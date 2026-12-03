import datetime as dt
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from helpers import cli, tmpdir, write  # noqa: E402
import audit_pages as ap  # noqa: E402
import score_coverage as sc  # noqa: E402
from stubfetch import StubFetcher  # noqa: E402

W = ("zebra quartz violin harbor maple copper falcon tundra saffron glacier orchid basalt lantern "
     "meadow walnut cobalt heron ember fjord juniper").split()
FILL = ("I record each episode in a small home studio and keep notes about every guest and every show "
        "so that later edits go faster and nothing gets lost along the way between recordings.")


def page(sections, **extra):
    secs = []
    for heading, text in sections:
        secs.append({"heading": heading, "level": 2, "text": text, "words": len(text.split()), "ordered_steps": 0})
    return {"url": "https://example.com/p/", "eligible": True, "blockers": [], "needs_js": False,
            "sections": secs, **extra}


def sq(text, typ="implicit need"):
    return {"id": "t1-s1", "text": text, "type": typ, "source": "generated"}


def score(q, pg, target=""):
    return sc.score_one(sq(q) if isinstance(q, str) else q, pg, 0.6, 0.3, 40, target)


class ThresholdTests(unittest.TestCase):
    def test_point_nine_is_answered(self):
        c = score(" ".join(W[:10]), page([("Notes", " ".join(W[:9]) + ". " + FILL)]))
        self.assertEqual(c["score"], 0.9)
        self.assertEqual(c["candidate"], "answered?")
        self.assertTrue(c["evidence"]["excerpt"])

    def test_point_four_five_is_partial(self):
        c = score(" ".join(W), page([("Notes", " ".join(W[:9]) + ". " + FILL)]))
        self.assertEqual(c["score"], 0.45)
        self.assertEqual(c["candidate"], "partial?")

    def test_point_one_is_missing(self):
        c = score(" ".join(W[:10]), page([("Notes", W[0] + " is here. " + FILL)]))
        self.assertEqual(c["score"], 0.1)
        self.assertEqual(c["candidate"], "missing?")

    def test_short_passage_downgraded(self):
        c = score(" ".join(W[:4]), page([("Notes", " ".join(W[:4]) + " yes.")]))
        self.assertEqual(c["candidate"], "partial?")
        self.assertTrue(any("under 40 words" in h for h in c["hints"]))

    def test_heading_only_gives_no_excerpt_and_missing(self):
        c = score(" ".join(W[:3]), page([(" ".join(W[:3]), FILL)]))
        self.assertIsNone(c["evidence"])
        self.assertEqual(c["candidate"], "missing?")

    def test_shared_topic_words_count_less(self):
        pg = page([("What it is", "Podcast transcription software turns audio into text. " + FILL)])
        c = score("podcast transcription software for court hearings", pg, "podcast transcription software")
        self.assertEqual(c["candidate"], "missing?")


class HintTests(unittest.TestCase):
    def test_stuffed_page_capped_at_partial(self):
        url = "https://example.com/stuffed/"
        pg = ap.audit([url], StubFetcher({url: {"file": "page_keyword_stuffed.html"}}), dt.date(2026, 12, 3))["pages"][0]
        c = score("how much does podcast transcription software cost", pg, "podcast transcription software")
        self.assertEqual(c["candidate"], "partial?")
        self.assertTrue(any(h.startswith("pricing") for h in c["hints"]))

    def test_real_price_passes(self):
        pg = page([("Cost", "Podcast transcription costs about $0.25 per minute on most plans. " + FILL)])
        c = score("how much does podcast transcription cost", pg, "podcast transcription")
        self.assertEqual(c["candidate"], "answered?")

    def test_comparison_needs_two_names(self):
        pg = page([("Picks", "Otter and Descript compared: Otter is cheaper, whereas Descript edits audio too. " + FILL)])
        self.assertEqual(score(sq("otter vs descript", "comparison"), pg)["candidate"], "answered?")
        pg2 = page([("Picks", "otter and descript are both tools people mention for notes. " + FILL)])
        self.assertEqual(score(sq("otter vs descript", "comparison"), pg2)["candidate"], "partial?")

    def test_definition_first_sentence(self):
        pg = page([("Meaning", "Podcast transcription happens after recording. " + FILL)])
        c = score("what is podcast transcription", pg)
        self.assertEqual(c["candidate"], "partial?")


class StateTests(unittest.TestCase):
    def test_needs_js_cannot_judge(self):
        c = score("podcast transcription cost", page([], needs_js=True))
        self.assertEqual(c["candidate"], "cannot_judge")

    def test_blocker_carried(self):
        c = score(" ".join(W[:2]), page([("Notes", " ".join(W[:2]) + ". " + FILL)], blockers=["set to noindex"], eligible=False))
        self.assertEqual(c["blocker"], "set to noindex")

    def test_bad_thresholds_cli(self):
        d = tmpdir()
        f = write(d, "x.json", '{"targets": [1]}')
        r = cli("score_coverage.py", "--subqueries", f, "--pages", f, "--answered", "0.2", "--partial", "0.5")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(len(r.stderr.strip().splitlines()), 1)

    def test_empty_pages_cli(self):
        d = tmpdir()
        r = cli("score_coverage.py", "--subqueries", write(d, "s.json", '{"targets": [{"query": "x"}]}'),
                "--pages", write(d, "p.json", '{"pages": []}'))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("audit_pages.py", r.stderr)


if __name__ == "__main__":
    unittest.main()
