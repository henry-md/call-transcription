"""Offline checks for both transcript formats."""

import shutil
import subprocess
import unittest
from pathlib import Path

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
        self.assertEqual(page.count('class="turn '), 3)
        self.assertEqual(page.count('class="turn c0"'), 2)
        self.assertIn('class="turn c1" data-start="2.25" data-end="3.0"', page)

    def test_untrusted_text_is_inert(self):
        attack = '</title></button><script>alert(1)</script>\n![x](https://example.org)'
        turns = [dict(TURNS[0], speaker=attack, text=attack)]
        page = render_html(turns, attack, attack)
        markdown = render_markdown(turns, attack, attack)
        self.assertEqual(page.count("<script>"), 1)
        self.assertEqual(page.split("<main>")[1].count("</button>"), 1)
        self.assertNotIn("innerHTML", page)
        self.assertNotIn("<script>", markdown)
        self.assertNotIn("![", markdown)
        self.assertEqual(markdown.count("\n"), 5)

    def test_search_is_embedded_and_does_not_depend_on_external_files(self):
        page = render_html(TURNS, NOTE, TITLE)
        self.assertIn('type="search"', page)
        self.assertIn('type="checkbox"', page)
        self.assertIn('TranscriptSearch.enableSearch(turns, reveal);', page)
        self.assertIn(Path(__file__).with_name("transcript_search.bundle.js").read_text(), page)
        self.assertNotIn("<script src", page)

    @unittest.skipUnless(shutil.which("node"), "requires Node to run the offline search code")
    def test_search_terms_and_original_highlight_offsets(self):
        script = Path(__file__).with_name("transcript_search.bundle.js").read_text()
        checks = """
        const assert = require('node:assert/strict');
        const { words, buildQuery } = TranscriptSearch;
        const text = 'Henry Let’s meet at Café Azul on Friday.';
        const tokens = words(text);
        const keys = tokens.map(token => token.key);
        const other = ['appointment', 'yes', '2026'];
        const search = query => buildQuery([...keys, ...other], query);
        const query = search("firday cafe HENYR");
        assert.ok(query.includes(keys));
        assert.deepEqual(tokens.filter(t => query.hits.has(t.key)).map(t => text.slice(t.start, t.end)),
                         ['Henry', 'Café', 'Friday']);
        assert.ok(search("let's, aziul").includes(keys));
        assert.ok(search("frday").includes(keys));
        assert.ok(search("apointmnet").includes(other));
        assert.ok(search("ppoint").includes(other));
        assert.ok(!search("henry appointment").includes(keys));
        assert.ok(!search("2025").includes(other));
        assert.ok(search("yet").includes(other));  // One typo in a short word.
        assert.ok(!search("why").includes(other));
        assert.ok(!search("  !... ").active);
        assert.ok(search("").includes([]));
        """
        subprocess.run(["node", "-"], input=script + "\n" + checks, text=True, check=True)

    @unittest.skipUnless(shutil.which("node"), "requires Node to run the offline search code")
    def test_short_queries_and_joined_names_in_the_embedded_bundle(self):
        bundle = Path(__file__).with_name("transcript_search.bundle.js").read_text()
        checks = """
        const assert = require('node:assert/strict');
        const { indexField, buildQuery } = TranscriptSearch;
        const agent = indexField('Grok Bot');
        const other = indexField('Henry');
        const vocabulary = [...agent.keys, ...other.keys];
        for (const term of ['g', 'gb', 'grk', 'grk bot', 'grokbot', 'grkbt', 'grk bt', 'grk bto']) {
          const q = buildQuery(vocabulary, term);
          assert.ok(q.includes(agent.keys), term);
          assert.ok(!q.includes(other.keys), term);
        }
        const query = buildQuery(vocabulary, 'grk bot');
        assert.ok(query.hits.has('grok') && query.hits.has('bot'));
        assert.ok(buildQuery(vocabulary, 'grokbot').hits.has('grok bot'));
        assert.ok(buildQuery(vocabulary, 'hny').includes(other.keys));
        assert.ok(!buildQuery(['a'], 'b').includes(['a']));
        assert.ok(buildQuery(['ab'], 'ba').includes(['ab']));
        assert.ok(!buildQuery(['grok', 'bot'], 'grokbot').includes(['grok', 'bot']));
        """
        subprocess.run(["node", "-"], input=bundle + "\n" + checks, text=True, check=True)

    def test_invalid_intervals_never_enter_the_html(self):
        for start, end in ((-1, 0), (4, 3), ("NaN", 2), (2, float("inf")), ('1" hidden', 2)):
            with self.assertRaises(ValueError):
                render_html([dict(TURNS[0], start=start, end=end)], NOTE, TITLE)
