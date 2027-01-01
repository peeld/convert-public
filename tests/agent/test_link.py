"""The cloud link: the WebSocket framing (ws.py) against a loopback server, and the link loop (link.py)
against a scripted socket and a fake cloud. Run from the python folder:  python -m unittest discover -s tests"""
import base64
import hashlib
import json
import socket
import struct
import threading
import unittest

from convert.agent.cloud import link as cloud_link
from convert.agent.cloud.client import CloudError
from convert.agent.cloud.ws import Closed, WebSocket, WebSocketError

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


# ---- a minimal WebSocket server for the framing tests (server frames are not masked) ----
def server_frame(opcode, payload, fin=True):
    header = bytes([(0x80 if fin else 0) | opcode])
    n = len(payload)
    if n < 126:
        header += bytes([n])
    elif n < 65536:
        header += bytes([126]) + struct.pack("!H", n)
    else:
        header += bytes([127]) + struct.pack("!Q", n)
    return header + payload


def read_client_frame(conn):
    first, second = _recv(conn, 2)
    opcode = first & 0x0F
    length = second & 0x7F
    if length == 126:
        (length,) = struct.unpack("!H", _recv(conn, 2))
    elif length == 127:
        (length,) = struct.unpack("!Q", _recv(conn, 8))
    mask = _recv(conn, 4)
    payload = bytes(b ^ mask[i % 4] for i, b in enumerate(_recv(conn, length)))
    return opcode, payload


def _recv(conn, count):
    data = b""
    while len(data) < count:
        chunk = conn.recv(count - len(data))
        if not chunk:
            raise ConnectionError("closed")
        data += chunk
    return data


class LoopbackServer:
    """Accepts one connection, completes the handshake, then runs `script(conn)`."""

    def __init__(self, script, accept_key=None):
        self.script = script
        self.accept_key = accept_key
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(1)
        self.port = self.listener.getsockname()[1]
        self.error = None
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        try:
            conn, _ = self.listener.accept()
            head = b""
            while b"\r\n\r\n" not in head:
                head += conn.recv(4096)
            key = [line.split(b":", 1)[1].strip() for line in head.split(b"\r\n")
                   if line.lower().startswith(b"sec-websocket-key")][0].decode()
            accept = self.accept_key or base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
            conn.sendall(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                          "Sec-WebSocket-Accept: %s\r\n\r\n" % accept).encode())
            self.script(conn)
            conn.close()
        except Exception as exc:          # noqa: BLE001 - surfaced by the test if it matters
            self.error = exc
        finally:
            self.listener.close()

    def url(self):
        return "ws://127.0.0.1:%d/link" % self.port


class FramingTests(unittest.TestCase):
    def test_text_round_trip_and_masking(self):
        seen = {}

        def script(conn):
            opcode, payload = read_client_frame(conn)
            seen["opcode"], seen["payload"] = opcode, payload
            conn.sendall(server_frame(0x1, b'{"type":"ready"}'))

        server = LoopbackServer(script)
        ws = WebSocket.connect(server.url(), timeout=5)
        ws.send_text('{"type":"hello"}')
        self.assertEqual(ws.recv_text(), '{"type":"ready"}')
        server.thread.join(5)
        self.assertEqual(seen["opcode"], 0x1)
        self.assertEqual(seen["payload"], b'{"type":"hello"}')
        ws.close()

    def test_long_message_uses_the_16_bit_length(self):
        big = "x" * 300

        def script(conn):
            read_client_frame(conn)
            conn.sendall(server_frame(0x1, big.encode()))

        server = LoopbackServer(script)
        ws = WebSocket.connect(server.url(), timeout=5)
        ws.send_text(big)
        self.assertEqual(ws.recv_text(), big)
        ws.close()

    def test_fragmented_messages_are_joined(self):
        def script(conn):
            conn.sendall(server_frame(0x1, b"hel", fin=False) + server_frame(0x0, b"lo", fin=True))

        server = LoopbackServer(script)
        ws = WebSocket.connect(server.url(), timeout=5)
        self.assertEqual(ws.recv_text(), "hello")
        ws.close()

    def test_server_ping_is_answered_with_pong(self):
        pong = {}

        def script(conn):
            conn.sendall(server_frame(0x9, b"abc"))
            pong["opcode"], pong["payload"] = read_client_frame(conn)
            conn.sendall(server_frame(0x1, b"after"))

        server = LoopbackServer(script)
        ws = WebSocket.connect(server.url(), timeout=5)
        self.assertEqual(ws.recv_text(), "after")
        server.thread.join(5)
        self.assertEqual((pong["opcode"], pong["payload"]), (0xA, b"abc"))
        ws.close()

    def test_server_close_raises_closed(self):
        def script(conn):
            conn.sendall(server_frame(0x8, struct.pack("!H", 1000)))
            try:
                read_client_frame(conn)
            except ConnectionError:
                pass

        server = LoopbackServer(script)
        ws = WebSocket.connect(server.url(), timeout=5)
        with self.assertRaises(Closed):
            ws.recv_text()

    def test_wrong_accept_key_is_refused(self):
        server = LoopbackServer(lambda conn: None, accept_key="nope")
        with self.assertRaises(WebSocketError):
            WebSocket.connect(server.url(), timeout=5)

    def test_bytes_that_arrive_with_the_handshake_are_not_lost(self):
        def script(conn):
            conn.sendall(server_frame(0x1, b"early"))

        server = LoopbackServer(script)
        # Everything the server sends right after the 101 reply must still be read by recv_text.
        ws = WebSocket.connect(server.url(), timeout=5)
        self.assertEqual(ws.recv_text(), "early")
        ws.close()

    def test_non_websocket_address_is_refused(self):
        with self.assertRaises(WebSocketError):
            WebSocket.connect("http://127.0.0.1:1/link")


# ---- the link loop, with a scripted socket and a fake cloud ----
class ScriptedSocket:
    """Replays inbound messages (dicts, or 'drop' to end the connection) and records what was sent."""

    def __init__(self, inbound):
        self.inbound = list(inbound)
        self.sent = []
        self.closed = False

    def send_text(self, text):
        self.sent.append(json.loads(text))

    def ping(self):
        pass

    def recv_text(self):
        if not self.inbound:
            raise Closed("the server closed the link")
        item = self.inbound.pop(0)
        if item == "drop":
            raise Closed("connection lost")
        if isinstance(item, Exception):
            raise item
        return json.dumps(item)

    def close(self, code=1000):
        self.closed = True


class FakeCloud:
    def __init__(self, sessions=None, error=None):
        self.sessions = sessions if sessions is not None else [SESSION]
        self.error = error
        self.closed_sessions = 0

    def open_session(self):
        if self.error:
            raise self.error
        return self.sessions.pop(0) if len(self.sessions) > 1 else self.sessions[0]

    def close_session(self):
        self.closed_sessions += 1


SESSION = {"session_id": "ses_1", "instance": {"link_url": "wss://gw.test/link"},
           "link": {"token": "link-token"}}


class FakeHandler:
    def __init__(self):
        self.calls = []

    def handle(self, message):
        method = message.get("method")
        if method == "initialize":
            return {"jsonrpc": "2.0", "id": message["id"], "result": {"instructions": "Use list_ops."}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": message["id"], "result": {"tools": [{"name": "list_ops"}]}}
        self.calls.append(message)
        return {"jsonrpc": "2.0", "id": message["id"], "result": {"content": [{"type": "text", "text": "ok"}]}}


class LinkTests(unittest.TestCase):
    def make(self, sockets, cloud=None, handler=None, states=None):
        handler = handler or FakeHandler()
        cloud = cloud or FakeCloud()
        opened = []

        def connect(url, headers=None):
            opened.append((url, headers))
            return sockets.pop(0)

        client = cloud_link.LinkClient(cloud, handler, "1.2.3", connect=connect,
                                       on_state=lambda s, d: (states.append(s) if states is not None else None),
                                       sleep=lambda seconds: None, workers=1)
        return client, handler, opened

    def run_one(self, client):
        # One pass of the loop: it runs until the scripted socket ends, then the retry sleep is a no-op.
        client._stop.clear()
        client._one_session()

    def test_hello_carries_the_tools_and_the_link_token(self):
        sock = ScriptedSocket([{"type": "ready", "session_id": "ses_1"}, "drop"])
        client, _, opened = self.make([sock])
        self.run_one(client)              # a drop ends the session quietly; the loop reconnects
        hello = sock.sent[0]
        self.assertEqual(hello["type"], "hello")
        self.assertEqual(hello["token"], "link-token")
        self.assertEqual(hello["tools"], [{"name": "list_ops"}])
        self.assertEqual(hello["instructions"], "Use list_ops.")
        self.assertEqual(opened[0], ("wss://gw.test/link", {"X-Peel-App-Version": "1.2.3"}))

    def test_mcp_request_is_answered_through_the_local_handler(self):
        request = {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "list_ops"}}
        sock = ScriptedSocket([{"type": "ready"}, {"type": "mcp", "id": "g1", "request": request}, "drop"])
        client, handler, _ = self.make([sock])
        client._pool = cloud_link.ThreadPoolExecutor(max_workers=1)
        self.run_one(client)
        client._pool.shutdown(wait=True)
        self.assertEqual(handler.calls, [request])
        results = [m for m in sock.sent if m.get("type") == "result"]
        self.assertEqual(results[0]["id"], "g1")
        self.assertEqual(results[0]["response"]["result"]["content"][0]["text"], "ok")

    def test_cancel_stops_the_reply_when_the_call_has_not_started(self):
        request = {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "list_ops"}}
        sock = ScriptedSocket([{"type": "ready"}, {"type": "cancel", "id": "g2"},
                               {"type": "mcp", "id": "g2", "request": request}, "drop"])
        client, handler, _ = self.make([sock])
        client._pool = cloud_link.ThreadPoolExecutor(max_workers=1)
        self.run_one(client)
        client._pool.shutdown(wait=True)
        self.assertEqual(handler.calls, [])

    def run_call(self, arguments, allow_input_paths=False, name="list_ops"):
        request = {"jsonrpc": "2.0", "id": 8, "method": "tools/call",
                   "params": {"name": name, "arguments": arguments}}
        sock = ScriptedSocket([{"type": "ready"}, {"type": "mcp", "id": "g8", "request": request}, "drop"])
        client, handler, _ = self.make([sock])
        client.allow_input_paths = allow_input_paths
        client._pool = cloud_link.ThreadPoolExecutor(max_workers=1)
        client._read_only = {"list_ops"}
        self.run_one(client)
        client._pool.shutdown(wait=True)
        result = [m for m in sock.sent if m.get("type") == "result"][0]["response"]
        return handler.calls, result

    def test_input_path_is_dropped_unless_allowed(self):
        calls, _ = self.run_call({"input_path": "/home/al/secret.mp4", "x": 1})
        self.assertEqual(calls[0]["params"]["arguments"], {"x": 1})

    def test_input_path_passes_when_the_person_allowed_it(self):
        calls, _ = self.run_call({"input_path": "/home/al/clip.mp4"}, allow_input_paths=True)
        self.assertEqual(calls[0]["params"]["arguments"], {"input_path": "/home/al/clip.mp4"})

    def test_arguments_over_64_kb_are_refused_without_running(self):
        calls, result = self.run_call({"blob": "x" * 70000})
        self.assertEqual(calls, [])
        self.assertTrue(result["result"]["isError"])
        self.assertIn("64 KB", result["result"]["content"][0]["text"])

    def test_write_tools_run_one_at_a_time(self):
        import time
        active = []
        peak = [0]
        lock = threading.Lock()

        class SlowHandler(FakeHandler):
            def handle(self, message):
                with lock:
                    active.append(1)
                    peak[0] = max(peak[0], len(active))
                time.sleep(0.05)
                with lock:
                    active.pop()
                return super().handle(message)

        sock = ScriptedSocket([{"type": "ready"}] + [
            {"type": "mcp", "id": "w%d" % i, "request": {"jsonrpc": "2.0", "id": i, "method": "tools/call",
                                                          "params": {"name": "save_op", "arguments": {}}}}
            for i in range(3)] + ["drop"])
        client, _, _ = self.make([sock], handler=SlowHandler())
        client._pool = cloud_link.ThreadPoolExecutor(max_workers=3)
        self.run_one(client)
        client._pool.shutdown(wait=True)
        self.assertEqual(peak[0], 1)

    def test_ping_gets_pong(self):
        sock = ScriptedSocket([{"type": "ready"}, {"type": "ping"}, "drop"])
        client, _, _ = self.make([sock])
        self.run_one(client)
        self.assertIn({"type": "pong"}, sock.sent)

    def test_refused_hello_raises(self):
        sock = ScriptedSocket([{"type": "error", "code": "invalid_token"}])
        client, _, _ = self.make([sock])
        with self.assertRaises(WebSocketError):
            self.run_one(client)

    def test_missing_link_url_is_a_stop_error_for_the_loop(self):
        cloud = FakeCloud(sessions=[{"session_id": "ses_1", "instance": {}, "link": {"token": "t"}}])
        client, _, _ = self.make([], cloud=cloud)
        with self.assertRaises(CloudError) as ctx:
            self.run_one(client)
        self.assertEqual(ctx.exception.code, "not_configured")

    def test_loop_stops_on_a_cloud_error_that_a_retry_cannot_fix(self):
        states = []
        cloud = FakeCloud(error=CloudError("entitlement_missing", "This license does not include cloud features."))
        client, _, _ = self.make([], cloud=cloud, states=states)
        client._run()                      # returns, does not retry
        self.assertEqual(states[-1], "error")

    def test_loop_retries_after_a_drop(self):
        calls = []
        sockets = [ScriptedSocket([{"type": "ready"}, "drop"]),
                   ScriptedSocket([{"type": "ready"}, "drop"])]
        client, _, _ = self.make(sockets)
        original = client._one_session

        def counted():
            calls.append(1)
            if len(calls) == 2:
                client._stop.set()
            original()

        client._one_session = counted
        client._run()
        self.assertEqual(len(calls), 2)

    def test_stop_ends_the_session(self):
        cloud = FakeCloud()
        client, _, _ = self.make([], cloud=cloud)
        client.stop()
        self.assertEqual(cloud.closed_sessions, 1)
        self.assertEqual(client.state, "off")


if __name__ == "__main__":
    unittest.main()
