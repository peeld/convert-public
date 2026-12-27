"""A small WebSocket client (RFC 6455) on the standard library, for the PC's link to the gateway.

Text messages only, which is all the link sends. Client frames are masked, as the RFC requires.
Pings from the server are answered. Fragmented messages are joined. Nothing here knows about the
gateway's messages; that is link.py.
"""
import base64
import hashlib
import os
import socket
import ssl
import struct
from urllib.parse import urlsplit

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_MESSAGE = 16 * 1024 * 1024
MAX_HEADERS = 16 * 1024

OP_CONT, OP_TEXT, OP_BINARY, OP_CLOSE, OP_PING, OP_PONG = 0x0, 0x1, 0x2, 0x8, 0x9, 0xA


class WebSocketError(Exception):
    pass


class Closed(WebSocketError):
    """The other side closed the connection (or the connection dropped)."""


class WebSocket:
    def __init__(self, sock, pending=b""):
        self._sock = sock
        self._pending = pending       # bytes that arrived with the handshake reply
        self._closed = False

    @classmethod
    def connect(cls, url, headers=None, timeout=20.0, ssl_context=None):
        parts = urlsplit(url)
        if parts.scheme not in ("ws", "wss"):
            raise WebSocketError("not a WebSocket address: %s" % url)
        secure = parts.scheme == "wss"
        host = parts.hostname or ""
        port = parts.port or (443 if secure else 80)
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        raw = socket.create_connection((host, port), timeout=timeout)
        try:
            if secure:
                raw = (ssl_context or ssl.create_default_context()).wrap_socket(raw, server_hostname=host)
            key = base64.b64encode(os.urandom(16)).decode("ascii")
            host_header = host if parts.port is None else "%s:%d" % (host, port)
            lines = ["GET %s HTTP/1.1" % path, "Host: " + host_header, "Upgrade: websocket",
                     "Connection: Upgrade", "Sec-WebSocket-Key: " + key, "Sec-WebSocket-Version: 13"]
            lines += ["%s: %s" % (k, v) for k, v in (headers or {}).items()]
            raw.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("ascii"))
            status, response_headers, leftover = _read_head(raw)
            if not status.startswith("HTTP/1.1 101"):
                raise WebSocketError("the link was refused: %s" % status)
            expected = base64.b64encode(hashlib.sha1((key + GUID).encode("ascii")).digest()).decode("ascii")
            if response_headers.get("sec-websocket-accept") != expected:
                raise WebSocketError("the server did not complete the WebSocket handshake")
            raw.settimeout(None)
        except Exception:
            raw.close()
            raise
        return cls(raw, leftover)

    # ---- sending ----
    def send_text(self, text):
        self._send(OP_TEXT, text.encode("utf-8"))

    def ping(self):
        self._send(OP_PING, b"")

    def close(self, code=1000):
        if self._closed:
            return
        try:
            self._write(OP_CLOSE, struct.pack("!H", code))
        except OSError:
            pass
        self._closed = True
        try:
            self._sock.close()
        except OSError:
            pass

    def _send(self, opcode, payload):
        if self._closed:
            raise Closed("connection closed")
        self._write(opcode, payload)

    def _write(self, opcode, payload):
        length = len(payload)
        if length < 126:
            header = bytes([0x80 | opcode, 0x80 | length])
        elif length < 65536:
            header = bytes([0x80 | opcode, 0x80 | 126]) + struct.pack("!H", length)
        else:
            header = bytes([0x80 | opcode, 0x80 | 127]) + struct.pack("!Q", length)
        mask = os.urandom(4)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self._sock.sendall(header + mask + masked)

    # ---- receiving ----
    def recv_text(self):
        """The next text message. Pings are answered; a close frame raises Closed."""
        chunks = []
        message_opcode = None
        total = 0
        while True:
            fin, opcode, payload = self._read_frame()
            if opcode == OP_PING:
                self._send(OP_PONG, payload)
                continue
            if opcode == OP_PONG:
                continue
            if opcode == OP_CLOSE:
                self.close()
                raise Closed("the server closed the link")
            if opcode in (OP_TEXT, OP_BINARY):
                message_opcode = opcode
                chunks = [payload]
            elif opcode == OP_CONT and message_opcode is not None:
                chunks.append(payload)
            else:
                raise WebSocketError("unexpected frame type %d" % opcode)
            total += len(payload)
            if total > MAX_MESSAGE:
                raise WebSocketError("message too large")
            if fin:
                data = b"".join(chunks)
                if message_opcode != OP_TEXT:
                    raise WebSocketError("binary messages are not used on the link")
                try:
                    return data.decode("utf-8")
                except UnicodeDecodeError:
                    raise WebSocketError("message is not UTF-8")

    def _read_frame(self):
        first, second = self._read_exact(2)
        fin = bool(first & 0x80)
        opcode = first & 0x0F
        if second & 0x80:
            raise WebSocketError("server frames must not be masked")
        length = second & 0x7F
        if length == 126:
            (length,) = struct.unpack("!H", self._read_exact(2))
        elif length == 127:
            (length,) = struct.unpack("!Q", self._read_exact(8))
        if length > MAX_MESSAGE:
            raise WebSocketError("frame too large")
        payload = self._read_exact(length) if length else b""
        return fin, opcode, payload

    def _read_exact(self, count):
        data = bytearray()
        if self._pending:
            take = self._pending[:count]
            self._pending = self._pending[len(take):]
            data += take
        while len(data) < count:
            chunk = self._sock.recv(count - len(data))
            if not chunk:
                self._closed = True
                raise Closed("connection lost")
            data += chunk
        return bytes(data)


def _read_head(sock):
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = sock.recv(4096)
        if not chunk:
            raise WebSocketError("connection closed during the handshake")
        data += chunk
        if len(data) > MAX_HEADERS:
            raise WebSocketError("handshake response too large")
    head, leftover = data.split(b"\r\n\r\n", 1)
    head = head.decode("latin-1")
    lines = head.split("\r\n")
    headers = {}
    for line in lines[1:]:
        if ":" in line:
            name, value = line.split(":", 1)
            headers[name.strip().lower()] = value.strip()
    return lines[0], headers, leftover
