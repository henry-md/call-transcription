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
import call_files as files
import postprocess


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
            "conference_sid": "CF" + "0" * 32,
            "status": "completed",
            "date_created": format_datetime(datetime.now(timezone.utc)),
        }
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.output = self.folder / "recordings"
        self.enterContext(patch.multiple(files, OUTPUT=self.output, DATA=self.folder / "data"))
        self.enterContext(patch.object(files, "bridge_number", return_value="+12025550125"))
        self.fetch = self.enterContext(patch.object(self.client, "_request"))
        self.enterContext(redirect_stdout(io.StringIO()))

    def test_partial_media_is_not_published(self):
        response = Audio(b"short")
        response.headers.replace_header("Content-Length", "20")
        self.fetch.return_value = response
        with self.assertRaises(bridge_api.BridgeError):
            files.save_recording(self.client, self.recording)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_missing_transcript_preserves_audio_for_retry(self):
        self.fetch.return_value = Audio(b"fixture")
        with patch.object(files, "save_mp4"), patch.object(files, "transcribe", side_effect=bridge_api.BridgeError), \
                patch.object(files, "digest") as notes:
            for _ in range(2):
                with self.assertRaises(bridge_api.BridgeError):
                    files.save_recording(self.client, self.recording)
            self.fetch.assert_called_once()
            notes.assert_not_called()
            self.assertEqual(next(self.output.glob("*/audio.mp3")).read_bytes(), b"fixture")

    def test_failed_export_preserves_transcript_and_original(self):
        self.fetch.return_value = Audio(b"fixture")

        segments = [{"speaker": "Speaker 1", "text": "Test transcript", "start": 1, "end": 2}]
        with patch.object(files, "transcribe", return_value=(segments, "Mixed audio")), \
                patch.object(files, "digest", return_value="## Summary\n\n- Test"), \
                patch("bridge_api.subprocess.run", side_effect=OSError):
            with self.assertRaisesRegex(bridge_api.BridgeError, "MP4 export"):
                files.save_recording(self.client, self.recording)
        self.assertIn("Test transcript", next(self.output.glob("*/transcript.md")).read_text())
        self.assertEqual(next(self.output.glob("*/audio.mp3")).read_bytes(), b"fixture")
        self.assertFalse(list(self.output.glob("*/*.mp4")))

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
        result = files.save_recording(self.client, self.recording)
        transcript = result.parent / "transcript.md"
        summary = result.parent / "summary.md"
        self.assertEqual(result.read_bytes(), mp3.read_bytes())
        self.assertIn("Speaker", transcript.read_text())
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
        paths = [result, mp4, transcript, summary, result.parent / "transcript.html"]
        for path in paths:
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        times = [p.stat().st_mtime_ns for p in paths]
        self.assertEqual(files.save_recording(self.client, self.recording), result)
        self.assertEqual([p.stat().st_mtime_ns for p in paths], times)
        self.fetch.assert_called_once()

    def fixture(self):
        self.fetch.side_effect = lambda path: Audio(b"fixture")
        self.enterContext(patch.object(files, "save_mp4"))
        turns = [{"speaker": "Speaker 1", "text": "Furnace repair.", "start": 1, "end": 2}]
        self.enterContext(patch.object(files, "transcribe", return_value=(turns, "Mixed audio")))
        self.enterContext(patch("summarize._choose", return_value=([], [])))
        return self.recording["conference_sid"]

    def test_after_sync_annotation_moves_all_files_and_keeps_reviewed_notes(self):
        sid = self.fixture()
        postprocess.annotate(sid, {"label": "service", "name": "Repair shop", "context": "Confirm date"})
        leg = {"sid": "CA" + "0" * 32, "role": "Business", "number": "+12025550123"}
        files.update_details(sid, {}, leg=leg)
        state = postprocess.read_state()
        state["pending"][sid] = {"first_seen": 1}
        with patch.object(self.client, "get", return_value={"recordings": [self.recording]}):
            postprocess.process_room(self.client, sid, state, 2)
        postprocess.save(state)
        folder = (self.output / state["processed"][sid][0]).parent
        self.assertRegex(folder.name, r"^\d{4}-\d\d-\d\d_\d{4}_service$")
        self.assertEqual(list(self.output.iterdir()), [folder])
        before = (folder / "summary.md").read_text()
        self.assertTrue(before.startswith("## Context\n"))
        self.assertIn("Confirm date", before)
        self.assertIn("Repair shop", before)
        self.assertIn(leg["number"], before)
        self.assertIn("+12025550125", before)
        self.assertIn("### Action items", before)
        (folder / "summary.md").write_text(before + "Checked by hand.\n")
        other = {p.name: p.stat().st_ino for p in folder.iterdir() if p.name != "summary.md"}
        postprocess.annotate(sid, {"label": "Heating bill", "context": "Ask about price."})
        self.assertFalse(folder.exists())
        state = postprocess.read_state()
        self.assertFalse(state["pending"])
        new = (self.output / state["processed"][sid][0]).parent
        self.assertTrue(new.name.endswith("_heating-bill"))
        self.assertEqual(other, {p.name: p.stat().st_ino for p in new.iterdir() if p.name != "summary.md"})
        updated = (new / "summary.md").read_text()
        self.assertIn("Ask about price.", updated)
        self.assertNotIn("Confirm date", updated)
        self.assertIn("Checked by hand.", updated)
        self.assertEqual(postprocess.manual_save(self.client, self.recording), new / "audio.mp3")
        self.fetch.assert_called_once()
        self.assertNotIn("Ask about price", (files.DATA / "sync.json").read_text())

    def test_unlabeled_summary_slug_and_same_minute_collisions(self):
        sid = self.fixture()
        a = files.save_recording(self.client, self.recording)
        self.assertTrue(a.parent.name.endswith("_furnace-repair"))
        self.assertIn(sid, (a.parent / "summary.md").read_text())
        second = dict(self.recording, sid="RE" + "2" * 32, conference_sid="CF" + "2" * 32)
        b = files.save_recording(self.client, second)
        self.assertEqual(b.parent.name, a.parent.name + "-2")
        self.assertEqual(files.save_recording(self.client, second), b)
        self.assertEqual(self.fetch.call_count, 2)
        self.assertEqual({a.parent, b.parent}, set(self.output.iterdir()))

    def test_symlinks_never_override_existing_data(self):
        sid = self.fixture()
        folder = files.save_recording(self.client, self.recording).parent
        summary = folder / "summary.md"
        saved = folder / "private"
        summary.rename(saved)
        original = saved.read_bytes()
        summary.symlink_to(saved)
        with self.assertRaises(bridge_api.BridgeError):
            postprocess.annotate(sid, {"context": "Do not write."})
        self.assertEqual(saved.read_bytes(), original)

    def test_manual_download_and_multiple_parts_follow_folder_rename(self):
        sid = self.fixture()
        a = postprocess.manual_save(self.client, self.recording)
        state = postprocess.read_state()
        self.assertEqual(state["pending"][sid]["files"], [postprocess.relative(a)])
        second = dict(self.recording, sid="RE" + "2" * 32)
        with patch.object(self.client, "get", return_value={"recordings": [self.recording, second]}):
            postprocess.process_room(self.client, sid, state, 1)
        postprocess.save(state)
        self.assertEqual(list(self.output.iterdir()), [a.parent])
        self.assertEqual(self.fetch.call_count, 2)
        postprocess.annotate(sid, {"label": "New title", "context": "Two parts."})
        indexed = postprocess.read_state()["processed"][sid]
        self.assertEqual(len(indexed), 2)
        for path in indexed:
            self.assertTrue((self.output / path).is_file())
            self.assertIn("_new-title/", path)
            self.assertIn("Two parts.", (self.output / path).with_name("summary.md").read_text())

    def test_manual_rename_reindexes_and_damaged_unrelated_folder_does_not_block_calls(self):
        sid = self.fixture()
        damaged = self.output / "damaged"
        damaged.mkdir(parents=True)
        (damaged / files.MARKER).write_text("{")
        a = postprocess.manual_save(self.client, self.recording)
        state = postprocess.read_state()
        state["processed"][sid] = state["pending"].pop(sid)["files"]
        postprocess.save(state)
        a.parent.rename(self.output / "My folder")
        with patch("postprocess.Client") as client:
            client.return_value.get.return_value = {"conferences": []}
            postprocess.sync()
        self.assertEqual(postprocess.read_state()["processed"][sid], ["My folder/audio.mp3"])
        self.assertEqual((damaged / files.MARKER).read_text(), "{")
        self.fetch.assert_called_once()
