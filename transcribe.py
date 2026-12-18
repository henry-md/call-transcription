"""Timestamp mixed audio locally and use caller-only tracks to identify speech."""

import json
import os
import re
import shutil
import subprocess
import time
from bisect import bisect_right
from datetime import datetime
from difflib import SequenceMatcher
from email.utils import parsedate_to_datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import diarize
from conferences import items
from twilio_login import BridgeError


class TracksPending(BridgeError):
    pass


def audible_segments(mp3, segments):
    """Drop words Whisper sometimes invents in long stretches of silence."""
    scan = subprocess.run(
        ["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-i", mp3,
         "-af", "silencedetect=n=-60dB:d=0.3", "-f", "null", "-"],
        capture_output=True, check=True, timeout=600,
    )
    starts = [float(t) for t in re.findall(rb"silence_start: ([0-9.]+)", scan.stderr)]
    ends = [float(t) for t in re.findall(rb"silence_end: ([0-9.]+)", scan.stderr)]
    result = []
    for segment in segments:
        start, end = segment["start"], segment["end"]
        text = segment["text"].strip()
        index = bisect_right(starts, start + 0.05) - 1
        if 0 <= index < len(ends) and end <= ends[index] + 0.05:
            continue
        if text and 0 <= start < end:
            result.append({"start": start, "end": end, "text": text})
    return result


def whisper_segments(mp3):
    whisper = shutil.which("whisper")
    ffmpeg = shutil.which("ffmpeg")
    model = Path.home() / ".cache" / "whisper" / "base.pt"
    if not (whisper and ffmpeg and model.is_file()):
        raise BridgeError("Local Whisper, ffmpeg or base.pt is missing.")
    with TemporaryDirectory(dir=mp3.parent) as work:
        env = {
            "PATH": os.pathsep.join([os.path.dirname(ffmpeg), os.path.dirname(whisper), os.defpath]),
            "HOME": work, "TMPDIR": work, "LANG": "en_US.UTF-8", "HF_HUB_OFFLINE": "1",
        }
        # A local checkpoint bypasses the model downloader. Word alignment
        # tightens segment boundaries and helps reject speech during silence.
        subprocess.run(
            [whisper, mp3.absolute(), "--model", model, "--output_format", "json",
             "--output_dir", work, "--verbose", "False", "--fp16", "False",
             "--word_timestamps", "True", "--hallucination_silence_threshold", "2",
             "--condition_on_previous_text", "False", "--threads", "4"],
            cwd=work, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, check=True, timeout=7200,
        )
        result = json.loads((Path(work) / (mp3.stem + ".json")).read_bytes())
        return audible_segments(mp3, result["segments"])


def leg_segments(client, folder, record, leg):
    sid = leg["sid"]
    if not re.fullmatch(r"CA[0-9a-fA-F]{32}", sid):
        raise BridgeError("Invalid participant SID.")
    rows = [row for row in items(client, f"/Calls/{sid}/Recordings.json", "recordings")
            if row.get("call_sid") == sid and row.get("status") == "completed"
            and row.get("conference_sid") in (None, record.get("conference_sid"))
            and row.get("source") != "Conference"]
    for row in rows:
        # Twilio can omit track on the mono recording requested at dial time.
        # Only trust our inbound request for a single matching outbound call.
        if row.get("track") != "inbound" and not (
            leg.get("separate") and len(rows) == 1 and "track" not in row
            and row.get("source") == "OutboundAPI" and row.get("channels") == 1
            and row.get("conference_sid") is None
        ):
            continue
        start = datetime.fromisoformat(record["start"])
        offset = (parsedate_to_datetime(row["start_time"]) - start).total_seconds()
        with TemporaryDirectory(dir=folder) as tmp:
            track = Path(tmp) / "leg.mp3"
            client.download(row["sid"], track)
            return [dict(s, start=s["start"] + offset, end=s["end"] + offset, speaker=leg["role"])
                    for s in whisper_segments(track)]
    return None


def match(turn, nearby):
    """Require both timing and words. Two legs can overlap or say the same thing."""
    def words(text):
        return re.findall(r"\w+", text.casefold())

    heard = words(turn["text"])
    sources = {}
    for other in nearby:
        sources.setdefault(other["speaker"], []).extend(words(other["text"]))
    matches = []
    for role, tokens in sources.items():
        blocks = SequenceMatcher(None, heard, tokens).get_matching_blocks()
        common = sum(b.size for b in blocks)
        if len(nearby) == 1 and common >= 3 and max(b.size for b in blocks) >= 2:
            # Prefer the isolated words for a single tightly aligned utterance.
            # Don't replace a longer exchange with one participant's reply.
            line = nearby[0]
            overlap = min(line["end"], turn["end"]) - max(line["start"], turn["start"])
            duration = max(line["end"] - line["start"], turn["end"] - turn["start"])
            if overlap >= 0.7 * duration and min(len(tokens), len(heard)) >= 0.7 * max(len(tokens), len(heard)):
                return role, line["text"]
        if common and common >= 0.65 * len(heard):
            matches.append(role)
    return (matches[0] if len(matches) == 1 else None), turn["text"]


def transcribe(client, mp3, record, info):
    start = datetime.fromisoformat(record["start"])
    # Twilio can finish the mix first. Give the next poll a chance to
    # pick up missing legs, then fall back even if one never answered.
    recent = time.time() < start.timestamp() + int(record.get("duration") or 0) + 120
    outbound = []
    legs = list(info.get("legs", {}).values())
    complete = bool(legs)
    for leg in legs:
        speech = None
        if leg.get("separate"):
            try:
                speech = leg_segments(client, mp3.parent, record, leg)
            except (BridgeError, OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError):
                pass
            if speech is None and recent:
                raise TracksPending("Waiting for participant recordings. The mixed MP3 is safe.")
        outbound.extend(speech or [])
        complete = complete and bool(speech)

    try:
        turns = whisper_segments(mp3)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        raise BridgeError("Local transcription failed. The MP3 is safe.") from None
    labels = diarize.label(mp3, turns)
    outbound.sort(key=lambda s: s["start"])
    # Twilio start times have second precision. Leave room for rounding
    # as well as differences in Whisper's segmentation of each track.
    first = 0
    for turn, fallback in zip(turns, labels):
        while first < len(outbound) and outbound[first]["end"] < turn["start"] - 1:
            first += 1
        last = first
        while last < len(outbound) and outbound[last]["start"] <= turn["end"] + 1:
            last += 1
        nearby = [s for s in outbound[first:last] if s["end"] >= turn["start"] - 1]
        speaker, turn["text"] = match(turn, nearby)
        if not nearby and complete and info.get("agent_sid"):
            speaker = "Grok Bot (likely)"
        turn["speaker"] = speaker or fallback

    note = ("Whisper transcribed the mixed recording. "
            "Numbered speakers are estimates based on voice and pitch. "
            "Similar or overlapping voices can be confused.")
    if outbound:
        note += (" Henry and Business labels indicate the lines dialed."
                 " Closely matched passages use the separate track’s wording.")
        if complete and info.get("agent_sid"):
            note += " Grok Bot is inferred from the waiting line and gaps in outbound speech."
    else:
        note += " No separate speaker tracks were available for attribution."
    return turns, note
