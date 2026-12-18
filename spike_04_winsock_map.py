"""Spike 4: Open RFCOMM to the iPhone MAS via raw Winsock (AF_BTH).

WinRT cached an invalid RFCOMM channel (0000) and won't re-resolve. The raw
Winsock Bluetooth API lets us connect by *service UUID* with port=0, which
makes Windows perform a live SDP lookup at connect time to find the real
channel. Then we send OBEX CONNECT and read iOS's answer.

0xA0 SUCCESS  => iOS grants a third-party MAP session. Path is viable.
0xC3 / close  => iOS refuses non-partner MAP. That's the wall.
"""

import ctypes
import struct
from ctypes import wintypes

AF_BTH = 32
SOCK_STREAM = 1
BTHPROTO_RFCOMM = 3
IPHONE_BTADDR = 0x000000000000

ws2 = ctypes.WinDLL("ws2_32", use_last_error=True)


class GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_ulong),
                ("Data2", ctypes.c_ushort),
                ("Data3", ctypes.c_ushort),
                ("Data4", ctypes.c_ubyte * 8)]


class SOCKADDR_BTH(ctypes.Structure):
    _fields_ = [("addressFamily", ctypes.c_ushort),
                ("btAddr", ctypes.c_ulonglong),
                ("serviceClassId", GUID),
                ("port", ctypes.c_ulong)]


class WSADATA(ctypes.Structure):
    _fields_ = [("wVersion", ctypes.c_ushort),
                ("wHighVersion", ctypes.c_ushort),
                ("szDescription", ctypes.c_char * 257),
                ("szSystemStatus", ctypes.c_char * 129),
                ("iMaxSockets", ctypes.c_ushort),
                ("iMaxUdpDg", ctypes.c_ushort),
                ("lpVendorInfo", ctypes.c_char_p)]


# MAS service class UUID 00001132-0000-1000-8000-00805f9b34fb
MAS_GUID = GUID(0x00001132, 0x0000, 0x1000,
                (ctypes.c_ubyte * 8)(0x80, 0x00, 0x00, 0x80, 0x5f, 0x9b, 0x34, 0xfb))

MAS_TARGET = bytes.fromhex("bb582b40420c11dbb0de0800200c9a66")
OBEX_RESP = {0xA0: "SUCCESS", 0xC0: "BAD REQUEST", 0xC1: "UNAUTHORIZED",
             0xC3: "FORBIDDEN", 0xC4: "NOT FOUND", 0xCD: "NOT ACCEPTABLE",
             0xD3: "SERVICE UNAVAILABLE"}


def build_obex_connect() -> bytes:
    target_hdr = b"\x46" + struct.pack(">H", 3 + len(MAS_TARGET)) + MAS_TARGET
    body = b"\x10\x00" + struct.pack(">H", 0xFFFF) + target_hdr
    return b"\x80" + struct.pack(">H", 3 + len(body)) + body


def main():
    data = WSADATA()
    if ws2.WSAStartup(0x0202, ctypes.byref(data)) != 0:
        print("WSAStartup failed"); return

    ws2.socket.restype = ctypes.c_void_p
    s = ws2.socket(AF_BTH, SOCK_STREAM, BTHPROTO_RFCOMM)
    if s == ctypes.c_void_p(-1).value or s is None:
        print(f"socket() failed, WSA err {ctypes.get_last_error()}"); return
    print(f"socket created (handle {s})")

    addr = SOCKADDR_BTH()
    addr.addressFamily = AF_BTH
    addr.btAddr = IPHONE_BTADDR
    addr.serviceClassId = MAS_GUID
    addr.port = 0  # 0 + serviceClassId => Windows does live SDP to find channel

    print("connect() to MAS by UUID (forces live SDP channel lookup)...")
    rc = ws2.connect(ctypes.c_void_p(s), ctypes.byref(addr), ctypes.sizeof(addr))
    if rc != 0:
        err = ctypes.get_last_error()
        names = {10060: "TIMED OUT", 10061: "CONN REFUSED", 10064: "HOST DOWN",
                 10050: "NET DOWN", 10013: "ACCESS DENIED (reserved?)",
                 10022: "INVALID ARG", 10052: "SERVICE NOT FOUND / no SDP match"}
        print(f"  connect FAILED: WSA {err} ({names.get(err, '?')})")
        ws2.closesocket(ctypes.c_void_p(s)); ws2.WSACleanup(); return
    print("  connected - RFCOMM channel is live")

    pkt = build_obex_connect()
    sent = ws2.send(ctypes.c_void_p(s), pkt, len(pkt), 0)
    print(f"  sent OBEX CONNECT ({sent} bytes)")

    buf = ctypes.create_string_buffer(1024)
    n = ws2.recv(ctypes.c_void_p(s), buf, 1024, 0)
    if n <= 0:
        print(f"  recv returned {n} (phone closed connection / no reply)")
        print("\nRESULT: iOS accepted the socket but refused the OBEX session. Likely the wall.")
    else:
        resp = buf.raw[:n]
        code = resp[0]
        print(f"  response ({n} bytes): {resp.hex()}")
        print(f"  OBEX code 0x{code:02X} = {OBEX_RESP.get(code, 'unknown')}")
        if code == 0xA0:
            print("\nRESULT: iOS GRANTED a third-party MAP session. The path is VIABLE.")
        else:
            print("\nRESULT: iOS answered but refused. Wall confirmed at OBEX layer.")

    ws2.closesocket(ctypes.c_void_p(s))
    ws2.WSACleanup()


if __name__ == "__main__":
    main()
