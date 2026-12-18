"""Spike 6: Connect to the iPhone's BLE GATT server and confirm ANCS access.

Gate check for the whole receive half: can a Windows user app reach the
Apple Notification Center Service characteristics (Notification Source,
Control Point, Data Source), or does Windows/iOS block them?
"""

import asyncio

from winrt.windows.devices.bluetooth import BluetoothLEDevice
from winrt.windows.devices.bluetooth.genericattributeprofile import (
    GattCharacteristicProperties,
)

BLE_ID = "BluetoothLE#BluetoothLE00:00:00:00:00:00-00:00:00:00:00:00"

ANCS_SVC = "7905f431-b5ce-4e99-a40f-4b1e122d00d0"
CHARS = {
    "9fbf120d-6301-42d9-8c58-25e699a21dbd": "Notification Source (notify)",
    "69d1d8f3-45e1-49a8-9821-9bbdfdaad9d9": "Control Point (write)",
    "22eac6e9-24d6-4bb5-be44-b36ace7c7bfb": "Data Source (notify)",
}


async def main():
    print("Opening BLE device...")
    dev = await BluetoothLEDevice.from_id_async(BLE_ID)
    if dev is None:
        print("FAIL: could not open device"); return
    print(f"  name={dev.name}  status={dev.connection_status}")

    print("Enumerating GATT services...")
    svc_result = await dev.get_gatt_services_async()
    print(f"  status={svc_result.status}, {svc_result.services.size} services")
    ancs = None
    for i in range(svc_result.services.size):
        s = svc_result.services.get_at(i)
        u = str(s.uuid)
        mark = "  <-- ANCS" if u == ANCS_SVC else ""
        print(f"    {u}{mark}")
        if u == ANCS_SVC:
            ancs = s
    if ancs is None:
        print("\nANCS not found on this device.")
        return

    print("\nReading ANCS characteristics...")
    ch_result = await ancs.get_characteristics_async()
    print(f"  status={ch_result.status}, {ch_result.characteristics.size} chars")
    found = {}
    for i in range(ch_result.characteristics.size):
        c = ch_result.characteristics.get_at(i)
        u = str(c.uuid)
        props = c.characteristic_properties
        plist = []
        if props & GattCharacteristicProperties.NOTIFY: plist.append("NOTIFY")
        if props & GattCharacteristicProperties.WRITE: plist.append("WRITE")
        if props & GattCharacteristicProperties.READ: plist.append("READ")
        print(f"    {u}  {CHARS.get(u,'?')}  [{'|'.join(plist)}]")
        found[u] = c

    have_all = all(k in found for k in CHARS)
    print()
    if have_all:
        print("RESULT: all three ANCS characteristics reachable. Receive half is buildable.")
    else:
        print("RESULT: some ANCS characteristics missing/blocked.")


if __name__ == "__main__":
    asyncio.run(main())
