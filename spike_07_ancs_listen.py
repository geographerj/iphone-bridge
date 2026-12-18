"""Spike 7: Live ANCS listener. Prove we can read incoming text content.

Subscribes to the Notification Source, and for each newly-added notification
asks the Control Point for its App Identifier, Title (sender) and Message
(body), then prints what comes back on the Data Source.

Run this, then send the iPhone a text (or wait for any notification).
"""

import asyncio
import struct

from winrt.windows.devices.bluetooth import BluetoothLEDevice
from winrt.windows.devices.bluetooth.genericattributeprofile import (
    GattClientCharacteristicConfigurationDescriptorValue as CCCD,
    GattWriteOption,
)
from winrt.windows.storage.streams import DataReader, DataWriter

BLE_ID = "BluetoothLE#BluetoothLE00:00:00:00:00:00-00:00:00:00:00:00"
ANCS_SVC = "7905f431-b5ce-4e99-a40f-4b1e122d00d0"
NOTIF_SOURCE = "9fbf120d-6301-42d9-8c58-25e699a21dbd"
CONTROL_POINT = "69d1d8f3-45e1-49a8-9821-9bbdfdaad9d9"
DATA_SOURCE = "22eac6e9-24d6-4bb5-be44-b36ace7c7bfb"

EVENT = {0: "Added", 1: "Modified", 2: "Removed"}
CATEGORY = {0: "Other", 1: "IncomingCall", 2: "MissedCall", 3: "Voicemail",
            4: "Social", 5: "Schedule", 6: "Email", 7: "News",
            8: "Health", 9: "Finance", 10: "Location", 11: "Entertainment"}

_chars = {}
_pending = set()


def buf_to_bytes(buffer):
    if buffer is None or buffer.length == 0:
        return b""
    r = DataReader.from_buffer(buffer)
    return bytes(r.read_buffer(buffer.length))


def bytes_to_buf(data: bytes):
    w = DataWriter()
    w.write_bytes(list(data))
    return w.detach_buffer()


def on_notification_source(sender, args):
    data = buf_to_bytes(args.characteristic_value)
    if len(data) < 8:
        return
    event_id, flags, cat, cat_count = data[0], data[1], data[2], data[3]
    uid = struct.unpack("<I", data[4:8])[0]
    print(f"[NotifSource] {EVENT.get(event_id,'?')} cat={CATEGORY.get(cat,'?')} uid={uid}")
    if event_id == 0:  # Added -> request attributes
        _pending.add(uid)
        # CommandID 0 (GetNotificationAttributes), UID, then attr requests:
        #   AppId(0), Title(1)+maxlen, Message(3)+maxlen
        cmd = struct.pack("<BI", 0, uid)
        cmd += struct.pack("<B", 0)                    # App Identifier
        cmd += struct.pack("<BH", 1, 100)              # Title, max 100
        cmd += struct.pack("<BH", 3, 500)              # Message, max 500
        cp = _chars["cp"]
        asyncio.run_coroutine_threadsafe(
            _write_cp(cp, cmd), _loop)


async def _write_cp(cp, cmd):
    try:
        await cp.write_value_async(bytes_to_buf(cmd), GattWriteOption.WRITE_WITH_RESPONSE)
    except Exception as e:
        print("  control-point write error:", e)


def on_data_source(sender, args):
    data = buf_to_bytes(args.characteristic_value)
    if len(data) < 5 or data[0] != 0:
        return
    uid = struct.unpack("<I", data[1:5])[0]
    i = 5
    attrs = {}
    names = {0: "app", 1: "sender", 3: "message"}
    while i + 3 <= len(data):
        attr_id = data[i]
        length = struct.unpack("<H", data[i+1:i+3])[0]
        i += 3
        val = data[i:i+length].decode("utf-8", "replace")
        i += length
        attrs[names.get(attr_id, attr_id)] = val
    _pending.discard(uid)
    print(f"  >>> MESSAGE  from={attrs.get('sender','?')!r}  "
          f"body={attrs.get('message','?')!r}  app={attrs.get('app','?')}")


async def main():
    global _loop
    _loop = asyncio.get_running_loop()
    print("Connecting to iPhone BLE...")
    dev = await BluetoothLEDevice.from_id_async(BLE_ID)
    svcs = await dev.get_gatt_services_async()
    ancs = next(svcs.services.get_at(i) for i in range(svcs.services.size)
                if str(svcs.services.get_at(i).uuid) == ANCS_SVC)
    chs = await ancs.get_characteristics_async()
    by_uuid = {str(chs.characteristics.get_at(i).uuid): chs.characteristics.get_at(i)
               for i in range(chs.characteristics.size)}
    ns = by_uuid[NOTIF_SOURCE]
    cp = by_uuid[CONTROL_POINT]
    ds = by_uuid[DATA_SOURCE]
    _chars["cp"] = cp

    # Data Source first, so replies land after we enable Notification Source
    ds.add_value_changed(on_data_source)
    r1 = await ds.write_client_characteristic_configuration_descriptor_async(CCCD.NOTIFY)
    print("Data Source subscribe:", r1)

    ns.add_value_changed(on_notification_source)
    r2 = await ns.write_client_characteristic_configuration_descriptor_async(CCCD.NOTIFY)
    print("Notification Source subscribe:", r2)

    # keep dev/ancs alive for the duration
    _chars["dev"] = dev
    _chars["ancs"] = ancs

    print("\nListening 90s. Send the iPhone a text now (or wait for any notification)...\n")
    await asyncio.sleep(90)
    print("\nDone listening.")


if __name__ == "__main__":
    asyncio.run(main())
