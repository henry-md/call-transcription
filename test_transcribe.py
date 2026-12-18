"""Offline tests for aligning optional participant audio to the conference clock."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from transcribe import TracksPending, audible_segments, transcribe, whisper_segments
from twilio_login import BridgeError


def turn(start, end, text):
    return {"start": start, "end": end, "text": text}


def track(sid, at):
    return {"sid": "RE" + sid[2:], "call_sid": sid, "track": "inbound", "status": "completed",
            "start_time": f"Fri, 18 Dec 2026 22:00:{at:02} +0000"}


class AttributionTests(unittest.TestCase):
    def setUp(self):
        self.mp3 = Path(self.enterContext(tempfile.TemporaryDirectory())) / "audio.mp3"
        self.client = Mock()
        self.record = {"start": "2026-12-18T17:00:00-05:00"}
        self.business, self.henry = "CA" + "1" * 32, "CA" + "2" * 32
        self.legs = {
            self.business: {"sid": self.business, "role": "Business", "separate": True},
            self.henry: {"sid": self.henry, "role": "Henry", "separate": True},
        }
        self.info = {"legs": self.legs, "agent_sid": "CA" + "3" * 32}
        self.now = self.enterContext(patch("transcribe.time.time", return_value=1900000000))
        self.whisper = self.enterContext(patch("transcribe.whisper_segments"))
        self.enterContext(patch("transcribe.diarize.label", side_effect=lambda _, turns: ["Speaker 1"] * len(turns)))

    def test_silence_filter_keeps_original_times_and_partial_overlap(self):
        segments = [turn(0, 1, "Noise"), turn(2, 4, "Hello"), turn(5, 6, "Bye"), turn(64, 65, "You")]
        with patch("transcribe.subprocess.run") as scan:
            scan.return_value.stderr = (b"silence_start: 0\nsilence_end: 2.1\n"
                                        b"silence_start: 5.9\nsilence_end: 65.03\n")
            self.assertEqual(audible_segments(self.mp3, segments), segments[1:3])

    @unittest.skipUnless(os.environ.get("BRIDGE_TEST_AUDIO") == "1", "requires local Whisper")
    def test_pure_silence_never_generates_a_followup(self):
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=8000:cl=mono",
                        "-t", "65", self.mp3], check=True)
        self.assertEqual(whisper_segments(self.mp3), [])

    def test_mix_and_two_lines_with_different_start_times(self):
        self.client.get.side_effect = [
            {"recordings": [track(self.henry, 0), dict(track(self.business, 0), track="both"),
                            track(self.business, 4)]},
            {"recordings": [track(self.henry, 10)]},
        ]
        self.whisper.side_effect = [
            [turn(1, 2, "We're open.")], [turn(2, 3, "Friday, please.")],
            [turn(0, 1, "Are you open?"), turn(5, 6, "We're open."), turn(12, 13, "Friday please!")],
        ]
        turns, note = transcribe(self.client, self.mp3, self.record, self.info)
        self.assertEqual([s["speaker"] for s in turns], ["Grok Bot (likely)", "Business", "Henry"])
        self.assertEqual([s["start"] for s in turns], [0, 5, 12])
        self.assertIn("inferred", note)
        self.assertEqual(self.client.download.call_count, 2)
        self.assertFalse(list(self.mp3.parent.iterdir()))

    def test_no_assignment_if_overlapping_or_too_far_apart(self):
        self.client.get.side_effect = [{"recordings": [track(sid, 0)]} for sid in self.legs]
        self.whisper.side_effect = [
            [turn(0, 10, "Sure, we have a number of options for you.")],
            [turn(1, 2, "Sure, yes.")],
            [turn(1, 2, "Sure"), turn(8, 9, "Yes")],
        ]
        turns, _ = transcribe(self.client, self.mp3, self.record, self.info)
        self.assertEqual([s["speaker"] for s in turns], ["Speaker 1", "Speaker 1"])

    def test_dial_time_recording_with_no_track_field(self):
        self.legs.pop(self.business)
        row = dict(track(self.henry, 7), source="OutboundAPI", channels=1, conference_sid=None)
        del row["track"]
        self.client.get.return_value = {"recordings": [row]}
        self.whisper.side_effect = [[turn(1, 2, "Yes")], [turn(8, 9, "Yes")]]
        turns, _ = transcribe(self.client, self.mp3, self.record, self.info)
        self.assertEqual(turns[0]["speaker"], "Henry")
        self.assertEqual(self.client.download.call_count, 1)

    def test_unverified_or_ambiguous_tracks_are_skipped(self):
        self.legs.pop(self.business)
        row = dict(track(self.henry, 7), source="OutboundAPI", channels=1, conference_sid=None)
        del row["track"]
        self.whisper.return_value = []
        for rows in ([dict(row, track="both")], [dict(row, track="outbound")],
                     [dict(row, channels=2)], [dict(row, source="Conference")],
                     [dict(row, source="RecordVerb")], [dict(row, call_sid=self.business)],
                     [dict(row, conference_sid="CF" + "a" * 32)],
                     [row, dict(row, sid="RE" + "b" * 32)]):
            with self.subTest(rows=rows):
                self.client.get.return_value = {"recordings": rows}
                transcribe(self.client, self.mp3, self.record, self.info)
                self.client.download.assert_not_called()

    def test_failed_or_missing_tracks_use_mixed_labels(self):
        self.client.get.side_effect = [BridgeError("Unavailable"), {"recordings": []}]
        self.whisper.return_value = [turn(0, 1, "Test")]
        turns, note = transcribe(self.client, self.mp3, self.record, self.info)
        self.assertEqual(turns[0]["speaker"], "Speaker 1")
        self.assertIn("No separate", note)
        self.client.download.assert_not_called()

    def test_missing_track_retries_only_while_recent(self):
        self.now.return_value = 1797631200
        self.client.get.return_value = {"recordings": []}
        with self.assertRaises(TracksPending):
            transcribe(self.client, self.mp3, self.record, self.info)
        self.whisper.assert_not_called()
        self.now.return_value += 200
        self.whisper.return_value = []
        turns, _ = transcribe(self.client, self.mp3, self.record, self.info)
        self.assertEqual(turns, [])

    @unittest.skipUnless(os.environ.get("BRIDGE_TEST_AUDIO") == "1", "requires local Mac voices")
    def test_synthetic_participant_recording(self):
        folder = self.mp3.parent
        outbound = folder / "outbound.mp3"
        incoming = folder / "incoming.mp3"
        for voice, destination, text in (
            ("Samantha", incoming, "I am calling to ask about the repair appointment."),
            ("Daniel", outbound, "The repair is scheduled for Friday morning at ten."),
        ):
            speech = destination.with_suffix(".aiff")
            subprocess.run(["say", "-v", voice, "-r", "155", "-o", speech, text], check=True)
            subprocess.run(["ffmpeg", "-v", "error", "-i", speech, "-ar", "8000",
                            "-ac", "1", destination], check=True)
        subprocess.run(["ffmpeg", "-v", "error", "-i", incoming, "-i", outbound,
                        "-filter_complex", "[1]adelay=7000[late];[0][late]amix=inputs=2", self.mp3], check=True)
        self.client.download.side_effect = lambda sid, path: path.write_bytes(outbound.read_bytes())
        self.client.get.return_value = {"recordings": [track(self.business, 7)]}
        self.info["legs"].pop(self.henry)
        self.whisper.side_effect = whisper_segments
        turns, _ = transcribe(self.client, self.mp3, self.record, self.info)
        self.assertTrue(any("friday" in t["text"].lower() and t["speaker"] == "Business"
                            and 6 <= t["start"] <= 9 for t in turns), turns)
        self.assertTrue(any(t["speaker"] == "Grok Bot (likely)" for t in turns), turns)
