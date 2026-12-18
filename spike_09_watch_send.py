"""Spike 9: Watch the classic-Bluetooth link while Phone Link sends a text.

Polls the iPhone's classic BR/EDR connection status and does a live SDP
query each tick, watching whether the Message Access Server (0x1132)
becomes an ACTIVE serviced connection when Phone Link sends. Prints only on
change, timestamped, so we can correlate with the moment you hit send.
"""

import asyncio
import time

from winrt.windows.devices.bluetooth import BluetoothDevice, BluetoothCacheMode

IPHONE_MAC = 0x000000000000
MAS_SHORT = "1132"


def ts():
    return time.strftime("%H:%M:%S")


async def snapshot(dev):
    status = int(dev.connection_status)  # 0=Disconnected, 1=Connected
    try:
        res = await dev.get_rfcomm_services_with_cache_mode_async(
            BluetoothCacheMode.UNCACHED)
        svc_uuids = [str(res.services.get_at(i).service_id.uuid)[4:8].upper()
                     for i in range(res.services.size)]
    except Exception as e:
        svc_uuids = [f"err:{e}"]
    mas_live = MAS_SHORT in svc_uuids
    return status, len(svc_uuids), mas_live, svc_uuids


async def main():
    dev = await BluetoothDevice.from_bluetooth_address_async(IPHONE_MAC)
    print(f"{ts()} watching iPhone classic link. Send a text from Phone Link now...")
    print(f"{ts()} (status: 0=disconnected 1=connected | live SDP service count | MAS live?)")
    last = None
    for _ in range(90):  # ~3 min at 2s
        snap = await snapshot(dev)
        status, n, mas_live, uuids = snap
        key = (status, n, mas_live)
        if key != last:
            print(f"{ts()} status={status}  liveSDP={n}  MAS_live={mas_live}  {uuids}",
                  flush=True)
            last = key
        await asyncio.sleep(2)
    print(f"{ts()} done.")


if __name__ == "__main__":
    asyncio.run(main())
