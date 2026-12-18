"""Phone functions for the bridge: contacts, send text, dial, incoming texts.

Everything talks to the paired iPhone over Bluetooth through Windows.
"""
import asyncio
import json
import quopri
import re
import struct
import time
from pathlib import Path

from winrt.windows.applicationmodel.calls import PhoneCallManager, PhoneLine
from winrt.windows.devices.bluetooth import (BluetoothCacheMode, BluetoothDevice,
                                             BluetoothLEDevice)
from winrt.windows.devices.bluetooth.genericattributeprofile import (
    GattClientCharacteristicConfigurationDescriptorValue as CCCD,
    GattCommunicationStatus, GattSession)
from winrt.windows.devices.enumeration import DeviceInformation
from winrt.windows.storage.streams import DataReader, DataWriter

from obex import (MapClient, ObexError, PBAP_TARGET, PBAP_UUID_SHORT, build_bmessage)

DATA = Path(__file__).parent / "data"
CONTACTS_FILE = DATA / "contacts.json"
BUSY_HINT = ("Phone Link is holding the iPhone's message connection. Turn off the "
             "iPhone toggle in Phone Link (or quit Phone Link) and try again.")


def norm(number):
    """Number as a comparison key: digits only, US leading 1 dropped. Never shortened further,
    so numbers from different countries cannot collide."""
    d = re.sub(r"\D", "", number or "")
    return d[1:] if len(d) == 11 and d[0] == "1" else d


async def find_iphone():
    """Return (classic BluetoothDevice, LE device id) for the paired iPhone."""
    sel = BluetoothDevice.get_device_selector_from_pairing_state(True)
    infos = await DeviceInformation.find_all_async_aqs_filter(sel)
    classic = None
    for i in range(infos.size):
        dev = await BluetoothDevice.from_id_async(infos.get_at(i).id)
        if dev is None:
            continue
        res = await dev.get_rfcomm_services_with_cache_mode_async(BluetoothCacheMode.CACHED)
        shorts = {str(res.services.get_at(j).service_id.uuid)[4:8].upper()
                  for j in range(res.services.size)}
        if "111F" in shorts and ("1132" in shorts or "112F" in shorts):
            if classic is not None and classic.bluetooth_address != dev.bluetooth_address:
                raise RuntimeError("More than one paired phone offers texting. Unpair the one you do "
                                   "not want this app to use.")
            classic = dev
    le_id = None
    sel = BluetoothLEDevice.get_device_selector_from_pairing_state(True)
    infos = await DeviceInformation.find_all_async_aqs_filter(sel)
    for i in range(infos.size):
        if "iphone" in infos.get_at(i).name.lower() or infos.size == 1:
            le_id = infos.get_at(i).id
    return classic, le_id


async def status():
    out = {"paired": False, "connected": False, "messages_offered": False,
           "contacts_offered": False, "line": None, "can_dial": False}
    dev, le_id = await find_iphone()
    if dev is None:
        return out
    out["paired"] = True
    out["name"] = dev.name
    out["connected"] = int(dev.connection_status) == 1
    res = await dev.get_rfcomm_services_with_cache_mode_async(BluetoothCacheMode.UNCACHED)
    shorts = {str(res.services.get_at(j).service_id.uuid)[4:8].upper()
              for j in range(res.services.size)}
    out["messages_offered"] = "1132" in shorts
    out["contacts_offered"] = "112F" in shorts
    out["notifications_device"] = bool(le_id)
    try:
        line = await _line()
        if line is not None:
            out["line"] = line.display_name
            out["can_dial"] = bool(line.can_dial)
    except Exception as e:
        out["line_error"] = repr(e)
    return out


# ---------- contacts (PBAP) ----------

PHOTOS = DATA / "photos"


def _unfold(raw: bytes):
    text = raw.decode("utf-8", "replace").replace("=\r\n", "").replace("=\n", "")
    return re.sub(r"\r?\n[ \t]", "", text)        # vCard 3.0 folded lines


def _cards(raw: bytes):
    for card in re.split(r"BEGIN:VCARD", _unfold(raw), flags=re.I)[1:]:
        rows = []
        for line in card.splitlines():
            if ":" not in line:
                continue
            key, val = line.split(":", 1)
            ku = key.upper()
            if "QUOTED-PRINTABLE" in ku:
                val = quopri.decodestring(val.encode()).decode("utf-8", "replace")
            rows.append((ku.split(";")[0].split(".")[-1], ku, val))
        yield rows


def _name_of(rows):
    name = n_name = ""
    for field, _, val in rows:
        if field == "FN":
            name = val.strip()
        elif field == "N":
            parts = [x.strip() for x in val.split(";")]
            n_name = " ".join(x for x in (parts[1:2] + parts[0:1]) if x)
    return (name or n_name).replace("\\,", ",").replace("\\;", ";")


def _parse_vcards(raw: bytes, save_photos=False):
    import base64
    import secrets
    people = []
    if save_photos:
        PHOTOS.mkdir(parents=True, exist_ok=True)
        for old in PHOTOS.glob("*.jpg"):
            old.unlink()
    for rows in _cards(raw):
        phones, photo = [], None
        for field, ku, val in rows:
            if field == "TEL" and val.strip():
                label = next((t for t in ("CELL", "IPHONE", "HOME", "WORK") if t in ku), "")
                phones.append({"number": val.strip(), "label": label.lower()})
            elif field == "PHOTO" and save_photos and photo is None:
                try:
                    data = base64.b64decode(val, validate=False)
                    if data[:2] == b"\xff\xd8" and len(data) < 2_000_000:      # JPEG only
                        photo = secrets.token_hex(12)
                        (PHOTOS / f"{photo}.jpg").write_bytes(data)
                except Exception:
                    photo = None
        name = _name_of(rows)
        if name and phones:
            person = {"name": name, "phones": phones}
            if photo:
                person["photo"] = photo
            people.append(person)
        elif photo:
            (PHOTOS / f"{photo}.jpg").unlink(missing_ok=True)      # contact not kept: do not keep its picture
    people.sort(key=lambda x: x["name"].lower())
    return people


async def _pbap(name, params):
    dev, _ = await find_iphone()
    if dev is None:
        raise RuntimeError("No paired iPhone found")
    c = MapClient(dev.bluetooth_address, timeout=60, service=PBAP_UUID_SHORT, target=PBAP_TARGET)
    try:
        await c.open()
        await c.connect()
        raw, _ = await c.get("x-bt/phonebook", name=name, app_params=params)
        return raw
    finally:
        await c.close()


async def contacts(refresh=False):
    if CONTACTS_FILE.exists() and not refresh:
        return json.loads(CONTACTS_FILE.read_text(encoding="utf-8"))
    # vCard 3.0, fields N, FN, PHOTO, TEL only
    flt = struct.pack(">Q", (1 << 1) | (1 << 2) | (1 << 3) | (1 << 7))
    raw = await _pbap("telecom/pb.vcf", bytes([0x04, 2, 0xFF, 0xFF, 0x07, 1, 1, 0x06, 8]) + flt)
    people = _parse_vcards(raw, save_photos=True)
    DATA.mkdir(exist_ok=True)
    tmp = CONTACTS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(people, ensure_ascii=False), encoding="utf-8")
    tmp.replace(CONTACTS_FILE)
    return people


async def call_history(limit=100):
    """Recent calls from the phone, newest first: name, number, kind (missed/received/dialed), ts."""
    from datetime import datetime as _dt
    raw = await _pbap("telecom/cch.vcf", bytes([0x04, 2, 0, limit, 0x07, 1, 1]))
    calls = []
    for rows in _cards(raw):
        number = kind = stamp = ""
        for field, ku, val in rows:
            if field == "TEL" and not number:
                number = val.strip()
            elif field == "X-IRMC-CALL-DATETIME":
                kind = next((k for k in ("MISSED", "RECEIVED", "DIALED") if k in ku), "")
                stamp = val.strip()
        try:
            ts = _dt.strptime(stamp[:15], "%Y%m%dT%H%M%S").timestamp()
        except ValueError:
            continue
        calls.append({"name": _name_of(rows), "number": number, "kind": kind.lower(), "ts": ts})
    calls.sort(key=lambda c: -c["ts"])
    return calls


# ---------- texts (MAP): one shared session for sending and reading the inbox ----------

import xml.etree.ElementTree as ET
from datetime import datetime

_map = None


async def _map_session():
    """Return a connected MapClient sitting in telecom/msg. Reused across calls."""
    global _map
    if _map is not None:
        return _map
    dev, _ = await find_iphone()
    if dev is None:
        raise RuntimeError("No paired iPhone found")
    c = MapClient(dev.bluetooth_address)
    try:
        try:
            await c.open()
        except OSError as e:
            if getattr(e, "winerror", None) == 10048 or 10048 in e.args:
                raise RuntimeError(BUSY_HINT) from e
            raise
        await c.connect()
        await c.setpath("telecom")
        await c.setpath("msg")
    except BaseException:
        await c.close()
        raise
    _map = c
    return c


async def _map_drop():
    global _map
    c, _map = _map, None
    if c is not None:
        await c.close()


async def send_text(to_number, text):
    # Check the session with a harmless read first, reconnecting if it went stale.
    # The push itself is tried exactly once so a text can never go out twice.
    c = await _map_session()
    try:
        await c.get("x-obex/folder-listing", app_params=bytes([0x01, 2, 0, 1]))
    except Exception:
        await _map_drop()
        c = await _map_session()
    try:
        await c.push_message("outbox", build_bmessage(to_number, text))
    except ObexError as e:
        await _map_drop()
        raise RuntimeError(f"The phone refused the text, so it was not sent ({e}).") from e
    except Exception as e:
        await _map_drop()
        raise RuntimeError("The phone did not confirm the text. It may have been sent anyway. "
                           "Check the phone before sending it again.") from e


def _body_of(bmessage: bytes):
    t = bmessage.decode("utf-8", "replace")
    a, b = t.find("BEGIN:MSG"), t.rfind("END:MSG")
    if a < 0 or b < 0:
        return ""
    return t[a + len("BEGIN:MSG"):b].strip("\r\n")


listing = {"count": 0, "newest": 0, "new": 0, "at": 0}   # what the phone offered on the last poll


async def reconnect():
    """Drop the message session so the next poll opens a fresh one."""
    await _map_drop()


async def fetch_inbox(known_handles, limit=50):
    """Return new incoming texts as dicts. known_handles: set of handles already stored."""
    try:
        c = await _map_session()
        data, _ = await c.get("x-bt/MAP-msg-listing", name="inbox",
                              app_params=bytes([0x01, 2, 0, limit]))
        out = []
        items = list(ET.fromstring(data.decode("utf-8", "replace")))
        newest = 0
        for m in items:
            try:
                newest = max(newest, datetime.strptime(m.attrib.get("datetime", "")[:15], "%Y%m%dT%H%M%S").timestamp())
            except ValueError:
                pass
        listing.update(count=len(items), newest=newest, at=time.time())
        for m in items:
            a = m.attrib
            h = a.get("handle")
            if not h or h in known_handles:
                continue
            try:
                body, _ = await c.get("x-bt/message", name=h, app_params=bytes([0x0A, 1, 0, 0x14, 1, 1]))
            except ObexError:
                body = b""      # phone will not hand this one over: keep its subject line and move on
            try:
                ts = datetime.strptime(a.get("datetime", "")[:15], "%Y%m%dT%H%M%S").timestamp()
            except ValueError:
                ts = time.time()
            out.append({"handle": h, "read": a.get("read") == "yes",
                        "number": a.get("sender_addressing") or a.get("sender_name") or "",
                        "name": a.get("sender_name") or "", "ts": ts,
                        "body": _body_of(body) or a.get("subject", "")})
        listing["new"] = len(out)
        return out
    except Exception:
        await _map_drop()
        raise


async def mark_read(handles):
    """Mark messages read on the phone. Returns how many the phone accepted. Raises ObexError if refused."""
    done = 0
    try:
        c = await _map_session()
        for h in handles:
            await c.set_read(h, True)
            done += 1
    except ObexError:
        raise
    except Exception:
        await _map_drop()
        raise
    return done


# ---------- place a call ----------

async def _line():
    store = await PhoneCallManager.request_store_async()
    guid = await store.get_default_line_async()
    return await PhoneLine.from_id_async(guid)


async def dial(number, name=""):
    line = await _line()
    if line is None or not line.can_dial:
        raise RuntimeError("Windows reports no phone line that can dial right now")
    line.dial(number, name or number)


# ---------- incoming texts (ANCS) ----------

ANCS_SVC = "7905f431-b5ce-4e99-a40f-4b1e122d00d0"
NOTIF_SOURCE = "9fbf120d-6301-42d9-8c58-25e699a21dbd"
CONTROL_POINT = "69d1d8f3-45e1-49a8-9821-9bbdfdaad9d9"
DATA_SOURCE = "22eac6e9-24d6-4bb5-be44-b36ace7c7bfb"
ATTRS = ((0, None), (1, 120), (3, 2000), (5, None))  # app, title, message, date


def _buf_bytes(buffer):
    if buffer is None or buffer.length == 0:
        return b""
    return bytes(DataReader.from_buffer(buffer).read_buffer(buffer.length))


def _bytes_buf(data):
    w = DataWriter()
    w.write_bytes(bytes(data))
    return w.detach_buffer()


class AncsListener:
    """Receives iPhone notifications. on_message(dict) is called on the event loop."""

    def __init__(self, on_message):
        self.on_message = on_message
        self.running = False
        self.error = None
        self._buf = b""
        self._flags = {}
        self._keep = []

    async def start(self):
        self.loop = asyncio.get_running_loop()
        _, le_id = await find_iphone()
        if not le_id:
            raise RuntimeError("No paired iPhone (low energy) found")
        dev = await BluetoothLEDevice.from_id_async(le_id)
        session = await GattSession.from_device_id_async(dev.bluetooth_device_id)
        session.maintain_connection = True
        await asyncio.sleep(3)
        svcs = await dev.get_gatt_services_async()
        ancs = next((svcs.services.get_at(i) for i in range(svcs.services.size)
                     if str(svcs.services.get_at(i).uuid) == ANCS_SVC), None)
        if ancs is None:
            raise RuntimeError("iPhone is not exposing notifications. On the iPhone open "
                               "Settings, Bluetooth, this PC, and turn on Share System Notifications.")
        chs = await ancs.get_characteristics_async()
        by = {str(chs.characteristics.get_at(i).uuid): chs.characteristics.get_at(i)
              for i in range(chs.characteristics.size)}
        ns, self.cp, ds = by[NOTIF_SOURCE], by[CONTROL_POINT], by[DATA_SOURCE]
        ds.add_value_changed(self._on_data)
        ns.add_value_changed(self._on_notif)
        for ch, label in ((ds, "data"), (ns, "notifications")):
            ok = False
            for _ in range(8):
                try:
                    r = await ch.write_client_characteristic_configuration_descriptor_async(CCCD.NOTIFY)
                    if r == GattCommunicationStatus.SUCCESS:
                        ok = True
                        break
                except Exception as e:
                    self.error = repr(e)
                await asyncio.sleep(2)
            if not ok:
                raise RuntimeError(f"Could not subscribe to {label}: {self.error}")
        self._keep = [dev, session, ancs, ns, ds]
        self.running, self.error = True, None

    def _on_notif(self, sender, args):
        data = _buf_bytes(args.characteristic_value)
        if len(data) < 8 or data[0] != 0:      # only "added"
            return
        uid = struct.unpack("<I", data[4:8])[0]
        self._flags[uid] = {"preexisting": bool(data[1] & 0x04), "category": data[2]}
        cmd = struct.pack("<BI", 0, uid)
        for attr, maxlen in ATTRS:
            cmd += bytes([attr]) + (struct.pack("<H", maxlen) if maxlen else b"")
        self.loop.call_soon_threadsafe(lambda: asyncio.ensure_future(self._write(cmd)))

    async def _write(self, cmd):
        try:
            await self.cp.write_value_async(_bytes_buf(cmd))
        except Exception as e:
            self.error = repr(e)

    def _on_data(self, sender, args):
        data = _buf_bytes(args.characteristic_value)
        self.loop.call_soon_threadsafe(self._feed, data)

    def _feed(self, data):
        self._buf += data
        if len(self._buf) > 8192:
            self._buf = data
        parsed = self._try_parse(self._buf)
        if parsed is not None:
            self._buf = b""
            self.on_message(parsed)

    def _try_parse(self, buf):
        if len(buf) < 5 or buf[0] != 0:
            return {} if False else None
        uid = struct.unpack("<I", buf[1:5])[0]
        i, vals = 5, {}
        for _ in ATTRS:
            if i + 3 > len(buf):
                return None
            attr, n = buf[i], struct.unpack("<H", buf[i + 1:i + 3])[0]
            if i + 3 + n > len(buf):
                return None
            vals[attr] = buf[i + 3:i + 3 + n].decode("utf-8", "replace")
            i += 3 + n
        meta = self._flags.pop(uid, {})
        return {"uid": uid, "app": vals.get(0, ""), "sender": vals.get(1, ""),
                "body": vals.get(3, ""), "date": vals.get(5, ""),
                "preexisting": meta.get("preexisting", False),
                "category": meta.get("category"), "received": time.time()}
