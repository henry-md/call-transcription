"""Offline tests for the recording queue. All files live in a temporary folder."""

import io
import unittest
from contextlib import ExitStack, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, call, patch

import postprocess as syncer
from conferences import ROOM


A, B, OTHER = ("CF" + digit * 32 for digit in "123")
DAY = 86400


def rooms(*sids, next_page=None):
    return {"conferences": [
        {"sid": sid, "friendly_name": ROOM if sid != OTHER else "other", "status": "completed"}
        for sid in sids
    ], "next_page_uri": next_page}


def audio(sid, status="completed"):
    return {"sid": "RE" + sid[2:], "conference_sid": sid, "status": status}


class SyncTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(redirect_stdout(io.StringIO()))
        self.now = int(datetime(2026, 1, 2, tzinfo=timezone.utc).timestamp())
        self.api = Mock(spec_set=["get"])
        self.output = root / "recordings"
        self.state = root / "sync.json"
        self.export = Mock(side_effect=lambda client, row: self.output / row["sid"] / "audio.mp3")
        stack.enter_context(patch.multiple(
            syncer.files, DATA=root, OUTPUT=self.output, save_recording=self.export,
        ))
        stack.enter_context(patch.multiple(
            syncer, Client=Mock(return_value=self.api), time=Mock(time=lambda: self.now),
        ))

    def sync(self, *responses):
        self.api.get.side_effect = responses
        syncer.sync()
        return syncer.read_state()

    def test_wake_after_a_week_paginates_and_ignores_duplicates_and_other_calls(self):
        self.sync(rooms())
        self.now += 7 * DAY
        self.api.get.reset_mock()
        self.sync(rooms(A, OTHER, next_page="/Conferences.json?Page=1"), rooms(B, A),
                  {"recordings": [audio(OTHER), audio(A), audio(A)]}, {"recordings": [audio(B)]})
        self.assertEqual(self.api.get.call_args_list[0], call("/Conferences.json", {
            "FriendlyName": ROOM, "Status": "completed", "DateUpdated>": "2026-01-01",
        }))
        state = self.sync(rooms(A, B))
        self.assertEqual(set(state["processed"]), {A, B})
        self.assertEqual(self.export.call_args_list, [call(self.api, audio(A)), call(self.api, audio(B))])

    def test_pending_survives_a_new_search_window(self):
        state = self.sync(rooms(A), {"recordings": []})
        self.assertIn(A, state["pending"])
        self.now += 60
        self.sync(rooms(), {"recordings": [audio(A, "processing")]})
        self.export.assert_not_called()
        self.now += 3 * DAY
        state = self.sync(rooms(), {"recordings": [audio(A)]})
        self.assertFalse(state["pending"])
        self.export.assert_called_once_with(self.api, audio(A))

    def test_failed_call_retries_after_backoff_without_blocking_the_next_call(self):
        self.export.side_effect = [OSError("private details"), self.output / "b/audio.mp3", self.output / "a/audio.mp3"]
        with self.assertRaises(syncer.BridgeError):
            self.sync(rooms(A, B), {"recordings": [audio(A)]}, {"recordings": [audio(B)]})
        state = syncer.read_state()
        self.assertNotIn("private details", self.state.read_text())
        self.assertEqual(state["processed"], {B: ["b/audio.mp3"]})
        self.now = state["pending"][A]["retry_at"] - 1
        self.sync(rooms(A, B))
        self.assertEqual(self.export.call_count, 2)
        self.now += 1
        state = self.sync(rooms(), {"recordings": [audio(A)]})
        self.assertEqual(state["processed"], {A: ["a/audio.mp3"], B: ["b/audio.mp3"]})
        self.assertFalse(state["pending"])

    def test_error_halfway_through_a_scan_keeps_the_previous_cursor(self):
        prior = self.sync(rooms())
        self.now += 4 * DAY
        with self.assertRaises(syncer.BridgeError):
            self.sync(rooms(A, next_page="/Conferences.json?Page=1"), TimeoutError("private details"))
        self.assertEqual(syncer.read_state()["checked"], prior["checked"])
        self.assertNotIn("private details", self.state.read_text())
        state = self.sync(rooms(A), {"recordings": [audio(A)]})
        self.assertNotIn("error", state)
        self.assertIn(A, state["processed"])

    def test_waiting_alone_eventually_stops_polling(self):
        self.sync(rooms(A), {"recordings": []})
        self.now += 7 * DAY
        state = self.sync(rooms(A), {"recordings": []})
        self.assertFalse(state["pending"])
        self.assertIn(A, state["processed"])
        self.export.assert_not_called()

    def test_late_participant_audio_stays_queued_for_the_next_poll(self):
        self.export.side_effect = [syncer.TracksPending(), self.output / "result/audio.mp3"]
        state = self.sync(rooms(A), {"recordings": [audio(A)]})
        self.assertIn("participant", state["pending"][A]["status"])
        self.assertNotIn("retry_at", state["pending"][A])
        self.now += 120
        state = self.sync(rooms(), {"recordings": [audio(A)]})
        self.assertEqual(state["processed"][A], ["result/audio.mp3"])
        self.assertFalse(state["pending"])
