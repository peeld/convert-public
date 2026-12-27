"""Qt side of "Make an operation": a window where the person types what they want, watches
progress, reviews the result and chooses Add or Discard.  The logic is in describe/loop.py (no Qt).
The key and model are set up in ui/anthropic_connect.py ("Connect to Anthropic").

The agent runs on a worker thread; its events come back to the UI thread through a Signal.
"""
import threading

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (QDialog, QFrame, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit,
                               QPushButton, QVBoxLayout, QWidget)

from .. import actions, guide
from ..describe import settings as describe_settings
from ..describe.loop import Session
from ..describe.model import AnthropicModel

_INTRO = ("Tell %s what you want to turn into what, in your own words. It will build the "
          "operation, try it on a small test file, and show it to you before adding it.")


class Bridge(QObject):
    event = Signal(object)


def _note(text):
    label = QLabel(text)
    label.setWordWrap(True)
    return label


class DescribeDialog(QDialog):
    def __init__(self, on_added, parent=None, model_factory=None, open_connect=None):
        super().__init__(parent)
        self.setWindowTitle("Make an operation")
        self.setMinimumWidth(560)
        self.on_added = on_added
        self.open_connect = open_connect or (lambda: None)
        self.model_factory = model_factory or (lambda key, name: AnthropicModel(key, name))
        self.session = None
        self.thread = None
        self.proposal = None
        self.bridge = Bridge()
        self.bridge.event.connect(self._on_event)

        root = QVBoxLayout(self)
        root.setSpacing(8)
        root.addWidget(self._build_main())
        self._show_page()

    # ---- main page ----
    def _build_main(self):
        page = QWidget()
        box = QVBoxLayout(page)
        box.addWidget(_note(_INTRO % guide.app_name()))
        self.need_key = QFrame()
        need = QHBoxLayout(self.need_key)
        need.setContentsMargins(0, 0, 0, 0)
        need.addWidget(_note("First connect to Anthropic, with your own key."), 1)
        connect = QPushButton("Connect to Anthropic...")
        connect.clicked.connect(self.open_connect)
        need.addWidget(connect)
        box.addWidget(self.need_key)
        self.ask = QPlainTextEdit()
        self.ask.setPlaceholderText("For example: turn any video into a small animated GIF")
        self.ask.setFixedHeight(80)
        box.addWidget(self.ask)
        row = QHBoxLayout()
        self.go = QPushButton("Make it")
        self.go.setDefault(True)
        self.go.clicked.connect(self._go)
        self.cancel_button = QPushButton("Stop")
        self.cancel_button.clicked.connect(self._stop)
        row.addStretch(1)
        row.addWidget(self.cancel_button)
        row.addWidget(self.go)
        box.addLayout(row)

        self.progress = QLabel("")
        box.addWidget(self.progress)
        self.said = QPlainTextEdit()
        self.said.setReadOnly(True)
        self.said.setFixedHeight(90)
        self.said.hide()
        box.addWidget(self.said)

        self.card = QFrame()
        self.card.setFrameShape(QFrame.StyledPanel)
        card = QVBoxLayout(self.card)
        self.card_title = QLabel()
        font = self.card_title.font()
        font.setBold(True)
        self.card_title.setFont(font)
        self.card_body = _note("")
        self.card_body.setTextInteractionFlags(Qt.TextSelectableByMouse)
        card.addWidget(self.card_title)
        card.addWidget(self.card_body)
        row = QHBoxLayout()
        row.addStretch(1)
        self.discard = QPushButton("Discard")
        self.discard.clicked.connect(self._discard)
        self.add = QPushButton("Add to my operations")
        self.add.clicked.connect(self._add)
        row.addWidget(self.discard)
        row.addWidget(self.add)
        card.addLayout(row)
        self.card.hide()
        box.addWidget(self.card)
        return page

    def _show_page(self):
        has_key = bool(describe_settings.get_key())
        self.need_key.setVisible(not has_key)
        self.go.setEnabled(has_key)
        self._busy(False)

    def _busy(self, busy):
        self.go.setEnabled(not busy and bool(describe_settings.get_key()))
        self.ask.setEnabled(not busy)
        self.cancel_button.setVisible(busy)

    # ---- running ----
    def _go(self):
        text = self.ask.toPlainText().strip()
        if not text:
            return
        if self.session is None:
            key = describe_settings.get_key()
            if not key:
                self._show_page()
                return
            model = self.model_factory(key, describe_settings.load().get("model") or describe_settings.DEFAULT_MODEL)
            self.session = Session(model, self.bridge.event.emit,
                                   usage_log=str(describe_settings.user_data_dir() / "describe-usage.jsonl"))
        self.card.hide()
        self.proposal = None
        self.said.clear()
        self.said.hide()
        self.progress.setText("Starting...")
        self._busy(True)
        self.thread = threading.Thread(target=self.session.send, args=(text,), daemon=True)
        self.thread.start()

    def _stop(self):
        if self.session:
            self.session.cancel()
            self.progress.setText("Stopping...")

    def _on_event(self, event):
        kind = event.get("type")
        if kind == "status":
            self.progress.setText(event["text"])
        elif kind in ("message", "question"):
            if kind == "message":
                self.said.appendPlainText(event["text"])
                self.said.show()
        elif kind == "proposal":
            self._show_card(event)
        elif kind == "error":
            self.progress.setText("")
            self.said.appendPlainText(event["text"])
            self.said.show()
            if event.get("kind") == "auth":
                self._show_page()
        elif kind == "done":
            if not self.proposal:
                self.progress.setText("")
            else:
                self.progress.setText("Ready: check it below.")
            self._busy(False)

    def _show_card(self, event):
        self.proposal = event
        d, t = event["definition"], event.get("test") or {}
        self.card_title.setText(d.get("label", d["id"]) + ("   (replaces your earlier version)" if event.get("replaces") else ""))
        types = ", ".join(d.get("inputs") or []) or "any file the tool can read"
        lines = ["Group: %s" % d.get("group", ""), "Takes: %s" % types, "Makes: .%s" % (d.get("output") or {}).get("extension", "?")]
        if t.get("output_name"):
            lines.append("Tried on a sample: made %s (%s bytes) in %s s" % (
                t["output_name"], t.get("output_bytes", "?"), t.get("seconds", "?")))
        for warning in event.get("warnings") or []:
            lines.append("Note: %s" % warning)
        self.card_body.setText("\n".join(lines))
        self.card.show()

    def _discard(self):
        self.card.hide()
        self.proposal = None
        self.progress.setText("Discarded. Describe a change, or something new.")

    def _add(self):
        if not self.proposal:
            return
        definition = self.proposal["definition"]
        try:
            actions.save_op({"definition": definition, "overwrite": bool(self.proposal.get("replaces"))})
        except actions.ToolError as exc:
            QMessageBox.warning(self, "Add operation", str(exc))
            return
        self.card.hide()
        self.proposal = None
        self.progress.setText("Added: %s" % definition.get("label", definition["id"]))
        self.on_added(definition)

    def closeEvent(self, event):
        self._stop()
        super().closeEvent(event)
