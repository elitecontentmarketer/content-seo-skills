import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers  # noqa: E402
from helpers import StubFetcher, fx, SITE  # noqa: E402

import collect_headlines as C  # noqa: E402


def run(argv, fetcher=None):
    err = io.StringIO()
    out = io.StringIO()
    with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
        code = C.main(argv, fetcher=fetcher)
    return code, out.getvalue(), err.getvalue()


class CollectSite(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = C.collect_site(SITE, StubFetcher(), 500, use_sitemap=True, progress=False)
        cls.by = {p["final_url"].rstrip("/").rsplit("/", 1)[-1]: p for p in cls.data["pages"]}

    def test_pages_collected(self):
        self.assertIn("good", self.by)
        self.assertEqual(self.by["good"]["title"], "Podcast Hosting Guide for Small Teams - Acme")
        self.assertEqual(self.by["good"]["h1s"], ["Podcast Hosting Guide for Small Teams"])
        self.assertEqual(self.by["good"]["depth"], 1)

    def test_list_counts_skip_navigation(self):
        self.assertEqual(self.by["eleven_tools"]["list_counts"], [7])
        self.assertEqual(self.by["good"]["list_counts"], [])

    def test_indexable_flags(self):
        self.assertFalse(self.by["noindex"]["indexable"])
        self.assertFalse(self.by["canonical_elsewhere"]["indexable"])
        self.assertTrue(self.by["good"]["indexable"])

    def test_skipped_reasons(self):
        reasons = {s["url"].rstrip("/").rsplit("/", 1)[-1]: s["reason"] for s in self.data["skipped"]}
        self.assertIn("robots.txt", reasons["private"])
        self.assertIn("not an HTML page", reasons["doc.pdf"])
        self.assertIn("403", reasons["forbidden"])

    def test_cap_reported(self):
        d = C.collect_site(SITE, StubFetcher(), 5, progress=False)
        self.assertEqual(len(d["pages"]), 5)
        self.assertGreater(d["cap_skipped"], 0)


class CollectUrls(unittest.TestCase):
    def test_url_list(self):
        with tempfile.TemporaryDirectory() as td:
            f = os.path.join(td, "urls.txt")
            with open(f, "w") as fh:
                fh.write("https://example.com/good/\nhttps://example.com/doc.pdf/\n")
            out = os.path.join(td, "h.json")
            code, _, err = run(["--urls", f, "--out", out, "--quiet"], StubFetcher())
            self.assertEqual(code, 0, err)
            data = helpers.load_json(out)
            self.assertEqual(len(data["pages"]), 1)
            self.assertEqual(len(data["skipped"]), 1)


    def test_bad_line_skipped(self):
        # one header or stray line must not stop a long URL list
        with tempfile.TemporaryDirectory() as td:
            out = os.path.join(td, "h.json")
            code, _, err = run(["--urls", fx("urls_bad.txt"), "--out", out, "--quiet"], StubFetcher())
            self.assertEqual(code, 0, err)
            self.assertIn("line 2", err)
            data = helpers.load_json(out)
            self.assertEqual(len(data["pages"]), 1)
            self.assertTrue(any(s["reason"] == "not a web address" for s in data["skipped"]))


class Failures(unittest.TestCase):
    def assertFails(self, argv, fetcher=None, needle=""):
        code, _, err = run(argv, fetcher or StubFetcher())
        self.assertEqual(code, 2)
        self.assertEqual(len(err.strip().splitlines()), 1, err)
        self.assertNotIn("Traceback", err)
        self.assertIn(needle, err)

    def test_missing_url_file(self):
        self.assertFails(["--urls", fx("nope.txt")], needle="not found")

    def test_empty_url_file(self):
        self.assertFails(["--urls", fx("urls_empty.txt")], needle="no URLs")

    def test_only_bad_lines(self):
        with tempfile.TemporaryDirectory() as td:
            f = os.path.join(td, "u.txt")
            helpers.write(f, "Address\nthis is not a url\n")
            self.assertFails(["--urls", f, "--quiet"], needle="Line 1")

    def test_site_403(self):
        f = StubFetcher(overrides={"/": (403, "text/html", b"denied")}, robots=False)
        self.assertFails(["--site", SITE, "--quiet"], f, needle="403")

    def test_start_blocked_by_robots(self):
        self.assertFails(["--site", SITE + "/private/", "--quiet", "--no-sitemap"], needle="robots.txt")

    def test_non_html_only(self):
        with tempfile.TemporaryDirectory() as td:
            f = os.path.join(td, "u.txt")
            helpers.write(f, "https://example.com/doc.pdf/\n")
            self.assertFails(["--urls", f, "--quiet"], needle="not an HTML page")

    def test_timeout(self):
        class Down(StubFetcher):
            def _raw(self, url, method="GET"):
                raise C.FetchError("Could not reach example.com: timed out")
        self.assertFails(["--site", SITE, "--quiet"], Down(), needle="Could not reach")


class Charset(unittest.TestCase):
    """A page served as plain text/html with no charset in the header."""

    def collect(self, body):
        f = StubFetcher(overrides={"/cafe/": (200, "text/html", body)}, robots=False)
        data = C.collect_urls(["https://example.com/cafe/"], f, 10, progress=False)
        return data["pages"][0]["title"]

    def test_meta_charset_is_used(self):
        html = '<html><head><meta charset="iso-8859-1"><title>Caf\u00e9 guide</title></head><body><h1>x</h1></body></html>'
        self.assertEqual(self.collect(html.encode("latin-1")), "Caf\u00e9 guide")

    def test_non_utf8_without_meta_falls_back_to_cp1252(self):
        html = "<html><head><title>Caf\u00e9 guide</title></head><body><h1>x</h1></body></html>"
        self.assertEqual(self.collect(html.encode("cp1252")), "Caf\u00e9 guide")

    def test_utf8_still_utf8(self):
        html = "<html><head><title>Caf\u00e9 guide</title></head><body><h1>x</h1></body></html>"
        self.assertEqual(self.collect(html.encode("utf-8")), "Caf\u00e9 guide")


if __name__ == "__main__":
    unittest.main()
