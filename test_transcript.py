"""Offline checks for both transcript formats."""

import unittest

from transcript import render_html, render_markdown, timestamp


NOTE = "Speaker numbers are estimates from mixed audio."
TITLE = "Furnace repair"
TURNS = [
    {"start": 0, "end": 2.7, "speaker": "Speaker 1", "text": "Is Friday open?"},
    {"start": 2.25, "end": 3, "speaker": "Speaker 2", "text": "Yes."},
    {"start": 4, "end": 5, "speaker": "Speaker 1", "text": "Thank you."},
]


class TranscriptTests(unittest.TestCase):
    def test_timestamp_rollover(self):
        self.assertEqual(timestamp(59.999), "01:00.00")
        self.assertEqual(timestamp(3600.12), "1:00:00.12")

    def test_formats_agree_on_timing_labels_and_words(self):
        page = render_html(TURNS, NOTE, TITLE)
        markdown = render_markdown(TURNS, NOTE, TITLE)
        for text in (page, markdown):
            self.assertIn(TITLE, text)
            self.assertIn(NOTE, text)
            for turn in TURNS:
                self.assertIn(timestamp(turn["start"]), text)
                self.assertIn(turn["speaker"], text)
                self.assertIn(turn["text"], text)
        self.assertIn("[00:02.25] **Speaker 2** Yes.", markdown)
        self.assertIn('src="audio.mp3"', page)
        self.assertNotIn("https://", page)
        self.assertEqual(page.count('<button '), 3)
        self.assertEqual(page.count('class="turn c0"'), 2)
        self.assertIn('class="turn c1" data-start="2.25" data-end="3.0"', page)

    def test_untrusted_text_is_inert(self):
        attack = '</title></button><script>alert(1)</script>\n![x](https://example.org)'
        turns = [dict(TURNS[0], speaker=attack, text=attack)]
        page = render_html(turns, attack, attack)
        markdown = render_markdown(turns, attack, attack)
        self.assertEqual(page.count("<script>"), 1)
        self.assertEqual(page.count("</button>"), 1)
        self.assertNotIn("<script>", markdown)
        self.assertNotIn("![", markdown)
        self.assertEqual(markdown.count("\n"), 5)

    def test_invalid_intervals_never_enter_the_html(self):
        for start, end in ((-1, 0), (4, 3), ("NaN", 2), (2, float("inf")), ('1" hidden', 2)):
            with self.assertRaises(ValueError):
                render_html([dict(TURNS[0], start=start, end=end)], NOTE, TITLE)
