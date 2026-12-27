"""The PC's end of the cloud link: keeps this PC connected to the gateway so an agent anywhere can use it.

Loop: open the cloud session (POST /resource/session, which returns a link token), connect the
WebSocket, send hello with the tool list and instructions from this PC's own MCP handler, then
answer each {"type": "mcp"} request by running it through the same handler a local agent uses.
When the link drops it reconnects with backoff. Cloud errors that a retry cannot fix (no license,
no cloud feature, app too old) stop the loop and are reported.

Not done here: a running tool cannot be interrupted yet. A "cancel" stops the reply from being sent,
not the work (see Cloud AI Plan.md, phase 3: cancel in trial.run_trial).
"""
import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from .. import cancel
from .client import CloudError
from .ws import Closed, WebSocket, WebSocketError

log = logging.getLogger("convert.cloud.link")

BACKOFF_SECONDS = (1, 2, 5, 10, 30, 60)
MAX_ARGS_BYTES = 65536           # plan: reject cloud call arguments over 64 KB
KEEPALIVE_SECONDS = 25
IDLE_LIMIT_SECONDS = 90          # no frame from the gateway for this long: treat the link as dead
STOP_CODES = {"license_invalid", "license_expired", "entitlement_missing", "app_too_old", "not_licensed",
              "unreadable_license", "not_configured"}


def _tool_error(request_id, text):
    return {"jsonrpc": "2.0", "id": request_id,
            "result": {"content": [{"type": "text", "text": text}], "isError": True}}


def _outcome(response, refusal):
    if refusal is not None:
        return "refused"
    if not isinstance(response, dict):
        return "error"
    if "error" in response or (response.get("result") or {}).get("isError"):
        return "error"
    return "ok"


def snapshot(handler):
    """This PC's tool list and instructions, as its own MCP handler reports them."""
    init = handler.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    listed = handler.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    instructions = (init or {}).get("result", {}).get("instructions", "") or ""
    tools = (listed or {}).get("result", {}).get("tools", []) or []
    return tools, instructions


class LinkClient:
    def __init__(self, cloud, handler, version, connect=WebSocket.connect, on_state=None, sleep=None,
                 workers=2, allow_input_paths=False, on_activity=None):
        self.cloud = cloud                  # CloudClient
        self.handler = handler              # the MCP Handler the local agent uses
        self.version = version
        # "let AI test on my files": off means cloud calls lose input_path, so a remote agent
        # cannot probe which files exist on this PC.
        self.allow_input_paths = allow_input_paths
        self._read_only = set()             # tool names that only read (from the snapshot)
        self._write_lock = threading.Lock() # tools that change things run one at a time
        self._on_activity = on_activity or (lambda entry: None)   # shown in the activity list

        self._connect = connect
        self._on_state = on_state or (lambda state, detail: None)
        self._stop = threading.Event()
        self._sleep = sleep or self._stop.wait
        self._thread = None
        self._ws = None
        self._ws_lock = threading.Lock()
        self._send_lock = threading.Lock()
        self._workers = workers
        self._pool = None
        self._cancelled = set()             # cancels that came before their call started
        self._inflight = {}                 # call id -> CancelScope, for calls running now
        self._inflight_lock = threading.Lock()
        self.state = "off"

    # ---- control ----
    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._pool = ThreadPoolExecutor(max_workers=self._workers, thread_name_prefix="link-call")
        self._thread = threading.Thread(target=self._run, name="cloud-link", daemon=True)
        self._thread.start()

    def stop(self, timeout=5.0):
        """Stop the loop, close the socket and end the cloud session."""
        self._stop.set()
        with self._ws_lock:
            ws, self._ws = self._ws, None
        if ws is not None:
            ws.close()
        if self._thread is not None:
            self._thread.join(timeout)
        try:
            self.cloud.close_session()
        except CloudError as exc:
            log.info("could not end the cloud session: %s", exc)
        self._set_state("off", "")
        if self._pool is not None:
            self._pool.shutdown(wait=False, cancel_futures=True)

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    # ---- loop ----
    def _run(self):
        attempt = 0
        while not self._stop.is_set():
            try:
                self._one_session()
                attempt = 0
            except CloudError as exc:
                self._set_state("error", str(exc))
                if exc.code in STOP_CODES:
                    log.warning("cloud link stopped: %s", exc)
                    return
                log.info("cloud link will retry: %s", exc)
            except (WebSocketError, OSError) as exc:
                log.info("cloud link dropped: %s", exc)
            if self._stop.is_set():
                return
            delay = BACKOFF_SECONDS[min(attempt, len(BACKOFF_SECONDS) - 1)]
            attempt += 1
            self._set_state("reconnecting", "in %d seconds" % delay)
            self._sleep(delay)

    def _one_session(self):
        session = self.cloud.open_session()
        link_url = (session.get("instance") or {}).get("link_url") or ""
        if not link_url:
            raise CloudError("not_configured", "The cloud service did not say where the link is.")
        tools, instructions = snapshot(self.handler)
        self._read_only = {t["name"] for t in tools if (t.get("annotations") or {}).get("readOnlyHint")}
        self._cancelled.clear()
        ws = self._connect(link_url, headers={"X-Peel-App-Version": self.version})
        with self._ws_lock:
            if self._stop.is_set():
                ws.close()
                return
            self._ws = ws
        try:
            self._send(ws, {"type": "hello", "token": session["link"]["token"], "tools": tools,
                            "instructions": instructions})
            reply = json.loads(ws.recv_text())
            if reply.get("type") != "ready":
                code = reply.get("code") or "bad_reply"
                raise WebSocketError("the link was refused: %s" % code)
            self._set_state("linked", session.get("session_id", ""))
            self._read_frames(ws)
        finally:
            with self._ws_lock:
                if self._ws is ws:
                    self._ws = None
            ws.close()
            if not self._stop.is_set():
                self._set_state("idle", "")

    def _read_frames(self, ws):
        keepalive_stop = threading.Event()
        last_seen = [time.monotonic()]
        threading.Thread(target=self._keepalive, args=(ws, keepalive_stop, last_seen),
                         name="cloud-link-keepalive", daemon=True).start()
        try:
            while not self._stop.is_set():
                message = json.loads(ws.recv_text())
                last_seen[0] = time.monotonic()
                if not isinstance(message, dict):
                    continue
                kind = message.get("type")
                if kind == "mcp":
                    self._pool.submit(self._answer, ws, message.get("id"), message.get("request"),
                                      message.get("connector"))
                elif kind == "cancel":
                    self._cancel_call(message.get("id"))
                elif kind == "ping":
                    self._send(ws, {"type": "pong"})
                elif kind == "error":
                    raise WebSocketError("the gateway sent an error: %s" % message.get("code"))
        except Closed:
            pass
        finally:
            keepalive_stop.set()
            self._cancel_all()                       # the gateway cannot take the answers any more

    def _cancel_call(self, message_id):
        with self._inflight_lock:
            scope = self._inflight.get(message_id)
            if scope is None:
                self._cancelled.add(message_id)
        if scope is not None:
            scope.cancel()

    def _cancel_all(self):
        with self._inflight_lock:
            scopes = list(self._inflight.values())
        for scope in scopes:
            scope.cancel()

    def _answer(self, ws, message_id, request, connector=None):
        scope = cancel.CancelScope()
        with self._inflight_lock:
            early = message_id in self._cancelled
            if early:
                self._cancelled.discard(message_id)
            else:
                self._inflight[message_id] = scope
        if early:
            self._activity(request, connector, "cancelled")
            return
        try:
            prepared, refusal, name = self._prepare(request)
            if refusal is not None:
                response = refusal
            elif scope.cancelled:
                response = _tool_error((request or {}).get("id"), "The call was cancelled.")
            else:
                response = self._run_call(prepared, name, scope)
        finally:
            with self._inflight_lock:
                self._inflight.pop(message_id, None)
        outcome = "cancelled" if scope.cancelled else _outcome(response, refusal)
        self._activity(request, connector, outcome)
        try:
            self._send(ws, {"type": "result", "id": message_id, "response": response})
        except (WebSocketError, OSError):
            log.info("could not send the result of %s; the link is gone", message_id)

    def _run_call(self, prepared, name, scope):
        """Run one call on this worker thread, with `scope` so a cancel can stop its processes."""
        try:
            cancel.bind(scope)
            if name in self._read_only:
                return self.handler.handle(prepared)
            with self._write_lock:
                return self.handler.handle(prepared)
        except Exception as exc:                    # noqa: BLE001 - tell the gateway, keep the link
            log.exception("call failed")
            return {"jsonrpc": "2.0", "id": (prepared or {}).get("id"),
                    "error": {"code": -32603, "message": "internal error: %s" % exc}}
        finally:
            cancel.bind(None)

    def _activity(self, request, connector, outcome):
        params = (request or {}).get("params") or {}
        entry = {"time": time.strftime("%H:%M:%S"), "tool": params.get("name") or (request or {}).get("method", ""),
                 "connector": connector or "", "outcome": outcome}
        try:
            self._on_activity(entry)
        except Exception:                           # noqa: BLE001 - the list is a nicety
            log.exception("activity callback failed")


    def _prepare(self, request):
        """Apply this PC's own rules to a cloud request. Returns (request_to_run, refusal_or_None, tool_name)."""
        if not isinstance(request, dict) or request.get("method") != "tools/call":
            return request, None, None
        params = dict(request.get("params") or {})
        name = params.get("name")
        args = params.get("arguments") or {}
        if not isinstance(args, dict):
            return request, None, name                  # the handler reports the bad shape
        if len(json.dumps(args).encode("utf-8")) > MAX_ARGS_BYTES:
            return None, _tool_error(request.get("id"), "The arguments are larger than 64 KB."), name
        if not self.allow_input_paths and "input_path" in args:
            params["arguments"] = {k: v for k, v in args.items() if k != "input_path"}
        return dict(request, params=params), None, name

    def _keepalive(self, ws, done, last_seen):
        while not done.wait(KEEPALIVE_SECONDS):
            if time.monotonic() - last_seen[0] > IDLE_LIMIT_SECONDS:
                log.info("no traffic from the gateway for %d s; dropping the link", IDLE_LIMIT_SECONDS)
                ws.close()
                return
            try:
                ws.ping()
            except (WebSocketError, OSError):
                return

    def _send(self, ws, obj):
        with self._send_lock:
            ws.send_text(json.dumps(obj, separators=(",", ":")))

    def _set_state(self, state, detail):
        self.state = state
        try:
            self._on_state(state, detail)
        except Exception:                           # noqa: BLE001 - a UI problem must not stop the link
            log.exception("state callback failed")
