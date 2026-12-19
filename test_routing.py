"""Check bridge identity and rollback guards without contacting Twilio or Keychain."""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import bridge_api
import bridge_config
import revert
import twilio_login


class RoutingTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.backup = root / "backup.json"
        env = root / ".env"
        self.enterContext(patch.multiple(bridge_config, ENV_FILE=env, BACKUP=self.backup))
        self.saved = dict(account_sid="AC" + "a" * 32, sid="PN" + "b" * 32,
                          phone_number="+12025550125", trunk_sid="TK" + "c" * 32,
                          voice_url="https://demo.twilio.com/welcome/voice",
                          voice_method="POST", voice_application_sid=None)
        self.backup.write_text(json.dumps(self.saved))
        self.live = dict(self.saved, trunk_sid=None, voice_url="https://example.twil.io/voice")
        env.write_text(f"TWILIO_BRIDGE_NUMBER={self.saved['phone_number']}\n"
                       f"HENRY_CELL=+12025550126\n"
                       f"TWILIO_ACCOUNT_SID={self.saved['account_sid']}\n"
                       f"TWILIO_NUMBER_SID={self.saved['sid']}\n"
                       f"TWILIO_ORIGINAL_TRUNK_SID={self.saved['trunk_sid']}\n"
                       f"TWILIO_VOICE_URL={self.live['voice_url']}\n")
        env.chmod(0o600)
        self.lookup = self.enterContext(patch.object(twilio_login.ctypes, "CDLL")).return_value
        self.open = self.enterContext(patch("urllib.request.build_opener")).return_value.open

    def test_keychain_account_is_the_configured_bridge(self):
        find = self.lookup.SecKeychainFindGenericPassword
        find.return_value = -25300
        with self.assertRaises(twilio_login.BridgeError):
            twilio_login.credentials()
        number = self.saved["phone_number"].encode()
        self.assertEqual(find.call_args.args[3:5], (len(number), number))

    def test_client_uses_verified_account(self):
        account = self.saved["account_sid"]
        with patch.object(bridge_api, "credentials", return_value=(account, "fixture")):
            self.assertEqual(bridge_api.Client().prefix, f"/2010-04-01/Accounts/{account}")

    def test_wrong_account_or_bridge_fails_before_login(self):
        with patch.object(bridge_api, "credentials") as login:
            for change in ({"phone_number": "+12025550127"}, {"account_sid": "AC" + "d" * 32},
                           {"sid": "PN" + "d" * 32}):
                self.backup.write_text(json.dumps({**self.saved, **change}))
                with self.assertRaises(twilio_login.BridgeError):
                    bridge_api.Client()
            login.assert_not_called()

    def test_changed_number_sid_or_original_trunk_prevents_restore(self):
        for change in ({"sid": "PN" + "d" * 32}, {"trunk_sid": "TK" + "d" * 32}):
            self.backup.write_text(json.dumps({**self.saved, **change}))
            with self.assertRaises((twilio_login.BridgeError, SystemExit)):
                revert.restore("fixture", apply=True)
        self.open.assert_not_called()

    def test_dry_run_checks_only_the_configured_number(self):
        self.open.return_value = io.StringIO(json.dumps(self.live))
        with redirect_stdout(io.StringIO()):
            revert.restore("fixture")
        self.open.assert_called_once()
        request = self.open.call_args.args[0]
        self.assertEqual(request.get_method(), "GET")
        self.assertTrue(request.full_url.endswith(f"/IncomingPhoneNumbers/{self.saved['sid']}.json"))

    def test_changed_live_route_prevents_update(self):
        changed = dict(self.live, voice_url="https://other.twil.io/voice")
        self.open.return_value = io.StringIO(json.dumps(changed))
        with self.assertRaises((twilio_login.BridgeError, SystemExit)):
            revert.restore("fixture", apply=True)
        self.open.assert_called_once()
        self.assertEqual(self.open.call_args.args[0].get_method(), "GET")
