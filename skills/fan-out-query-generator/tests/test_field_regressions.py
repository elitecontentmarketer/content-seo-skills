"""Regressions found by running the skill on real public pages (field test)."""
import datetime as dt
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from helpers import tmpdir, write  # noqa: E402,F401
from stubfetch import StubFetcher  # noqa: E402
import audit_pages as ap  # noqa: E402
import check_subqueries as cs  # noqa: E402
import plan_targets as pt  # noqa: E402

TODAY = dt.date(2026, 12, 3)
FILLER = " ".join(["Plain sentence about the topic with enough words to read."] * 3)

TOC_PAGE = f"""<html><head><title>Content workflow guide</title>
<link rel="canonical" href="https://example.com/w/"></head><body><main>
<h1>Content workflow guide</h1>
<ul class="toc"><li>What is a workflow?</li><li>Step one</li></ul>
<h2>What is a workflow?</h2><p>A workflow is the set of steps a team follows. {FILLER}</p>
<h2>Step one</h2><p>Collect ideas in one place. {FILLER}</p>
<h2>Related articles</h2><ul><li>What is a workflow template and why use one</li></ul>
</main></body></html>"""

FAQ_PAGE = f"""<html><head><title>Acme coupon</title><link rel="canonical" href="https://example.com/c/">
<script src="a.js"></script><script src="b.js"></script><script src="c.js"></script></head><body><main>
<h1>Acme coupon</h1><p>{FILLER} {FILLER} {FILLER}</p>
<h3><button>Does Acme have a promo code?</button></h3>
<div role="region"><div class="answer">No public promo codes; the annual plan takes 20% off.</div></div>
</main></body></html>"""

SHORT_PAGE = """<html><head><title>Widget</title><link rel="canonical" href="https://example.com/s/">
<script src="a.js"></script><script src="b.js"></script><script src="c.js"></script></head><body>
<nav><a href="/">Home</a></nav><main><h1>Widget</h1>
<p>Widget is a desktop app that transcribes audio on your own machine.</p></main>
<footer>""" + " ".join(["Footer link text"] * 80) + """</footer></body></html>"""


def audit_one(html, url):
    return ap.audit([url], StubFetcher({url: {"body": html}}), TODAY)["pages"][0]


class SectionSplitting(unittest.TestCase):
    def test_table_of_contents_does_not_steal_headings(self):
        p = audit_one(TOC_PAGE, "https://example.com/w/")
        secs = {s["heading"]: s for s in p["sections"]}
        self.assertIn("team follows", secs["What is a workflow?"]["text"])
        self.assertIn("Collect ideas", secs["Step one"]["text"])

    def test_related_articles_dropped(self):
        p = audit_one(TOC_PAGE, "https://example.com/w/")
        self.assertNotIn("Related articles", [s["heading"] for s in p["sections"]])

    def test_faq_answer_in_div_is_kept(self):
        p = audit_one(FAQ_PAGE, "https://example.com/c/")
        secs = {s["heading"]: s for s in p["sections"]}
        self.assertIn("20% off", secs["Does Acme have a promo code?"]["text"])

    def test_short_server_rendered_page_is_thin_not_javascript(self):
        p = audit_one(SHORT_PAGE, "https://example.com/s/")
        self.assertFalse(p["needs_js"])
        self.assertTrue(p["thin"])


class Intent(unittest.TestCase):
    def test_best_practices_is_informational(self):
        self.assertEqual(pt.classify("email marketing best practices", [])[0], "informational")

    def test_deal_queries_are_transactional(self):
        for q in ("acme black friday", "initech promo code", "acme lifetime deal"):
            self.assertEqual(pt.classify(q, [])[0], "transactional", q)

    def test_other_brands_deals_are_not_related(self):
        self.assertFalse(pt.shares_head("acme black friday", "globex black friday"))
        self.assertTrue(pt.shares_head("acme black friday", "acme discount code"))


class TextMatch(unittest.TestCase):
    def test_title_and_slug_beat_menu_headings(self):
        index = [
            {"url": "https://example.com/how-to-start-a-blog/", "main": "How to start a blog how to start a blog",
             "text": "How to start a blog Content marketing Email marketing"},
            {"url": "https://example.com/content-marketing/", "main": "What is content marketing content marketing",
             "text": "What is content marketing"},
        ]
        self.assertEqual(pt.text_match("what is content marketing", index)[0]["url"],
                         "https://example.com/content-marketing/")


class Duplicates(unittest.TestCase):
    def test_real_qualifier_is_not_a_duplicate(self):
        self.assertFalse(cs.is_dup("free note taking apps for students", "note taking app for students", 0.8))
        self.assertTrue(cs.is_dup("best note taking apps for students", "note taking apps for students", 0.8))

    def test_gsc_rewordings(self):
        self.assertTrue(cs.is_rewording("acme black friday deal", "acme black friday"))
        self.assertTrue(cs.is_rewording("acmee black friday", "acme black friday"))
        self.assertFalse(cs.is_rewording("acme military discount", "acme black friday"))


if __name__ == "__main__":
    unittest.main()
