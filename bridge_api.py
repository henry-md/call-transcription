"""Twilio REST requests and private, local conference media downloads."""

import base64
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from twilio_login import BridgeError, credentials


def save_mp4(mp3: Path) -> Path:
    """Encode one private, audio-only MP4 and preserve the original download."""
    target = mp3.with_suffix(".mp4")
    if target.is_symlink():
        raise BridgeError("Refusing to follow an MP4 symlink.")
    if target.exists():
        if not target.is_file() or not target.stat().st_size:
            raise BridgeError("The MP4 path is occupied by an invalid file.")
        return target
    try:
        with tempfile.TemporaryDirectory(dir=mp3.parent) as tmp:
            draft = Path(tmp) / "audio.mp4"
            subprocess.run(
                ["ffmpeg", "-nostdin", "-v", "error", "-i", mp3, "-map", "0:a:0",
                 "-map_metadata", "-1", "-c:a", "aac", "-b:a", "48k",
                 "-movflags", "+faststart", draft],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=3600,
            )
            if not draft.stat().st_size:
                raise BridgeError("The MP4 is empty.")
            draft.chmod(0o600)
            os.link(draft, target)
    except (OSError, subprocess.SubprocessError):
        raise BridgeError("The MP3 is safe. MP4 export failed.") from None
    return target


class NoRedirect(HTTPRedirectHandler):
    # Recording downloads can redirect to signed CDN URLs. Never forward Basic auth.
    def redirect_request(self, *args, **kwargs):
        return None


class Client:
    def __init__(self):
        config = json.loads(Path(__file__).with_name("previous-number-config.json").read_bytes())
        account = config["account_sid"]
        if config["phone_number"] != "+12025550125" or not re.fullmatch("AC[0-9a-fA-F]{32}", account):
            raise BridgeError("The number backup does not match this bridge.")
        self.prefix = f"/2010-04-01/Accounts/{account}"
        key, secret = credentials()
        if not (key == account or re.fullmatch("SK[0-9a-fA-F]{32}", key)) or not secret:
            raise BridgeError("Invalid Twilio credentials.")
        self._auth = "Basic " + base64.b64encode(f"{key}:{secret}".encode()).decode()
        self._opener = build_opener(NoRedirect)

    def _request(self, path, query=None, form=None):
        # Pagination links may include the complete version and account path.
        url = urlsplit(path)
        if url.netloc or url.scheme:
            if url.scheme != "https" or url.netloc != "api.twilio.com":
                raise BridgeError("Unexpected Twilio pagination URL.")
        suffix = url.path.removeprefix(self.prefix)
        if form is not None and suffix.startswith("/Calls/"):
            raise BridgeError("Participant recording lookups must be read-only.")
        if not re.fullmatch(r"/(?:Conferences(?:/(?:CF[0-9a-fA-F]{32}|grokbot-bridge)"
                            r"(?:/(?:Participants|Recordings))?)?\.json|Calls/CA[0-9a-fA-F]{32}/Recordings\.json|"
                            r"Recordings/RE[0-9a-fA-F]{32}\.mp3)", suffix):
            raise BridgeError("Unexpected Twilio resource.")
        target = "https://api.twilio.com" + self.prefix + suffix
        params = urlencode(query) if query is not None else url.query
        if params:
            target += "?" + params
        body = None if form is None else urlencode(form).encode()
        request = Request(target, body, {"Authorization": self._auth})
        try:
            return self._opener.open(request, timeout=35)
        except HTTPError as exc:
            with exc:
                if suffix.endswith(".mp3") and exc.code in (301, 302, 303, 307, 308):
                    location = exc.headers.get("Location", "")
                    dest = urlsplit(location)
                    if dest.scheme == "https" and dest.hostname and not dest.username:
                        try:
                            return self._opener.open(Request(location), timeout=60)
                        except (URLError, OSError):
                            raise BridgeError("Recording download failed.") from None
                try:
                    code = json.load(exc).get("code")
                except (ValueError, AttributeError):
                    code = None
                detail = f", code {code}" if isinstance(code, int) else ""
                raise BridgeError(f"Twilio HTTP {exc.code}{detail}.") from None
        except (URLError, OSError):
            raise BridgeError("Twilio connection failed. Check status before retrying a call.") from None

    def get(self, path, query=None):
        with self._request(path, query=query) as response:
            return json.load(response)

    def post(self, path, form):
        with self._request(path, form=form) as response:
            return json.load(response)

    def download(self, sid, target):
        """Fetch one complete MP3. Keep credentials off the redirect request."""
        if not re.fullmatch(r"RE[0-9a-fA-F]{32}", sid):
            raise BridgeError("Invalid recording identifier.")
        with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
            part = Path(tmp) / "download.mp3"
            with self._request(f"/Recordings/{sid}.mp3") as response, part.open("xb") as out:
                if response.headers.get_content_type() not in ("audio/mpeg", "audio/mp3", "application/octet-stream"):
                    raise BridgeError("Twilio did not return MP3 audio.")
                shutil.copyfileobj(response, out)
                expected = response.headers.get("Content-Length")
                if not out.tell() or (expected and out.tell() != int(expected)):
                    raise BridgeError("Twilio returned incomplete audio. Try again later.")
            part.chmod(0o600)
            os.link(part, target)
