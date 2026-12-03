"""Regressions for review findings: bad URL lines, menus, MCP output, version years, intent words,
hand-written file shapes, quote checks, stale years, loose text and repeated headers."""
import datetime as dt
import http.client
import io
import json
import os
import sys
import unittest
from contextlib import redirect_stderr

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from helpers import cli, fx, load, tmpdir, write  # noqa: E402
from stubfetch import StubFetcher  # noqa: E402
import audit_pages as ap  # noqa: E402
import build_report as br  # noqa: E402
import check_subqueries as cs  # noqa: E402
import fanout_common as fc  # noqa: E402
import plan_targets as pt  # noqa: E402
import score_coverage as sc  # noqa: E402
from seokit.fetch import FetchError  # noqa: E402

TODAY = dt.date(2026, 12, 3)
FILL = " ".join(["This sentence is plain filler text about the subject at hand."] * 4)
GOOD = f"""<html><head><title>Guide</title><link rel="canonical" href="https://example.com/a/"></head>
<body><main><h1>Guide</h1><p>{FILL}</p></main></body></html>"""


# --- 1. one bad line in a URL list ---------------------------------------------------------

class FakeResp:
    def __init__(self, headers, body=b"<html><body><p>hi</p></body></html>", status=200):
        self.status, self.headers, self._body = status, headers, body

    def read(self, n=-1):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeOpener:
    def __init__(self, resp=None, exc=None):
        self.resp, self.exc = resp, exc

    def open(self, req, *a, **k):
        if self.exc:
            raise self.exc
        return self.resp


class BadUrlLines(unittest.TestCase):
    def test_bad_lines_do_not_stop_the_good_ones(self):
        good1, good2 = "https://example.com/a/", "https://example.com/b/"
        stub = StubFetcher({good1: {"body": GOOD}, good2: {"body": GOOD}})
        out = ap.audit([good1, "not a url", "https://ja.wikipedia.org/wiki/検索エンジン最適化", good2], stub, TODAY)
        self.assertEqual([p["url"] for p in out["pages"]], [good1, good2])
        bad = {e["url"] for e in out["errors"]}
        self.assertIn("not a url", bad)
        self.assertIn("https://ja.wikipedia.org/wiki/検索エンジン最適化", bad)

    def test_safe_url_encodes_and_rejects(self):
        self.assertEqual(fc.safe_url("https://ja.wikipedia.org/wiki/検索"),
                         "https://ja.wikipedia.org/wiki/%E6%A4%9C%E7%B4%A2")
        self.assertTrue(fc.safe_url("https://bücher.de/x").startswith("https://xn--bcher-kva.de/"))
        for bad in ("not a url", "https://exa mple.com/", "ftp://example.com/x", "https://exa\x01mple.com/"):
            with self.assertRaises(FetchError, msg=bad):
                fc.safe_url(bad)

    def test_safe_fetcher_turns_invalid_url_into_fetch_error(self):
        f = fc.SafeFetcher(delay=0, respect_robots=False)
        f._opener = fc._JoinHeadersOpener(FakeOpener(exc=http.client.InvalidURL("bad")))
        with self.assertRaises(FetchError):
            f.get("https://example.com/a/")
        with self.assertRaises(FetchError):
            f.get("not a url")

    def test_cli_bad_list_writes_pages_json(self):
        d = tmpdir()
        urls = write(d, "u.txt", "not a url\n")
        txt = os.path.join(d, "pasted")
        os.mkdir(txt)
        write(txt, "a.txt", "URL: https://example.com/a/\n# Guide\n" + FILL)
        r = cli("audit_pages.py", "--urls", urls, "--text-dir", txt, "--out", f"{d}/p.json")
        self.assertEqual(r.returncode, 0, r.stderr)
        out = load(f"{d}/p.json")
        self.assertEqual(out["errors"][0]["url"], "not a url")

    def test_plan_targets_page_list_with_bad_line(self):
        good = "https://example.com/a/"
        stub = StubFetcher({good: {"body": GOOD}})
        index, problems = pt.page_index_from_urls([good, "not a url"], stub)
        self.assertEqual([p["url"] for p in index], [good])
        self.assertEqual(problems[0]["url"], "not a url")


class RepeatedHeaders(unittest.TestCase):
    def test_two_x_robots_tag_headers_are_both_kept(self):
        msg = http.client.HTTPMessage()
        msg["Content-Type"] = "text/html"
        msg["X-Robots-Tag"] = "googlebot: noindex"
        msg["X-Robots-Tag"] = "otherbot: nofollow"
        f = fc.SafeFetcher(delay=0, respect_robots=False)
        f._opener = fc._JoinHeadersOpener(FakeOpener(resp=FakeResp(msg)))
        r = f.get("https://example.com/a/")
        self.assertIn("googlebot: noindex", r.headers["x-robots-tag"])
        self.assertIn("noindex", ap.robots_directives("", r.headers))


# --- 2. mega-menu headings -------------------------------------------------------------------

class MegaMenu(unittest.TestCase):
    def test_more_than_thirty_nav_headings(self):
        menu = "".join(f"<h4>Menu item {i}</h4>" for i in range(35))
        html = (f"<html><head><title>Plans</title><link rel='canonical' href='https://example.com/m/'></head><body>"
                f"<nav>{menu}</nav><main><h1>Plans</h1><p>{FILL}</p><h2>Pricing</h2><p>{FILL}</p>"
                f"<h2>Setup</h2><p>{FILL}</p></main></body></html>")
        p = ap.audit(["https://example.com/m/"], StubFetcher({"https://example.com/m/": {"body": html}}), TODAY)["pages"][0]
        self.assertEqual([s["heading"] for s in p["sections"]], ["Plans", "Pricing", "Setup"])
        self.assertNotIn("Menu item 3", p["headings"])


# --- 3. MCP output and broken CSV rows ------------------------------------------------------

class SearchConsoleInput(unittest.TestCase):
    def test_default_tsv_with_meta_line(self):
        d = tmpdir()
        t = write(d, "r.tsv", '# meta {"hasMore": false}\nquery\tpage\tclicks\timpressions\tctr\tposition\n'
                              "seo tools\thttps://example.com/a/\t3\t120\t0.025\t7.1\n")
        r = cli("save_gsc_rows.py", "--json", t, "--out", f"{d}/g.csv")
        self.assertEqual(r.returncode, 0, r.stderr)
        rows, _ = fc.read_gsc(f"{d}/g.csv")
        self.assertEqual((rows[0]["query"], rows[0]["page"], rows[0]["impressions"]),
                         ("seo tools", "https://example.com/a/", 120))

    def test_swapped_keys_are_detected(self):
        d = tmpdir()
        j = write(d, "r.json", json.dumps({"meta": {}, "rows": [
            {"keys": ["https://example.com/page-a", "seo tools"], "clicks": 1, "impressions": 50}]}))
        r = cli("save_gsc_rows.py", "--json", j, "--out", f"{d}/g.csv")
        self.assertEqual(r.returncode, 0, r.stderr)
        rows, _ = fc.read_gsc(f"{d}/g.csv")
        self.assertEqual(rows[0]["query"], "seo tools")
        self.assertEqual(rows[0]["page"], "https://example.com/page-a")

    def test_dims_flag(self):
        d = tmpdir()
        j = write(d, "r.json", json.dumps({"rows": [{"keys": ["page-a", "seo tools"], "impressions": 5}]}))
        r = cli("save_gsc_rows.py", "--json", j, "--dims", "page,query", "--out", f"{d}/g.csv")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(fc.read_gsc(f"{d}/g.csv")[0][0]["query"], "seo tools")

    def test_urls_in_query_column_fail_plainly(self):
        d = tmpdir()
        c = write(d, "g.csv", "query,page,impressions\nhttps://example.com/a/,seo tools,10\n")
        r = cli("save_gsc_rows.py", "--json", c, "--out", f"{d}/o.csv")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(len(r.stderr.strip().splitlines()), 1)
        self.assertIn("swapped", r.stderr)

    def test_broken_row_is_skipped_and_reported(self):
        d = tmpdir()
        c = write(d, "g.csv", 'query,page,clicks,impressions\nseo tools,https://x/a,1,40\n"broken,quote,https://x,2\n')
        err = io.StringIO()
        with redirect_stderr(err):
            rows, skipped = fc.read_gsc(c)
        self.assertEqual(skipped, 1)
        self.assertEqual([r["query"] for r in rows], ["seo tools"])
        self.assertIn("skipped 1", err.getvalue())

    def test_semicolon_export_uses_european_numbers(self):
        d = tmpdir()
        c = write(d, "g.csv", "Top queries;Clicks;Impressions;CTR;Position\nseo tools;12;1.234;1,5%;4,2\n")
        rows, _ = fc.read_gsc(c)
        self.assertEqual(rows[0]["impressions"], 1234)
        self.assertAlmostEqual(rows[0]["ctr"], 0.015)
        self.assertAlmostEqual(rows[0]["position"], 4.2)


# --- 4. version years ------------------------------------------------------------------------

class VersionYears(unittest.TestCase):
    def test_year_from_parent_query_is_kept(self):
        self.assertFalse(pt.is_fresh("excel 2016 shortcuts", "informational", [], 2026))
        self.assertEqual(cs.fix_year("excel 2016 shortcut list pdf", True, 2026, "excel 2016 shortcuts"),
                         ("excel 2016 shortcut list pdf", None))
        new, _ = cs.fix_year("windows 2000 printer drivers", True, 2026, "windows 2000 printer drivers")
        self.assertEqual(new, "windows 2000 printer drivers")

    def test_recent_year_still_counts(self):
        self.assertTrue(pt.is_fresh("crm software 2025", "informational", [], 2026))


# --- 5. intent words -------------------------------------------------------------------------

class IntentWords(unittest.TestCase):
    def test_sales_and_order_topics_are_not_transactional(self):
        for q in ("sales enablement content", "b2b sales funnel", "order of operations"):
            self.assertNotEqual(pt.classify(q, [])[0], "transactional", q)
            self.assertNotIn("transactional", pt.classify(q, [])[1], q)

    def test_new_york_is_not_fresh(self):
        i, c = pt.classify("new york content agencies", [])
        self.assertFalse(pt.is_fresh("new york content agencies", i, c, 2026))
        self.assertTrue(pt.is_fresh("what's new in notion", "informational", [], 2026))

    def test_deal_phrases_still_transactional(self):
        for q in ("is acme on sale", "acme black friday sale", "acme sale price"):
            self.assertEqual(pt.classify(q, [])[0], "transactional", q)

    def test_sales_is_not_filler(self):
        self.assertFalse(cs.is_rewording("sales enablement content", "enablement content"))
        self.assertTrue(cs.is_rewording("acme black friday sale", "acme black friday"))


# --- 6. hand-written file shapes -------------------------------------------------------------

def _judged(d, cells):
    return write(d, "j.json", json.dumps({"cells": cells}))


class FileShapes(unittest.TestCase):
    def test_string_evidence_and_fix_are_accepted(self):
        d = tmpdir()
        cells = br.load_judged(_judged(d, [{"subquery_id": "t1-s1", "page": "u", "status": "answered",
                                            "evidence": "a quote", "fix": "add pricing"}]))
        self.assertEqual(cells[0]["evidence"], {"excerpt": "a quote"})
        self.assertEqual(cells[0]["fix"], {"suggested_heading": "add pricing"})

    def test_bad_cell_shapes_give_one_line(self):
        d = tmpdir()
        for cells in (["not a cell"], [{"subquery_id": "t1-s1", "status": "missing", "evidence": 5}],
                      [{"subquery_id": "t1-s1", "status": "missing", "fix": [1]}]):
            r = cli("build_report.py", "--targets", fx("targets_small.json"), "--subqueries", fx("subqueries_small.json"),
                    "--pages", fx("pages_small.json"), "--judged", _judged(d, cells))
            self.assertNotEqual(r.returncode, 0)
            self.assertEqual(len(r.stderr.strip().splitlines()), 1, r.stderr)
            self.assertNotIn("Traceback", r.stderr)

    def test_bad_subquery_items(self):
        t = {"targets": [{"query": "seo tools", "allowed_types": fc.TYPES}]}
        for subs in ([42], "oops"):
            with self.assertRaises(fc.SkillError):
                cs.run(t, {"targets": [{"query": "seo tools", "subqueries": subs}]}, 8, 12, 0.8, TODAY)

    def test_target_without_query(self):
        with self.assertRaises(fc.SkillError):
            cs.run({"targets": [{"top_page": "x"}]}, {"targets": [{"query": "a", "subqueries": ["b"]}]},
                   8, 12, 0.8, TODAY)

    def test_section_without_text(self):
        subq = {"targets": [{"id": "t1", "query": "seo tools", "top_page": "https://example.com/a/",
                             "subqueries": [{"id": "t1-s1", "text": "seo tools pricing", "type": "implicit need",
                                             "source": "generated"}]}]}
        pages = {"pages": [{"url": "https://example.com/a/", "sections": [{"heading": "Intro"}]}]}
        out = sc.run(subq, pages, 0.6, 0.3, 40, None)
        self.assertEqual(out["cells"][0]["candidate"], "missing?")


# --- 7. quotes must come from the page -------------------------------------------------------

class QuoteCheck(unittest.TestCase):
    PAGE = {"url": "https://example.com/a/", "sections": [
        {"heading": "Cost", "text": "Plans start at twelve dollars.\nThe team plan adds shared folders and more seats."}]}

    def test_copied_quote_passes(self):
        self.assertIsNone(br.excerpt_problem("plans start at  twelve dollars. The team plan ...", self.PAGE))

    def test_invented_quote_fails(self):
        self.assertEqual(br.excerpt_problem("Plans start at ten dollars.", self.PAGE), "excerpt not found on the page")

    def test_long_quote_fails(self):
        self.assertIn("over 40 words", br.excerpt_problem(" ".join(["word"] * 41), self.PAGE))

    def test_report_demotes_invented_quote(self):
        d = tmpdir()
        judged = load(fx("judged.json"))
        for c in judged["cells"]:
            if c["subquery_id"] == "t1-s8":
                c["evidence"]["excerpt"] = "A paraphrase that is nowhere on the page."
        r = cli("build_report.py", "--targets", fx("targets_small.json"), "--subqueries", fx("subqueries_small.json"),
                "--pages", fx("pages_small.json"), "--judged", write(d, "j.json", json.dumps(judged)),
                "--out-json", f"{d}/r.json")
        self.assertEqual(r.returncode, 0, r.stderr)
        demoted = {x["subquery_id"]: x for x in load(f"{d}/r.json")["demoted"]}
        self.assertEqual(demoted["t1-s8"]["reason"], "excerpt not found on the page")


# --- 8. stale year, loose text, plain blocker words ------------------------------------------

class PageDetails(unittest.TestCase):
    def test_forecast_year_does_not_hide_old_title(self):
        y = TODAY.year
        html = (f"<html><head><title>Email stats {y - 2}</title><link rel='canonical' href='https://example.com/s/'>"
                f"</head><body><main><h1>Email stats {y - 2}</h1><p>Spend will double by {y + 4}. {FILL}</p>"
                "</main></body></html>")
        p = ap.audit(["https://example.com/s/"], StubFetcher({"https://example.com/s/": {"body": html}}), TODAY,
                     fresh_pages={"https://example.com/s/"})["pages"][0]
        self.assertEqual(p["latest_year"], y - 2)
        self.assertTrue(p["stale_year"])

    def test_text_straight_inside_divs_is_kept(self):
        html = ("<html><head><title>T</title><link rel='canonical' href='https://example.com/d/'></head><body>"
                f"<div class='wrap'>Lead-in text sits here. {FILL}<div class='box'><span>Inner</span> text "
                f"too.</div>Tail text after the box.</div></body></html>")
        p = ap.audit(["https://example.com/d/"], StubFetcher({"https://example.com/d/": {"body": html}}), TODAY)["pages"][0]
        body = " ".join(s["text"] for s in p["sections"])
        self.assertIn("Lead-in text", body)
        self.assertIn("Inner text too.", body)
        self.assertIn("Tail text", body)
        self.assertGreater(p["words"], 40)

    def test_error_page_blocker_in_plain_words(self):
        p = ap.audit(["https://example.com/x/"], StubFetcher({"https://example.com/x/": {"status": 404, "body": ""}}),
                     TODAY)["pages"][0]
        self.assertIn("page not found", p["blockers"][0])


if __name__ == "__main__":
    unittest.main()
