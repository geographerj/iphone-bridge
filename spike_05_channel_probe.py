"""Spike 5: Brute-probe RFCOMM channels 1..30 on the iPhone.

Non-blocking connect with a short timeout per channel. Whatever channel
accepts is a live RFCOMM listener; we then send OBEX CONNECT to see if it's
MAS and whether iOS grants the session. If NOTHING accepts, iOS is not
serving any RFCOMM/MAP endpoint to this PC -> the wall.
"""

import ctypes
import struct
import time

AF_BTH = 32
SOCK_STREAM = 1
BTHPROTO_RFCOMM = 3
FIONBIO = 0x8004667E
IPHONE_BTADDR = 0x000000000000

ws2 = ctypes.WinDLL("ws2_32", use_last_error=True)
ws2.socket.restype = ctypes.c_void_p


class GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort),
                ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]


class SOCKADDR_BTH(ctypes.Structure):
    _fields_ = [("addressFamily", ctypes.c_ushort), ("btAddr", ctypes.c_ulonglong),
                ("serviceClassId", GUID), ("port", ctypes.c_ulong)]


class WSADATA(ctypes.Structure):
    _fields_ = [("wVersion", ctypes.c_ushort), ("wHighVersion", ctypes.c_ushort),
                ("szDescription", ctypes.c_char * 257),
                ("szSystemStatus", ctypes.c_char * 129),
                ("iMaxSockets", ctypes.c_ushort), ("iMaxUdpDg", ctypes.c_ushort),
                ("lpVendorInfo", ctypes.c_char_p)]


class TIMEVAL(ctypes.Structure):
    _fields_ = [("tv_sec", ctypes.c_long), ("tv_usec", ctypes.c_long)]


class FDSET(ctypes.Structure):
    _fields_ = [("fd_count", ctypes.c_uint), ("fd_array", ctypes.c_void_p * 64)]


MAS_TARGET = bytes.fromhex("bb582b40420c11dbb0de0800200c9a66")
OBEX_RESP = {0xA0: "SUCCESS", 0xC0: "BAD REQUEST", 0xC1: "UNAUTHORIZED",
             0xC3: "FORBIDDEN", 0xC4: "NOT FOUND", 0xCD: "NOT ACCEPTABLE",
             0xD3: "SERVICE UNAVAILABLE"}


def obex_connect_pkt():
    t = b"\x46" + struct.pack(">H", 3 + len(MAS_TARGET)) + MAS_TARGET
    body = b"\x10\x00" + struct.pack(">H", 0xFFFF) + t
    return b"\x80" + struct.pack(">H", 3 + len(body)) + body


def try_channel(ch, timeout=3.0):
    s = ws2.socket(AF_BTH, SOCK_STREAM, BTHPROTO_RFCOMM)
    mode = ctypes.c_ulong(1)
    ws2.ioctlsocket(ctypes.c_void_p(s), FIONBIO, ctypes.byref(mode))

    addr = SOCKADDR_BTH()
    addr.addressFamily = AF_BTH
    addr.btAddr = IPHONE_BTADDR
    addr.port = ch
    ws2.connect(ctypes.c_void_p(s), ctypes.byref(addr), ctypes.sizeof(addr))
    err = ctypes.get_last_error()
    if err not in (0, 10035):  # 10035 = WSAEWOULDBLOCK (expected for non-blocking)
        ws2.closesocket(ctypes.c_void_p(s))
        return ("err", err)

    wset = FDSET(); wset.fd_count = 1; wset.fd_array[0] = s
    eset = FDSET(); eset.fd_count = 1; eset.fd_array[0] = s
    tv = TIMEVAL(int(timeout), int((timeout % 1) * 1e6))
    r = ws2.select(0, None, ctypes.byref(wset), ctypes.byref(eset), ctypes.byref(tv))
    if r <= 0:
        ws2.closesocket(ctypes.c_void_p(s))
        return ("timeout", None)
    if eset.fd_count and eset.fd_array[0] == s:
        ws2.closesocket(ctypes.c_void_p(s))
        return ("refused", None)

    # connected -> back to blocking, send OBEX CONNECT
    mode = ctypes.c_ulong(0)
    ws2.ioctlsocket(ctypes.c_void_p(s), FIONBIO, ctypes.byref(mode))
    pkt = obex_connect_pkt()
    ws2.send(ctypes.c_void_p(s), pkt, len(pkt), 0)
    buf = ctypes.create_string_buffer(1024)
    n = ws2.recv(ctypes.c_void_p(s), buf, 1024, 0)
    ws2.closesocket(ctypes.c_void_p(s))
    if n <= 0:
        return ("connected_no_obex", None)
    return ("obex", buf.raw[:n])


def main():
    d = WSADATA()
    ws2.WSAStartup(0x0202, ctypes.byref(d))
    print("Probing RFCOMM channels 1..30 on the iPhone...\n")
    hits = []
    for ch in range(1, 31):
        kind, val = try_channel(ch)
        if kind == "obex":
            code = val[0]
            print(f"  ch {ch:2d}: OBEX reply 0x{code:02X} = {OBEX_RESP.get(code,'?')}  [{val.hex()}]")
            hits.append((ch, code))
        elif kind == "connected_no_obex":
            print(f"  ch {ch:2d}: RFCOMM connected but no OBEX reply")
            hits.append((ch, None))
        elif kind == "err":
            print(f"  ch {ch:2d}: connect error WSA {val}")
        # timeout / refused: stay quiet to keep output readable
    ws2.WSACleanup()

    print("\n--- SUMMARY ---")
    if not hits:
        print("No RFCOMM channel accepted a connection.")
        print("iOS is not serving any RFCOMM/MAP endpoint to this PC. THE WALL.")
    else:
        got_success = any(c == 0xA0 for _, c in hits if c)
        for ch, code in hits:
            print(f"  channel {ch}: {'OBEX 0x%02X' % code if code else 'open, no OBEX'}")
        if got_success:
            print("\nAt least one channel GRANTED an OBEX/MAP session. PATH VIABLE.")
        else:
            print("\nChannels open but MAP session refused. Wall at the OBEX layer.")


if __name__ == "__main__":
    main()
