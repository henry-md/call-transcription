"""Update local transcript pages without transcribing or changing the recordings."""

import argparse
import re
from hashlib import sha256
from html import unescape

import call_files as files
from postprocess import locked
from transcript import render_html


# Fingerprint released players without their three call-specific sections.
# A hand-edited player or unrelated HTML file should stay untouched.
_PLAYERS = {
    "a1f86a9778b02133ae7fb236a4fd56e47966618f88714a86b32913962dbc6b91",  # Original
    "b6f330db27bbec798aa906bf1f298c8e09c7bf60f7d7b170922916a200d6e21d",  # First search box
}
_SECTIONS = re.compile(r"(<title>[^<]*</title>|<header>.*?</header>|<main>.*?</main>)", re.S)
_HEADER = re.compile(r"<header><b>Transcript</b><h1>([^<]*)</h1>([^<]*)</header>")
_TURN = re.compile(
    r'<button type="button" class="turn c\d" data-start="([^"]+)" data-end="([^"]+)">'
    r'<span class="time">[^<]*</span> <strong>([^<]*)</strong> <span>([^<]*)</span></button>'
)


def rebuild(page):
    header = _HEADER.search(page)
    if not header:
        raise ValueError("Unknown transcript header.")
    title, note = map(unescape, header.groups())
    turns = [dict(start=start, end=end, speaker=unescape(speaker), text=unescape(text))
             for start, end, speaker, text in _TURN.findall(page)]
    updated = render_html(turns, note, title)
    if updated != page:
        parts = _SECTIONS.split(page)
        if (sha256("".join(parts[::2]).encode()).hexdigest() not in _PLAYERS
                or parts[1::2] != _SECTIONS.split(updated)[1::2]):
            raise ValueError("Unrecognized template or transcript edits.")
    return updated


def refresh(apply=False):
    if files.OUTPUT.is_symlink():
        raise ValueError("The recordings folder must not be a symlink.")
    changed = current = skipped = 0
    for path in sorted(files.OUTPUT.rglob("transcript.html")):
        if path.is_symlink() or not path.is_file():
            skipped += 1
            continue
        try:
            page = path.read_bytes().decode()
            updated = rebuild(page)
        except ValueError:
            skipped += 1
            continue
        if updated == page:
            current += 1
            continue
        if apply:
            files.write(path, updated)
        changed += 1
    return changed, current, skipped


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Write the updated pages.")
    args = parser.parse_args()
    with locked():
        count, current, skipped = refresh(args.apply)
    action = "Updated" if args.apply else "Would update"
    print(f"{action} {count} pages. {current} already current. Skipped {skipped}.")
