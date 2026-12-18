"""Command line interface for the recorded Grok Bot conference."""

import argparse
import json
import re
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlencode

from bridge_api import BridgeError, Client
from call_files import BRIDGE_NUMBER as FROM_NUMBER, slug, update_details, validate_sid
from conferences import ROOM, conferences, items


LOCAL_CONFIG = Path(__file__).resolve().with_name("bridge.local.json")
PARTICIPANTS = f"/Conferences/{ROOM}/Participants.json"


class Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, allow_abbrev=False, **kwargs)

    def error(self, message):
        raise BridgeError(f"{self.prog} {message}. See '{self.prog} --help'.")


def parse_args():
    parser = Parser(prog="bridge", description=f"Manage the {ROOM} conference.")
    commands = parser.add_subparsers(dest="command", required=True)
    dial = commands.add_parser("dial", help="Call a number and join it to the bridge")
    dial.add_argument("number", metavar="E.164", help="Phone number including + and country code")
    henry = commands.add_parser("add-henry", help="Call Henry's cell and join him to the bridge")
    annotate = commands.add_parser("annotate", help="Set or update a call's local details")
    annotate.add_argument("--conference-sid", required=True, metavar="CF...")
    for command in (dial, annotate):
        command.add_argument("--label", help="One or two words for the folder name")
        command.add_argument("--name", help="Person or business being called")
        command.add_argument("--context", help="Why you're calling, as text or @path to a UTF-8 file")
    for command in (dial, henry):
        command.add_argument("--conference-sid", metavar="CF...", help="Only join this specific live bridge")
        command.add_argument("--mix-only", action="store_true",
                             help="Skip the extra participant recording when using --conference-sid")
        command.add_argument("--dry-run", action="store_true", help="Show the request without making a call")
    commands.add_parser("status", help="List the active conference and its participants")
    commands.add_parser("end", help="End the active conference for everyone")
    recordings = commands.add_parser("recordings", help="List recent recordings and save the newest call folder")
    recordings.add_argument("count", metavar="N", nargs="?", type=int, default=5, help="Number to list (default 5)")
    commands.add_parser("sync", help="Process all outstanding bridge recordings now")
    commands.add_parser("sync-status", help="Show the last local check, retries and processed calls")
    return parser.parse_args()


def henry_cell():
    try:
        cell = json.loads(LOCAL_CONFIG.read_bytes())["henry_cell"]
    except (OSError, ValueError, KeyError, TypeError):
        raise BridgeError("Set henry_cell in the private bridge.local.json file.") from None
    if not isinstance(cell, str):
        raise BridgeError("henry_cell must be an E.164 phone number.")
    return cell


def annotation(args):
    fields = {}
    if args.label is not None:
        fields["label"] = slug(args.label)
    for key in ("name", "context"):
        value = getattr(args, key)
        if value is None:
            continue
        if key == "context" and value.startswith("@"):
            try:
                path = Path(value[1:]).expanduser()
                if not path.is_file():
                    raise OSError
                value = path.read_text(encoding="utf-8")
            except (OSError, RuntimeError, ValueError):
                raise BridgeError("Could not read the UTF-8 context file.") from None
        if not value.strip():
            raise BridgeError(f"Provide a nonempty --{key}.")
        fields[key] = value.strip()
    return fields


def add_participant(number, dry_run, conference_sid=None, *, fields=None, role="Business", mix_only=False):
    if not re.fullmatch(r"\+[1-9][0-9]{1,14}", number):
        raise BridgeError("Use an E.164 phone number with a leading + and country code.")
    if number == FROM_NUMBER:
        raise BridgeError("The bridge cannot dial its own number.")
    path = PARTICIPANTS
    if conference_sid is not None:
        validate_sid(conference_sid)
        path = f"/Conferences/{conference_sid}/Participants.json"
    form = {
        "From": FROM_NUMBER,
        "To": number,
        "ConferenceRecord": "record-from-start",
        "ConferenceTrim": "do-not-trim",
        "StartConferenceOnEnter": "true",
        "EndConferenceOnExit": "false",
        "Beep": "onEnter",
    }
    separate = conference_sid is not None and not mix_only
    if separate:
        # Only record the additional line when joining a confirmed live room.
        form.update(Record="true", RecordingTrack="inbound", Trim="do-not-trim")
    if dry_run:
        print(f"Dry run from {FROM_NUMBER} to {number}. No request sent.")
        print("POST /2010-04-01/Accounts/{accountSid}" + path)
        print("Content-Type: application/x-www-form-urlencoded\n")
        print(urlencode(form))
        return
    client = Client()
    waiting = None
    if conference_sid is not None:
        room = client.get(f"/Conferences/{conference_sid}.json")
        if (room.get("sid") != conference_sid or room.get("friendly_name") != ROOM
                or room.get("status") not in ("init", "in-progress")):
            raise BridgeError("The requested room is not a live Grok Bot bridge.")
        connected = [p for p in items(client, path, "participants") if p.get("status") == "connected"]
        if not connected:
            raise BridgeError("No one is connected to the requested bridge.")
        # The agent can start the room before anyone else joins. The local
        # call history excludes known outbound lines from this inference.
        if len(connected) == 1:
            waiting = connected[0].get("call_sid")
    participant = client.post(path, form)
    sid = participant.get("conference_sid") or conference_sid
    call = participant.get("call_sid")
    print(f"Requested a call to {number} for {ROOM}. Call SID {call}. Conference SID {sid}.")
    try:
        if (conference_sid and sid != conference_sid) or not re.fullmatch(r"CA[0-9a-fA-F]{32}", call or ""):
            raise BridgeError("Unexpected participant.")
        leg = {"sid": call, "number": number, "role": role, "separate": separate}
        update_details(sid, fields or {}, leg=leg, waiting=waiting)
    except (OSError, ValueError, TypeError, BridgeError):
        raise BridgeError("Call requested but details were not saved. Check status and use annotate. Do not redial.") from None


def live(client, end):
    # A waiting room may start between these two requests.
    active = {room["sid"]: room for state in ("init", "in-progress")
              for room in conferences(client, state)}
    if not active:
        print(f"No active {ROOM} conference.")
        return
    if end and len(active) != 1:
        raise BridgeError("Found multiple live conferences. Run 'bridge status' before retrying.")
    for sid, room in active.items():
        if end:
            result = client.post(f"/Conferences/{sid}.json", {"Status": "completed"})
            if result.get("status") != "completed":
                raise BridgeError("Twilio did not confirm completion. Check 'bridge status'.")
            print(f"Ended {ROOM} ({sid}).")
            return
        print(f"{ROOM}  {sid}  {room['status']}")
        participants = list(items(client, f"/Conferences/{sid}/Participants.json", "participants"))
        print(f"Participants ({len(participants)})")
        for person in participants:
            fields = [person["call_sid"], person.get("label"), person.get("status"),
                      "muted" if person.get("muted") else "", "on hold" if person.get("hold") else ""]
            print("  " + "  ".join(filter(None, fields)))


def created(resource):
    return parsedate_to_datetime(resource["date_created"]).timestamp()


def recordings(client, count):
    # A friendly name is reused. Each completed call has its own conference SID.
    rooms = sorted(conferences(client, "completed"), key=created, reverse=True)
    found = {}
    for room in rooms:
        sid = room["sid"]
        for rec in items(client, f"/Conferences/{sid}/Recordings.json", "recordings"):
            if rec.get("conference_sid") == sid and rec.get("status") == "completed":
                found[rec["sid"]] = rec
        if len(found) >= count:
            break
    if not found:
        print(f"No completed recordings for {ROOM}.")
        return
    recent = sorted(found.values(), key=created, reverse=True)[:count]
    for rec in recent:
        print(f"{rec['date_created']}  {rec['sid']}  {rec.get('duration') or '?'} seconds")
    from postprocess import manual_save
    manual_save(client, recent[0])


def main():
    args = parse_args()
    if args.command in ("sync", "sync-status"):
        from postprocess import sync, report
        return sync() if args.command == "sync" else report()
    if args.command == "annotate":
        from postprocess import annotate
        validate_sid(args.conference_sid)
        fields = annotation(args)
        if not fields:
            raise BridgeError("Provide --label, --name or --context.")
        annotate(args.conference_sid, fields)
    elif args.command in ("dial", "add-henry"):
        henry = args.command == "add-henry"
        add_participant(henry_cell() if henry else args.number, args.dry_run, args.conference_sid,
                        fields={} if henry else annotation(args), role="Henry" if henry else "Business",
                        mix_only=args.mix_only)
    elif args.command == "recordings":
        if args.count < 1:
            raise BridgeError("N must be a positive integer.")
        recordings(Client(), args.count)
    else:
        live(Client(), end=args.command == "end")
