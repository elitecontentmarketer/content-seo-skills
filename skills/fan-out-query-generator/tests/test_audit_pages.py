import datetime as dt
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from helpers import cli, fx, load, tmpdir, write  # noqa: E402
import audit_pages as ap  # noqa: E402
import fanout_common as fc  # noqa: E402
from stubfetch import StubFetcher  # noqa: E402

TODAY = dt.date(2026, 12, 3)
U = "https://example.com/"


def one(spec, url=U + "p/", blocked=()):
    res = ap.audit([url], StubFetcher({url: spec}, blocked), TODAY)
    return res["pages"][0] if res["pages"] else None


class EligibilityTests(unittest.TestCase):
    def test_good_page(self):
        p = one({"file": "page_good.html"}, U + "podcast-transcription/")
        self.assertTrue(p["eligible"])
        self.assertFalse(p["needs_js"])
        self.assertFalse(p["thin"])
        heads = [s["heading"] for s in p["sections"]]
        self.assertIn("How much does podcast transcription cost?", heads)
        self.assertNotIn("Menu", heads)                       # nav heading is boilerplate
        howto = next(s for s in p["sections"] if s["heading"].startswith("How to"))
        self.assertEqual(howto["ordered_steps"], 4)

    def test_noindex_meta(self):
        p = one({"file": "page_noindex.html"})
        self.assertFalse(p["eligible"])
        self.assertIn("noindex", p["blockers"][0])

    def test_noindex_header(self):
        p = one({"file": "page_good.html", "headers": {"X-Robots-Tag": "googlebot: noindex"}}, U + "podcast-transcription/")
        self.assertFalse(p["eligible"])

    def test_header_for_other_bot_ignored(self):
        p = one({"file": "page_good.html", "headers": {"X-Robots-Tag": "otherbot: noindex"}}, U + "podcast-transcription/")
        self.assertTrue(p["eligible"])

    def test_nosnippet_and_max_snippet_zero(self):
        self.assertFalse(one({"file": "page_nosnippet.html"})["eligible"])
        p = one({"file": "page_good.html", "headers": {"X-Robots-Tag": "max-snippet: 0"}}, U + "podcast-transcription/")
        self.assertFalse(p["eligible"])
        self.assertIn("snippet", p["blockers"][0])

    def test_canonical_elsewhere(self):
        p = one({"file": "page_canonical_other.html"})
        self.assertFalse(p["eligible"])
        self.assertIn("https://example.com/other-page/", p["blockers"][0])

    def test_redirect_reported(self):
        url = U + "old/"
        res = ap.audit([url], StubFetcher({url: {"status": 301, "redirect_to": U + "podcast-transcription/"},
                                           U + "podcast-transcription/": {"file": "page_good.html"}}), TODAY)
        p = res["pages"][0]
        self.assertEqual(p["final_url"], U + "podcast-transcription/")
        self.assertTrue(any(n.startswith("redirects to") for n in p["notes"]))
        self.assertTrue(p["eligible"])

    def test_404_and_403(self):
        p = one({"status": 404, "body": "gone"})
        self.assertFalse(p["eligible"])
        self.assertIn("404", p["blockers"][0])
        p = one({"status": 403, "body": "no"})
        self.assertIn("Paste the page text", p["blockers"][0])

    def test_robots_block_skipped(self):
        url = U + "private/"
        res = ap.audit([url, U + "podcast-transcription/"],
                       StubFetcher({url: {"file": "page_good.html"}, U + "podcast-transcription/": {"file": "page_good.html"}},
                                   blocked=[url]), TODAY)
        self.assertEqual(len(res["pages"]), 1)
        self.assertIn("robots.txt", res["errors"][0]["problem"])


class ContentTests(unittest.TestCase):
    def test_js_shell(self):
        p = one({"file": "page_js_shell.html"})
        self.assertTrue(p["needs_js"])
        self.assertFalse(p["thin"])

    def test_thin(self):
        p = one({"file": "page_thin.html"}, U + "podcast-transcription-guide/")
        self.assertTrue(p["thin"])
        self.assertLess(p["words"], 300)

    def test_stale_year(self):
        p = one({"file": "page_stale.html"}, U + "stale/")
        self.assertEqual(p["latest_year"], 2024)
        self.assertTrue(p["stale_year"])

    def test_merge_candidates(self):
        a, b = U + "podcast-transcription/", U + "best-transcription/"
        res = ap.audit([a, b], StubFetcher({a: {"file": "page_good.html"}, b: {"file": "page_overlap.html"}}), TODAY)
        self.assertEqual(res["merge_candidates"][0]["pages"], [a, b])

    def test_pasted_text(self):
        res = ap.audit([], None, TODAY, text_dir=fx("pasted"))
        p = res["pages"][0]
        self.assertEqual(p["source"], "pasted")
        self.assertIsNone(p["eligible"])
        self.assertEqual(p["url"], "https://example.com/transcribe-audio/")
        howto = next(s for s in p["sections"] if s["heading"].startswith("How to"))
        self.assertEqual(howto["ordered_steps"], 3)

    def test_pasted_replaces_fetch(self):
        url = "https://example.com/transcribe-audio/"
        stub = StubFetcher({url: {"file": "page_js_shell.html"}})
        res = ap.audit([url], stub, TODAY, text_dir=fx("pasted"))
        self.assertEqual(len(res["pages"]), 1)
        self.assertEqual(res["pages"][0]["source"], "pasted")
        self.assertEqual(stub.calls, [])


class FailureTests(unittest.TestCase):
    def test_pdf_only_gives_one_line_error(self):
        url = U + "guide.pdf"
        with self.assertRaises(fc.SkillError) as ctx:
            ap.audit([url], StubFetcher({url: {"body": b"%PDF-1.4", "headers": {"content-type": "application/pdf"}}}), TODAY)
        self.assertIn("not an HTML page", str(ctx.exception))
        self.assertNotIn("\n", str(ctx.exception))

    def test_bad_url_cli(self):
        d = tmpdir()
        r = cli("audit_pages.py", "--urls", write(d, "u.txt", "ftp://nope\n"))
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(len(r.stderr.strip().splitlines()), 1)
        self.assertIn("Not a web address", r.stderr)

    def test_empty_text_dir(self):
        r = cli("audit_pages.py", "--text-dir", tmpdir())
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no .txt or .md", r.stderr)

    def test_targets_without_pages(self):
        d = tmpdir()
        r = cli("audit_pages.py", "--pages-from", write(d, "t.json", '{"targets": [{"query": "x", "top_page": null}]}'))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("mapped", r.stderr)


if __name__ == "__main__":
    unittest.main()
