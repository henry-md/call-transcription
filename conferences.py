"""Enumerate only the named Twilio bridge, across all result pages."""

import re

from twilio_login import BridgeError


ROOM = "grokbot-bridge"


def items(client, path, key, query=None):
    seen = set()
    while path:
        if path in seen:
            raise BridgeError("Twilio repeated a page of results.")
        seen.add(path)
        page = client.get(path, query) if query else client.get(path)
        yield from page[key]
        path = page.get("next_page_uri")
        query = None


def conferences(client, status, since=None):
    query = {"FriendlyName": ROOM, "Status": status}
    if since:
        query["DateUpdated>"] = since
    for room in items(client, "/Conferences.json", "conferences", query):
        if room.get("friendly_name") != ROOM or room.get("status") != status:
            continue
        if not re.fullmatch(r"CF[0-9a-fA-F]{32}", room.get("sid") or ""):
            raise BridgeError("Twilio returned an invalid conference SID.")
        yield room
