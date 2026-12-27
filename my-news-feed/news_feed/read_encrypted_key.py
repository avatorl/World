"""Reads the encrypted key of an AI service."""
# Reads a key that PowerShell's Export-Clixml saved. Works on Windows only and needs no extra packages.
# Usage in a script: api_key = read_key("my-tool", "openai")
import ctypes
import os
import xml.etree.ElementTree as ET
from ctypes import wintypes


class _Blob(ctypes.Structure):
    """A block of bytes in the form that the Windows encryption functions expect."""

    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]


def _decrypt(encrypted: bytes) -> bytes:
    """Asks Windows to decrypt data that was encrypted for the current user."""
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    buffer = ctypes.create_string_buffer(encrypted, len(encrypted))
    source = _Blob(len(encrypted), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    result = _Blob()
    # The value 1 tells Windows to fail instead of showing a window.
    if not crypt32.CryptUnprotectData(
        ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)
    ):
        raise OSError("Windows could not decrypt the data")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        # Windows allocated this memory, so it has to be given back.
        kernel32.LocalFree(result.data)


def _path(app: str, key: str) -> str:
    """Where the encrypted key belongs."""
    return os.path.join(os.environ["LOCALAPPDATA"], app, f"{key}.key.xml")


def key_is_saved(app: str, key: str) -> bool:
    """Tells whether there is a file with this key. It isn't opened."""
    return os.path.exists(_path(app, key))


def read_key(app: str, key: str) -> str:
    """Returns the saved key, or raises RuntimeError with a plain explanation."""
    path = _path(app, key)
    if not key_is_saved(app, key):
        raise RuntimeError(
            f"No saved '{key}' key was found for {app}. The README in the my-news-feed folder says how to save it."
        )
    try:
        # The file has one SS element, which holds the encrypted key as hexadecimal text.
        element = ET.parse(path).getroot().find(".//{*}SS")
        return _decrypt(bytes.fromhex(element.text)).decode("utf-16-le").strip()
    except (ET.ParseError, AttributeError, TypeError, ValueError, OSError):
        raise RuntimeError(
            f"The saved '{key}' key for {app} could not be opened. It may be damaged, or it was saved by "
            "another user or on another PC. Save it again as the README in the my-news-feed folder says."
        ) from None
