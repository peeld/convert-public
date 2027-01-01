"""Qt side of "Connect to Anthropic": the window that keeps the person's Anthropic API key and model.
It only connects; making operations is in ui/describe.py.  The storage is in describe/settings.py.
"""
import webbrowser

from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout

from .. import guide
from ..describe import settings as describe_settings
from .connect import _heading, _line, _note

KEY_URL = "https://console.anthropic.com/settings/keys"

_PRIVACY = ("Your description, and the operations you already have, are sent to the AI service you "
            "chose, using your own key. Your files are never sent. Nothing is added until you say so.")


class AnthropicDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Connect to Anthropic")
        self.setMinimumWidth(560)

        root = QVBoxLayout(self)
        root.setSpacing(8)
        root.addWidget(_note("To make operations in your own words, %s needs an API key from an AI service "
                             "(Anthropic). You pay that service directly for what you use; making an "
                             "operation usually costs a few cents." % guide.app_name()))
        root.addWidget(_line())
        root.addWidget(_heading("1. Your key"))
        link = QPushButton("Get a key (opens your browser)")
        link.clicked.connect(lambda: webbrowser.open(KEY_URL))
        root.addWidget(link)
        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.Password)
        self.key_edit.setPlaceholderText("Paste your key here")
        root.addWidget(self.key_edit)
        row = QHBoxLayout()
        row.addWidget(QLabel("Model"))
        self.model_edit = QLineEdit(describe_settings.load().get("model", describe_settings.DEFAULT_MODEL))
        self.model_edit.setToolTip("Leave this alone unless the AI service tells you the model name is wrong.")
        row.addWidget(self.model_edit, 1)
        root.addLayout(row)
        root.addWidget(_note(_PRIVACY))
        self.key_state = _note("")
        root.addWidget(self.key_state)

        row = QHBoxLayout()
        row.addStretch(1)
        self.remove_key = QPushButton("Remove saved key")
        self.remove_key.clicked.connect(self._remove_key)
        save = QPushButton("Save")
        save.setDefault(True)
        save.clicked.connect(self._save)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        row.addWidget(self.remove_key)
        row.addWidget(save)
        row.addWidget(close)
        root.addLayout(row)
        self.refresh()

    def refresh(self):
        key = describe_settings.get_key()
        self.remove_key.setEnabled(bool(key))
        self.key_state.setText("A key is saved on this computer (%s)." % describe_settings.mask(key)
                               if key else "No key saved yet.")

    def _save(self):
        key = self.key_edit.text().strip()
        model = self.model_edit.text().strip() or describe_settings.DEFAULT_MODEL
        try:
            if key:
                describe_settings.set_key(key)
            describe_settings.save(model)
        except (OSError, ValueError) as exc:
            self.key_state.setText("Could not save: %s" % exc)
            return
        self.key_edit.clear()
        self.refresh()

    def _remove_key(self):
        describe_settings.clear_key()
        self.refresh()
