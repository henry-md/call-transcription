"""Offline checks for dry runs, routing and one-room limits."""

import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch, Mock
from urllib.parse import parse_qs

import bridge_api
import bridge_config
import bridge_cli as cli
import call_files as files


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.output = self.enterContext(redirect_stdout(io.StringIO()))
        self.client = self.enterContext(patch.object(cli, "Client"))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.env = self.root / ".env"
        self.env.write_text("TWILIO_BRIDGE_NUMBER=+12025550125\nHENRY_CELL=+12025550124\n")
        self.enterContext(patch.object(bridge_config, "ENV_FILE", self.env))
        self.enterContext(patch.multiple(files, DATA=self.root / "data", OUTPUT=self.root / "recordings"))

    def invoke(self, *args):
        with patch("sys.argv", ["bridge", *args]):
            cli.main()

    def assert_dry(self, target):
        self.client.assert_not_called()
        lines = self.output.getvalue().splitlines()
        self.assertTrue(lines[1].endswith("/Conferences/grokbot-bridge/Participants.json"))
        self.assertEqual(parse_qs(lines[-1]), {
            "From": ["TWILIO_BRIDGE_NUMBER"], "To": [target], "ConferenceRecord": ["record-from-start"],
            "StartConferenceOnEnter": ["true"], "EndConferenceOnExit": ["false"],
            "Beep": ["onEnter"], "ConferenceTrim": ["do-not-trim"],
        })

    def test_business_preview(self):
        self.invoke("dial", "+12025550123", "--dry-run")
        self.assert_dry("RECIPIENT")

    def test_handoff_preview(self):
        self.invoke("add-henry", "--dry-run")
        self.assert_dry("HENRY_CELL")
        self.assertNotIn("12025550124", self.output.getvalue())
        self.assertNotIn("12025550125", self.output.getvalue())

    def test_number_only_prints_the_bridge(self):
        self.env.write_text("# local settings\nTWILIO_BRIDGE_NUMBER = '+12025550125'\n")
        self.invoke("number")
        self.assertEqual(self.output.getvalue(), "+12025550125\n")
        self.client.assert_not_called()

    def test_invalid_or_missing_settings_stop_before_a_call(self):
        self.env.unlink()
        with self.assertRaisesRegex(cli.BridgeError, ".env"):
            self.invoke("number")
        for text in ("TWILIO_BRIDGE_NUMBER=bad-value", "HENRY_CELL=", "invalid-line",
                     "TWILIO_BRIDGE_NUMBER=+12025550125\nTWILIO_BRIDGE_NUMBER=+12025550126"):
            self.env.write_text(text)
            with self.assertRaises(cli.BridgeError) as failure:
                self.invoke("dial", "+12025550123")
            self.assertNotIn("bad-value", str(failure.exception))
        self.env.write_text("TWILIO_BRIDGE_NUMBER=+12025550125\n")
        with self.assertRaisesRegex(cli.BridgeError, "HENRY_CELL"):
            self.invoke("add-henry")
        self.client.assert_not_called()

    def test_handoff_to_waiting_room_uses_sid(self):
        sid = "CF" + "1" * 32
        client = self.client.return_value
        client.get.side_effect = [
            {"sid": sid, "friendly_name": cli.ROOM, "status": "init"},
            {"participants": [{"status": "connected"}]},
        ]
        client.post.return_value = {"call_sid": "CA" + "2" * 32}
        self.invoke("add-henry", "--conference-sid", sid, "--dry-run")
        self.client.assert_not_called()
        self.assertIn(f"/Conferences/{sid}/Participants.json", self.output.getvalue())
        self.invoke("add-henry", "--conference-sid", sid)
        client.post.assert_called_once()
        self.assertEqual(client.post.call_args.args[0], f"/Conferences/{sid}/Participants.json")
        self.assertEqual(client.post.call_args.args[1]["To"], "+12025550124")
        self.assertEqual(client.post.call_args.args[1]["From"], "+12025550125")
        self.assertNotIn("12025550124", self.output.getvalue())

    def test_lone_inbound_caller_can_start_room_before_first_dial(self):
        sid, agent, business = "CF" + "1" * 32, "CA" + "2" * 32, "CA" + "3" * 32
        client = self.client.return_value
        client.get.side_effect = [
            {"sid": sid, "friendly_name": cli.ROOM, "status": "in-progress"},
            {"participants": [{"status": "connected", "call_sid": agent}]},
        ]
        client.post.return_value = {"conference_sid": sid, "call_sid": business}
        self.invoke("dial", "+12025550123", "--conference-sid", sid)
        self.assertEqual(files.details(sid)["agent_sid"], agent)

    def test_lone_known_outbound_line_is_not_the_agent(self):
        sid, business = "CF" + "1" * 32, "CA" + "2" * 32
        files.update_details(sid, {}, leg={"sid": business, "role": "Business"})
        client = self.client.return_value
        client.get.side_effect = [
            {"sid": sid, "friendly_name": cli.ROOM, "status": "in-progress"},
            {"participants": [{"status": "connected", "call_sid": business}]},
        ]
        client.post.return_value = {"conference_sid": sid, "call_sid": "CA" + "3" * 32}
        self.invoke("add-henry", "--conference-sid", sid)
        self.assertNotIn("agent_sid", files.details(sid))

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
        for number, flag in (("+12025550125", "--dry-run"), ("911", "--dry-run"),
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

    def test_private_annotation_file_and_dry_run(self):
        sid = "CF" + "1" * 32
        context = self.root / "notes.txt"
        context.write_text("Ask about the furnace.\nBring the warranty.")
        params = ["--conference-sid", sid, "--name", "Example Company",
                  "--context", f"@{context}", "--label", "Furnace repair"]
        self.invoke("dial", "+12025550123", *params, "--dry-run")
        self.assertFalse(files.DATA.exists())
        preview = self.output.getvalue()
        self.assertNotIn("Example Company", preview)
        self.assertNotIn("furnace", preview.lower())
        self.assertIn("RecordingTrack=inbound", preview)
        self.invoke("annotate", *params)
        self.client.assert_not_called()
        self.assertEqual(files.details(sid), {
            "name": "Example Company", "context": context.read_text(), "label": "furnace-repair",
        })
        self.assertEqual((files.DATA / f"{sid}.json").stat().st_mode & 0o777, 0o600)
        self.invoke("annotate", "--conference-sid", sid, "--label", "New title")
        self.assertEqual(files.details(sid)["context"], context.read_text())

    def test_bad_metadata_fails_before_call(self):
        for flag, value in (("--context", "@/missing/notes"), ("--name", "  "),
                            ("--label", "../.."), ("--label", "one two three")):
            with self.assertRaises(cli.BridgeError):
                self.invoke("dial", "+12025550123", flag, value)
        for args in (["--conference-sid", "../wrong", "--label", "Title"],
                     ["--conference-sid", "CF" + "1" * 32]):
            with self.assertRaises(cli.BridgeError):
                self.invoke("annotate", *args)
        self.client.assert_not_called()
        self.assertFalse(files.DATA.exists())

    def test_caller_metadata_is_stored_by_conference_and_call_sid(self):
        sid, agent, business, cell = "CF" + "1" * 32, "CA" + "2" * 32, "CA" + "3" * 32, "CA" + "4" * 32
        client = self.client.return_value
        client.get.side_effect = [
            {"sid": sid, "friendly_name": cli.ROOM, "status": "init"},
            {"participants": [{"status": "connected", "call_sid": agent}]},
            {"sid": sid, "friendly_name": cli.ROOM, "status": "in-progress"},
            {"participants": [{"status": "connected", "call_sid": business}]},
        ]
        client.post.side_effect = [{"conference_sid": sid, "call_sid": call} for call in (business, cell)]
        self.invoke("dial", "+12025550123", "--conference-sid", sid, "--label", "Repair",
                    "--name", "Example Company", "--context", "Confirm Friday")
        self.invoke("add-henry", "--conference-sid", sid, "--mix-only")
        info = files.details(sid)
        self.assertEqual(info["name"], "Example Company")
        self.assertEqual(info["agent_sid"], agent)
        self.assertEqual(info["context"], "Confirm Friday")
        self.assertEqual(info["legs"][business]["role"], "Business")
        self.assertEqual(info["legs"][cell]["role"], "Henry")
        self.assertFalse(info["legs"][cell]["separate"])
        (_, form), (_, handoff) = [call.args for call in client.post.call_args_list]
        self.assertEqual(form["RecordingTrack"], "inbound")
        self.assertEqual(form["Record"], "true")
        self.assertEqual(form["Trim"], "do-not-trim")
        self.assertNotIn("Example Company", str(form))
        self.assertNotIn("Confirm Friday", str(form))
        self.assertNotIn("Record", handoff)

    def test_named_room_uses_returned_sid_and_never_redials_on_storage_failure(self):
        sid = "CF" + "f" * 32
        client = self.client.return_value
        client.post.return_value = {"conference_sid": sid, "call_sid": "CA" + "1" * 32}
        self.invoke("dial", "+12025550123", "--context", "Check order")
        self.assertEqual(files.details(sid)["context"], "Check order")
        client.post.reset_mock()
        with patch.object(cli, "update_details", side_effect=OSError):
            with self.assertRaisesRegex(cli.BridgeError, "Do not redial"):
                self.invoke("dial", "+12025550123", "--label", "Bakery")
        client.post.assert_called_once()

    def test_participant_recording_api_is_read_only_and_scoped(self):
        client = object.__new__(bridge_api.Client)
        client.prefix = "/2010-04-01/Accounts/AC" + "0" * 32
        client._opener = Mock()
        client._auth = "fixture"
        path = "/Calls/CA" + "1" * 32 + "/Recordings.json"
        for invalid in ("/Calls.json", "/Calls/other/Recordings.json", "https://example.com" + path):
            with self.assertRaises(cli.BridgeError):
                client.get(invalid)
        with self.assertRaises(cli.BridgeError):
            client.post(path, {})
        client._opener.open.assert_not_called()
        client._request(path)
        request = client._opener.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.twilio.com" + client.prefix + path)
        self.assertEqual(request.get_method(), "GET")
