"""Secrets on disk: DPAPI for the current Windows user, owner-only files elsewhere.

    protect(data, entropy)     -> bytes to write          (Windows: DPAPI)
    unprotect(data, entropy)   -> the secret              (raises OSError when unreadable)
    write_secret(path, data)   write bytes readable by the user only (0600 where it applies)

Used by the describe key (describe/settings.py) and the cloud license file (cloud/auth.py).
On systems other than Windows (development and tests only) protect() only base64-encodes
with a marker: that is NOT encryption, the file's 0600 permissions are the protection.
"""
import base64
import ctypes
import os
import sys

_PLAIN = b"PLAIN:"


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.c_void_p)]


def _blob(data):
    buf = ctypes.create_string_buffer(data, len(data))
    return _Blob(len(data), ctypes.addressof(buf)), buf        # keep buf alive with the blob


def dpapi(protect, data, entropy_bytes=None, description="secret"):
    """CryptProtectData / CryptUnprotectData for the current user, never showing UI."""
    from ctypes import wintypes
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    pblob = ctypes.POINTER(_Blob)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    entropy, entropy_buf = _blob(entropy_bytes) if entropy_bytes else (None, None)
    entropy_ref = ctypes.byref(entropy) if entropy is not None else None
    source, source_buf = _blob(data)
    out = _Blob()
    if protect:
        crypt32.CryptProtectData.argtypes = [pblob, wintypes.LPCWSTR, pblob, ctypes.c_void_p,
                                             ctypes.c_void_p, wintypes.DWORD, pblob]
        crypt32.CryptProtectData.restype = wintypes.BOOL
        ok = crypt32.CryptProtectData(ctypes.byref(source), description, entropy_ref,
                                      None, None, 1, ctypes.byref(out))        # 1 = never show UI
    else:
        crypt32.CryptUnprotectData.argtypes = [pblob, ctypes.c_void_p, pblob, ctypes.c_void_p,
                                               ctypes.c_void_p, wintypes.DWORD, pblob]
        crypt32.CryptUnprotectData.restype = wintypes.BOOL
        ok = crypt32.CryptUnprotectData(ctypes.byref(source), None, entropy_ref,
                                        None, None, 1, ctypes.byref(out))
    if not ok:
        raise OSError("Windows could not %s the secret: %s" % ("protect" if protect else "unprotect",
                                                               ctypes.WinError(ctypes.get_last_error())))
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


def protect(data, entropy=None, description="secret"):
    if sys.platform == "win32":
        return dpapi(True, data, entropy, description)
    return _PLAIN + base64.b64encode(data)


def unprotect(data, entropy=None):
    if sys.platform == "win32":
        return dpapi(False, data, entropy)
    if not data.startswith(_PLAIN):
        raise OSError("unreadable secret file")
    return base64.b64decode(data[len(_PLAIN):])


def write_secret(path, data):
    """Write `data` (bytes) to `path`, readable by the user only where permissions apply."""
    path.write_bytes(data)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
