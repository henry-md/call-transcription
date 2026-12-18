"""Offline speaker checks. Synthetic speech goes straight to temporary files."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import diarize


class SpeakerTests(unittest.TestCase):
    @patch("diarize.subprocess.run", side_effect=OSError)
    def test_missing_analysis_keeps_each_segment(self, run):
        self.assertEqual(diarize.label(Path("call.mp3"), []), [])
        run.assert_not_called()
        segments = [{"start": 0, "end": 1, "text": "private"}] * 2
        self.assertEqual(diarize.label(Path("call.mp3"), segments), [diarize.UNKNOWN] * 2)
        self.assertNotIn(b"private", run.call_args.kwargs["input"])

    @unittest.skipUnless(os.environ.get("BRIDGE_TEST_AUDIO") == "1", "requires local Mac voices")
    def test_mixed_phone_audio(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        turns = [
            ("Samantha", "Hello there, is this the recording line?"),
            ("Samantha", "I am calling to confirm the appointment for Friday morning."),
            ("Daniel", "Thank you for calling. How may I assist you?"),
            ("Samantha", "Okay. Could you send an email?"),
            ("Daniel", "Certainly, I will send it after this call."),
        ]
        segments = [{"start": 0, "end": 1}]
        audio = bytearray(16000)  # One second of silence at 8 kHz.
        for index, (voice, line) in enumerate(turns):
            speech = root / f"{index}.aiff"
            subprocess.run(["say", "-v", voice, "-o", speech, line], check=True)
            start = len(audio) / 16000
            audio.extend(subprocess.check_output([
                "ffmpeg", "-v", "error", "-i", speech, "-ar", "8000", "-ac", "1",
                "-af", "highpass=f=300,lowpass=f=3400", "-f", "s16le", "-",
            ]))
            segments.append({"start": start, "end": len(audio) / 16000, "text": line})
        mp3 = root / "test.mp3"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "s16le", "-ar", "8000", "-ac", "1",
                        "-i", "-", mp3], input=audio, check=True)
        self.assertEqual(diarize.label(mp3, segments), [
            diarize.UNKNOWN, "Speaker 1", "Speaker 1", "Speaker 2", "Speaker 1", "Speaker 2"
        ])
        self.assertEqual(diarize.label(mp3, segments[1:3]), ["Speaker 1", "Speaker 1"])
