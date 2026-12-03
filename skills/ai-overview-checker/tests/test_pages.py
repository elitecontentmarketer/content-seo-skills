import os
import tempfile
import unittest

import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
from helpers import FakeFetcher, run_script, load  # noqa: E402
import aio_pages as pg  # noqa: E402

F = FakeFetcher()


def chk(name):
    return pg.check(f"https://example.com/{name}/", F)


class TestPages(unittest.TestCase):
    def test_normal(self):
        r = chk("normal")
        self.assertIs(r["eligible"], True)
        self.assertEqual(r["problems"], [])
        self.assertEqual(r["warnings"], [])

    def test_firewall_403_is_unknown_not_blocked(self):
        r = chk("forbidden")
        self.assertEqual(r["eligible"], "unknown")
        self.assertIn("URL Inspection", r["evidence"][0])

    def test_robots_txt_refused_is_unknown(self):
        import urllib.robotparser

        class Refused:
            def robots_for(self, url):
                rp = urllib.robotparser.RobotFileParser()
                rp.disallow_all = True
                return rp

            def allowed(self, url):
                return False

        r = pg.check("https://example.com/normal/", Refused())
        self.assertEqual(r["eligible"], "unknown")
        self.assertEqual(r["problems"], [])

    def test_bad_address_is_unknown_without_crash(self):
        r = pg.check("not a url", F)
        self.assertEqual(r["eligible"], "unknown")
        self.assertIn("web address", r["evidence"][0])

    def test_404_has_evidence(self):
        r = chk("missing-page")
        self.assertIs(r["eligible"], False)
        self.assertTrue(r["evidence"])

    def test_noindex_meta_and_header(self):
        self.assertIs(chk("noindex")["eligible"], False)
        r = chk("header_noindex")
        self.assertIs(r["eligible"], False)
        self.assertIn("X-Robots-Tag", r["problems"][0])
        self.assertIs(chk("header_otherbot")["eligible"], True)

    def test_snippet_controls(self):
        self.assertIs(chk("nosnippet")["eligible"], False)
        self.assertIs(chk("maxsnippet0")["eligible"], False)
        r = chk("maxsnippet20")
        self.assertIs(r["eligible"], True)
        self.assertTrue(any("max-snippet:20" in w for w in r["warnings"]))

    def test_data_nosnippet_share(self):
        r = chk("datanosnippet80")
        self.assertIs(r["eligible"], False)
        self.assertGreater(r["data_nosnippet_share"], 0.7)
        r = chk("datanosnippet10")
        self.assertIs(r["eligible"], True)
        self.assertLess(r["data_nosnippet_share"], 0.3)

    def test_canonical_elsewhere_warns_only(self):
        r = chk("canonical_elsewhere")
        self.assertIs(r["eligible"], True)
        self.assertTrue(any("another page" in w for w in r["warnings"]))

    def test_robots_googlebot_rules(self):
        r = pg.check("https://example.com/blocked/page/", F)
        self.assertIs(r["eligible"], False)
        self.assertIn("Googlebot", r["problems"][0])
        r = pg.check("https://example.com/private-all/normal/", F)      # pack agent blocked, Googlebot not
        self.assertEqual(r["eligible"], "unknown")

    def test_unreachable_non_html_404_5xx(self):
        r = chk("unreachable")
        self.assertEqual(r["eligible"], "unknown")
        self.assertIn("Could not reach", r["evidence"][0])
        r = pg.check("https://example.com/file.pdf", F)
        self.assertEqual(r["eligible"], "unknown")
        self.assertIn("not an HTML page", r["evidence"][0])
        r = chk("missing-page")
        self.assertIs(r["eligible"], False)
        self.assertIn("404", r["problems"][0])
        self.assertEqual(chk("server-error")["eligible"], "unknown")

    def test_header_directive_parsing(self):
        self.assertEqual(pg.header_directives("googlebot: noindex, nosnippet"), {"noindex", "nosnippet"})
        self.assertEqual(pg.header_directives("otherbot: noindex"), set())
        self.assertIn("max-snippet:0", pg.header_directives("max-snippet:0"))

    def test_cli_unreachable_host_plain(self):
        out = os.path.join(tempfile.mkdtemp(), "e.json")
        r = run_script("aio_pages.py", "--urls", "http://127.0.0.1:9/x/", "--delay", "0", "--timeout", "2", "--out", out)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        d = load(out)
        self.assertEqual(d["pages"][0]["eligible"], "unknown")

    def test_cli_bad_pages_file(self):
        p = os.path.join(tempfile.mkdtemp(), "p.csv")
        with open(p, "w") as fh:
            fh.write("nothing here\n")
        r = run_script("aio_pages.py", "--pages", p)
        self.assertEqual(r.returncode, 1)
        self.assertIn("No page URLs", r.stderr)


if __name__ == "__main__":
    unittest.main()
