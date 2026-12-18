"""Spike 10: Read-only snapshot of the current iPhone classic link.

Reports connection status, cached and live SDP service lists, and whether
the Message Access Server (0x1132) is offered right now. Sends nothing.
"""
import asyncio
import sys

from winrt.windows.devices.bluetooth import BluetoothDevice, BluetoothCacheMode

sys.stdout.reconfigure(encoding="utf-8")
IPHONE_MAC = 0x000000000000


async def services(dev, mode):
    res = await dev.get_rfcomm_services_with_cache_mode_async(mode)
    out = []
    for i in range(res.services.size):
        s = res.services.get_at(i)
        out.append((str(s.service_id.uuid)[4:8].upper(), s.connection_service_name,
                    str(s.device_access_information.current_status)))
    return res.error, out


async def main():
    dev = await BluetoothDevice.from_bluetooth_address_async(IPHONE_MAC)
    if dev is None:
        print("could not open device")
        return
    print("name:", dev.name, "| status:", int(dev.connection_status),
          "(1=connected) | id:", dev.device_id)
    for label, mode in (("cached", BluetoothCacheMode.CACHED),
                        ("live", BluetoothCacheMode.UNCACHED)):
        try:
            err, svcs = await services(dev, mode)
            print(f"{label}: error={err} count={len(svcs)}")
            for short, chan, access in svcs:
                print(f"   {short}  chan={chan!r}  access={access}")
        except Exception as e:
            print(f"{label}: exception {e!r}")


asyncio.run(main())
