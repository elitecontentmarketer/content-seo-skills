"""Offline tests for the geo-checker skill. A fake fetcher serves saved responses; no network."""
from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
from unittest import mock
import os
import re
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(HERE)
FIX = os.path.join(HERE, "fixtures")
sys.path.insert(0, os.path.join(SKILL, "scripts"))

from seokit import Fetcher, FetchError, Response  # noqa: E402
import robots_eval  # noqa: E402
from robots_eval import RobotsFile  # noqa: E402
import geo_signals as gs  # noqa: E402
import geo_site  # noqa: E402
import geo_scan  # noqa: E402
import geo_rank  # noqa: E402
import geo_psi  # noqa: E402

TODAY = dt.date(2026, 12, 3)


def fx(name: str) -> str:
    with open(os.path.join(FIX, name), encoding="utf-8") as fh:
        return fh.read()


def html(name, status=200, headers=None):
    h = {"content-type": "text/html; charset=utf-8"}
    h.update(headers or {})
    return (status, h, fx(name).encode())


def text(name_or_body, status=200, ctype="text/plain"):
    body = fx(name_or_body) if os.path.exists(os.path.join(FIX, name_or_body)) else name_or_body
    return (status, {"content-type": ctype}, body.encode())


def redirect(to, status=301):
    return (status, {"location": to}, b"")


class FakeFetcher(Fetcher):
    """seokit's Fetcher with the network call replaced by a lookup table. Unknown URLs are 404."""

    def __init__(self, routes, **kw):
        kw.setdefault("delay", 0)
        super().__init__(**kw)
        self.routes = routes
        self.calls = []

    def _raw(self, url, method="GET"):
        self.calls.append(url)
        r = self.routes.get(url, (404, {"content-type": "text/html"}, b"not found"))
        if isinstance(r, Exception):
            raise r
        if callable(r):
            r = r(self.user_agent)
        status, headers, body = r
        return Response(url=url, requested=url, status=status, headers={k.lower(): v for k, v in headers.items()}, body=body)


# ====================================================================== robots
class RobotsTests(unittest.TestCase):
    def test_longest_match_differs_from_first_match(self):
        rf = RobotsFile.parse(fx("robots_specificity.txt"))
        url = "https://example.com/shop/sale/shoes"
        self.assertTrue(rf.allowed("Bingbot", url))
        # a first-match reader stops at "Disallow: /shop/", which comes first in the file
        first = next(r for g in rf.groups if "*" in g.agents for r in g.rules if r.matches("/shop/sale/shoes"))
        self.assertFalse(first.allow, "fixture must show first-match and longest-match disagree")
        self.assertFalse(rf.allowed("Bingbot", "https://example.com/shop/bags"))

    def test_wildcards_and_dollar(self):
        rf = RobotsFile.parse(fx("robots_specificity.txt"))
        self.assertFalse(rf.allowed("Googlebot", "https://example.com/files/report.pdf"))
        self.assertTrue(rf.allowed("Googlebot", "https://example.com/files/report.pdf?v=2"))
        self.assertFalse(rf.allowed("Googlebot", "https://example.com/tmp-file"))

    def test_named_group_replaces_star_and_is_case_insensitive(self):
        rf = RobotsFile.parse(fx("robots_specificity.txt"))
        self.assertTrue(rf.allowed("OAI-SearchBot", "https://example.com/shop/bags"))
        self.assertFalse(rf.allowed("OAI-SearchBot", "https://example.com/drafts/x"))
        self.assertTrue(rf.allowed("OAI-SearchBot", "https://example.com/drafts/public-page"))

    def test_allow_wins_tie(self):
        rf = RobotsFile.parse("User-agent: *\nDisallow: /page\nAllow: /page\n")
        self.assertTrue(rf.allowed("GPTBot", "https://example.com/page"))

    def test_empty_and_blanket(self):
        self.assertTrue(RobotsFile.parse("").allowed("GPTBot", "https://example.com/"))
        rf = RobotsFile.parse(fx("robots_blanket.txt"))
        self.assertTrue(rf.blanket_disallow("*"))
        self.assertFalse(rf.allowed("PerplexityBot", "https://example.com/a"))
        self.assertTrue(rf.allowed("PerplexityBot", "https://example.com/robots.txt"))

    def test_load_states(self):
        for status, body, ctype, state in [(404, "", "text/plain", "missing"), (500, "", "text/plain", "unreachable"),
                                           (200, "<!doctype html><html></html>", "text/html", "not_text")]:
            f = FakeFetcher({"https://example.com/robots.txt": (status, {"content-type": ctype}, body.encode())})
            rf = robots_eval.load_robots(f, "https://example.com/")
            self.assertEqual(rf.state, state)
            self.assertTrue(rf.allowed("PerplexityBot", "https://example.com/x"))

    def test_cli(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = robots_eval.main(["--robots", os.path.join(FIX, "robots_block_search.txt"),
                                     "--url", "https://example.com/", "--agent", "PerplexityBot"])
        self.assertEqual(code, 0)
        self.assertFalse(json.loads(out.getvalue())["allowed"])


# ====================================================================== site
def site_routes(robots="robots_good.txt", page="page_ready.html", llms=None):
    r = {
        "https://example.com/robots.txt": text(robots),
        "https://example.com/": html(page),
        "https://example.com/sitemap.xml": (404, {}, b""),
        "https://example.com/sitemap_index.xml": (404, {}, b""),
    }
    if llms:
        r["https://example.com/llms.txt"] = text(llms)
    return r


class SiteTests(unittest.TestCase):
    def bots(self, out):
        return {b["token"]: b for b in out["bots"]}

    def test_search_bot_block_fails(self):
        out = geo_site.run_site("https://example.com", FakeFetcher(site_routes("robots_block_search.txt")), sample=1)
        b = self.bots(out)
        self.assertEqual(b["PerplexityBot"]["result"], "fail")
        self.assertEqual(b["OAI-SearchBot"]["result"], "pass")
        self.assertEqual(out["llms_txt"]["present"], False)

    def test_training_only_block_is_info(self):
        out = geo_site.run_site("https://example.com", FakeFetcher(site_routes("robots_block_training_only.txt")), sample=1)
        b = self.bots(out)
        for tok in ("GPTBot", "ClaudeBot", "Google-Extended"):
            self.assertEqual(b[tok]["result"], "info")
            self.assertFalse(b[tok]["allowed"])
            self.assertNotIn("rank", b[tok]["note"].lower())
        self.assertTrue(all(x["result"] == "pass" for x in out["bots"] if x["role"] == "search"))
        self.assertIn("unreliable", b["ChatGPT-User"]["note"])

    def test_missing_robots_is_allow(self):
        routes = site_routes()
        routes["https://example.com/robots.txt"] = (404, {}, b"")
        out = geo_site.run_site("https://example.com", FakeFetcher(routes), sample=1)
        self.assertEqual(out["robots"]["state"], "missing")
        self.assertTrue(all(b["allowed"] for b in out["bots"]))

    def test_blanket(self):
        out = geo_site.run_site("https://example.com", FakeFetcher(site_routes("robots_blanket.txt")), sample=1)
        self.assertTrue(out["robots"]["blanket_disallow_all"])

    def test_llms(self):
        out = geo_site.run_site("https://example.com", FakeFetcher(site_routes(llms="llms_present.txt")), sample=1)
        self.assertEqual((out["llms_txt"]["present"], out["llms_txt"]["h1"], out["llms_txt"]["links"]), (True, "Example Co", 2))
        self.assertIn("Optional", out["llms_txt"]["verdict"])
        out = geo_site.run_site("https://example.com", FakeFetcher(site_routes(llms="llms_no_h1.txt")), sample=1)
        self.assertEqual(out["llms_txt"]["h1"], "")

    def test_render_resources_blocked(self):
        routes = site_routes("robots_assets_blocked.txt")
        routes["https://example.com/"] = (200, {"content-type": "text/html"},
                                          b"<html><body><script src='/assets/js/app.js'></script><p>x</p></body></html>")
        out = geo_site.run_site("https://example.com", FakeFetcher(routes), sample=1)
        self.assertEqual(out["render_blocking"]["result"], "warn")

    def test_probe_refuses_without_owner(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as cm:
            geo_site.main(["--site", "https://example.com", "--probe-bots"])
        self.assertEqual(cm.exception.code, 2)
        self.assertIn("--confirm-owner", err.getvalue())

    def test_probe_detects_challenge(self):
        routes = site_routes()
        waf = fx("page_waf_challenge.html").encode()
        normal = fx("page_ready.html").encode()
        routes["https://example.com/"] = lambda ua: (403, {"content-type": "text/html"}, waf) if "PerplexityBot" in ua \
            else (200, {"content-type": "text/html"}, normal)
        out = geo_site.run_site("https://example.com", FakeFetcher(routes), sample=1, probe=True,
                                fetcher_for=lambda ua: FakeFetcher(routes, user_agent=ua), sleep=lambda s: None)
        self.assertEqual(out["probe"]["blocked_bots"], ["PerplexityBot"])
        self.assertIn("IP address", out["probe"]["note"])

    def test_bad_site_address_one_line(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as cm:
            geo_site.main(["--site", "my site.com"])
        self.assertNotEqual(cm.exception.code, 0)
        self.assertEqual(err.getvalue().strip(), "Not a web address: my site.com")

    def test_training_signal_noted(self):
        routes = site_routes()
        routes["https://example.com/robots.txt"] = text("User-agent: __usage_ai-training\nDisallow: /\n\nUser-agent: *\nAllow: /\n")
        out = geo_site.run_site("https://example.com", FakeFetcher(routes), sample=1)
        self.assertTrue(out["robots"]["ai_training_signal"])
        self.assertTrue(all(b["allowed"] for b in out["bots"]))

    def test_site_unreachable(self):
        routes = site_routes()
        routes["https://example.com/"] = FetchError("Could not reach example.com: timed out")
        with self.assertRaises(FetchError):
            geo_site.run_site("https://example.com", FakeFetcher(routes), sample=1)


# ====================================================================== page checks
def scan_one(name, url="https://example.com/blog/analytics-guide/", headers=None, robots="robots_good.txt"):
    routes = {"https://example.com/robots.txt": text(robots), url: html(name, headers=headers)}
    f = FakeFetcher(routes)
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as fh:
        fh.write(url + "\n")
    try:
        out = geo_scan.run_scan("urls", fh.name, fetcher=f, today=TODAY)
    finally:
        os.unlink(fh.name)
    return out["pages"][0]


def scan_html(page_html, url="https://example.com/blog/analytics-guide/", robots="robots_good.txt", headers=None):
    h = {"content-type": "text/html"}
    h.update(headers or {})
    routes = {"https://example.com/robots.txt": text(robots), url: (200, h, page_html.encode())}
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as fh:
        fh.write(url + "\n")
    try:
        return geo_scan.run_scan("urls", fh.name, fetcher=FakeFetcher(routes), today=TODAY)["pages"][0]
    finally:
        os.unlink(fh.name)


def ev(page, rule):
    return next((c["evidence"] for c in page["checks"] if c["rule"] == rule), "")


def res(page, rule):
    return next((c["result"] for c in page["checks"] if c["rule"] == rule), None)


class PageTests(unittest.TestCase):
    def test_ready_page(self):
        p = scan_one("page_ready.html")
        for rule in (1, 2, 3, 8, 11, 14, 16, 17, 18, 21):
            self.assertEqual(res(p, rule), "pass", f"rule {rule}: {p['checks']}")
        self.assertEqual(p["page_type"], "article")
        self.assertEqual(geo_rank.page_status(p["checks"]), "Ready")
        self.assertLessEqual(len(" ".join(json.dumps(p["judgment_pack"]).split())), 12000)

    def test_noindex_meta_and_header(self):
        self.assertEqual(res(scan_one("page_noindex_meta.html"), 1), "fail")
        spec = json.loads(fx("page_noindex_header.json"))
        p = scan_one(spec["html_fixture"], headers=spec["headers"])
        self.assertEqual(res(p, 1), "fail", "a noindex header beats an indexable meta tag")

    def test_snippet_controls(self):
        self.assertEqual(res(scan_one("page_nosnippet.html"), 2), "fail")
        p = scan_one("page_maxsnippet_50.html")
        self.assertEqual(res(p, 2), "warn")
        self.assertIn("our judgment", next(c["evidence"] for c in p["checks"] if c["rule"] == 2))
        self.assertEqual(res(scan_one("page_maxsnippet_minus1.html"), 2), "pass")

    def test_search_bot_blocked_per_page(self):
        p = scan_one("page_ready.html", robots="robots_block_search.txt")
        self.assertEqual(res(p, 3), "fail")
        self.assertEqual(p["metrics"]["blocked_search_bots"], ["PerplexityBot"])
        p = scan_one("page_ready.html", robots="robots_block_training_only.txt")
        self.assertEqual(res(p, 3), "pass")

    def test_spa_shell(self):
        self.assertEqual(res(scan_one("page_spa_shell.html"), 8), "fail")

    def test_empty_tabs(self):
        self.assertEqual(res(scan_one("page_tabs_empty.html", url="https://example.com/plans/"), 9), "warn")

    def test_dates(self):
        self.assertEqual(res(scan_one("page_date_mismatch.html"), 18), "fail")
        self.assertEqual(res(scan_one("page_future_date.html"), 18), "fail")

    def test_date_tolerance_near_midnight(self):
        self.assertEqual(gs.parse_date("2026-10-01T23:30:00-07:00"), dt.date(2026, 10, 1))
        self.assertEqual(gs.parse_date("Oct. 2nd, 2026"), dt.date(2026, 10, 2))
        self.assertEqual(gs.parse_date("2 October 2026"), dt.date(2026, 10, 2))
        # ready page: visible Oct 2 vs markup 23:30 on Oct 1 (UTC-7) stays within one day
        self.assertEqual(res(scan_one("page_ready.html"), 18), "pass")

    def test_schema(self):
        self.assertEqual(res(scan_one("page_bad_jsonld.html"), 21), "warn")
        # Google's Article page lists no required properties: a missing author is optional, not a defect
        page = fx("page_ready.html").replace(', "author": {"@type": "Person", "name": "Dana Writer"}', "")
        p = scan_html(page)
        self.assertEqual(res(p, 21), "info")
        self.assertIn("optional", next(c["evidence"] for c in p["checks"] if c["rule"] == 21))
        p = scan_one("page_faq_markup_not_visible.html")
        self.assertEqual(res(p, 21), "warn")
        self.assertIn("FAQ", next(c["evidence"] for c in p["checks"] if c["rule"] == 21))
        self.assertEqual(res(scan_one("page_thin.html", url="https://example.com/contact/"), 21), "info")

    def test_sections(self):
        self.assertEqual(res(scan_one("page_pronoun_sections.html", url="https://example.com/blog/email/"), 13), "warn")
        self.assertEqual(res(scan_one("page_generic_headings.html", url="https://example.com/blog/podcast/"), 13), "warn")

    def test_figures(self):
        p = scan_one("page_unsourced_figures.html", url="https://example.com/blog/video/")
        self.assertEqual(res(p, 11), "warn")
        self.assertEqual(p["metrics"]["figures"], 4)
        # no figures at all is not a to-do: how-tos, opinion pieces and definitions need none
        p = scan_one("page_no_figures_informational.html", url="https://example.com/blog/brief/")
        self.assertEqual(res(p, 11), "na")
        self.assertEqual(p["metrics"]["figures"], 0)

    def test_not_figures(self):
        blocks = [{"kind": "block", "text": "In 2026 we shipped Step 3 of v2.1 for the 2nd time.", "ext": 0}]
        self.assertEqual(gs.figure_sentences(blocks), [])
        blocks = [{"kind": "block", "text": "Teams grew 40% and saved $1,200.", "ext": 0}]
        self.assertEqual(len(gs.figure_sentences(blocks)), 1)

    def test_outline_and_thin(self):
        self.assertEqual(res(scan_one("page_two_h1_skipped_level.html", url="https://example.com/x/"), 14), "warn")
        # word count is a metric, not a warning; the agent judges "thin for its purpose?"
        p = scan_one("page_thin.html", url="https://example.com/contact/")
        self.assertEqual(res(p, 16), "pass")
        self.assertIn("thin for what the page is for", p["judgment_pack"]["thin_check"])
        self.assertEqual(res(p, 8), "info")
        self.assertIn("not a target", next(c["evidence"] for c in p["checks"] if c["rule"] == 8))
        self.assertEqual(geo_rank.page_status(p["checks"]), "Ready")

    def test_directive_parsing(self):
        self.assertIn("noindex", geo_scan.directives("googlebot: noindex"))
        self.assertNotIn("noindex", geo_scan.directives("otherbot: noindex"))
        self.assertIn("max-snippet:50", geo_scan.directives("max-snippet:50, nofollow"))


    def test_field_regressions(self):
        """Seen on real sites: template headings, <time>Updated ...</time>, quoted 'updated' dates, 'by:' bylines."""
        body = ("Content marketing analytics means tracking which articles bring readers, leads and revenue "
                "over time for every editorial team. ") * 30
        page = (
            "<!doctype html><html><head><title>Analytics guide | Example Co</title>"
            "<meta property='og:type' content='article'>"
            "<script type='application/ld+json'>{\"@type\": \"BlogPosting\", \"headline\": \"Analytics guide\", "
            "\"datePublished\": \"2026-03-05\", \"dateModified\": \"2026-11-28\", "
            "\"author\": {\"@type\": \"Person\", \"name\": \"Dana Writer\"}}</script></head><body>"
            "<h1>Analytics guide</h1><p>Curated by: Dana Writer</p><time>Updated November 28, 2026</time>"
            f"<p>{body}</p>"
            "<h2>Analytics reports explained</h2><p>Analytics reports show which articles bring readers and leads.</p>"
            "<h2>Choosing analytics tools</h2><p>Analytics tools differ in price, setup time and the reports they offer.</p>"
            "<p>The vendor's help page, updated 24 July 2026, lists the plans.</p>"
            "<section><h2>Related tags</h2><p>Analytics</p></section>"
            "<section><h2>Subscribe to receive notifications of new posts</h2><p>Email</p></section>"
            "</body></html>")
        url = "https://example.com/blog/analytics-guide/"
        routes = {"https://example.com/robots.txt": text("robots_good.txt"),
                  url: (200, {"content-type": "text/html"}, page.encode())}
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as fh:
            fh.write(url + "\n")
        try:
            p = geo_scan.run_scan("urls", fh.name, fetcher=FakeFetcher(routes), today=TODAY)["pages"][0]
        finally:
            os.unlink(fh.name)
        self.assertEqual(res(p, 18), "pass", p["checks"])
        self.assertEqual(res(p, 17), "pass")
        self.assertEqual(res(p, 13), "pass")
        self.assertNotIn("Related tags", p["judgment_pack"]["flagged_sections"])

# ====================================================================== site scan
def scan_site_routes():
    return {
        "https://example.com/robots.txt": text("Sitemap: https://example.com/sitemap_index.xml\nUser-agent: *\nDisallow: /private/\n"),
        "https://example.com/sitemap_index.xml": text("sitemap_index.xml", ctype="application/xml"),
        "https://example.com/sitemap-posts.xml": text("sitemap_posts.xml", ctype="application/xml"),
        "https://example.com/blog/analytics-guide/": html("page_ready.html"),
        "https://example.com/blog/old-post/": redirect("https://example.com/blog/step/"),
        "https://example.com/blog/step/": redirect("https://example.com/blog/analytics-guide/"),
        "https://example.com/blog/gone/": (404, {"content-type": "text/html"}, b"gone"),
    }


class ScanTests(unittest.TestCase):
    def test_sitemap_index_and_other_host(self):
        out = geo_scan.run_scan("site", "https://example.com", fetcher=FakeFetcher(scan_site_routes()), today=TODAY)
        urls = [p["url"] for p in out["pages"]]
        self.assertNotIn("https://other-host.com/blog/not-ours/", urls)
        self.assertEqual(len(urls), 3)
        old = next(p for p in out["pages"] if p["url"].endswith("/old-post/"))
        self.assertEqual(res(old, 7), "warn")
        gone = next(p for p in out["pages"] if p["url"].endswith("/gone/"))
        self.assertEqual(res(gone, 1), "fail")

    def test_cap(self):
        out = geo_scan.run_scan("site", "https://example.com", fetcher=FakeFetcher(scan_site_routes()), max_pages=1, today=TODAY)
        self.assertEqual(out["skipped_cap"], 2)

    def test_duplicates(self):
        routes = {"https://example.com/robots.txt": text("robots_good.txt"),
                  "https://example.com/a/": html("dup_a.html"), "https://example.com/b/": html("dup_b.html")}
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as fh:
            fh.write("https://example.com/a/\nhttps://example.com/b/\n")
        out = geo_scan.run_scan("urls", fh.name, fetcher=FakeFetcher(routes), today=TODAY)
        os.unlink(fh.name)
        self.assertEqual(len(out["duplicates"]), 1)
        self.assertTrue(all(res(p, 16) == "warn" for p in out["pages"]))

    def test_redirect_variants_checked_once(self):
        routes = {"https://example.com/robots.txt": text("robots_good.txt"),
                  "https://example.com/blog/analytics-guide": redirect("https://example.com/blog/analytics-guide/"),
                  "https://example.com/blog/analytics-guide/": html("page_ready.html")}
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as fh:
            fh.write("https://example.com/blog/analytics-guide\nhttps://example.com/blog/analytics-guide/\n")
        try:
            out = geo_scan.run_scan("urls", fh.name, fetcher=FakeFetcher(routes), today=TODAY)
        finally:
            os.unlink(fh.name)
        self.assertEqual(len(out["pages"]), 1)
        self.assertEqual(out["duplicates"], [])
        self.assertTrue(any("land on" in n for n in out["notes"]))

    def test_failures_recorded(self):
        routes = {"https://example.com/robots.txt": text("robots_good.txt"),
                  "https://example.com/timeout/": FetchError("Could not reach example.com: TimeoutError"),
                  "https://example.com/forbidden/": (403, {"content-type": "text/html"}, b"no"),
                  "https://example.com/file/": (200, {"content-type": "application/pdf"}, b"%PDF"),
                  "https://example.com/loop-a/": redirect("https://example.com/loop-b/"),
                  "https://example.com/loop-b/": redirect("https://example.com/loop-a/")}
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as fh:
            fh.write("\n".join(u for u in routes if "robots" not in u))
        out = geo_scan.run_scan("urls", fh.name, fetcher=FakeFetcher(routes), today=TODAY)
        os.unlink(fh.name)
        by = {p["url"].rsplit("/", 2)[-2]: p for p in out["pages"]}
        self.assertEqual(by["timeout"]["status"], "error")
        self.assertEqual(by["forbidden"]["status"], 403)
        self.assertEqual(res(by["file"], 1), "na")
        self.assertEqual(by["file"]["status"], "not_html")
        self.assertTrue(any("non-HTML" in n for n in out["notes"]))
        ranked = geo_rank.rank(out, {})
        self.assertNotIn("https://example.com/file/", [r["url"] for r in ranked["pages"]])
        self.assertEqual(ranked["bottom_line"]["ready"], 0)
        self.assertTrue(any("non-HTML" in n for n in ranked["notes"]))
        self.assertIn("Redirect loop", by["loop-a"]["checks"][0]["evidence"])

    def test_main_all_fail_exits_nonzero_one_line(self):
        routes = {"https://example.com/robots.txt": text("robots_good.txt"),
                  "https://example.com/x/": FetchError("Could not reach example.com: TimeoutError")}
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as fh:
            fh.write("https://example.com/x/\n")
        old = geo_scan.make_fetcher
        geo_scan.make_fetcher = lambda: FakeFetcher(routes)
        err = io.StringIO()
        try:
            with contextlib.redirect_stderr(err):
                code = geo_scan.main(["--urls", fh.name])
        finally:
            geo_scan.make_fetcher = old
            os.unlink(fh.name)
        self.assertEqual(code, 1)
        self.assertNotIn("Traceback", err.getvalue())
        self.assertEqual(len(err.getvalue().strip().splitlines()), 1)

    def test_bad_inputs(self):
        with self.assertRaises(ValueError) as cm:
            geo_scan.run_scan("gsc", os.path.join(FIX, "gsc_no_page.csv"), fetcher=FakeFetcher({}))
        self.assertIn("page", str(cm.exception))
        with self.assertRaises(ValueError):
            geo_scan.run_scan("urls", os.path.join(FIX, "empty.txt"), fetcher=FakeFetcher({}))
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as fh:
            fh.write("ftp://nope\n")
        with self.assertRaises(ValueError) as cm:
            geo_scan.run_scan("urls", fh.name, fetcher=FakeFetcher({}))
        self.assertIn("ftp://nope", str(cm.exception))
        os.unlink(fh.name)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(geo_scan.main(["--gsc", os.path.join(FIX, "gsc_no_page.csv")]), 2)
        self.assertNotIn("Traceback", err.getvalue())

    def test_gsc_ui_export_and_urls_csv(self):
        routes = {"https://example.com/robots.txt": text("robots_good.txt"),
                  "https://example.com/blog/analytics-guide/": html("page_ready.html"),
                  "https://example.com/blog/b/": html("page_thin.html")}
        out = geo_scan.run_scan("gsc", os.path.join(FIX, "gsc_ui_export.csv"), fetcher=FakeFetcher(routes), today=TODAY)
        self.assertEqual(out["pages"][0]["url"], "https://example.com/blog/analytics-guide/")
        out = geo_scan.run_scan("urls", os.path.join(FIX, "urls.csv"), fetcher=FakeFetcher(routes), today=TODAY)
        self.assertEqual(len(out["pages"]), 2)

    def test_text_mode(self):
        out = geo_scan.run_scan("text", os.path.join(FIX, "article.md"), today=TODAY)
        rules = {c["rule"] for c in out["pages"][0]["checks"]}
        self.assertEqual(rules, {11, 13, 14, 16})
        self.assertIn("skipped", out["notes"][0])

    def test_html_dir(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "a.html"), "w") as fh:
                fh.write(fx("page_ready.html"))
            out = geo_scan.run_scan("html-dir", d, today=TODAY)
        self.assertEqual(out["pages"][0]["url"], "https://example.com/blog/analytics-guide/")
        self.assertNotIn(1, {c["rule"] for c in out["pages"][0]["checks"]})


# ====================================================================== ranking
def fake_page(url, fails=(), warns=(), status=200, ptype="article", bots=()):
    checks = [gs.check(r, "fail", f"rule {r} failed") for r in fails] + [gs.check(r, "warn", f"rule {r} warned") for r in warns]
    checks.append(gs.check(14, "pass", "ok"))
    checks.append(gs.check(21, "info", "no structured data (not required)"))
    return {"url": url, "final_url": url, "status": status, "page_type": ptype, "checks": checks,
            "metrics": {"blocked_search_bots": list(bots)}, "judgment_pack": {"title": url}}


def site_doc(robots_name):
    return geo_site.run_site("https://example.com", FakeFetcher(site_routes(robots_name)), sample=1)


class RankTests(unittest.TestCase):
    def test_training_block_changes_nothing(self):
        pages = {"pages": [fake_page("https://example.com/a/", warns=(13,)), fake_page("https://example.com/b/")]}
        a = geo_rank.rank(json.loads(json.dumps(pages)), site_doc("robots_good.txt"))
        b = geo_rank.rank(json.loads(json.dumps(pages)), site_doc("robots_block_training_only.txt"))
        self.assertEqual([p["status"] for p in a["pages"]], [p["status"] for p in b["pages"]])
        self.assertEqual([(f["rule"], f["priority"]) for f in a["fixes"]], [(f["rule"], f["priority"]) for f in b["fixes"]])

    def test_llms_and_schema_never_fixes(self):
        out = geo_rank.rank({"pages": [fake_page("https://example.com/a/")]}, site_doc("robots_good.txt"))
        self.assertFalse(any(f["rule"] in (21, 25) for f in out["fixes"]))
        self.assertFalse(out["informational"]["llms_txt"]["present"])
        self.assertEqual(out["informational"]["schema_missing_pages"], 1)

    def test_impressions_order(self):
        pages = {"pages": [fake_page("https://example.com/blog/b/", fails=(8,)),
                           fake_page("https://example.com/blog/analytics-guide/", fails=(8,))]}
        rows = geo_rank.gsc_mod.read_rows(os.path.join(FIX, "gsc_with_page_column.csv"), need=("page", "impressions"))
        out = geo_rank.rank(pages, {}, rows)
        self.assertEqual(out["fixes"][0]["url"], "https://example.com/blog/analytics-guide/")
        self.assertEqual(out["weighting"], "Search Console impressions")

    def test_site_wide_first(self):
        pages = {"pages": [fake_page(f"https://example.com/p{i}/", fails=(8, 3), bots=("PerplexityBot",)) for i in range(3)]}
        out = geo_rank.rank(pages, site_doc("robots_block_search.txt"))
        self.assertEqual(out["fixes"][0]["scope"], "site")
        self.assertIn("PerplexityBot", out["fixes"][0]["what"])
        self.assertFalse(any(f["rule"] == 3 for f in out["fixes"]), "page rule 3 is folded into the site-wide item")
        self.assertEqual(out["pages"][0]["status"], "Blocked")

    def test_grouping(self):
        pages = {"pages": [fake_page(f"https://example.com/blog/p{i}/", warns=(17,)) for i in range(6)]}
        out = geo_rank.rank(pages, {})
        g = out["groups"][0]
        self.assertEqual((g["pages"], g["pattern"], len(g["examples"])), (6, "/blog/", 3))

    def test_status_rules(self):
        self.assertEqual(geo_rank.page_status([gs.check(8, "fail")]), "Blocked")
        self.assertEqual(geo_rank.page_status([gs.check(18, "fail")]), "Needs work")
        self.assertEqual(geo_rank.page_status([gs.check(13, "warn"), gs.check(14, "warn"), gs.check(16, "warn")]), "Needs work")
        self.assertEqual(geo_rank.page_status([gs.check(13, "warn"), gs.check(5, "info")]), "Ready")

    def test_inspection_rows(self):
        pages = {"pages": [fake_page("https://example.com/blog/analytics-guide/"), fake_page("https://example.com/blog/b/")]}
        out = geo_rank.rank(pages, {}, inspect=geo_rank.read_inspect(os.path.join(FIX, "inspect_rows.csv")))
        b = next(p for p in out["pages"] if p["url"].endswith("/b/"))
        self.assertEqual(b["status"], "Blocked")
        self.assertIn("not indexed", b["evidence"])

    def test_inspection_stale_redirect_is_warning(self):
        page = fake_page("https://example.com/blog/a")
        page["final_url"] = "https://example.com/blog/a/"
        geo_rank.apply_inspection(page, {"verdict": "PASS", "google_canonical": "https://example.com/blog/a",
                                         "coverage_state": "Submitted and indexed", "last_crawl": "2026-10-17T04:01:33Z"})
        c = [c for c in page["checks"] if c["rule"] == 1][-1]
        self.assertEqual(c["result"], "warn")
        self.assertIn("redirects", c["evidence"])

    def test_wording(self):
        pages = {"pages": [fake_page(f"https://example.com/blog/p{i}/", fails=(8,), warns=(11, 17)) for i in range(6)]}
        out = json.dumps(geo_rank.rank(pages, site_doc("robots_block_search.txt"))).lower()
        self.assertNotIn("will be cited", out)
        self.assertIsNone(re.search(r"\bfree\b", out))
        with open(os.path.join(SKILL, "SKILL.md"), encoding="utf-8") as fh:
            skill = fh.read().lower()
        self.assertNotIn("will be cited", skill.replace("never \"will be cited\"", ""))
        self.assertIsNone(re.search(r"\bfree\b", skill))

    def test_rank_cli_errors(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(geo_rank.main(["--pages", os.path.join(FIX, "empty.txt")]), 2)
            self.assertEqual(geo_rank.main(["--pages", os.path.join(FIX, "missing.json")]), 2)
        self.assertNotIn("Traceback", err.getvalue())


class PsiTests(unittest.TestCase):
    def test_summary_and_quota(self):
        sample = {"id": "https://example.com/", "loadingExperience": {"metrics": {
            "LARGEST_CONTENTFUL_PAINT_MS": {"percentile": 2100, "category": "FAST"}}},
            "lighthouseResult": {"categories": {"performance": {"score": 0.9}}, "audits": {}}}
        out = geo_psi.run(["https://example.com/"], runner=lambda u, **k: sample)
        self.assertEqual(out["results"][0]["field_lcp_ms"]["p75"], 2100)

        def boom(u, **k):
            raise geo_psi.pagespeed.PageSpeedError("PageSpeed's quota without a key is used up.")
        out = geo_psi.run(["https://a.example/", "https://b.example/"], runner=boom)
        self.assertEqual(len(out["errors"]), 1)
        self.assertIn("for today", out["errors"][0]["error"])
        self.assertNotIn("Wait a minute", out["errors"][0]["error"])
        out = geo_psi.run(["https://a.example/"], runner=boom, key="SECRETKEY123")
        self.assertEqual(out["errors"][0]["error"], geo_psi.KEYED_QUOTA_MESSAGE)
        self.assertNotIn("SECRETKEY123", json.dumps(out))
        seen = []
        with mock.patch.dict(os.environ, {"PAGESPEED_API_KEY": "ENVKEY456"}):
            out = geo_psi.run(["https://a.example/"], runner=lambda u, **k: seen.append(k["key"]) or boom(u))
        self.assertEqual(seen, ["ENVKEY456"])
        self.assertEqual(out["errors"][0]["error"], geo_psi.KEYED_QUOTA_MESSAGE)
        with mock.patch.dict(os.environ, {}, clear=True):
            geo_psi.run(["https://a.example/"], runner=lambda u, **k: seen.append(k["key"]) or boom(u))
        self.assertEqual(seen[-1], "")   # explicit "": pagespeed.run must not go reading .env itself


# ====================================================================== review regressions
class _FirstMatchFetcher(FakeFetcher):
    """Behaves like Python 3.9's urllib.robotparser, which applies the first matching rule."""

    def allowed(self, url):
        return False


def scan_urls(routes, urls, fetcher=None):
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as fh:
        fh.write("\n".join(urls) + "\n")
    try:
        return geo_scan.run_scan("urls", fh.name, fetcher=fetcher or FakeFetcher(routes), today=TODAY)
    finally:
        os.unlink(fh.name)


class RobotsRegressionTests(unittest.TestCase):
    def test_allow_list_is_not_a_blanket_block(self):
        url = "https://example.com/blog/analytics-guide/"
        routes = {"https://example.com/robots.txt": text("robots_allow_list.txt"), url: html("page_ready.html")}
        out = scan_urls(routes, [url])
        p = out["pages"][0]
        self.assertEqual(p["status"], "not_scanned_robots")
        self.assertEqual(res(p, 1), "na")
        self.assertIn("rule 3", ev(p, 1))
        self.assertEqual(res(p, 3), "pass")
        site = site_doc("robots_allow_list.txt")
        self.assertTrue(site["robots"]["blanket_disallow_all"])
        self.assertTrue(all(b["allowed"] for b in site["bots"] if b["role"] == "search"))
        ranked = geo_rank.rank(out, site)
        self.assertFalse(any(f["rule"] == 4 for f in ranked["fixes"]), ranked["fixes"])
        self.assertEqual(ranked["bottom_line"]["blocked"], 0)
        self.assertEqual(ranked["bottom_line"]["site_wide_blockers"], 0)
        self.assertEqual(ranked["pages"][0]["status"], "Not scanned")
        self.assertIn("allows every AI search bot by name", ranked["informational"]["robots_allow_list"])

    def test_robots_refused_page_still_blocked_when_a_search_bot_is(self):
        url = "https://example.com/blog/analytics-guide/"
        robots = "User-agent: *\nDisallow: /\n\nUser-agent: Googlebot\nAllow: /\n"
        routes = {"https://example.com/robots.txt": text(robots), url: html("page_ready.html")}
        p = scan_urls(routes, [url])["pages"][0]
        self.assertEqual(res(p, 1), "na", "a robots block is reported once, under rule 3")
        self.assertEqual(res(p, 3), "fail")
        self.assertEqual(geo_rank.page_status(p["checks"]), "Blocked")

    def test_longest_match_gates_the_crawl_on_any_python(self):
        url = "https://example.com/blog/post"
        routes = {"https://example.com/robots.txt": text("robots_longest_match.txt"), url: html("page_ready.html")}
        out = scan_urls(routes, [url], fetcher=_FirstMatchFetcher(routes))
        self.assertEqual(out["pages"][0]["status"], 200, out["pages"][0]["checks"])
        self.assertEqual(res(out["pages"][0], 3), "pass")

    def test_bom_is_ignored(self):
        rf = RobotsFile.parse(fx("robots_bom.txt"))
        self.assertFalse(rf.allowed("PerplexityBot", "https://example.com/a"))
        self.assertTrue(rf.blanket_disallow("*"))
        site = site_doc("robots_bom.txt")
        self.assertTrue(site["robots"]["blanket_disallow_all"])

    def test_one_cause_one_item(self):
        site = site_doc("robots_blanket.txt")
        pages = {"pages": [fake_page(f"https://example.com/p{i}/", fails=(3,),
                                     bots=("Googlebot", "Bingbot", "OAI-SearchBot", "Claude-SearchBot", "PerplexityBot"))
                           for i in range(3)]}
        out = geo_rank.rank(pages, site)
        site_items = [f for f in out["fixes"] if f["scope"] == "site"]
        self.assertEqual(len(site_items), 1, site_items)
        self.assertEqual(out["bottom_line"]["site_wide_blockers"], 1)
        for tok in ("Googlebot", "PerplexityBot", "OAI-SearchBot"):
            self.assertIn(tok, site_items[0]["what"])
        self.assertIn("every other crawler", site_items[0]["what"])

    def test_bots_sharing_one_named_group_are_one_item(self):
        robots = "User-agent: OAI-SearchBot\nUser-agent: PerplexityBot\nDisallow: /\n\nUser-agent: *\nAllow: /\n"
        routes = site_routes()
        routes["https://example.com/robots.txt"] = text(robots)
        site = geo_site.run_site("https://example.com", FakeFetcher(routes), sample=1)
        out = geo_rank.rank({"pages": [fake_page("https://example.com/a/")]}, site)
        site_items = [f for f in out["fixes"] if f["scope"] == "site"]
        self.assertEqual(len(site_items), 1, site_items)
        self.assertEqual(sorted(site_items[0]["bots"]), ["OAI-SearchBot", "PerplexityBot"])

    def test_checked_and_passed_counts_every_page(self):
        pages = {"pages": [fake_page("https://example.com/a/"),
                           {"url": "https://example.com/b/", "final_url": "https://example.com/b/",
                            "status": "not_scanned_robots", "page_type": "other", "metrics": {"blocked_search_bots": ["PerplexityBot"]},
                            "judgment_pack": {}, "checks": [gs.check(1, "na", "x"), gs.check(3, "fail", "robots.txt blocks PerplexityBot")]}]}
        pages["pages"][0]["checks"].append(gs.check(3, "pass", "all AI search bots allowed"))
        out = geo_rank.rank(pages, {})
        self.assertNotIn(gs.RULES[3][2], out["checked_and_passed"])


class HeaderTests(unittest.TestCase):
    def test_repeated_x_robots_tag_headers_are_joined(self):
        import http.server
        import threading

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/robots.txt":
                    body, ctype = b"User-agent: *\nAllow: /\n", "text/plain"
                else:
                    body, ctype = fx("page_ready.html").encode(), "text/html"
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                if self.path != "/robots.txt":
                    self.send_header("X-Robots-Tag", "noindex")
                    self.send_header("X-Robots-Tag", "nosnippet")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{srv.server_port}/blog/analytics-guide/"
            out = scan_urls({}, [url], fetcher=geo_scan.GeoFetcher(delay=0, timeout=5))
        finally:
            srv.shutdown()
            srv.server_close()
        p = out["pages"][0]
        self.assertEqual(res(p, 1), "fail", p["checks"])
        self.assertIn("noindex", ev(p, 1))
        self.assertEqual(res(p, 2), "fail")


class DateRegressionTests(unittest.TestCase):
    def test_related_posts_and_sidebar_dates_ignored(self):
        p = scan_one("page_date_related_sidebar.html")
        self.assertEqual(res(p, 18), "pass", ev(p, 18))

    def test_comment_dates_ignored(self):
        p = scan_one("page_date_comment.html")
        self.assertEqual(res(p, 18), "pass", ev(p, 18))
        self.assertNotIn("Great guide", " ".join(gs.extract(fx("page_date_comment.html"), "https://example.com/")["main_text"].split()))

    def test_only_first_time_counts_without_main(self):
        body = "Analytics guides help editorial teams measure what works across many articles. " * 40
        page = ("<html><head><title>Guide</title><meta property='og:type' content='article'></head><body>"
                "<h1>Guide</h1><p>By Dana Writer</p><time class='entry-date published' datetime='2026-10-02'>October 2, 2026</time>"
                f"<p>{body}</p><h3>More posts</h3><ul><li>Old post <time class='entry-date published' datetime='2023-01-01'>"
                "January 1, 2023</time></li></ul></body></html>")
        p = scan_html(page)
        self.assertEqual(res(p, 18), "pass", ev(p, 18))

    def test_real_mismatch_still_fails(self):
        self.assertEqual(res(scan_one("page_date_mismatch.html"), 18), "fail")


class InputAndOutputTests(unittest.TestCase):
    def test_one_bad_url_row_is_skipped(self):
        routes = {"https://example.com/robots.txt": text("robots_good.txt"),
                  "https://example.com/blog/analytics-guide/": html("page_ready.html"),
                  "https://example.com/blog/b/": html("page_thin.html")}
        out = geo_scan.run_scan("urls", os.path.join(FIX, "urls_one_bad_row.txt"), fetcher=FakeFetcher(routes), today=TODAY)
        self.assertEqual(len(out["pages"]), 2)
        self.assertTrue(any("1 row(s) skipped" in n and "not a url at all" in n for n in out["notes"]))
        out = geo_scan.run_scan("gsc", os.path.join(FIX, "gsc_bad_row_crlf.csv"), fetcher=FakeFetcher(routes), today=TODAY)
        self.assertEqual(out["pages"][0]["url"], "https://example.com/blog/analytics-guide/")
        self.assertEqual(len(out["pages"]), 2)
        self.assertTrue(any("skipped" in n for n in out["notes"]))

    def test_outputs_create_missing_folders(self):
        url = "https://example.com/blog/analytics-guide/"
        routes = {"https://example.com/robots.txt": text("robots_good.txt"), url: html("page_ready.html")}
        old = geo_scan.make_fetcher
        geo_scan.make_fetcher = lambda: FakeFetcher(routes)
        err = io.StringIO()
        with tempfile.TemporaryDirectory() as d:
            lst = os.path.join(d, "urls.txt")
            with open(lst, "w") as fh:
                fh.write(url + "\n")
            pages_out = os.path.join(d, "run", "deep", "pages.json")
            try:
                with contextlib.redirect_stderr(err):
                    code = geo_scan.main(["--urls", lst, "--today", "2026-12-03", "--out", pages_out,
                                          "--csv", os.path.join(d, "run2", "pages.csv")])
            finally:
                geo_scan.make_fetcher = old
            self.assertEqual(code, 0, err.getvalue())
            self.assertTrue(os.path.exists(pages_out))
            self.assertTrue(os.path.exists(os.path.join(d, "run2", "pages.csv")))
            ranked = os.path.join(d, "run3", "ranked.json")
            with contextlib.redirect_stderr(err):
                self.assertEqual(geo_rank.main(["--pages", pages_out, "--out", ranked, "--csv", os.path.join(d, "run4", "r.csv")]), 0)
            self.assertTrue(os.path.exists(ranked))
            old_site = geo_site.GeoFetcher
            geo_site.GeoFetcher = lambda *a, **k: FakeFetcher(site_routes())
            try:
                with contextlib.redirect_stderr(err):
                    self.assertEqual(geo_site.main(["--site", "https://example.com", "--sample", "1",
                                                    "--out", os.path.join(d, "run5", "site.json")]), 0)
            finally:
                geo_site.GeoFetcher = old_site
            self.assertTrue(os.path.exists(os.path.join(d, "run5", "site.json")))
            psi_out = os.path.join(d, "run6", "psi.json")
            old_run = geo_psi.pagespeed.run
            geo_psi.pagespeed.run = lambda u, **k: {"id": u, "loadingExperience": {}, "lighthouseResult": {}}
            try:
                with contextlib.redirect_stderr(err):
                    self.assertEqual(geo_psi.main(["--urls", lst, "--out", psi_out]), 0)
            finally:
                geo_psi.pagespeed.run = old_run
        self.assertNotIn("Traceback", err.getvalue())

    def test_wrong_json_for_rank_is_one_line(self):
        with tempfile.TemporaryDirectory() as d:
            for content in ({"top_fixes": [], "pages": [{"url": "x", "status": "Ready"}]}, [1, 2], {"bottom_line": {}}):
                path = os.path.join(d, "wrong.json")
                with open(path, "w") as fh:
                    json.dump(content, fh)
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    self.assertEqual(geo_rank.main(["--pages", path]), 2)
                self.assertNotIn("Traceback", err.getvalue())
                self.assertIn("not a geo_scan.py pages file", err.getvalue())


class ScoringTests(unittest.TestCase):
    def test_priority_is_linear_in_pages(self):
        def prio(k):
            pages = {"pages": [fake_page(f"https://example.com/blog/p{i}/", warns=(17,) if i < k else ()) for i in range(20)]}
            items = [f for f in geo_rank.rank(pages, {})["fixes"] if f["rule"] == 17]
            return sum(f["priority"] for f in items)
        self.assertAlmostEqual(prio(5) / prio(4), 5 / 4, places=2)

    def test_core_web_vitals_needs_every_metric_good(self):
        def page():
            return fake_page("https://example.com/a/")
        p = page()
        geo_rank.apply_psi(p, {"field_lcp_ms": {"p75": 2100, "rating": "FAST"}, "field_inp_ms": {"p75": 300, "rating": "AVERAGE"}})
        self.assertIn("need improvement on INP", p["checks"][-1]["evidence"])
        p = page()
        geo_rank.apply_psi(p, {"field_lcp_ms": {"p75": 2100, "rating": "FAST"}, "field_cls": {"p75": 0, "rating": "FAST"}})
        self.assertIn("pass", p["checks"][-1]["evidence"])
        p = page()
        geo_rank.apply_psi(p, {"field_lcp_ms": {"p75": 2100, "rating": "FAST"}, "origin_fallback": True})
        self.assertIn("site-wide data only", p["checks"][-1]["evidence"])

    def test_psi_origin_fallback_and_env_file(self):
        sample = {"id": "https://example.com/", "loadingExperience": {"origin_fallback": True, "metrics": {
            "LARGEST_CONTENTFUL_PAINT_MS": {"percentile": 2100, "category": "FAST"}}}, "lighthouseResult": {}}
        seen = {}

        def runner(u, **k):
            seen.update(k)
            return sample
        with tempfile.TemporaryDirectory() as d:
            env = os.path.join(d, ".env")
            with open(env, "w") as fh:
                fh.write("OTHER=1\nexport PAGESPEED_API_KEY=\"abc123\"\n")
            self.assertEqual(geo_psi.read_key(env), "abc123")
            with open(env, "w") as fh:
                fh.write("OTHER=1\n")
            self.assertEqual(geo_psi.read_key(env), "")
        out = geo_psi.run(["https://example.com/"], runner=runner, key="abc123")
        self.assertEqual(seen.get("key"), "abc123")
        self.assertTrue(out["results"][0]["origin_fallback"])
        self.assertNotIn("abc123", json.dumps(out))

        def quota(u, **k):
            raise geo_psi.pagespeed.PageSpeedError("PageSpeed's free quota without a key is used up.")
        out = geo_psi.run(["https://a.example/"], runner=quota)
        self.assertIsNone(re.search(r"\bfree\b", out["errors"][0]["error"], re.I))
        self.assertIn("--env-file", out["errors"][0]["error"])


class SignalTests(unittest.TestCase):
    def test_unclosed_tags_parse_fast(self):
        import time
        page = "<html><body><main>" + "<p>word word word" * 32000 + "</main></body></html>"
        start = time.monotonic()
        sig = gs.extract(page, "https://example.com/")
        self.assertLess(time.monotonic() - start, 3.0)
        self.assertEqual(sig["main_words"], 96000)

    def test_cjk_word_estimate(self):
        p = scan_one("page_cjk.html", url="https://example.com/guide/")
        self.assertGreater(p["metrics"]["main_words"], 1000)
        self.assertTrue(p["metrics"]["words_estimated"])
        self.assertEqual(res(p, 8), "pass")

    def test_sourced_regex(self):
        def sourced(t):
            return gs.figure_sentences([{"kind": "block", "text": t, "ext": 0}])[0]["sourced"]
        self.assertFalse(sourced("Plans start at $29 per Month for one seat."))
        self.assertTrue(sourced("Per Gartner, 50% of teams use it."))
        self.assertTrue(sourced("Teams grew 40%, per HubSpot."))

    def test_probe_wording(self):
        routes = site_routes()
        normal = fx("page_ready.html").encode()
        routes["https://example.com/"] = lambda ua: (200, {"content-type": "text/html"}, b"<html>x</html>") \
            if "PerplexityBot" in ua else (200, {"content-type": "text/html"}, normal)
        out = geo_site.run_site("https://example.com", FakeFetcher(routes), sample=1, probe=True,
                                fetcher_for=lambda ua: FakeFetcher(routes, user_agent=ua), sleep=lambda s: None)
        why = next(r["why"] for r in out["probe"]["requests"] if r["token"] == "PerplexityBot")
        self.assertIn("normal request", why)
        self.assertNotIn("browser", why)

    def test_render_uses_throwaway_profile(self):
        seen = {}

        class R:
            returncode, stdout = 0, "<html><body><main><p>rendered</p></main></body></html>"

        def runner(cmd, **kw):
            seen["cmd"] = cmd
            prof = next(c.split("=", 1)[1] for c in cmd if c.startswith("--user-data-dir="))
            seen["existed"] = os.path.isdir(prof)
            seen["prof"] = prof
            return R()
        self.assertIn("rendered", geo_scan.render_dom("/fake/chrome", "https://example.com/", runner=runner))
        for flag in ("--disable-background-networking", "--disable-component-update", "--disable-sync",
                     "--no-default-browser-check"):
            self.assertIn(flag, seen["cmd"])
        self.assertTrue(seen["existed"])
        self.assertFalse(os.path.exists(seen["prof"]))


if __name__ == "__main__":
    unittest.main()
