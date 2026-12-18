"""Spike 3: Diagnose why the RFCOMM/MAS channel won't open.

Checks: (a) live connection status, (b) what RFCOMM services Windows can
enumerate via the device selector (not the stale cache), (c) the actual
host/service name the cached MAS record hands us, (d) whether a known
system consumer (Phone Link) is running and might hold the channel.
"""

import asyncio
import subprocess

import winrt.windows.networking  # noqa: F401
from winrt.windows.devices.bluetooth import BluetoothDevice, BluetoothCacheMode
from winrt.windows.devices.bluetooth.rfcomm import RfcommDeviceService
from winrt.windows.devices.enumeration import DeviceInformation

IPHONE_MAC = 0x000000000000


async def main():
    device = await BluetoothDevice.from_bluetooth_address_async(IPHONE_MAC)
    print(f"(a) name={device.name}  connection_status={device.connection_status} "
          f"(0=Disconnected, 1=Connected)")

    print("\n(b) Enumerating RFCOMM services Windows knows for this device (selector):")
    # Build a device selector for all RFCOMM services, then filter to the iPhone
    selector = RfcommDeviceService.get_device_selector_for_all_services()  # may not exist
    try:
        infos = await DeviceInformation.find_all_async_aqs_filter(selector)
        print(f"    {infos.size} RFCOMM service endpoints total on this PC")
        for i in range(infos.size):
            info = infos.get_at(i)
            if "000000000000" in info.id.lower() or "iphone" in info.name.lower():
                print(f"      MATCH: {info.name}  |  {info.id}")
    except Exception as e:
        print(f"    selector enumeration failed: {e}")

    print("\n(c) Cached MAS record details:")
    result = await device.get_rfcomm_services_with_cache_mode_async(BluetoothCacheMode.CACHED)
    for i in range(result.services.size):
        svc = result.services.get_at(i)
        if str(svc.service_id.uuid)[4:8].upper() == "1132":
            try:
                host = svc.connection_host_name
                port = svc.connection_service_name
                print(f"    host={host.raw_name if host else None}  service_name={port}")
            except Exception as e:
                print(f"    could not read host/service: {e}")

    print("\n(d) Is Phone Link / a system MAP consumer running?")
    out = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "Get-Process | Where-Object {$_.ProcessName -match "
         "'PhoneExperienceHost|YourPhone|CrossDevice'} | "
         "Select-Object ProcessName,Id | Format-Table -AutoSize | Out-String"],
        capture_output=True, text=True)
    print("   ", (out.stdout.strip() or "none found"))


if __name__ == "__main__":
    asyncio.run(main())
