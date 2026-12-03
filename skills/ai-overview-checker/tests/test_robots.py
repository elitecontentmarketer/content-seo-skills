import unittest

import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
from helpers import FakeFetcher, FetchError  # noqa: E402,F401
import aio_pages as pg  # noqa: E402
import aio_robots as rb  # noqa: E402

U = "https://example.com"


class TestGoogleRules(unittest.TestCase):
    """Cases where Python's urllib.robotparser (3.9) disagrees with Google's documented rules."""

    def test_longer_allow_beats_shorter_disallow(self):
        t = "User-agent: *\nDisallow: /\nAllow: /blog/\n"
        self.assertTrue(rb.can_fetch(t, U + "/blog/a"))
        self.assertFalse(rb.can_fetch(t, U + "/about"))

    def test_longer_disallow_beats_earlier_allow(self):
        t = "User-agent: *\nAllow: /blog/\nDisallow: /blog/private\n"
        self.assertFalse(rb.can_fetch(t, U + "/blog/private/a"))
        self.assertTrue(rb.can_fetch(t, U + "/blog/public"))

    def test_wildcards_and_end_anchor(self):
        t = "User-agent: *\nDisallow: /*.pdf$\nDisallow: /*?s=\n"
        self.assertFalse(rb.can_fetch(t, U + "/files/guide.pdf"))
        self.assertTrue(rb.can_fetch(t, U + "/files/guide.pdf?v=2"))
        self.assertFalse(rb.can_fetch(t, U + "/search/?s=seo"))
        self.assertTrue(rb.can_fetch(t, U + "/blog/seo"))

    def test_tie_goes_to_allow(self):
        t = "User-agent: *\nDisallow: /page\nAllow: /page\n"
        self.assertTrue(rb.can_fetch(t, U + "/page"))

    def test_most_specific_group_only(self):
        t = "User-agent: *\nDisallow: /\n\nUser-agent: Googlebot\nDisallow: /tmp/\n"
        self.assertTrue(rb.can_fetch(t, U + "/blog/a"))       # Googlebot ignores the * group
        self.assertFalse(rb.can_fetch(t, U + "/tmp/x"))
        t2 = "User-agent: Googlebot\nUser-agent: Bingbot\nDisallow: /x/\n"
        self.assertFalse(rb.can_fetch(t2, U + "/x/1"))       # grouped user-agent lines share rules
        t3 = "User-agent: googlebot-news\nDisallow: /\n"
        self.assertTrue(rb.can_fetch(t3, U + "/a"))          # another crawler's group does not apply

    def test_empty_disallow_and_robots_itself(self):
        self.assertTrue(rb.can_fetch("User-agent: *\nDisallow:\n", U + "/a"))
        self.assertTrue(rb.can_fetch("User-agent: *\nDisallow: /\n", U + "/robots.txt"))

    def test_status_handling(self):
        self.assertTrue(rb.verdict(404, "", U + "/a"))
        self.assertTrue(rb.verdict(403, "", U + "/a"))
        self.assertIsNone(rb.verdict(503, "", U + "/a"))
        self.assertIsNone(rb.verdict(429, "", U + "/a"))
        self.assertIsNone(rb.verdict(None, "", U + "/a"))


class TestPagesUseGoogleRules(unittest.TestCase):
    def fetcher(self, text, status=200):
        f = FakeFetcher()
        f.robots_text, f.robots_status = text, status
        return f

    def test_allowed_subfolder_is_not_a_false_blocker(self):
        f = self.fetcher("User-agent: *\nDisallow: /private-all/\n\nUser-agent: Googlebot\nDisallow: /\nAllow: /normal/\n")
        r = pg.check(U + "/normal/", f)
        self.assertIs(r["eligible"], True, r)

    def test_redirect_target_blocked_for_googlebot(self):
        r = pg.check(U + "/redir-gbot/", FakeFetcher())
        self.assertIs(r["eligible"], False)
        self.assertIn("redirects to", r["problems"][0])
        self.assertIn("/gbot/x/", r["problems"][0])

    def test_robots_server_error_is_unknown(self):
        r = pg.check(U + "/normal/", self.fetcher("", 503))
        self.assertEqual(r["eligible"], "unknown")
        self.assertIn("robots.txt", r["evidence"][0])

    def test_robots_404_allows(self):
        self.assertIs(pg.check(U + "/normal/", self.fetcher("", 404))["eligible"], True)


class TestFetchEdges(unittest.TestCase):
    def test_redirect_loop_and_too_many(self):
        r = pg.check(U + "/redir-loop/", FakeFetcher())
        self.assertIs(r["eligible"], False)
        self.assertIn("redirect loop", r["problems"][0])
        r = pg.check(U + "/redir-many/", FakeFetcher())
        self.assertIs(r["eligible"], False)
        self.assertIn("redirects in a row", r["problems"][0])

    def test_huge_page_warns(self):
        r = pg.check(U + "/huge/", FakeFetcher())
        self.assertTrue(any("larger than 5 MB" in w for w in r["warnings"]), r["warnings"])
        self.assertNotIn("no blocking signal found", r["evidence"])

    def test_max_snippet_ignores_no_limit(self):
        self.assertEqual(pg.max_snippet({"max-snippet:-1", "max-snippet:20"}), 20)
        self.assertIsNone(pg.max_snippet({"max-snippet:-1"}))
        self.assertEqual(pg.max_snippet({"max-snippet:0", "max-snippet:-1"}), 0)

    def test_repeated_header_segments_do_not_leak_bot_names(self):
        self.assertEqual(pg.header_directives("otherbot: noindex | nosnippet"), {"nosnippet"})
        self.assertEqual(pg.header_directives("noindex | googlebot: nosnippet"), {"noindex", "nosnippet"})


if __name__ == "__main__":
    unittest.main()
