"""Offline checks for dry runs, routing and one-room limits."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch, Mock
from urllib.parse import parse_qs

import bridge_cli as cli


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.output = self.enterContext(redirect_stdout(io.StringIO()))
        self.client = self.enterContext(patch.object(cli, "Client"))

    def invoke(self, *args):
        with patch("sys.argv", ["bridge", *args]):
            cli.main()

    def assert_dry(self, target):
        self.client.assert_not_called()
        lines = self.output.getvalue().splitlines()
        self.assertTrue(lines[1].endswith("/Conferences/grokbot-bridge/Participants.json"))
        self.assertEqual(parse_qs(lines[-1]), {
            "From": [cli.FROM_NUMBER], "To": [target], "ConferenceRecord": ["record-from-start"],
            "StartConferenceOnEnter": ["true"], "EndConferenceOnExit": ["false"],
            "Beep": ["onEnter"], "ConferenceTrim": ["do-not-trim"],
        })

    def test_business_preview(self):
        self.invoke("dial", "+12025550123", "--dry-run")
        self.assert_dry("+12025550123")

    def test_handoff_preview(self):
        settings = Path(self.enterContext(tempfile.TemporaryDirectory())) / "local.json"
        settings.write_text(json.dumps({"henry_cell": "+12025550124"}))
        with patch.object(cli, "LOCAL_CONFIG", settings):
            self.invoke("add-henry", "--dry-run")
        self.assert_dry("+12025550124")

    def test_handoff_to_waiting_room_uses_sid(self):
        sid = "CF" + "1" * 32
        client = self.client.return_value
        client.get.side_effect = [
            {"sid": sid, "friendly_name": cli.ROOM, "status": "init"},
            {"participants": [{"status": "connected"}]},
        ]
        client.post.return_value = {"call_sid": "CA" + "2" * 32}
        with patch.object(cli, "henry_cell", return_value="+12025550124"):
            self.invoke("add-henry", "--conference-sid", sid, "--dry-run")
            self.client.assert_not_called()
            self.assertIn(f"/Conferences/{sid}/Participants.json", self.output.getvalue())
            self.invoke("add-henry", "--conference-sid", sid)
        client.post.assert_called_once()
        self.assertEqual(client.post.call_args.args[0], f"/Conferences/{sid}/Participants.json")
        self.assertEqual(client.post.call_args.args[1]["To"], "+12025550124")

    def test_invalid_closed_unrelated_or_empty_bridge_never_rings(self):
        sid = "CF" + "1" * 32
        client = self.client.return_value
        with self.assertRaises(cli.BridgeError):
            cli.add_participant("+12025550124", False, "")
        self.client.assert_not_called()
        for name, status in [(cli.ROOM, "completed"), ("other", "init"), (cli.ROOM, "in-progress")]:
            client.get.side_effect = [
                {"sid": sid, "friendly_name": name, "status": status},
                {"participants": []},
            ]
            with self.assertRaises(cli.BridgeError):
                cli.add_participant("+12025550124", False, sid)
        client.post.assert_not_called()

    def test_block_self_dial_and_ambiguous_flags(self):
        for number, flag in ((cli.FROM_NUMBER, "--dry-run"), ("911", "--dry-run"),
                             ("+12025550123", "--dry")):
            with self.assertRaises(cli.BridgeError):
                self.invoke("dial", number, flag)
        self.client.assert_not_called()

    def test_ambiguous_hangup_never_submits(self):
        client = Mock()
        client.get.side_effect = [
            {"conferences": [{"sid": "CF" + digit * 32, "status": state, "friendly_name": cli.ROOM}]}
            for digit, state in (("1", "init"), ("2", "in-progress"))
        ]
        with self.assertRaises(cli.BridgeError):
            cli.live(client, end=True)
        client.post.assert_not_called()
