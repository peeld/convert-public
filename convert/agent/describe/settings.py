"""Settings for "Describe an operation": which AI service, which model, and the person's API key.

Pure Python (no Qt).  Files in the app's user data folder (next to settings.json):

    describe.json   {"provider": "anthropic", "model": "..."}     plain, nothing secret
    describe.key    the API key, encrypted for this Windows user with DPAPI (the same
                    protection the license file gets).  Never written as plain text on
                    Windows, never logged, never sent anywhere except the AI service.

On other systems (development and tests only) the key file holds the key base64-encoded with
owner-only permissions: that is NOT encryption, and the app is Windows-only.
"""
import json

from ...engine.folders import user_data_dir
from .. import keystore
from ... import app_settings

DEFAULT_PROVIDER = "anthropic"
DEFAULT_MODEL = "claude-sonnet-5-5"
_ENTROPY = b"PeelConvert describe key v1"      # names the app on purpose: changing it makes saved keys unreadable


def protect(data):
    return keystore.protect(data, _ENTROPY, "API key")


def unprotect(data):
    return keystore.unprotect(data, _ENTROPY)


# ---- the settings ------------------------------------------------------------------------
def settings_path():
    return user_data_dir() / "describe.json"


def key_path():
    return user_data_dir() / "describe.key"


def load():
    """{'provider', 'model'} with defaults filled in."""
    cpp = app_settings.native()
    if cpp is not None:
        return {"provider": DEFAULT_PROVIDER, "model": cpp.describe_model()}
    data = {}
    try:
        data = json.loads(settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    if not isinstance(data, dict):
        data = {}
    model = data.get("model") if isinstance(data.get("model"), str) and data.get("model").strip() else DEFAULT_MODEL
    return {"provider": DEFAULT_PROVIDER, "model": model.strip()}


def save(model):
    cpp = app_settings.native()
    if cpp is not None:
        app_settings.check(cpp.set_describe_model(model or DEFAULT_MODEL), cpp, "describe.json")
        return
    user_data_dir().mkdir(parents=True, exist_ok=True)
    settings_path().write_text(json.dumps({"provider": DEFAULT_PROVIDER, "model": (model or DEFAULT_MODEL).strip()},
                                          indent=2) + "\n", encoding="utf-8")


def get_key():
    """The saved API key, or None.  Never raises: a key that cannot be read counts as missing."""
    cpp = app_settings.native()
    if cpp is not None:
        return cpp.describe_key() or None
    try:
        text = unprotect(key_path().read_bytes()).decode("utf-8").strip()
    except (OSError, ValueError):
        return None
    return text or None


def set_key(key):
    key = (key or "").strip()
    if not key:
        raise ValueError("the key is empty")
    cpp = app_settings.native()
    if cpp is not None:
        app_settings.check(cpp.set_describe_key(key), cpp, "describe.key")
        return
    user_data_dir().mkdir(parents=True, exist_ok=True)
    keystore.write_secret(key_path(), protect(key.encode("utf-8")))


def clear_key():
    cpp = app_settings.native()
    if cpp is not None:
        cpp.clear_describe_key()
        return
    try:
        key_path().unlink()
    except OSError:
        pass


def mask(key):
    """'sk-ant-...wxyz' style text that is safe to show."""
    if not key:
        return ""
    return (key[:7] + "..." + key[-4:]) if len(key) > 14 else "..."
