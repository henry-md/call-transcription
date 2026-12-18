"""Read the bridge credential from the environment or macOS login Keychain."""

import ctypes
import os


class BridgeError(Exception):
    pass


KEYCHAIN_SERVICE = b"grokbot-bridge.twilio"
KEYCHAIN_ACCOUNT = b"+12025550125"


def credentials():
    """Read a matching API key pair or use the dedicated login Keychain item."""
    if os.environ.get("TWILIO_API_KEY_SID") and os.environ.get("TWILIO_API_KEY_SECRET"):
        return os.environ["TWILIO_API_KEY_SID"], os.environ["TWILIO_API_KEY_SECRET"]
    security = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
    size, ptr = ctypes.c_uint32(), ctypes.c_void_p()
    status = security.SecKeychainFindGenericPassword(
        None, len(KEYCHAIN_SERVICE), KEYCHAIN_SERVICE,
        len(KEYCHAIN_ACCOUNT), KEYCHAIN_ACCOUNT,
        ctypes.byref(size), ctypes.byref(ptr), None,
    )
    if status:
        raise BridgeError(f"Cannot access the bridge login in macOS Keychain ({status}).")
    try:
        return ctypes.string_at(ptr, size.value).decode().split(":", 1)
    finally:
        security.SecKeychainItemFreeContent(None, ptr)
