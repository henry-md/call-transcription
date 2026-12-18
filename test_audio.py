"""Local MP3 processing checks. No Twilio login, network or real calls."""

import io
import os
import stat
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from email.message import Message
from email.utils import format_datetime
from pathlib import Path
from unittest.mock import patch

import bridge_api


class Audio(io.BytesIO):
    def __init__(self, payload):
        super().__init__(payload)
        self.headers = Message()
        self.headers["Content-Type"] = "audio/mpeg"
        self.headers["Content-Length"] = str(len(payload))


class RecordingTests(unittest.TestCase):
    def setUp(self):
        self.client = object.__new__(bridge_api.Client)
        self.recording = {
            "sid": "RE" + "0" * 32,
            "date_created": format_datetime(datetime.now(timezone.utc)),
        }
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.output = self.folder / "recordings"
        self.enterContext(patch.object(bridge_api, "OUTPUT", self.output))
        self.fetch = self.enterContext(patch.object(self.client, "_request"))
        self.enterContext(redirect_stdout(io.StringIO()))

    def test_partial_media_is_not_published(self):
        response = Audio(b"short")
        response.headers.replace_header("Content-Length", "20")
        self.fetch.return_value = response
        with self.assertRaises(bridge_api.BridgeError):
            self.client.save_recording(self.recording)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_missing_transcript_preserves_audio_for_retry(self):
        self.fetch.return_value = Audio(b"fixture")
        with patch.object(bridge_api, "save_mp4"), patch.object(bridge_api, "transcribe"), patch.object(bridge_api, "summarize") as notes:
            for _ in range(2):
                with self.assertRaises(bridge_api.BridgeError):
                    self.client.save_recording(self.recording)
            self.fetch.assert_called_once()
            notes.assert_not_called()
            self.assertEqual(next(self.output.glob("*.mp3")).read_bytes(), b"fixture")

    def test_failed_export_preserves_transcript_and_original(self):
        self.fetch.return_value = Audio(b"fixture")

        def transcribe(mp3):
            mp3.with_suffix(".txt").write_text("Test transcript")

        with patch.object(bridge_api, "transcribe", transcribe), patch.object(bridge_api, "summarize"), \
                patch("bridge_api.subprocess.run", side_effect=OSError):
            with self.assertRaisesRegex(bridge_api.BridgeError, "MP4 export"):
                self.client.save_recording(self.recording)
        self.assertEqual(next(self.output.glob("*.txt")).read_text(), "Test transcript")
        self.assertEqual(next(self.output.glob("*.mp3")).read_bytes(), b"fixture")
        self.assertFalse(list(self.output.glob("*.mp4")))

    def test_mp4_export_rejects_symlinks(self):
        mp3 = self.folder / "fixture.mp3"
        mp3.with_suffix(".mp4").symlink_to(self.folder / "other")
        with self.assertRaisesRegex(bridge_api.BridgeError, "symlink"):
            bridge_api.save_mp4(mp3)

    @unittest.skipUnless(os.environ.get("BRIDGE_TEST_AUDIO") == "1", "requires the local Mac models")
    def test_offline_speech_to_notes(self):
        speech = self.folder / "sample.aiff"
        mp3 = self.folder / "sample.mp3"
        script = ("Thank you for calling about the furnace repair. "
                  "We have confirmed the repair for Friday morning at ten. "
                  "Please email the signed estimate by Thursday afternoon. "
                  "I will send you the confirmation tonight.")
        subprocess.run(["/usr/bin/say", "-v", "Samantha", "-r", "155", "-o", speech, script], check=True)
        subprocess.run(["ffmpeg", "-v", "error", "-i", speech, "-ar", "8000", "-ac", "1", mp3], check=True)
        self.fetch.return_value = Audio(mp3.read_bytes())
        result = self.client.save_recording(self.recording)
        transcript = result.with_suffix(".txt")
        summary = result.with_suffix(".summary.md")
        self.assertEqual(result.read_bytes(), mp3.read_bytes())
        self.assertIn("friday", transcript.read_text().lower())
        self.assertIn("friday", summary.read_text().lower())
        self.assertIn("confirmation", summary.read_text().split("## Action items")[-1].lower())
        mp4 = result.with_suffix(".mp4")
        streams = subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,codec_type",
             "-of", "csv=p=0", mp4], text=True,
        )
        self.assertEqual(streams.strip(), "aac,audio")
        subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-i", mp4, "-f", "null", "-"], check=True)
        paths = [result, mp4, transcript, summary]
        for path in paths:
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        times = [p.stat().st_mtime_ns for p in paths]
        self.assertEqual(self.client.save_recording(self.recording), result)
        self.assertEqual([p.stat().st_mtime_ns for p in paths], times)
        self.fetch.assert_called_once()
