"""Spike 8: ANCS listener that HOLDS the BLE link open via GattSession.

iPhones drop idle BLE links. GattSession.maintain_connection=True tells
Windows to keep paging the phone so notifications keep flowing. Retries the
subscribe until the link is actually up, then listens and decodes incoming
message content.
"""

import asyncio
import struct

from winrt.windows.devices.bluetooth import BluetoothLEDevice
from winrt.windows.devices.bluetooth.genericattributeprofile import (
    GattSession,
    GattClientCharacteristicConfigurationDescriptorValue as CCCD,
    GattWriteOption,
    GattCommunicationStatus,
)
from winrt.windows.storage.streams import DataReader, DataWriter

BLE_ID = "BluetoothLE#BluetoothLE00:00:00:00:00:00-00:00:00:00:00:00"
ANCS_SVC = "7905f431-b5ce-4e99-a40f-4b1e122d00d0"
NOTIF_SOURCE = "9fbf120d-6301-42d9-8c58-25e699a21dbd"
CONTROL_POINT = "69d1d8f3-45e1-49a8-9821-9bbdfdaad9d9"
DATA_SOURCE = "22eac6e9-24d6-4bb5-be44-b36ace7c7bfb"

EVENT = {0: "Added", 1: "Modified", 2: "Removed"}
CATEGORY = {0: "Other", 1: "IncomingCall", 2: "MissedCall", 3: "Voicemail",
            4: "Social", 5: "Schedule", 6: "Email", 7: "News", 8: "Health",
            9: "Finance", 10: "Location", 11: "Entertainment"}

state = {}


def buf_to_bytes(buffer):
    if buffer is None or buffer.length == 0:
        return b""
    r = DataReader.from_buffer(buffer)
    return bytes(r.read_buffer(buffer.length))


def bytes_to_buf(data: bytes):
    w = DataWriter()
    w.write_bytes(bytes(data))
    return w.detach_buffer()


def on_notification_source(sender, args):
    data = buf_to_bytes(args.characteristic_value)
    if len(data) < 8:
        return
    event_id, flags, cat, cat_count = data[0], data[1], data[2], data[3]
    uid = struct.unpack("<I", data[4:8])[0]
    print(f"[notif] {EVENT.get(event_id,'?'):8s} cat={CATEGORY.get(cat,'?'):12s} uid={uid}", flush=True)
    if event_id == 0:
        cmd = struct.pack("<BI", 0, uid)
        cmd += struct.pack("<B", 0)          # App Identifier
        cmd += struct.pack("<BH", 1, 100)    # Title (sender)
        cmd += struct.pack("<BH", 3, 500)    # Message (body)
        asyncio.run_coroutine_threadsafe(_write_cp(cmd), state["loop"])


async def _write_cp(cmd):
    try:
        # 1-arg form defaults to write-with-response (required by ANCS CP)
        await state["cp"].write_value_async(bytes_to_buf(cmd))
    except Exception as e:
        print("  cp write error:", e, flush=True)


def on_data_source(sender, args):
    data = buf_to_bytes(args.characteristic_value)
    if len(data) < 5 or data[0] != 0:
        return
    i = 5
    names = {0: "app", 1: "sender", 3: "message"}
    attrs = {}
    while i + 3 <= len(data):
        attr_id = data[i]
        length = struct.unpack("<H", data[i+1:i+3])[0]
        i += 3
        attrs[names.get(attr_id, attr_id)] = data[i:i+length].decode("utf-8", "replace")
        i += length
    print(f"  >>> from={attrs.get('sender','?')!r} body={attrs.get('message','?')!r} "
          f"app={attrs.get('app','?')}", flush=True)


async def subscribe_with_retry(char, label, tries=10):
    for n in range(1, tries + 1):
        try:
            r = await char.write_client_characteristic_configuration_descriptor_async(CCCD.NOTIFY)
            if r == GattCommunicationStatus.SUCCESS:
                print(f"  {label}: subscribed")
                return True
            print(f"  {label}: status={r} (try {n}), waiting for link...")
        except Exception as e:
            print(f"  {label}: {e} (try {n})")
        await asyncio.sleep(2)
    return False


async def main():
    state["loop"] = asyncio.get_running_loop()
    print("Opening device + GattSession (maintain_connection=True)...")
    dev = await BluetoothLEDevice.from_id_async(BLE_ID)
    session = await GattSession.from_device_id_async(dev.bluetooth_device_id)
    session.maintain_connection = True
    state["dev"], state["session"] = dev, session

    # give Windows a moment to bring the link up
    await asyncio.sleep(3)
    print("  session.can_maintain_connection =", session.can_maintain_connection)

    svcs = await dev.get_gatt_services_async()
    ancs = next(svcs.services.get_at(i) for i in range(svcs.services.size)
                if str(svcs.services.get_at(i).uuid) == ANCS_SVC)
    chs = await ancs.get_characteristics_async()
    by = {str(chs.characteristics.get_at(i).uuid): chs.characteristics.get_at(i)
          for i in range(chs.characteristics.size)}
    ns, cp, ds = by[NOTIF_SOURCE], by[CONTROL_POINT], by[DATA_SOURCE]
    state["cp"] = cp

    ds.add_value_changed(on_data_source)
    ns.add_value_changed(on_notification_source)
    await subscribe_with_retry(ds, "DataSource")
    await subscribe_with_retry(ns, "NotifSource")

    print("\nListening 5 min. Trigger the incoming text whenever...\n", flush=True)
    for t in range(30):
        await asyncio.sleep(10)
    print("\nDone.", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
