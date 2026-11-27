"""Where things live: the shipped ops, the user's data folder and the user's ops.

    <user data>/                 convert.host.user_data_dir()
      userPython/ops/            the user's own ops (*.json, *.py), any depth
      userPython/startup/        start-up scripts
      tools.json, settings.json

No update or installer ever writes under userPython/.
"""
from pathlib import Path


def shipped_dir():
    """The ops that ship with this package (convert/ops/)."""
    return Path(__file__).resolve().parent.parent / "ops"


def user_data_dir():
    """The app's user data folder (convert.host): settings.json, tools, userPython."""
    from .. import host
    return host.user_data_dir()


def user_python_dir():
    """The user's own Python: ops and start-up scripts."""
    return user_data_dir() / "userPython"


def user_ops_dir():
    """Where the user's op files (*.json, *.py) live."""
    return user_python_dir() / "ops"
