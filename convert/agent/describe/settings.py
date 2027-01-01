"""Settings for "Make an operation": Peel's hosted AI service (the default, included with the
license) or the person's own Anthropic key, and for the own key, which model.

Pure Python (no Qt).  Files in the app's user data folder (next to settings.json):

    describe.json   {"source": HOSTED or OWN_KEY, "provider": "anthropic", "model": "..."}
                    plain, nothing secret
    describe.key    the API key, encrypted for this Windows user with DPAPI (the same
                    protection the license file gets).  Never written as plain text on
                    Windows, never logged, never sent anywhere except the AI service.

On other systems (development and tests only) the key file holds the key base64-encoded with
owner-only permissions: that is NOT encryption, and the app is Windows-only.

In the C++ host app the C++ side owns the model and the key (app_settings.py).  It has no `source`
option, and keeps the keys it does not know, so `source` is always read and written here.
"""
import json

from ...engine.folders import user_data_dir
from .. import keystore
from ... import app_settings

DEFAULT_PROVIDER = "anthropic"
HOSTED = "peelconvert"       # Peel's hosted service; names the app on purpose: it is saved in describe.json
OWN_KEY = "own_key"
SOURCES = (HOSTED, OWN_KEY)
DEFAULT_SOURCE = HOSTED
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


def _read():
    """describe.json as a dict; missing or unreadable is an empty one."""
    try:
        data = json.loads(settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(**changes):
    user_data_dir().mkdir(parents=True, exist_ok=True)
    data = {**_read(), **changes}
    settings_path().write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def load():
    """{'source', 'provider', 'model'} with defaults filled in."""
    data = _read()
    source = data.get("source") if data.get("source") in SOURCES else DEFAULT_SOURCE
    cpp = app_settings.native()
    if cpp is not None:
        model = cpp.describe_model()
    else:
        model = data.get("model") if isinstance(data.get("model"), str) and data.get("model").strip() else DEFAULT_MODEL
    return {"source": source, "provider": DEFAULT_PROVIDER, "model": model.strip()}


def save(model=None, source=None):
    """Change the model and/or the source; what is None keeps its saved value.  An empty model
    means the default one."""
    if source in SOURCES:
        _write(source=source, provider=DEFAULT_PROVIDER)
    if model is None:
        return
    model = model.strip() or DEFAULT_MODEL
    cpp = app_settings.native()
    if cpp is not None:
        app_settings.check(cpp.set_describe_model(model), cpp, "describe.json")
        return
    _write(provider=DEFAULT_PROVIDER, model=model)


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
