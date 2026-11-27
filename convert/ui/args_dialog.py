"""The arg editor: the user's values for one op's args (AGENTS.md section 2.2).

    edit_args(op, parent=None) -> bool     open it on the user's stored values; OK saves them

Built from the op's describe() data, so every app gets the same window and a new arg type
ships with a Python update.  One row per arg the user can change (`fixed` args have none):
an enable checkbox (ticked and greyed out for `always`), the arg's label or key, and a value
editor: a text field for text / int / float, a combo box for choice, a checkbox for bool,
nothing for arg.  Invalid values are marked and OK is disabled.  Jobs already queued keep
the values they were added with.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QGridLayout, QLabel,
                               QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from ..engine import args as arglib

_BAD = "QLineEdit { border: 1px solid #d9534f; }"


def _number_text(arg, value):
    return arglib.text(arg, value) if value is not None else ""


class _Row:
    """One arg's widgets, and its value back as settings ({"on", "value"})."""

    def __init__(self, arg, entry, grid, row, changed):
        self.arg = arg
        self.on = QCheckBox()
        self.on.setChecked(entry["on"])
        self.on.setEnabled(arg["use"] in ("on", "off"))
        self.on.setToolTip("Always on" if arg["use"] == "always" else "Use this setting")
        self.name = QLabel(arg.get("label") or arg["key"])
        tip = "%s  (%s)" % (arg["key"], arg["flag"]) if arg["flag"] else arg["key"]
        self.name.setToolTip(tip)
        self.name.setBuddy(self.on)
        self.editor = None
        self.error = QLabel()
        self.error.setStyleSheet("color: #d9534f;")
        self.error.hide()
        kind = arg["type"]
        if kind == "bool":
            self.editor = QCheckBox()
            signal = "toggled"
        elif kind == "choice":
            self.editor = QComboBox()
            self.editor.addItems(list(arg["choices"]))
            signal = "currentIndexChanged"
        elif kind in ("text", "int", "float"):
            self.editor = QLineEdit()
            if kind != "text":
                low, high = arg.get("min"), arg.get("max")
                if low is not None or high is not None:
                    self.editor.setPlaceholderText("%s to %s" % ("…" if low is None else low,
                                                                 "…" if high is None else high))
            signal = "textChanged"
        if self.editor is not None:
            self.editor.setToolTip(tip)
            self.set_value(entry["value"])
            getattr(self.editor, signal).connect(changed)      # after the first value: no early calls
        self.on.toggled.connect(changed)
        grid.addWidget(self.on, row, 0)
        grid.addWidget(self.name, row, 1)
        if self.editor is not None:
            grid.addWidget(self.editor, row, 2)
        grid.addWidget(self.error, row + 1, 2)

    def set_value(self, value):
        kind = self.arg["type"]
        if kind == "bool":
            self.editor.setChecked(bool(value))
        elif kind == "choice":
            self.editor.setCurrentIndex(max(0, self.editor.findText(str(value))))
        elif kind == "text":
            self.editor.setText(str(value))
        elif kind in ("int", "float"):
            self.editor.setText(_number_text(self.arg, value))

    def reset(self):
        self.on.setChecked(self.arg["use"] != "off")
        if self.arg["type"] != "arg":
            self.set_value(self.arg.get("default"))

    def value(self):
        """The typed value, or raise ArgError."""
        kind = self.arg["type"]
        if kind == "arg":
            return True
        if kind == "bool":
            return self.editor.isChecked()
        if kind == "choice":
            return self.editor.currentText()
        if kind == "text":
            return self.editor.text()
        return arglib.coerce(self.arg, self.editor.text())

    def refresh(self):
        """Grey out a switched-off value, mark a bad one.  True when the row is valid."""
        if self.editor is not None:
            self.editor.setEnabled(self.on.isChecked())
        problem = ""
        if self.on.isChecked():
            try:
                self.value()
            except arglib.ArgError as exc:
                problem = str(exc)
        if isinstance(self.editor, QLineEdit):
            self.editor.setStyleSheet(_BAD if problem else "")
        self.error.setText(problem)
        self.error.setVisible(bool(problem))
        return not problem

    def entry(self):
        on = self.on.isChecked()
        try:
            value = self.value()
        except arglib.ArgError:
            value = self.arg.get("default")       # only reachable while off: OK is disabled otherwise
        return {"on": on, "value": value}


class ArgsDialog(QDialog):
    """The editor for one op, given its describe() data and its current settings."""

    def __init__(self, description, settings, parent=None):
        super().__init__(parent)
        self.description = description
        self.setWindowTitle("%s - arguments" % description.get("label", description.get("id", "")))
        self.rows = []
        grid = QGridLayout()
        grid.setColumnStretch(2, 1)
        grid.setHorizontalSpacing(10)
        n = 0
        for arg in description.get("args", ()):
            if arg["use"] == "fixed":
                continue
            entry = settings.get(arg["key"]) or {"on": arg["use"] != "off", "value": arg.get("default")}
            self.rows.append(_Row(arg, entry, grid, n, self._changed))
            n += 2
        body = QWidget()
        body.setLayout(grid)
        scroll = QScrollArea()
        scroll.setWidget(body)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.reset_button = QPushButton("Reset to defaults")
        self.buttons.addButton(self.reset_button, QDialogButtonBox.ResetRole)
        self.reset_button.clicked.connect(self.reset)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        if not self.rows:
            layout.addWidget(QLabel("This operation has no settings to change."))
        layout.addWidget(scroll, 1)
        note = QLabel("Applies to files added from now on. Files already in the queue keep their settings.")
        note.setWordWrap(True)
        note.setStyleSheet("color: gray;")
        layout.addWidget(note)
        layout.addWidget(self.buttons)
        self.resize(520, min(120 + 34 * len(self.rows), 640))
        self._changed()

    def _changed(self, *_):
        ok = all([row.refresh() for row in self.rows])
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(ok)

    def reset(self):
        for row in self.rows:
            row.reset()
        self._changed()

    def valid(self):
        return self.buttons.button(QDialogButtonBox.Ok).isEnabled()

    def settings(self):
        """{key: {"on", "value"}} for every row (fixed args are not included)."""
        return {row.arg["key"]: row.entry() for row in self.rows}


def edit_args(op, parent=None, path=None):
    """Open the editor on the user's stored values for `op`; OK saves them (args.save).
    Returns True when something was saved."""
    dialog = ArgsDialog(op.describe(), arglib.load(op, path), parent)
    dialog.setWindowModality(Qt.WindowModal)
    if dialog.exec() != QDialog.Accepted:
        return False
    arglib.save(op, dialog.settings(), path)
    return True
