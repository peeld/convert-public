"""The PC's cloud connection, without any UI: the on/off link, the "let AI test on my files" setting,
connectors (create, list, revoke) and the activity list. The Connect dialog only shows these.

Starts off every time the app starts. The person turns it on. Callbacks come from worker threads;
the UI must hand them to its own thread.
"""
import collections
import json
import threading

from ...engine.folders import user_data_dir
from ... import app_settings
from ..mcp.server import Handler
from .client import CloudClient, app_version
from .link import LinkClient

SETTINGS_FILE = "cloud.json"
ACTIVITY_LIMIT = 200


def settings_path():
    return user_data_dir() / SETTINGS_FILE


def load_settings(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return {"allow_input_paths": bool(data.get("allow_input_paths", False))}


def save_settings(path, settings):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + ".tmp")
        temp.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
        temp.replace(path)
        return ""
    except OSError as exc:
        return "could not save %s: %s" % (path.name, exc)


class CloudLink:
    def __init__(self, cloud=None, handler=None, path=None, version=None, on_change=None, connect=None):
        self.cloud = cloud or CloudClient()
        self.handler = handler or Handler()
        self.version = version or app_version()
        self.path = path or settings_path()
        # In the C++ host app the C++ settings hold it; a test that passes its own path uses that file.
        self._cpp = app_settings.native() if path is None else None
        if self._cpp is not None:
            self.allow_input_paths = bool(self._cpp.cloud_allow_input_paths())
        else:
            self.allow_input_paths = load_settings(self.path)["allow_input_paths"]
        self.error = ""                                   # last problem to show, from the settings save
        self._connect = connect
        self._on_change = on_change or (lambda: None)
        self._lock = threading.Lock()
        self._link = None
        self._activity = collections.deque(maxlen=ACTIVITY_LIMIT)   # newest last
        self._state = "off"
        self._detail = ""

    # ---- the link ----
    @property
    def running(self):
        with self._lock:
            return self._link is not None

    @property
    def state(self):
        """off, linked, idle, reconnecting or error."""
        with self._lock:
            return self._state if self._link is not None else "off"

    @property
    def detail(self):
        with self._lock:
            return self._detail

    def turn_on(self):
        with self._lock:
            if self._link is not None:
                return
            kwargs = {"connect": self._connect} if self._connect else {}
            link = LinkClient(self.cloud, self.handler, self.version, on_state=self._on_state,
                              allow_input_paths=self.allow_input_paths, on_activity=self._record, **kwargs)
            self._link = link
            self._state, self._detail = "reconnecting", ""
        link.start()
        self._on_change()

    def turn_off(self):
        with self._lock:
            link, self._link = self._link, None
            self._state, self._detail = "off", ""
        if link is not None:
            link.stop()
        self._on_change()

    def set_allow_input_paths(self, allowed):
        self.allow_input_paths = bool(allowed)
        if self._cpp is not None:
            self.error = "" if self._cpp.set_cloud_allow_input_paths(self.allow_input_paths) else self._cpp.last_error()
        else:
            self.error = save_settings(self.path, {"allow_input_paths": self.allow_input_paths})
        with self._lock:
            if self._link is not None:
                self._link.allow_input_paths = self.allow_input_paths
        self._on_change()

    def set_on_change(self, callback):
        """Called from worker threads when the state, the activity or the settings change."""
        self._on_change = callback

    def _on_state(self, state, detail):
        with self._lock:
            if self._link is None:
                return                      # turned off while a state change was on its way
            self._state, self._detail = state, detail
        self._on_change()

    # ---- activity ----
    def _record(self, entry):
        with self._lock:
            self._activity.append(entry)
        self._on_change()

    def recent_activity(self, count=20):
        with self._lock:
            return list(self._activity)[-count:][::-1]       # newest first

    # ---- connectors ----
    def connectors(self):
        return self.cloud.list_connectors()

    def create_connector(self, label, scopes, expires_in_days=90):
        return self.cloud.create_connector(label, scopes, expires_in_days)

    def revoke_connector(self, connector_id):
        self.cloud.revoke_connector(connector_id)

    def status_text(self):
        state = self.state
        if state == "off":
            return "Off"
        if state == "linked":
            return "On: AI agents can reach this computer"
        if state == "idle":
            return "On, but the link is not up right now"
        if state == "reconnecting":
            return "On, connecting..." + (" (%s)" % self.detail if self.detail else "")
        return "Could not connect: %s" % (self.detail or "unknown problem")

