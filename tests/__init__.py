"""convert-public's unit tests.  Run from the repository root:

    python -m unittest discover -s tests -t . -v

They use a fake PeelCore and a fake _peelhost (tests/fakecore) and fake tools (Python
scripts), so they need neither the C++ build nor a real ffmpeg.  The folders mirror the
package: engine/, ops/, media/, agent/, update/, ui/ (ui/ needs PySide6 and is skipped
without it).

Importing this package puts the repository root and tests/fakecore on sys.path.
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
for _path in (HERE / "fakecore", HERE.parent):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))
