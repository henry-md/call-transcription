"""Read the bridge's private settings relative to the CLI, including under launchd."""

import json
import re
from pathlib import Path


ENV_FILE = Path(__file__).resolve().with_name(".env")
BACKUP = ENV_FILE.with_name("previous-number-config.json")
PHONE = r"\+[1-9][0-9]{1,14}"


class BridgeError(Exception):
    pass


def setting(name, pattern):
    """Load literal KEY=value lines without running a shell or exporting private data."""
    try:
        lines = ENV_FILE.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        raise BridgeError("Could not read .env beside bridge. See .env.example.") from None
    values = {}
    for index, line in enumerate(lines, 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if not separator or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key) or key in values:
            raise BridgeError(f"Invalid or duplicate setting in .env on line {index}.")
        if len(value) >= 2 and value[0] in "'\"" and value[0] == value[-1]:
            value = value[1:-1]
        values[key] = value
    if not re.fullmatch(pattern, values.get(name, "")):
        raise BridgeError(f"Set a valid {name} in .env beside bridge.")
    return values[name]


def bridge_number():
    return setting("TWILIO_BRIDGE_NUMBER", PHONE)


def henry_cell():
    return setting("HENRY_CELL", PHONE)


def verified_backup():
    """Require the private route snapshot and local account settings to agree."""
    try:
        saved = json.loads(BACKUP.read_bytes())
    except (OSError, ValueError):
        raise BridgeError("Could not read the private number backup.") from None
    if (not isinstance(saved, dict) or saved.get("phone_number") != bridge_number()
            or saved.get("account_sid") != setting("TWILIO_ACCOUNT_SID", r"AC[0-9a-fA-F]{32}")
            or saved.get("sid") != setting("TWILIO_NUMBER_SID", r"PN[0-9a-fA-F]{32}")):
        raise BridgeError("The number backup does not match this bridge.")
    return saved
