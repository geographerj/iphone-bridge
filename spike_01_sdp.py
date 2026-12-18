"""Spike 1: Query the paired iPhone's RFCOMM (SDP) services.

Answers: does the iPhone advertise Message Access Service (MAS, UUID 0x1132)
to this PC at all? Also lists everything else it offers, uncached.
"""

import asyncio

from winrt.windows.devices.bluetooth import BluetoothDevice
from winrt.windows.devices.bluetooth.rfcomm import RfcommDeviceService
from winrt.windows.devices.enumeration import DeviceInformation

IPHONE_MAC = 0x000000000000

# Well-known RFCOMM service class UUIDs (short form 0x____)
KNOWN = {
    "1101": "Serial Port",
    "1105": "OBEX Object Push",
    "1106": "OBEX File Transfer",
    "110A": "Audio Source (A2DP)",
    "110C": "AVRCP Target",
    "110E": "AVRCP Controller",
    "1112": "Headset AG",
    "1115": "PANU",
    "1116": "NAP",
    "111F": "Handsfree AG",
    "112F": "Phonebook Access PSE (PBAP)",
    "1132": "Message Access Server (MAP MAS)  <-- THE ONE WE WANT",
    "1133": "Message Notification Server (MAP MNS)",
    "1134": "Message Access Profile",
}


async def main():
    print(f"Connecting to iPhone at {IPHONE_MAC:012X} ...")
    device = await BluetoothDevice.from_bluetooth_address_async(IPHONE_MAC)
    if device is None:
        print("FAIL: could not open BluetoothDevice (is it paired/in range?)")
        return
    print(f"Device: {device.name}, connection status: {device.connection_status}")

    # Uncached query forces a live SDP round-trip to the phone
    from winrt.windows.devices.bluetooth import BluetoothCacheMode
    result = await device.get_rfcomm_services_with_cache_mode_async(
        BluetoothCacheMode.UNCACHED
    )
    print(f"SDP query status: {result.error}")
    services = result.services
    print(f"\n{services.size} RFCOMM services advertised:")
    found_mas = False
    for i in range(services.size):
        svc = services.get_at(i)
        uuid = str(svc.service_id.uuid)
        short = uuid[4:8].upper()
        name = KNOWN.get(short, "?")
        print(f"  {uuid}  [{short}]  {name}")
        if short == "1132":
            found_mas = True

    print()
    if found_mas:
        print("RESULT: MAS is advertised. MAP client connection is worth attempting.")
    else:
        print("RESULT: No MAS advertised to this PC.")
        print("Next: check iPhone Settings > Bluetooth > (this PC) > 'Show Notifications',")
        print("then re-run. iPhones often gate MAP behind that per-device toggle.")


if __name__ == "__main__":
    asyncio.run(main())
