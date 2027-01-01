"""Qt side of the cloud connection: the dialog that turns the link on and off, sets "let AI test on my
files", makes and revokes connectors, and shows recent activity. The logic is in cloud/manager.py.

Network calls run on worker threads and come back through a Qt signal, so the window never waits.
"""
import threading

from PySide6.QtCore import QObject, QTimer, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout)

from ..cloud.client import CloudError
from .connect import _copy, _heading, _line, _note

SCOPES = [
    ("read", "Read: the guide, the list of operations, and what the app can do. (Always included.)"),
    ("test", "Test: run a test of an operation on a sample file."),
    ("write", "Write: save and delete operations."),
]
EXPIRY_CHOICES = [(30, "30 days"), (90, "90 days"), (365, "1 year")]

_TEST_FILES_NOTE = ("Let the connected AI test operations on real files on this computer. Off: the AI "
                    "tests with sample files it makes itself, so it cannot see what files you have.")


class _Bridge(QObject):
    changed = Signal()            # the link's state, activity or settings changed (any thread)
    result = Signal(object)       # (kind, value) from a worker thread


def _in_thread(bridge, kind, work):
    def run():
        try:
            bridge.result.emit((kind, work()))
        except CloudError as exc:
            bridge.result.emit(("error", str(exc)))
        except Exception as exc:          # noqa: BLE001 - show it, keep the window
            bridge.result.emit(("error", "Something went wrong: %s" % exc))
    threading.Thread(target=run, daemon=True).start()


class CloudDialog(QDialog):
    def __init__(self, link, parent=None):
        super().__init__(parent)
        self.link = link
        self.setWindowTitle("Remote Control")
        self.setMinimumWidth(680)
        root = QVBoxLayout(self)
        root.setSpacing(8)
        root.addWidget(_note("Lets an AI agent on another computer use this computer's operations, through "
                             "the cloud. It is off until you turn it on. Only connectors you make can reach "
                             "this computer, and each one can be revoked."))
        root.addWidget(_line())

        # 1. the link
        root.addWidget(_heading("1. Turn on the cloud connection"))
        row = QHBoxLayout()
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.toggle = QPushButton()
        self.toggle.clicked.connect(self._toggle)
        row.addWidget(self.status, 1)
        row.addWidget(self.toggle)
        root.addLayout(row)
        self.test_files = QCheckBox(_TEST_FILES_NOTE)
        self.test_files.setChecked(self.link.allow_input_paths)
        self.test_files.toggled.connect(self._set_test_files)
        root.addWidget(self.test_files)

        # 2. connectors
        root.addWidget(_line())
        root.addWidget(_heading("2. Connectors"))
        root.addWidget(_note("A connector is a private address for one AI app. Paste it into that app once. "
                             "Revoke it to cut that app off within a minute."))
        self.connectors = QListWidget()
        self.connectors.setFixedHeight(110)
        root.addWidget(self.connectors)
        row = QHBoxLayout()
        new = QPushButton("New connector...")
        new.clicked.connect(self._new_connector)
        revoke = QPushButton("Revoke selected")
        revoke.clicked.connect(self._revoke)
        refresh = QPushButton("Refresh")
        refresh.clicked.connect(self._load_connectors)
        row.addWidget(new)
        row.addWidget(revoke)
        row.addStretch(1)
        row.addWidget(refresh)
        root.addLayout(row)
        self.message = _note("")
        root.addWidget(self.message)

        # 3. activity
        root.addWidget(_line())
        root.addWidget(_heading("Recent activity"))
        self.activity = QListWidget()
        self.activity.setFixedHeight(120)
        root.addWidget(self.activity)
        row = QHBoxLayout()
        row.addStretch(1)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        row.addWidget(close)
        root.addLayout(row)

        self._bridge = _Bridge()
        self._bridge.changed.connect(self.refresh)
        self._bridge.result.connect(self._got)
        self.link.set_on_change(self._bridge.changed.emit)
        self._tick = QTimer(self)
        self._tick.setInterval(2000)
        self._tick.timeout.connect(self.refresh)
        self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self._load_connectors()
        self._tick.start()

    def hideEvent(self, event):
        self._tick.stop()
        super().hideEvent(event)

    # ---- showing ----
    def refresh(self):
        state = self.link.state
        colour = {"linked": "#4caf50", "off": "#9e9e9e"}.get(state, "#e0a040" if state != "error" else "#e57373")
        self.status.setText("<b style='color:%s'>●</b>  %s" % (colour, self.link.status_text()))
        self.toggle.setText("Turn off" if self.link.running else "Turn on")
        self.test_files.blockSignals(True)
        self.test_files.setChecked(self.link.allow_input_paths)
        self.test_files.blockSignals(False)
        self.activity.clear()
        recent = self.link.recent_activity()
        if not recent:
            self.activity.addItem("(nothing yet)")
        for entry in recent:
            who = entry.get("connector") or "connector"
            self.activity.addItem("%s   %s   %s   %s" % (entry.get("time", ""), entry.get("tool", ""),
                                                         who, entry.get("outcome", "")))

    def _got(self, pair):
        kind, value = pair
        if kind == "connectors":
            self.connectors.clear()
            live = [c for c in value if not c.get("revoked")]
            if not live:
                self.connectors.addItem("(no connectors yet)")
                self.connectors.item(0).setFlags(Qt.NoItemFlags)
            for c in live:
                item = self.connectors.addItem("%s   [%s]   expires %s" % (
                    c.get("label", ""), ", ".join(c.get("scopes") or []), (c.get("expires_at") or "")[:10]))
                self.connectors.item(self.connectors.count() - 1).setData(Qt.UserRole, c.get("id"))
            self.message.setText("")
        elif kind == "revoked":
            self.message.setText("Connector revoked.")
            self._load_connectors()
        elif kind == "toggled":
            self.toggle.setEnabled(True)
        elif kind == "error":
            self.toggle.setEnabled(True)
            self.message.setText("<b style='color:#e57373'>%s</b>" % value)
        self.refresh()

    # ---- actions ----
    def _toggle(self):
        self.toggle.setEnabled(False)
        if self.link.running:
            _in_thread(self._bridge, "toggled", self.link.turn_off)
        else:
            self.link.turn_on()
            self.toggle.setEnabled(True)
        self.refresh()

    def _set_test_files(self, checked):
        self.link.set_allow_input_paths(checked)
        if self.link.error:
            self.message.setText("<b style='color:#e57373'>%s</b>" % self.link.error)

    def _load_connectors(self):
        _in_thread(self._bridge, "connectors", self.link.connectors)

    def _new_connector(self):
        NewConnectorDialog(self.link, self).exec()
        self._load_connectors()

    def _revoke(self):
        item = self.connectors.currentItem()
        connector_id = item.data(Qt.UserRole) if item else None
        if not connector_id:
            return
        if QMessageBox.question(self, "Revoke connector",
                                "The AI app using \"%s\" will stop working within a minute. Revoke it?"
                                % item.text().split("   [")[0]) != QMessageBox.Yes:
            return
        _in_thread(self._bridge, "revoked", lambda: self.link.revoke_connector(connector_id))


class NewConnectorDialog(QDialog):
    """Makes a connector, then shows its address once. The token is not kept after this window closes."""

    def __init__(self, link, parent=None):
        super().__init__(parent)
        self.link = link
        self.setWindowTitle("New connector")
        self.setMinimumWidth(620)
        self._bridge = _Bridge()
        self._bridge.result.connect(self._got)
        root = QVBoxLayout(self)
        root.setSpacing(8)
        root.addWidget(_heading("Make a connector"))
        self.label = QLineEdit()
        self.label.setPlaceholderText("e.g. Claude Code on my laptop")
        root.addWidget(self.label)
        self.checks = {}
        for scope, text in SCOPES:
            box = QCheckBox(text)
            box.setChecked(scope in ("read", "test"))
            if scope == "read":
                box.setChecked(True)
                box.setEnabled(False)
            self.checks[scope] = box
            root.addWidget(box)
        row = QHBoxLayout()
        row.addWidget(QLabel("Valid for"))
        self.expiry = QComboBox()
        for days, text in EXPIRY_CHOICES:
            self.expiry.addItem(text, days)
        self.expiry.setCurrentIndex(1)
        row.addWidget(self.expiry)
        row.addStretch(1)
        root.addLayout(row)
        self.message = _note("")
        root.addWidget(self.message)

        self.address = QPlainTextEdit()
        self.address.setReadOnly(True)
        self.address.setFixedHeight(96)
        self.address.hide()
        root.addWidget(self.address)
        self.warning = _note("Copy this now. It is shown once and cannot be shown again. If you lose it, "
                             "revoke this connector and make a new one.")
        self.warning.hide()
        root.addWidget(self.warning)

        row = QHBoxLayout()
        self.create = QPushButton("Make connector")
        self.create.clicked.connect(self._make)
        self.copy = QPushButton("Copy")
        self.copy.hide()
        self.copy.clicked.connect(lambda: _copy(self.address.toPlainText(), self.copy))
        done = QPushButton("Done")
        done.clicked.connect(self.accept)
        row.addWidget(self.create)
        row.addStretch(1)
        row.addWidget(self.copy)
        row.addWidget(done)
        root.addLayout(row)

    def _scopes(self):
        return [scope for scope, box in self.checks.items() if box.isChecked()]

    def _make(self):
        label = self.label.text().strip()
        if not label:
            self.message.setText("<b style='color:#e57373'>Give the connector a name.</b>")
            return
        self.create.setEnabled(False)
        self.message.setText("Making the connector...")
        scopes, days = self._scopes(), self.expiry.currentData()
        _in_thread(self._bridge, "created", lambda: self.link.create_connector(label, scopes, days))

    def _got(self, pair):
        kind, value = pair
        if kind == "error":
            self.create.setEnabled(True)
            self.message.setText("<b style='color:#e57373'>%s</b>" % value)
            return
        if kind != "created":
            return
        self.create.hide()
        self.copy.show()
        self.message.setText("Connector made.")
        self.address.setPlainText("Address:  %s\nAuthorization: Bearer %s" % (value.get("mcp_url", ""),
                                                                              value.get("token", "")))
        self.address.show()
        self.warning.show()
