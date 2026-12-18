"""Spike 15: Shape of the MAP inbox listing and of one fetched message. Read-only.
Prints attribute names and masked values only."""
import asyncio, re, sys, os
import xml.etree.ElementTree as ET
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "app"))
from obex import MapClient, ObexError
sys.stdout.reconfigure(encoding="utf-8")

def mask(v):
    return re.sub(r"[A-Za-z]", "x", re.sub(r"\d", "9", v))[:60]

async def main():
    c = MapClient(0x000000000000)
    try:
        await c.open(); await c.connect()
        await c.setpath("telecom"); await c.setpath("msg")
        data, _ = await c.get("x-bt/MAP-msg-listing", name="inbox", app_params=bytes([0x01, 2, 0, 50]))
        root = ET.fromstring(data.decode("utf-8", "replace"))
        msgs = list(root)
        print("entries:", len(msgs))
        for m in msgs[:4]:
            print({k: (v if k in ("type","datetime","read","sent","size","attachment_size","text","reception_status","priority","protected") else mask(v)) for k, v in m.attrib.items()})
        print("types:", {m.attrib.get("type") for m in msgs}, "| datetimes:", [m.attrib.get("datetime") for m in msgs][:12])
        h = msgs[0].attrib["handle"]
        await c.setpath("inbox")
        for params in (bytes([0x0A,1,0,0x14,1,1]),):
            try:
                body, _ = await c.get("x-bt/message", name=h, app_params=params)
                print("message fetch ok, bytes:", len(body))
                print(mask(body.decode("utf-8","replace")).replace("\r\n", " | ")[:400])
            except ObexError as e:
                print("get message:", e)
    except Exception as e:
        print("FAILED:", repr(e))
    finally:
        await c.close()
asyncio.run(main())
