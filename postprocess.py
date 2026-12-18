"""Catch up completed recorded calls, keyed by Twilio conference SID."""

import fcntl
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from bridge_api import BridgeError, Client, OUTPUT
from conferences import conferences, items


DATA = Path.home() / "Library" / "Application Support" / "call-transcription"
STATE = DATA / "sync.json"


def read_state():
    if not STATE.exists():
        return {"checked": 0, "processed": {}, "pending": {}}
    return json.loads(STATE.read_bytes())


def save(state):
    with NamedTemporaryFile(mode="w", dir=DATA, delete=False) as f:
        json.dump(state, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, STATE)


def report():
    state = read_state()
    if state["checked"]:
        print("Last successful Twilio check:", datetime.fromtimestamp(state["checked"]).astimezone())
    else:
        print("No successful Twilio check yet.")
    if state.get("error"):
        print("Last sync error:", state["error"])
    print("Processed conferences:", len(state["processed"]))
    for sid, files in list(state["processed"].items())[-5:]:
        print(sid, *files)
    print("Pending conferences:", len(state["pending"]))
    for sid, info in state["pending"].items():
        print(sid, info["status"])


def process_room(client, sid, state, now):
    if not re.fullmatch(r"CF[a-fA-F0-9]{32}", sid):
        raise BridgeError("Invalid conference SID in the queue.")
    pending = state["pending"][sid]
    rows = [r for r in items(client, f"/Conferences/{sid}/Recordings.json", "recordings")
            if r.get("conference_sid") == sid]
    rows = list({r["sid"]: r for r in rows}.values())
    # A caller who waited alone can leave without ever starting a recording.
    if not rows and now - pending["first_seen"] < 7 * 86400:
        # Check promptly at first, then hourly for delayed media.
        if now - pending["first_seen"] > 1800:
            pending["retry_at"] = now + 3600
        pending["status"] = "waiting for Twilio"
        return
    if any(r["status"] not in ("completed", "absent", "deleted") for r in rows):
        pending["status"] = "Twilio is processing the audio"
        return
    files = [client.save_recording(r).name for r in rows if r["status"] == "completed"]
    state["processed"][sid] = files or ["No recording available"]
    del state["pending"][sid]


def sync():
    DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (DATA / "sync.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("A recording sync is already running.")
            return
        state = read_state()
        now = int(time.time())
        # Overlap a day at the cursor so late updates and sleep don't lose calls.
        since = datetime.fromtimestamp(state["checked"] - 86400, timezone.utc).date().isoformat() if state["checked"] else None
        try:
            OUTPUT.mkdir(mode=0o700, parents=True, exist_ok=True)
            if OUTPUT.is_symlink():
                raise BridgeError("The recording folder must not be a symlink.")
            client = Client()
            rooms = list(conferences(client, "completed", since))
        except Exception as error:
            state["error"] = type(error).__name__
            save(state)
            raise BridgeError("Could not check Twilio or access the recordings folder. Will retry.") from None
        state.pop("error", None)
        for room in rooms:
            sid = room["sid"]
            if sid not in state["processed"]:
                state["pending"].setdefault(sid, {"first_seen": now, "status": "queued"})
        state["checked"] = now
        save(state)
        failures = 0
        for sid, info in list(state["pending"].items()):
            if now < info.get("retry_at", 0):
                continue
            try:
                process_room(client, sid, state, now)
            except Exception as error:
                # Never persist provider responses, transcript text or addresses.
                info["attempts"] = info.get("attempts", 0) + 1
                info["status"] = f"{type(error).__name__}, retry scheduled"
                info["retry_at"] = now + min(3600, 60 * 2**min(info["attempts"], 6))
                failures += 1
            save(state)
        print(f"Sync finished. {len(state['pending'])} pending.")
        if failures:
            raise BridgeError("Some recordings need another attempt. See 'bridge sync-status'.")
