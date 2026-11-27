"""The package's import rules (AGENTS.md section 2.0), checked on every module's AST.

- Only engine/jobs.py imports PeelCore.
- Only ui/, */ui/ and */ui.py import PySide6.
- engine/, ops/ and media/ never import agent/, update/ or any ui.
- Ops import only from `convert` (the public API) and `convert.media`.
- Only host.py imports _peelhost.
- Nothing imports an app's module (convertapp), and nothing outside agent/ names an app.
"""
import ast
import re
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PACKAGE = ROOT / "convert"
sys.path.insert(0, str(ROOT))

APP_MODULES = ("convertapp",)
APP_NAMES = re.compile(r"Peel(Convert|Post)", re.IGNORECASE)
# agent/'s guide and prompt text still name the app; step 7 of the ops restructure makes
# them ask convert.host instead, and then this goes.
APP_NAMES_ALLOWED = ("agent",)


def modules():
    """(relative path parts, module name, AST) for every .py in the package."""
    for path in sorted(PACKAGE.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        rel = path.relative_to(ROOT)
        parts = rel.with_suffix("").parts
        name = ".".join(parts[:-1] if parts[-1] == "__init__" else parts)
        yield rel.parts, name, path, ast.parse(path.read_text(encoding="utf-8"), str(path))


def imports(name, is_package, tree):
    """Every module name imported (absolute), and for `from X import Y` also X.Y, so a
    submodule imported by name counts."""
    package = name if is_package else name.rpartition(".")[0]
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out += [(a.name, node.lineno) for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package.split(".")
                base = base[:len(base) - (node.level - 1)]
                mod = ".".join(base + ([node.module] if node.module else []))
            else:
                mod = node.module
            out.append((mod, node.lineno))
            out += [(mod + "." + a.name, node.lineno) for a in node.names]
    return out


def top(mod):
    return mod.split(".")[0]


def is_ui(parts):
    """ui/, */ui/, */ui.py (parts relative to the repository root)."""
    inner = parts[1:]
    return "ui" in inner[:-1] or inner[-1] == "ui.py"


class ImportRuleTests(unittest.TestCase):
    def setUp(self):
        self.found = list(modules())
        self.assertTrue(self.found)

    def check(self, rule, bad):
        self.assertEqual(bad, [], rule + ":\n  " + "\n  ".join(bad))

    def _each(self):
        for parts, name, path, tree in self.found:
            for mod, line in imports(name, path.name == "__init__.py", tree):
                yield parts, name, "%s:%d %s" % ("/".join(parts), line, mod), mod

    def test_only_jobs_imports_peelcore(self):
        self.check("PeelCore outside engine/jobs.py",
                   [w for parts, _, w, mod in self._each()
                    if top(mod) == "PeelCore" and parts[1:] != ("engine", "jobs.py")])

    def test_only_ui_imports_pyside(self):
        self.check("PySide6 outside a ui module",
                   [w for parts, _, w, mod in self._each() if top(mod) == "PySide6" and not is_ui(parts)])

    def test_engine_ops_media_stay_below(self):
        bad = []
        for parts, _, w, mod in self._each():
            if parts[1] not in ("engine", "ops", "media"):
                continue
            pieces = mod.split(".")
            if pieces[0] == "convert" and (len(pieces) > 1 and pieces[1] in ("agent", "update", "ui")
                                           or "ui" in pieces[1:]):
                bad.append(w)
        self.check("engine/, ops/ or media/ importing agent/, update/ or ui", bad)

    def test_ops_use_only_the_public_api(self):
        import convert
        public = set(convert.__all__) | {"media"}
        bad = []
        for parts, _, w, mod in self._each():
            if parts[1] != "ops" or top(mod) != "convert":
                continue
            pieces = mod.split(".")
            if len(pieces) == 1:
                continue
            if pieces[1] == "media" or (len(pieces) == 2 and pieces[1] in public):
                continue
            bad.append(w)
        self.check("an op importing more than convert and convert.media", bad)

    def test_only_host_imports_peelhost(self):
        self.check("_peelhost outside host.py",
                   [w for parts, _, w, mod in self._each()
                    if top(mod) == "_peelhost" and parts[1:] != ("host.py",)])

    def test_no_app_module(self):
        self.check("an app's module imported",
                   [w for _, _, w, mod in self._each() if top(mod) in APP_MODULES])

    def test_no_app_named(self):
        bad = []
        for parts, _, path, _ in self.found:
            if parts[1] in APP_NAMES_ALLOWED:
                continue
            for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if APP_NAMES.search(line):
                    bad.append("%s:%d %s" % ("/".join(parts), n, line.strip()))
        self.check("an app named", bad)

    def test_layout(self):
        """The folders the rules are about exist, so a rename cannot make them pass by accident."""
        for folder in ("engine", "ops", "media", "agent", "update"):
            self.assertTrue((PACKAGE / folder / "__init__.py").is_file() or folder == "ops", folder)
        self.assertTrue((PACKAGE / "engine" / "jobs.py").is_file())


if __name__ == "__main__":
    unittest.main()
