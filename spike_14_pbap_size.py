"""Spike 14: Open a phonebook (PBAP) session and ask only for the contact COUNT."""
import asyncio
import struct
import sys

import sys, os; sys.path.insert(0, os.path.join(os.path.dirname(__file__), "app")); from obex import MapClient, PBAP_TARGET, PBAP_UUID_SHORT

sys.stdout.reconfigure(encoding="utf-8")


async def main():
    c = MapClient(0x000000000000, service=PBAP_UUID_SHORT, target=PBAP_TARGET)
    try:
        await c.open()
        print("RFCOMM to phonebook: OPEN")
        print("session granted, id", await c.connect())
        data, hdrs = await c.get("x-bt/phonebook", name="telecom/pb.vcf",
                                 app_params=bytes([0x04, 2, 0, 0]))
        for hi, val in hdrs:
            if hi == 0x4C and val[:2] == b"\x08\x02":
                print("contacts on phone:", struct.unpack(">H", val[2:4])[0])
        print("body bytes:", len(data))
    except Exception as e:
        print("FAILED:", repr(e))
    finally:
        await c.close()


asyncio.run(main())
