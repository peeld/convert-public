"""Qt side of "Make an operation": a window where the person types what they want, watches
progress, reviews the result and chooses Add or Discard.  The logic is in describe/loop.py (no Qt).
The person picks the AI here: Peel's hosted one (the default) or their own Anthropic key.  That key
and its model are set up in ui/anthropic_connect.py ("Connect to Anthropic").

The agent runs on a worker thread; its events come back to the UI thread through a Signal.
"""
import threading

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtWidgets import (QButtonGroup, QDialog, QFrame, QHBoxLayout, QLabel, QMessageBox,
                               QPlainTextEdit, QPushButton, QRadioButton, QVBoxLayout, QWidget)

from .. import actions, guide
from ..describe import settings as describe_settings
from ..describe.loop import Session
from ..describe.model import AnthropicModel, CloudModel

_INTRO = ("Tell %s what you want to turn into what, in your own words. It will build the "
          "operation, try it on a small test file, and show it to you before adding it.")
_PRIVACY = {
    describe_settings.HOSTED: ("Your description, and the operations you already have, are sent to Peel's AI "
                    "service, which uses Anthropic's AI. Your files are never sent. Nothing is added until "
                    "you say so."),
    describe_settings.OWN_KEY: ("Your description, and the operations you already have, are sent to Anthropic using your "
                "own key. Your files are never sent. Nothing is added until you say so."),
}


class Bridge(QObject):
    event = Signal(object)


def _note(text):
    label = QLabel(text)
    label.setWordWrap(True)
    return label


class DescribeDialog(QDialog):
    def __init__(self, on_added, parent=None, model_factory=None, open_connect=None, cloud_factory=None):
        super().__init__(parent)
        self.setWindowTitle("Make an operation")
        self.setMinimumWidth(560)
        self.on_added = on_added
        self.open_connect = open_connect or (lambda: None)
        self.model_factory = model_factory or (lambda key, name: AnthropicModel(key, name))
        self.cloud_factory = cloud_factory or self._default_cloud
        self.session = None
        self.session_ai = None          # the settings the session was made with
        self.thread = None
        self._running = False
        self.proposal = None
        self.bridge = Bridge()
        self.bridge.event.connect(self._on_event)

        root = QVBoxLayout(self)
        root.setSpacing(8)
        root.addWidget(self._build_main())
        self._show_page()

    @staticmethod
    def _default_cloud():
        from ..cloud.client import CloudClient
        return CloudModel(CloudClient())

    # ---- main page ----
    def _build_main(self):
        page = QWidget()
        box = QVBoxLayout(page)
        box.addWidget(_note(_INTRO % guide.app_name()))
        self.use_ours = QRadioButton("Peel's AI (included with your license)")
        self.use_own = QRadioButton("My own Anthropic API key (you pay Anthropic for what you use)")
        self.sources = QButtonGroup(self)
        for button in (self.use_ours, self.use_own):
            self.sources.addButton(button)
            box.addWidget(button)
        self.sources.buttonClicked.connect(self._source_picked)
        self.need_key = QFrame()
        need = QHBoxLayout(self.need_key)
        need.setContentsMargins(0, 0, 0, 0)
        need.addWidget(_note("First connect to Anthropic, with your own key."), 1)
        connect = QPushButton("Connect to Anthropic...")
        connect.clicked.connect(self.open_connect)
        need.addWidget(connect)
        box.addWidget(self.need_key)
        self.privacy = _note("")
        box.addWidget(self.privacy)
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

    def _source_picked(self, button):
        try:
            describe_settings.save(source=describe_settings.HOSTED if button is self.use_ours else describe_settings.OWN_KEY)
        except OSError as exc:
            QMessageBox.warning(self, "Make an operation", "Could not save the choice: %s" % exc)
        self._show_page()

    def _ready(self):
        """Can the chosen AI be used without connecting a key first?"""
        return describe_settings.load()["source"] == describe_settings.HOSTED or bool(describe_settings.get_key())

    def _show_page(self):
        source = describe_settings.load()["source"]
        (self.use_ours if source == describe_settings.HOSTED else self.use_own).setChecked(True)
        self.privacy.setText(_PRIVACY[source])
        self.need_key.setVisible(source == describe_settings.OWN_KEY and not describe_settings.get_key())
        self._busy(False)

    def changeEvent(self, event):
        # back from the Connect to Anthropic window or Settings: the key may have changed
        super().changeEvent(event)
        if event.type() == QEvent.ActivationChange and self.isActiveWindow() and not self._running:
            self._show_page()

    def _busy(self, busy):
        self._running = busy
        self.go.setEnabled(not busy and self._ready())
        self.use_ours.setEnabled(not busy)
        self.use_own.setEnabled(not busy)
        self.ask.setEnabled(not busy)
        self.cancel_button.setVisible(busy)

    # ---- running ----
    def _go(self):
        text = self.ask.toPlainText().strip()
        if not text:
            return
        settings = describe_settings.load()
        key = describe_settings.get_key() if settings["source"] == describe_settings.OWN_KEY else None
        ai = (settings["source"], key, settings["model"] if key else None)
        if self.session is None or ai != self.session_ai:
            if settings["source"] == describe_settings.HOSTED:
                model = self.cloud_factory()
            elif key:
                model = self.model_factory(key, settings["model"])
            else:
                self._show_page()
                return
            self.session_ai = ai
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
            elif event.get("kind") == "plan":
                self.said.appendPlainText("You can use your own Anthropic key instead: choose it above.")
        elif kind == "done":
            if not self.proposal:
                self.progress.setText(self._allowance_text())
            else:
                self.progress.setText("Ready: check it below. " + self._allowance_text())
            self._busy(False)

    def _allowance_text(self):
        allowance = getattr(self.session.model, "allowance", None) if self.session else None
        if not allowance or not allowance.get("limit"):
            return ""
        return "Today's AI allowance: %d%% used." % min(100, round(100 * allowance["used"] / allowance["limit"]))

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
