"""Spike 12: Can a plain desktop Python process see the Windows calling API
for the iPhone? Enumerates only. Does not register, dial or answer."""
import asyncio
import sys

from winrt.windows.applicationmodel.calls import PhoneLineTransportDevice, PhoneCallManager
from winrt.windows.devices.enumeration import DeviceInformation

sys.stdout.reconfigure(encoding="utf-8")


async def main():
    sel = PhoneLineTransportDevice.get_device_selector()
    infos = await DeviceInformation.find_all_async_aqs_filter(sel)
    print("transport devices:", infos.size)
    for i in range(infos.size):
        info = infos.get_at(i)
        print(" ", info.name, "|", info.id)
        dev = PhoneLineTransportDevice.from_id(info.id)
        if dev is None:
            print("   from_id returned None")
            continue
        print("   transport:", dev.transport, "| registered to this app:", dev.is_registered())
        for attr in ("audio_routing_status", "in_band_ringing_enabled"):
            try:
                print(f"   {attr}:", getattr(dev, attr))
            except Exception as e:
                print(f"   {attr}: {e!r}")
        try:
            access = await dev.request_access_async()
            print("   request_access:", access, "(1=allowed, 2=denied by user, 3=denied by system)")
        except Exception as e:
            print("   request_access exception:", repr(e))
    try:
        print("calling supported:", PhoneCallManager.is_call_active, PhoneCallManager.is_call_incoming)
        store = await PhoneCallManager.request_store_async()
        print("call store:", store)
    except Exception as e:
        print("call manager:", repr(e))


asyncio.run(main())
