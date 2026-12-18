"""Spike 16: How much history will the phone hand over, and are attachments real?
Read-only. Prints counts, dates and sizes only. Run with the app stopped (one MAP slot)."""
import asyncio, os, struct, sys
import xml.etree.ElementTree as ET
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "app"))
from obex import MapClient, ObexError
from phone import find_iphone
sys.stdout.reconfigure(encoding="utf-8")


def size_of(hdrs):
    for hi, val in hdrs:
        if hi == 0x4C:
            i = 0
            while i + 2 <= len(val):
                tag, n = val[i], val[i + 1]
                if tag == 0x12:
                    return struct.unpack(">H", val[i + 2:i + 4])[0]
                i += 2 + n
    return None


async def listing(c, folder, params, label):
    try:
        data, hdrs = await c.get("x-bt/MAP-msg-listing", name=folder, app_params=params)
        msgs = list(ET.fromstring(data.decode("utf-8", "replace")))
        dates = sorted(m.attrib.get("datetime", "") for m in msgs)
        print(f"{label}: returned={len(msgs)} phone_says_total={size_of(hdrs)} "
              f"oldest={dates[0] if dates else '-'} newest={dates[-1] if dates else '-'} "
              f"senders={len({m.attrib.get('sender_addressing') for m in msgs})}")
        return msgs
    except ObexError as e:
        print(f"{label}: {e}")
        return []


async def main():
    dev, _ = await find_iphone()
    c = MapClient(dev.bluetooth_address, timeout=30)
    try:
        await c.open(); await c.connect()
        await c.setpath("telecom"); await c.setpath("msg")
        big = bytes([0x01, 2, 0x04, 0x00])                      # MaxListCount 1024
        msgs = await listing(c, "inbox", big, "inbox, ask for 1024")
        await listing(c, "inbox", big + bytes([0x02, 2, 0, 10]), "inbox, skip first 10")
        begin = b"20250101T000000"
        await listing(c, "inbox", big + bytes([0x04, len(begin)]) + begin, "inbox, since 2025-01-01")
        await listing(c, "inbox", big + bytes([0x06, 1, 2]), "inbox, read only")
        await listing(c, "inbox", big + bytes([0x03, 1, 0]), "inbox, all message types")
        for folder in ("sent", "outbox", "deleted"):
            await listing(c, folder, big, folder)
        photo = next((m for m in msgs if m.attrib.get("subject", "").startswith("Attachment")), None)
        if photo is not None:
            for att in (0, 1):
                try:
                    body, _ = await c.get("x-bt/message", name=photo.attrib["handle"],
                                          app_params=bytes([0x0A, 1, att, 0x14, 1, 1]))
                    print(f"photo message, attachment={att}: {len(body)} bytes returned "
                          f"(listing size={photo.attrib.get('size')} attachment_size={photo.attrib.get('attachment_size')})")
                except ObexError as e:
                    print(f"photo message, attachment={att}: {e}")
        else:
            print("no attachment message in the listing to test")
    except Exception as e:
        print("FAILED:", repr(e))
    finally:
        await c.close()

asyncio.run(main())
