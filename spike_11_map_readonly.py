"""Spike 11: Open a MAP session to the iPhone and look around. Sends no text."""
import asyncio
import sys

import sys, os; sys.path.insert(0, os.path.join(os.path.dirname(__file__), "app")); from obex import MapClient, ObexError

sys.stdout.reconfigure(encoding="utf-8")
IPHONE_MAC = 0x000000000000


async def main():
    c = MapClient(IPHONE_MAC)
    try:
        await c.open()
        print("RFCOMM socket to MAS: OPEN")
        cid = await c.connect()
        print(f"OBEX MAP session GRANTED, connection id {cid}, max packet {c.max_pkt}")
        for step in ("telecom", "msg"):
            try:
                await c.setpath(step)
                print(f"setpath {step}: ok")
            except ObexError as e:
                print(e)
        try:
            data, _ = await c.get("x-obex/folder-listing", app_params=bytes([0x01, 2, 0, 20]))
            print("folder listing:\n", data.decode("utf-8", "replace"))
        except ObexError as e:
            print(e)
        for folder in ("inbox", "sent", "outbox"):
            try:
                data, hdrs = await c.get("x-bt/MAP-msg-listing", name=folder,
                                         app_params=bytes([0x01, 2, 0, 3]))
                print(f"{folder} listing: {len(data)} bytes, headers={[(hex(h), v.hex()) for h, v in hdrs]}")
                # print structure only, not message content
                print("   ", data.decode("utf-8", "replace")[:160].replace("\n", " "))
            except ObexError as e:
                print(e)
    except Exception as e:
        print("FAILED:", repr(e))
    finally:
        await c.close()
        print("closed")


asyncio.run(main())
