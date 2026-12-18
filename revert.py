"""Restore just the inbound voice settings saved before bridge deployment."""
import argparse
import base64
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.dont_write_bytecode = True
from twilio_login import BridgeError, credentials


BACKUP = Path(__file__).with_name("previous-number-config.json")
DEPLOYED_URL = "https://example.twil.io/voice"
NUMBER_SID = "PN00000000000000000000000000000000"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def restore(token, apply=False):
    saved = json.loads(BACKUP.read_bytes())
    ac = saved["account_sid"]
    if (saved["sid"] != NUMBER_SID or saved["phone_number"] != "+12025550125"
            or not re.fullmatch("AC[0-9a-fA-F]{32}", ac)
            or saved["trunk_sid"] != "TK00000000000000000000000000000000"
            or saved["voice_application_sid"]
            or saved["voice_method"] != "POST"
            or saved["voice_url"].rstrip("/") != "https://demo.twilio.com/welcome/voice"):
        sys.exit("The backup does not match the original phone number and voice route.")

    opener = urllib.request.build_opener(NoRedirect)
    auth = "Basic " + base64.b64encode(f"{ac}:{token}".encode()).decode()
    url = f"https://api.twilio.com/2010-04-01/Accounts/{ac}/IncomingPhoneNumbers/{NUMBER_SID}.json"

    def number(form=None):
        body = urllib.parse.urlencode(form).encode() if form else None
        request = urllib.request.Request(url, body, {"Authorization": auth})
        with opener.open(request, timeout=30) as result:
            return json.load(result)

    current = number()
    if current["phone_number"] != saved["phone_number"] or current["account_sid"] != ac:
        sys.exit("The live number does not match the backup.")
    keys = ("voice_url", "voice_method", "trunk_sid", "voice_application_sid")
    if all(current[k] == saved[k] for k in keys):
        print("The original voice route is already in place.")
        return
    if (current["voice_url"] != DEPLOYED_URL or current["voice_method"] != "POST"
            or current["trunk_sid"] or current["voice_application_sid"]):
        sys.exit("The live voice route changed after setup. No update sent.")
    if not apply:
        print("Checked the live bridge and original SIP trunk. No update sent.")
        return
    number({"VoiceUrl": saved["voice_url"], "VoiceMethod": saved["voice_method"],
            "TrunkSid": saved["trunk_sid"]})
    result = number()
    expected = {**current, **{k: saved[k] for k in keys}}
    if any(result.get(k) != v for k, v in expected.items() if k != "date_updated"):
        sys.exit("The restore request ran, but the number did not match the expected settings. Check Twilio.")
    print("Restored the original voice route. All other settings match the pre-restore values.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Restore the original voice route")
    args = parser.parse_args()
    try:
        username, token = credentials()
        if username != json.loads(BACKUP.read_bytes())["account_sid"]:
            sys.exit("Restore requires the account login. Unset TWILIO_API_KEY_SID and TWILIO_API_KEY_SECRET.")
        restore(token, args.apply)
    except BridgeError as exc:
        sys.exit(str(exc))
    except urllib.error.HTTPError as exc:
        sys.exit(f"Twilio HTTP {exc.code}. Check the live voice route before retrying.")
    except (OSError, KeyError, ValueError):
        sys.exit("Could not confirm the number settings. Check the live voice route before retrying.")
