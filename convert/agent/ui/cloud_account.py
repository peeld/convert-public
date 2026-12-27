"""Qt side of the cloud account: the window that signs this computer's license in to the Peel cloud and
shows what it allows.  The calls are in cloud/client.py.  This is not the cloud AI connection
(cloud_dialog.py), which turns the link on and off.

The network call runs on a worker thread and comes back through a Qt signal, so the window never waits.
"""
import threading

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from .. import guide
from ..cloud.client import CloudClient, CloudError
from .connect import _heading, _line, _note


class _Bridge(QObject):
    done = Signal(object)          # ("ok", reply) or ("error", CloudError)


class CloudAccountDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Connect / Sign In")
        self.setMinimumWidth(560)
        self.cloud = CloudClient()
        self._bridge = _Bridge()
        self._bridge.done.connect(self._done)

        root = QVBoxLayout(self)
        root.setSpacing(8)
        root.addWidget(_note("Signs this computer in to the Peel cloud with its %s license." % guide.app_name()))
        root.addWidget(_line())
        root.addWidget(_heading("Sign-in"))
        row = QHBoxLayout()
        self.state = QLabel("Not checked yet")
        self.state.setWordWrap(True)
        self.check = QPushButton("Check sign-in")
        self.check.setToolTip("Signs in with this computer's %s license" % guide.app_name())
        self.check.clicked.connect(self._check)
        row.addWidget(self.state, 1)
        row.addWidget(self.check)
        root.addLayout(row)

        row = QHBoxLayout()
        row.addStretch(1)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        row.addWidget(close)
        root.addLayout(row)

    def _check(self):
        self.check.setEnabled(False)
        self.state.setText("Checking...")

        def work():
            try:
                self._bridge.done.emit(("ok", self.cloud.sign_in()))
            except CloudError as exc:
                self._bridge.done.emit(("error", exc))
            except Exception as exc:      # noqa: BLE001 - show it, keep the window
                self._bridge.done.emit(("error", CloudError("internal", "Something went wrong: %s" % exc)))
        threading.Thread(target=work, daemon=True).start()

    def _done(self, result):
        self.check.setEnabled(True)
        kind, value = result
        if kind == "ok":
            plan = value.get("plan") or {}
            features = ", ".join(plan.get("features") or []) or "none"
            self.state.setText("<b style='color:#4caf50'>●</b>  Signed in (license %s). Includes: %s"
                               % (plan.get("license", "?"), features))
        else:
            self.state.setText("<b style='color:#e57373'>●</b>  %s" % value)
