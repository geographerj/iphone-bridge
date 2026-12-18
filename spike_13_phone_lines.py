"""Spike 13: List phone lines visible to a plain desktop process. Read-only."""
import asyncio
import sys

from winrt.windows.applicationmodel.calls import PhoneCallManager, PhoneLine

sys.stdout.reconfigure(encoding="utf-8")


async def main():
    store = await PhoneCallManager.request_store_async()
    try:
        guid = await store.get_default_line_async()
        print("default line id:", guid)
    except Exception as e:
        print("default line:", repr(e))
    watcher = store.request_line_watcher()
    found = []
    done = asyncio.Event()
    loop = asyncio.get_running_loop()
    watcher.add_line_added(lambda w, a: found.append(a.line_id))
    watcher.add_enumeration_completed(lambda w, a: loop.call_soon_threadsafe(done.set))
    watcher.start()
    try:
        await asyncio.wait_for(done.wait(), 10)
    except asyncio.TimeoutError:
        print("line enumeration timed out")
    watcher.stop()
    print("lines found:", len(found))
    for lid in found:
        try:
            line = await PhoneLine.from_id_async(lid)
            print("  ", lid, "| name:", line.display_name, "| transport:", line.transport,
                  "| can dial:", line.can_dial, "| network:", line.network_name,
                  "| device id:", line.transport_device_id)
        except Exception as e:
            print("  ", lid, repr(e))


asyncio.run(main())
