"""OpRegistry: every op the app offers, loaded from JSON and Python files.

    registry.load_all([user folder, ...])   the shipped ops, then each folder given
    registry.get(id), .all(), .describe(), .problems

The shipped folder (convert/ops/) is loaded first, then each folder given; a later
definition with the same id replaces an earlier one, so a user can override a shipped op.
Each folder is walked recursively (any depth: the shipped one is laid out one folder per
tool, one file per group, but only the `tool` field counts).  In each folder every *.py is
executed first (sorted by path), then every *.json.  A JSON "class" names
"<stem of a .py in the same folder>.<ClassName>" or a dotted import path.

A broken file or an invalid definition is skipped and a line is added to `problems`.
"""
import importlib
import importlib.util
import json
import re
import sys
from pathlib import Path

from .folders import shipped_dir
from .op import JSON_FIELDS, SCHEMA, Op


def walk(folder, pattern):
    """The files under `folder` matching `pattern`, by relative path, skipping hidden and
    __pycache__ folders."""
    return sorted((p for p in folder.rglob(pattern)
                   if not any(part.startswith((".", "__")) for part in p.relative_to(folder).parts)),
                  key=lambda p: p.relative_to(folder).as_posix())


class OpRegistry:
    def __init__(self):
        self._items = {}
        self.problems = []      # text lines for the user, newest last
        self.overrides = set()  # ids a later folder (the user's) replaced

    # ---- registering -------------------------------------------------------
    def register(self, op, source=""):
        """Add an Op instance or class.  Returns it, or None if it is not valid."""
        if isinstance(op, type):
            op = op()
        found = op.problems()
        if found:
            self.problems.append("%s: %s" % (source or op.id or "?", "; ".join(found)))
            return None
        self._items[op.id] = op
        return op

    def get(self, op_id):
        return self._items.get(op_id)

    def all_ids(self):
        return list(self._items)

    def all(self):
        return sorted(self._items.values(), key=lambda o: (o.group.lower(), o.label.lower(), o.id))

    def describe(self):
        """Every op's describe(), in all() order."""
        return [o.describe() for o in self.all()]

    def clear(self):
        self._items.clear()
        self.problems = []
        self.overrides = set()

    # ---- loading -----------------------------------------------------------
    def load_dir(self, folder, prefix="convert_user_"):
        """Load every op under `folder`.  `prefix` starts the module names its .py files
        are imported under, so two folders' files of the same path don't collide."""
        folder = Path(folder)
        if not folder.is_dir():
            return
        modules = {}            # (folder of the file, stem) -> module
        for path in walk(folder, "*.py"):
            module = self._load_py(path, prefix + _module_part(path.relative_to(folder)))
            if module is not None:
                modules[(path.parent, path.stem)] = module
        for path in walk(folder, "*.json"):
            self._load_json(path, path.relative_to(folder).as_posix(), modules)

    def load_all(self, extra_dirs=()):
        """Shipped definitions, then the user's: later ones replace earlier ones."""
        self.clear()
        self.load_dir(shipped_dir(), "convert_shipped_")
        shipped = dict(self._items)
        for n, folder in enumerate(extra_dirs):
            self.load_dir(folder, "convert_user_" if n == 0 else "convert_user%d_" % n)
        self.overrides = {i for i, o in shipped.items() if self._items.get(i) is not o}

    def load_json_file(self, path, source=None):
        """Load the ops of one JSON file, without executing any Python (a "class" must then
        be a dotted import path).  For code that must never run a .py, such as the agent."""
        path = Path(path)
        self._load_json(path, source or path.name, {})

    def add_json(self, entry, source="definition"):
        """Add one definition given as a dict, as if read from a JSON file (no Python is run;
        a "class" must be a dotted import path).  Problems go to `problems`."""
        self._from_json(entry, source, None, {})

    def _load_py(self, path, name):
        try:
            spec = importlib.util.spec_from_file_location(name, path)
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module
            spec.loader.exec_module(module)       # @register adds its classes
            return module
        except Exception as exc:
            self.problems.append("%s: %s: %s" % (path.name, type(exc).__name__, exc))
            return None

    def _load_json(self, path, source, modules):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            self.problems.append("%s: %s" % (source, exc))
            return
        entries = data if isinstance(data, list) else [data]
        for entry in entries:
            self._from_json(entry, source, path.parent, modules)

    def _from_json(self, entry, source, folder, modules):
        if not isinstance(entry, dict):
            self.problems.append("%s: not an object" % source)
            return
        label = "%s (%s)" % (entry.get("id", "?"), source)
        unknown = sorted(set(entry) - set(JSON_FIELDS))
        if unknown:
            self.problems.append("%s: unknown field(s) %s" % (label, ", ".join(unknown)))
            return
        if entry.get("schema") != SCHEMA:
            self.problems.append('%s: needs "schema": %d' % (label, SCHEMA))
            return
        if "output" in entry and not isinstance(entry["output"], dict):
            self.problems.append('%s: output must be an object: {"name": ..., "extension": ...}' % label)
            return
        if "args" in entry and not isinstance(entry["args"], list):
            self.problems.append("%s: args must be a list" % label)
            return
        for name in ("inputs", "values"):
            value = entry.get(name)
            if value is not None and not (isinstance(value, list) and all(isinstance(v, str) for v in value)):
                self.problems.append("%s: %s must be a list of strings" % (label, name))
                return
        cls = Op
        if entry.get("class"):
            cls = self._resolve_class(entry["class"], folder, modules)
            if cls is None:
                self.problems.append("%s: cannot find class %s" % (label, entry["class"]))
                return
        try:
            op = cls()
        except Exception as exc:
            self.problems.append("%s: class %s failed: %s" % (label, entry["class"], exc))
            return
        for name in JSON_FIELDS:
            if name in entry and name != "class":
                value = entry[name]
                setattr(op, name, tuple(value) if name in ("inputs", "values") else value)
        self.register(op, label)

    @staticmethod
    def _resolve_class(dotted, folder, modules):
        module_name, _, class_name = dotted.rpartition(".")
        if not module_name:
            return None
        module = modules.get((folder, module_name))
        if module is None:
            try:
                module = importlib.import_module(module_name)
            except Exception:
                return None
        cls = getattr(module, class_name, None)
        return cls if isinstance(cls, type) and issubclass(cls, Op) else None


def _module_part(rel):
    """ffmpeg/video.py -> ffmpeg_video: a module name piece from a path."""
    return re.sub(r"\W", "_", "_".join(Path(rel).with_suffix("").parts))


registry = OpRegistry()


def register(cls_or_instance):
    """Decorator (or call) that adds an Op to the registry."""
    registry.register(cls_or_instance, source=getattr(cls_or_instance, "__name__", ""))
    return cls_or_instance
