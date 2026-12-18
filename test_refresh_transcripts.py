"""Exercise transcript upgrades using only temporary, synthetic call folders."""

import re
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

import call_files as files
import refresh_transcripts as updater
from transcript import render_html


CONTROLS = """
<div class="controls">
  <audio controls preload="metadata" src="audio.mp3" aria-label="Call recording"></audio>
  <span id="hint" role="status">Select a line to play from that point.</span>
  <label><input type="checkbox" checked> Follow playback</label>
</div>
"""


def original(page):
    return re.sub(r"(?<=</header>).*?(?=<main>)", CONTROLS, page, flags=re.S)


class RefreshTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.output = root / "recordings"
        self.output.mkdir()
        self.enterContext(patch.object(files, "OUTPUT", self.output))
        turns = [dict(start=3751.123, end=3752.7, speaker="Renée & Jo",
                      text="Edited $5 <offer>\n</button><script>alert(1)</script>")]
        self.page = render_html(turns, 'Reviewed "today" & yesterday', "A < B")
        self.old = original(self.page)
        # The fixture uses the old controls with today's CSS and script.
        shell = "".join(updater._SECTIONS.split(self.old)[::2])
        self.enterContext(patch.object(updater, "_PLAYERS", {sha256(shell.encode()).hexdigest()}))

    def test_preview_then_upgrade_preserves_reviewed_text_times_and_empty_parts(self):
        folder = self.output / "renamed call"
        part = folder / "part-2"
        part.mkdir(parents=True)
        page = folder / "transcript.html"
        page.write_text(self.old)
        empty = render_html([], "Silent call", "Test")
        (part / "transcript.html").write_text(original(empty))
        (folder / "transcript.md").write_text("Reviewed Markdown")
        self.assertEqual(updater.refresh(), (2, 0, 0))
        self.assertEqual(page.read_text(), self.old)
        self.assertEqual(updater.refresh(apply=True), (2, 0, 0))
        self.assertEqual(page.read_text(), self.page)
        self.assertEqual(page.stat().st_mode & 0o777, 0o600)
        self.assertEqual((part / "transcript.html").read_text(), empty)
        self.assertEqual((folder / "transcript.md").read_text(), "Reviewed Markdown")
        with patch.object(files, "write") as write:
            self.assertEqual(updater.refresh(apply=True), (0, 2, 0))
            write.assert_not_called()

    def test_unknown_pages_edits_and_links_stay_untouched(self):
        for index, content in enumerate(("<html>Unrelated</html>", self.old + "Custom footer",
                                         self.old.replace("<main>", "<main>Private note"))):
            folder = self.output / str(index)
            folder.mkdir()
            (folder / "transcript.html").write_text(content)
        outside = self.output.parent / "outside"
        outside.mkdir()
        target = outside / "transcript.html"
        target.write_text(self.old)
        (self.output / "link").symlink_to(outside)
        (self.output / "transcript.html").symlink_to(target)
        with patch.object(files, "write") as write:
            self.assertEqual(updater.refresh(apply=True), (0, 0, 4))
            write.assert_not_called()
