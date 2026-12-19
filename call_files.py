"""Private conference metadata, recording folders and local exports."""

import fcntl
import json
import os
import re
from datetime import datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from bridge_api import BridgeError, save_mp4
from bridge_config import bridge_number
from summarize import digest, suggested_label
from transcript import render_html, render_markdown
from transcribe import transcribe


DATA = Path.home() / "Library" / "Application Support" / "call-transcription"
OUTPUT = Path(__file__).resolve().parent / "call-recordings"
MARKER = ".bridge.json"


def validate_sid(sid):
    if not re.fullmatch(r"CF[0-9a-fA-F]{32}", sid or ""):
        raise BridgeError("Invalid conference SID.")


def slug(label):
    words = re.findall(r"[^\W_]+", label.lower())
    if not 1 <= len(words) <= 2:
        raise BridgeError("Use one or two words for the call label.")
    return "-".join(word[:24] for word in words)


def check(path):
    """Reject links (including dangling ones) and incomplete files."""
    if path.is_symlink():
        raise BridgeError(f"Refusing to follow a symlink for {path.name}.")
    if not path.exists():
        return False
    if not path.is_file() or not path.stat().st_size:
        raise BridgeError(f"Invalid file at {path.name}.")
    return True


def write(path, content):
    check(path)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
        try:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)


def details(sid):
    validate_sid(sid)
    path = DATA / f"{sid}.json"
    return json.loads(path.read_bytes()) if check(path) else {}


def update_details(sid, fields, *, leg=None, waiting=None):
    # A handoff must not have to wait for another call to finish transcribing.
    DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (DATA / "metadata.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        info = details(sid)
        info.update(fields)
        if leg:
            legs = info.setdefault("legs", {})
            if waiting and waiting not in legs:
                info.setdefault("agent_sid", waiting)
            legs[leg["sid"]] = leg
        write(DATA / f"{sid}.json", json.dumps(info, indent=2))
        return info


def context(record, info):
    # Keep context out of model prompts and out of the Markdown structure.
    def plain(value):
        return re.sub(r"([\\*_\[\]()<>~!`|#&])", r"\\\1", " ".join(value.split()))

    lines = ["## Context", ""]
    if info.get("context"):
        lines += [plain(info["context"]), ""]
    if info.get("name"):
        lines.append(f"- Recipient: {plain(info['name'])}")
    if info.get("agent_sid"):
        lines.append("- Expected inbound caller: Grok Bot voice agent")
    for leg in info.get("legs", {}).values():
        lines.append(f"- Dialed {plain(leg['role'])} at {plain(leg['number'])}")
    start = datetime.fromisoformat(record["start"])
    when = f"{start:%Y-%m-%d %H:%M:%S %z}"
    if record.get("duration"):
        when += f" ({record['duration']} seconds)"
    lines += [f"- Bridge: {bridge_number()}", f"- Recording: {when}",
              f"- Conference: `{record['conference_sid']}`"]
    return "\n".join(lines) + "\n\n"


def read_marker(folder, sid):
    marker = folder / MARKER
    if folder.is_symlink() or marker.is_symlink() or not marker.is_file():
        return None
    try:
        record = json.loads(marker.read_bytes())
        if record["conference_sid"] == sid and re.fullmatch(r"RE[0-9a-fA-F]{32}", record["sid"]):
            datetime.fromisoformat(record["start"])
            return record
    except (OSError, ValueError, KeyError, TypeError):
        # An unrelated or damaged folder must not block subsequent calls.
        return None


def folders(sid):
    """Find by identity, even after a rename or an interrupted index update."""
    validate_sid(sid)
    if OUTPUT.is_symlink():
        raise BridgeError("The recording folder must not be a symlink.")
    if not OUTPUT.exists():
        return
    for folder in sorted(OUTPUT.iterdir()):
        record = read_marker(folder, sid)
        if record:
            yield folder, record
            for part in sorted(folder.glob("part-*")):
                extra = read_marker(part, sid)
                if extra:
                    yield part, extra


def destination(record, label, current=None):
    stamp = datetime.fromisoformat(record["start"])
    base = f"{stamp:%Y-%m-%d_%H%M}_{slug(label)}"
    target = OUTPUT / base
    suffix = 1
    while target != current and (target.exists() or target.is_symlink()):
        suffix += 1
        target = OUTPUT / f"{base}-{suffix}"
    return target


def prepare(client, row, info):
    sid, recording = row["conference_sid"], row["sid"]
    existing = list(folders(sid))
    for folder, record in existing:
        if record["sid"] == recording:
            if not check(folder / "audio.mp3"):
                client.download(recording, folder / "audio.mp3")
            return folder, record
    start = parsedate_to_datetime(row.get("start_time") or row["date_created"]).astimezone()
    record = {"sid": recording, "conference_sid": sid, "start": start.isoformat(),
              "duration": row.get("duration")}
    OUTPUT.mkdir(mode=0o700, parents=True, exist_ok=True)
    if existing:
        # A restarted recording still belongs to the same conversation.
        root = existing[0][0]
        index = 2
        while (root / f"part-{index}").exists() or (root / f"part-{index}").is_symlink():
            index += 1
        folder = root / f"part-{index}"
    else:
        folder = destination(record, info.get("label", "call"))
    with TemporaryDirectory(dir=OUTPUT) as work:
        draft = Path(work) / "call"
        draft.mkdir(mode=0o700)
        client.download(recording, draft / "audio.mp3")
        write(draft / MARKER, json.dumps(record))
        draft.rename(folder)
    return folder, record


def publish(folder, record, info, segments, note, summary):
    start = datetime.fromisoformat(record["start"])
    title = f"Call on {start:%B %d, %Y at %I:%M %p}"
    for file, render in (("transcript.md", render_markdown), ("transcript.html", render_html)):
        if not check(folder / file):
            write(folder / file, render(segments, note, title))
    if not check(folder / "summary.md"):
        write(folder / "summary.md", context(record, info) + summary)


def refresh(folder, record, info):
    """Replace only the context, preserving reviewed notes and transcripts."""
    path = folder / "summary.md"
    if check(path):
        previous = path.read_text(encoding="utf-8")
        _, heading, body = previous.partition("\n## Summary\n")
        if not heading:
            raise BridgeError("The existing notes have no Summary heading. Kept the original file.")
        updated = context(record, info) + "## Summary\n" + body
        if updated != previous:
            write(path, updated)


def annotate(sid, fields):
    info = update_details(sid, fields)
    found = list(folders(sid))
    for folder, record in found:
        refresh(folder, record, info)
    if found and "label" in fields:
        root, record = found[0]
        target = destination(record, fields["label"], root)
        if target != root:
            root.rename(target)


def save_recording(client, row):
    """Recover partial work by recording SID. Never re-download a good mix."""
    sid = row["conference_sid"]
    info = details(sid)
    folder, record = prepare(client, row, info)
    mp3 = folder / "audio.mp3"
    export_error = None
    try:
        save_mp4(mp3)
    except BridgeError as error:
        export_error = error
    if not all(check(folder / name) for name in ("transcript.md", "transcript.html", "summary.md")):
        segments, note = transcribe(client, mp3, record, info)
        summary = digest(segments)
        publish(folder, record, info, segments, note, summary)
        if folder.parent == OUTPUT and not info.get("label"):
            target = destination(record, suggested_label(summary), folder)
            if target != folder:
                folder = folder.rename(target)
    if export_error:
        raise export_error
    print(f"Call saved at {folder}")
    return folder / "audio.mp3"
