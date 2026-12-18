"""Minimal OBEX / Bluetooth MAP client for the iPhone over WinRT RFCOMM.

Library module. Nothing here sends a text unless push_message() is called.
"""
import asyncio
import re
import struct

from winrt.windows.devices.bluetooth import BluetoothDevice, BluetoothCacheMode
from winrt.windows.networking.sockets import StreamSocket, SocketProtectionLevel
from winrt.windows.storage.streams import DataReader, DataWriter, InputStreamOptions

MAS_UUID_SHORT = "1132"
MAS_TARGET = bytes.fromhex("bb582b40420c11dbb0de0800200c9a66")
PBAP_UUID_SHORT = "112F"
PBAP_TARGET = bytes.fromhex("796135f0f0c511d809660800200c9a66")
RESP = {0x90: "CONTINUE", 0xA0: "SUCCESS", 0xC0: "BAD REQUEST", 0xC1: "UNAUTHORIZED",
        0xC3: "FORBIDDEN", 0xC4: "NOT FOUND", 0xC6: "NOT ACCEPTABLE",
        0xCC: "PRECONDITION FAILED", 0xD0: "INTERNAL ERROR", 0xD1: "NOT IMPLEMENTED",
        0xD3: "SERVICE UNAVAILABLE"}


def hdr_bytes(hi, data):
    return bytes([hi]) + struct.pack(">H", 3 + len(data)) + data


def hdr_text(hi, text):
    data = (text + "\0").encode("utf-16-be") if text else b""
    return bytes([hi]) + struct.pack(">H", 3 + len(data)) + data


def parse_headers(buf):
    out, i = [], 0
    while i < len(buf):
        hi = buf[i]
        kind = hi >> 6
        if kind in (0, 1):
            if i + 3 > len(buf):
                raise ValueError("truncated OBEX header")
            n = struct.unpack(">H", buf[i + 1:i + 3])[0]
            if n < 3 or i + n > len(buf):
                raise ValueError("bad OBEX header length")
            out.append((hi, buf[i + 3:i + n]))
            i += n
        elif kind == 2:
            out.append((hi, buf[i + 1:i + 2]))
            i += 2
        else:
            out.append((hi, buf[i + 1:i + 5]))
            i += 5
    return out


class ObexError(Exception):
    def __init__(self, code, where):
        super().__init__(f"{where}: OBEX 0x{code:02X} {RESP.get(code, '?')}")
        self.code = code


class MapClient:
    def __init__(self, bt_address, timeout=15.0, service=MAS_UUID_SHORT, target=MAS_TARGET):
        self.addr = bt_address
        self.service = service
        self.target = target
        self.timeout = timeout
        self.sock = None
        self.conn_id = None
        self.max_pkt = 1024

    async def _io(self, coro):
        return await asyncio.wait_for(coro, self.timeout)

    async def open(self):
        dev = await BluetoothDevice.from_bluetooth_address_async(self.addr)
        if dev is None:
            raise RuntimeError("iPhone not found (paired and in range?)")
        res = await dev.get_rfcomm_services_with_cache_mode_async(BluetoothCacheMode.UNCACHED)
        svc = None
        for i in range(res.services.size):
            s = res.services.get_at(i)
            if str(s.service_id.uuid)[4:8].upper() == self.service:
                svc = s
        if svc is None:
            raise RuntimeError(f"iPhone is not offering service {self.service} right now")
        self.sock = StreamSocket()
        await self._io(self.sock.connect_with_protection_level_async(
            svc.connection_host_name, svc.connection_service_name,
            SocketProtectionLevel.BLUETOOTH_ENCRYPTION_ALLOW_NULL_AUTHENTICATION))
        self.reader = DataReader(self.sock.input_stream)
        self.reader.input_stream_options = InputStreamOptions.PARTIAL
        self.writer = DataWriter(self.sock.output_stream)

    async def _read_exact(self, n):
        out = bytearray()
        while len(out) < n:
            got = await self._io(self.reader.load_async(n - len(out)))
            if got == 0:
                raise ConnectionError("socket closed by phone")
            for _ in range(got):
                out.append(self.reader.read_byte())
        return bytes(out)

    async def _xfer(self, pkt):
        self.writer.write_bytes(pkt)
        await self._io(self.writer.store_async())
        head = await self._read_exact(3)
        n = struct.unpack(">H", head[1:3])[0]
        if n < 3:
            raise ConnectionError("bad OBEX packet length from phone")
        body = await self._read_exact(n - 3) if n > 3 else b""
        return head[0], body

    def _cid(self):
        return b"\xCB" + struct.pack(">I", self.conn_id)

    async def connect(self):
        body = b"\x10\x00" + struct.pack(">H", 0xFFFF) + hdr_bytes(0x46, self.target)
        code, resp = await self._xfer(b"\x80" + struct.pack(">H", 3 + len(body)) + body)
        if code != 0xA0:
            raise ObexError(code, "connect")
        self.max_pkt = min(struct.unpack(">H", resp[2:4])[0], 0xFFFF)
        for hi, val in parse_headers(resp[4:]):
            if hi == 0xCB:
                self.conn_id = struct.unpack(">I", val)[0]
        return self.conn_id

    async def setpath(self, name=None, up=False):
        flags = 0x03 if up else 0x02
        body = bytes([flags, 0]) + self._cid() + (b"" if up else hdr_text(0x01, name or ""))
        code, _ = await self._xfer(b"\x85" + struct.pack(">H", 3 + len(body)) + body)
        if code != 0xA0:
            raise ObexError(code, f"setpath {name!r}")

    async def get(self, type_, name=None, app_params=b""):
        body = self._cid()
        if name is not None:
            body += hdr_text(0x01, name)
        body += hdr_bytes(0x42, type_.encode() + b"\0")
        if app_params:
            body += hdr_bytes(0x4C, app_params)
        code, resp = await self._xfer(b"\x83" + struct.pack(">H", 3 + len(body)) + body)
        data, headers = b"", []
        while True:
            if code not in (0x90, 0xA0):
                raise ObexError(code, f"get {type_}")
            for hi, val in parse_headers(resp):
                if hi in (0x48, 0x49):
                    data += val
                else:
                    headers.append((hi, val))
            if code == 0xA0:
                return data, headers
            code, resp = await self._xfer(b"\x83\x00\x03")

    async def push_message(self, folder, bmessage: bytes):
        """PushMessage. THIS SENDS A REAL TEXT."""
        app = bytes([0x14, 1, 1])  # Charset = UTF-8
        first = True
        pos = 0
        while True:
            fixed = self._cid() if first else b""
            if first:
                fixed += hdr_text(0x01, folder)
                fixed += hdr_bytes(0x42, b"x-bt/message\0")
                fixed += hdr_bytes(0x4C, app)
            room = self.max_pkt - 3 - len(fixed) - 3
            chunk = bmessage[pos:pos + room]
            pos += len(chunk)
            last = pos >= len(bmessage)
            body = fixed + hdr_bytes(0x49 if last else 0x48, chunk)
            op = 0x82 if last else 0x02
            code, resp = await self._xfer(bytes([op]) + struct.pack(">H", 3 + len(body)) + body)
            first = False
            if last:
                if code != 0xA0:
                    raise ObexError(code, "push_message")
                return parse_headers(resp)
            if code != 0x90:
                raise ObexError(code, "push_message (mid)")

    async def set_read(self, handle, read=True):
        """MAP SetMessageStatus: mark one message read (or unread) on the phone."""
        body = (self._cid() + hdr_text(0x01, handle) + hdr_bytes(0x42, b"x-bt/messageStatus\0")
                + hdr_bytes(0x4C, bytes([0x17, 1, 0, 0x18, 1, 1 if read else 0])) + hdr_bytes(0x49, b"0"))
        code, _ = await self._xfer(b"\x82" + struct.pack(">H", 3 + len(body)) + body)
        if code != 0xA0:
            raise ObexError(code, "set_read")

    async def close(self):
        try:
            if self.conn_id is not None:
                await self._xfer(b"\x81\x00\x08" + self._cid())
        except Exception:
            pass
        if self.sock is not None:
            self.sock.close()
            self.sock = None


def build_bmessage(to_number, text):
    if not re.fullmatch(r"\+?[\d ().\-]{3,24}", to_number):
        raise ValueError("refusing to build a message for a malformed number")
    body = text.replace("\r\n", "\n").replace("\n", "\r\n")
    msg = f"BEGIN:MSG\r\n{body}\r\nEND:MSG\r\n".encode("utf-8")
    parts = [
        "BEGIN:BMSG", "VERSION:1.0", "STATUS:UNREAD", "TYPE:SMS_GSM", "FOLDER:telecom/msg/outbox",
        "BEGIN:BENV",
        "BEGIN:VCARD", "VERSION:2.1", "N:", f"TEL:{to_number}", "END:VCARD",
        "BEGIN:BBODY", "CHARSET:UTF-8", f"LENGTH:{len(msg)}",
    ]
    return ("\r\n".join(parts) + "\r\n").encode("utf-8") + msg + b"END:BBODY\r\nEND:BENV\r\nEND:BMSG\r\n"
