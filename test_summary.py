"""Offline checks for call notes and automatic folder names."""

import json
import unittest
from unittest.mock import patch

from summarize import digest, suggested_label


def phrase(speaker, text, start=0):
    return {"speaker": speaker, "text": text, "start": start, "end": start + 2}


class SummaryTests(unittest.TestCase):
    @patch("summarize.subprocess.run")
    def test_preserves_purpose_outcome_and_tasks_even_if_model_misses_them(self, run):
        run.return_value.stdout = json.dumps([{
            "summary": ["An appointment was canceled."],
            "actions": ["Confirmed for Friday at ten.", "Send money."],
        }])
        body = digest([
            phrase("Grok Bot", "Hello. I'm calling about the furnace"),
            phrase("Grok Bot", "repair.", 3),
            phrase("Business", "Confirmed for Friday at ten.", 7),
            phrase("Business", "Please email the estimate.", 10),
            phrase("Speaker 2", "I'll send it tomorrow. Thank you very much.", 13),
        ])
        summary, tasks = body.split("### Action items")
        self.assertTrue(summary.startswith("## Summary\n"))
        self.assertIn("**Grok Bot** I'm calling about the furnace repair.", summary)
        self.assertEqual(suggested_label(body), "furnace repair")
        self.assertIn("Confirmed for Friday", summary)
        self.assertNotIn("Friday", tasks)
        self.assertIn("**Business** Please email", tasks)
        self.assertIn("**Speaker 2** I'll send", tasks)
        for word in ("Hello", "Thank", "canceled", "money"):
            self.assertNotIn(word, body)

    @patch("summarize.subprocess.run")
    def test_silence_and_greetings(self, run):
        for segments in ([], [phrase("Speaker 1", "[silence]. Thank you. Bye!")]):
            body = digest(segments)
            self.assertIn("No clear discussion", body)
            self.assertIn("No follow-up", body)
            self.assertEqual(suggested_label(body), "call")
        run.assert_not_called()

    @patch("summarize.subprocess.run", side_effect=OSError)
    def test_offline_fallback_escapes_speakers_and_text(self, run):
        body = digest([
            phrase("[Bot]", "The claim was denied. <div> ![secret](file:///tmp/sensitive)"),
            phrase("Staff", "I will check the claim.", 4),
        ])
        self.assertIn("model was unavailable", body)
        self.assertIn("claim was denied", body)
        self.assertIn("I will check", body.split("### Action items")[1])
        for unsafe in ("[Bot]", "<div>", "![", "]("):
            self.assertNotIn(unsafe, body)

    @patch("summarize._choose", return_value=(["The form was missing."], ["Bring the form."]))
    def test_keeps_model_picks_without_repeated_sentences(self, choose):
        body = digest([
            phrase("Staff", "The form was missing. The door is blue. Bring the form."),
            phrase("Staff", "Bring the form.", 4),
        ])
        self.assertIn("The form was missing.", body)
        self.assertNotIn("blue", body)
        self.assertEqual(body.count("Bring the form."), 1)
