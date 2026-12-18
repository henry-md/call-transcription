"""Install or refresh this user's local, read-only Twilio recording poller."""

import os
import plistlib
import subprocess
import sys
from pathlib import Path

LABEL = "com.henry.call-transcription"
DOMAIN = f"gui/{os.getuid()}"
PLIST = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
BRIDGE = Path(__file__).resolve().with_name("bridge")


def launch(*args, check=True):
    return subprocess.run(["/bin/launchctl", *args], check=check, capture_output=True)


def install():
    if sys.platform != "darwin" or not BRIDGE.is_file():
        sys.exit("Install on the Mac alongside bridge.")
    os.umask(0o077)
    PLIST.parent.mkdir(exist_ok=True, parents=True)
    if PLIST.is_symlink():
        sys.exit("Refusing to replace a symlink.")
    if PLIST.exists():
        existing = plistlib.loads(PLIST.read_bytes())
        if existing.get("Label") != LABEL or str(BRIDGE) not in existing.get("ProgramArguments", []):
            sys.exit("An unrelated job already uses this label.")
    job = {
        "Label": LABEL,
        "ProgramArguments": [sys.executable, "-B", str(BRIDGE), "sync"],
        "RunAtLoad": True,
        "StartInterval": 120,
        "ProcessType": "Background",
        "EnvironmentVariables": {"PATH": "/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"},
    }
    if launch("print", f"{DOMAIN}/{LABEL}", check=False).returncode == 0:
        launch("bootout", f"{DOMAIN}/{LABEL}")
    PLIST.write_bytes(plistlib.dumps(job))
    launch("bootstrap", DOMAIN, str(PLIST))
    print(f"Installed {LABEL}. Run 'bridge sync-status' to check progress.")


if __name__ == "__main__":
    install()
