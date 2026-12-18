"""Spike 2: Open an OBEX session against the iPhone's Message Access Service.

Steps: find the MAS RFCOMM service -> open StreamSocket -> send OBEX CONNECT
with the MAS target UUID -> read the response. 0xA0 = phone accepted us as a
MAP client; anything else tells us where the wall is.
"""

import asyncio
import struct

from winrt.windows.devices.bluetooth import BluetoothDevice, BluetoothCacheMode
import winrt.windows.networking  # noqa: F401  (registers HostName type)
from winrt.windows.networking.sockets import StreamSocket
from winrt.windows.storage.streams import DataReader, DataWriter, InputStreamOptions

IPHONE_MAC = 0x000000000000
MAS_SHORT = "1132"
# Message Access Service target UUID from the MAP spec (goes in OBEX Target header)
MAS_TARGET = bytes.fromhex("bb582b40420c11dbb0de0800200c9a66")

OBEX_RESPONSES = {
    0xA0: "SUCCESS",
    0xC0: "BAD REQUEST",
    0xC1: "UNAUTHORIZED",
    0xC3: "FORBIDDEN",
    0xC4: "NOT FOUND",
    0xCD: "NOT ACCEPTABLE",
    0xD3: "SERVICE UNAVAILABLE",
}


def build_obex_connect() -> bytes:
    # OBEX CONNECT: opcode 0x80, len, version 1.0, flags 0, max packet 0xFFFF
    # Target header: 0x46, 2-byte length (header incl.), value
    target_hdr = b"\x46" + struct.pack(">H", 3 + len(MAS_TARGET)) + MAS_TARGET
    body = b"\x10\x00" + struct.pack(">H", 0xFFFF) + target_hdr
    pkt = b"\x80" + struct.pack(">H", 3 + len(body)) + body
    return pkt


async def main():
    print("Opening BluetoothDevice ...")
    device = await BluetoothDevice.from_bluetooth_address_async(IPHONE_MAC)
    print(f"  name={device.name} status={device.connection_status}")

    print("SDP query for MAS (uncached, then cached fallback) ...")
    mas = None
    for mode, label in ((BluetoothCacheMode.UNCACHED, "uncached"),
                        (BluetoothCacheMode.CACHED, "cached")):
        result = await device.get_rfcomm_services_with_cache_mode_async(mode)
        for i in range(result.services.size):
            svc = result.services.get_at(i)
            if str(svc.service_id.uuid)[4:8].upper() == MAS_SHORT:
                mas = svc
        if mas is not None:
            print(f"  MAS found via {label}: {mas.service_id.uuid}")
            break
        print(f"  {label}: {result.services.size} services, no MAS")
    if mas is None:
        print("  No MAS available. Wake the phone and re-run.")
        return

    print("Opening RFCOMM socket to MAS ...")
    sock = StreamSocket()
    try:
        await sock.connect_async(
            mas.connection_host_name, mas.connection_service_name
        )
    except Exception as e:
        print(f"  SOCKET CONNECT FAILED: {e}")
        print("  (If this is an access-denied HRESULT, Windows may reserve MAP")
        print("   for system components - that would be the wall.)")
        return
    print("  socket connected")

    print("Sending OBEX CONNECT with MAS target ...")
    writer = DataWriter(sock.output_stream)
    pkt = build_obex_connect()
    writer.write_bytes(pkt)
    await writer.store_async()

    reader = DataReader(sock.input_stream)
    reader.input_stream_options = InputStreamOptions.PARTIAL
    n = await reader.load_async(1024)
    resp = bytes(reader.read_buffer(n)) if n else b""
    print(f"  raw response ({n} bytes): {resp.hex()}")
    if resp:
        code = resp[0]
        print(f"  OBEX response: 0x{code:02X} = {OBEX_RESPONSES.get(code, 'unknown')}")
        if code == 0xA0 and len(resp) >= 7:
            print("\nRESULT: iPhone accepted a third-party MAP session. We're in.")
        else:
            print("\nRESULT: phone answered but refused the session.")
    else:
        print("\nRESULT: no response (phone closed the connection).")

    sock.close()


if __name__ == "__main__":
    asyncio.run(main())
