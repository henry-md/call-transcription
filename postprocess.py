"""Catch up completed recorded calls, keyed by Twilio conference SID."""

import fcntl
import json
import time
from contextlib import contextmanager
from datetime import datetime, timezone

import call_files as files
from bridge_api import BridgeError, Client
from conferences import conferences, items
from transcribe import TracksPending


def read_state():
    path = files.DATA / "sync.json"
    if not files.check(path):
        return {"checked": 0, "processed": {}, "pending": {}}
    return json.loads(path.read_bytes())


def save(state):
    files.write(files.DATA / "sync.json", json.dumps(state, indent=2))


@contextmanager
def locked(*, wait=True):
    files.DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (files.DATA / "sync.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        yield


def relative(audio):
    return str(audio.relative_to(files.OUTPUT))


def reindex(state, sid):
    paths = [relative(folder / "audio.mp3") for folder, _ in files.folders(sid)]
    if paths:
        if sid in state["processed"]:
            state["processed"][sid] = paths
        elif sid in state["pending"]:
            state["pending"][sid]["files"] = paths
    return paths


def annotate(sid, fields):
    with locked():
        state = read_state()
        files.annotate(sid, fields)
        paths = reindex(state, sid)
        if paths:
            save(state)
        print(f"Saved call details for {sid}.", *paths)


def manual_save(client, row):
    with locked():
        sid = row["conference_sid"]
        state = read_state()
        # The listing downloads just the latest recording. Let the next
        # worker pass reconcile the whole room, including any earlier parts.
        if sid not in state["processed"]:
            state["pending"].setdefault(sid, {"first_seen": int(time.time()), "status": "queued"})
            save(state)
        audio = files.save_recording(client, row)
        reindex(state, sid)
        save(state)
        return audio


def report():
    state = read_state()
    if state["checked"]:
        print("Last successful Twilio check:", datetime.fromtimestamp(state["checked"]).astimezone())
    else:
        print("No successful Twilio check yet.")
    if state.get("error"):
        print("Last sync error:", state["error"])
    print("Processed conferences:", len(state["processed"]))
    for sid, paths in list(state["processed"].items())[-5:]:
        print(sid, *paths)
    print("Pending conferences:", len(state["pending"]))
    for sid, info in state["pending"].items():
        print(sid, info["status"], *info.get("files", []))


def process_room(client, sid, state, now):
    files.validate_sid(sid)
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
    paths = [relative(files.save_recording(client, r)) for r in rows if r["status"] == "completed"]
    state["processed"][sid] = paths or ["No recording available"]
    del state["pending"][sid]


def sync():
    try:
        with locked(wait=False):
            _sync()
    except BlockingIOError:
        print("A recording sync is already running.")


def _sync():
    state = read_state()
    now = int(time.time())
    # Overlap a day at the cursor so late updates and sleep don't lose calls.
    since = datetime.fromtimestamp(state["checked"] - 86400, timezone.utc).date().isoformat() if state["checked"] else None
    try:
        files.OUTPUT.mkdir(mode=0o700, parents=True, exist_ok=True)
        if files.OUTPUT.is_symlink():
            raise BridgeError("The recording folder must not be a symlink.")
        client = Client()
        rooms = list(conferences(client, "completed", since))
    except Exception as error:
        state["error"] = type(error).__name__
        save(state)
        raise BridgeError("Could not check Twilio or access the recordings folder. Will retry.") from None
    state.pop("error", None)
    for sid, paths in state["processed"].items():
        if any(p.endswith("/audio.mp3") and not (files.OUTPUT / p).is_file() for p in paths):
            reindex(state, sid)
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
        except TracksPending:
            info["status"] = "waiting for participant recordings"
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
