"""Spike 17: Does the phone share call history and contact photos over the phonebook link?
Read-only. Prints counts and field names only."""
import asyncio, os, re, struct, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "app"))
from obex import MapClient, ObexError, PBAP_TARGET, PBAP_UUID_SHORT
from phone import find_iphone
sys.stdout.reconfigure(encoding="utf-8")

async def main():
    dev, _ = await find_iphone()
    c = MapClient(dev.bluetooth_address, timeout=60, service=PBAP_UUID_SHORT, target=PBAP_TARGET)
    try:
        await c.open(); await c.connect()
        for book in ("telecom/cch.vcf", "telecom/ich.vcf", "telecom/och.vcf", "telecom/mch.vcf"):
            try:
                raw, _ = await c.get("x-bt/phonebook", name=book, app_params=bytes([0x04, 2, 0, 25, 0x07, 1, 1]))
                t = raw.decode("utf-8", "replace")
                cards = t.count("BEGIN:VCARD")
                fields = sorted({l.split(":")[0].split(";")[0] for l in t.splitlines() if ":" in l})
                stamps = re.findall(r"X-IRMC-CALL-DATETIME;?([A-Z]*):(\S+)", t)
                print(f"{book}: {cards} entries, fields={fields}, kinds={sorted({k for k,_ in stamps})}, "
                      f"newest={max((s for _,s in stamps), default='-')}")
            except ObexError as e:
                print(f"{book}: {e}")
        # photos: vCard 3.0 with PHOTO attribute bit (bit 3) plus N, FN, TEL (bits 1,2,7)
        flt = struct.pack(">Q", (1 << 1) | (1 << 2) | (1 << 3) | (1 << 7))
        try:
            raw, _ = await c.get("x-bt/phonebook", name="telecom/pb.vcf",
                                 app_params=bytes([0x04, 2, 0, 40, 0x07, 1, 1, 0x06, 8]) + flt)
            t = raw.decode("utf-8", "replace")
            print(f"first 40 contacts with photos requested: {len(raw)} bytes, cards={t.count('BEGIN:VCARD')}, "
                  f"with PHOTO={len(re.findall(r'^PHOTO', t, flags=re.M))}")
        except ObexError as e:
            print("photos:", e)
    except Exception as e:
        print("FAILED:", repr(e))
    finally:
        await c.close()
asyncio.run(main())
