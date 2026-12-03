"""Regression tests for review findings: deep-ranking pages, non-English words, relative hub URLs,
filtered crawls, Search Console-only orphans, bad addresses, malformed hierarchy files, off-site
redirects, CSV URL lists, menus outside <nav>, and pages cut off at the size limit."""
import json
import unittest
from pathlib import Path

try:
    from . import helpers as H
except ImportError:
    import helpers as H

import audit_links
import cluster_queries
import crawl_site
import map_topics
import seed_topics
import tmg_common as C
from seokit.fetch import MAX_BYTES, Response
from seokit import parse_html

FIX = H.FIX
S = "https://ex.test"


def page(path, h1, paragraphs=(), links=(), inlinks=(), **extra):
    d = {"url": S + path, "status": 200, "title": h1, "h1": h1, "h2s": [], "indexable": True, "word_count": 100,
         "paragraphs": list(paragraphs), "uncrawlable": [],
         "out_links": [{"href": S + t, "anchor": a, "body": True, "rel": "", "image_no_alt": False} for t, a in links],
         "inlinks": [{"from": S + f, "anchor": a, "body": True} for f, a in inlinks]}
    d.update(extra)
    return d


def write_inputs(site, mp, hierarchy=None, raw_hierarchy=None):
    d = Path(H.tmpdir())
    (d / "site.json").write_text(json.dumps(site))
    (d / "map.json").write_text(json.dumps(mp))
    argv = ["--site", str(d / "site.json"), "--map", str(d / "map.json")]
    if hierarchy is not None or raw_hierarchy is not None:
        (d / "h.json").write_text(raw_hierarchy if raw_hierarchy is not None else json.dumps(hierarchy))
        argv += ["--hierarchy", str(d / "h.json")]
    return d, argv


def audit(site, mp, hierarchy=None):
    _, argv = write_inputs(site, mp, hierarchy)
    code, out, err = H.run_main(audit_links, argv)
    assert code == 0, err
    return json.loads(out)


class PlainFail:
    def assertPlainFail(self, code, err, contains=None):
        self.assertNotEqual(code, 0)
        self.assertNotIn("Traceback", err)
        self.assertEqual(len(err.strip().splitlines()), 1, err)
        if contains:
            self.assertIn(contains, err)


class DeepRankingPages(unittest.TestCase):
    """A home page shown at position 48-72 for unrelated searches must not merge them."""

    def run_cluster(self, *extra):
        code, out, err = H.run_main(cluster_queries, ["--gsc", str(FIX / "gsc_home_deep.csv"), "--quiet", *extra])
        self.assertEqual(code, 0, err)
        return json.loads(out)

    def test_four_separate_gaps_with_brand(self):
        d = self.run_cluster("--brand", "acme")
        topical = [c for c in d["clusters"] if not c["branded"]]
        self.assertEqual(len(topical), 4)
        self.assertEqual(sorted(c["lead"] for c in topical),
                         ["bounce rate benchmark", "cold email subject lines", "dkim selector lookup",
                          "email warm up schedule"])
        self.assertTrue(all(len(c["members"]) == 1 for c in topical))
        self.assertEqual(d["settings"]["max_share_position"], 20.0)

    def test_four_separate_without_brand(self):
        d = self.run_cluster()
        self.assertEqual(len(d["clusters"]), 5)
        self.assertTrue(all(len(c["members"]) == 1 for c in d["clusters"]))

    def test_setting_can_be_loosened(self):
        d = self.run_cluster("--max-share-position", "100")
        self.assertEqual(len(d["clusters"]), 1)

    def test_bad_setting(self):
        code, _, err = H.run_cli("cluster_queries.py", "--gsc", FIX / "gsc_home_deep.csv", "--max-share-position", "0")
        self.assertNotEqual(code, 0)
        self.assertNotIn("Traceback", err)


class NonEnglishWords(unittest.TestCase):
    def test_accented_and_cjk_words_kept(self):
        self.assertEqual(C.stem_key("café crème recette"), "café crème recette")
        self.assertEqual(C.stem_key("キーワード 検索"), "キーワード 検索")
        self.assertTrue(C.contains_phrase("la meilleure recette café crème", "café crème"))
        self.assertTrue(C.stem_phrase_in("Recette du café crème", "café crème"))

    def test_cluster_keeps_them_and_counts_symbol_only_queries(self):
        d = H.tmpdir()
        csv = H.write(f"{d}/u.csv", "query,page,clicks,impressions,position\n"
                                    "café crème recette,https://a.fr/c/,1,50,3\n"
                                    "café crème,https://a.fr/c/,1,40,3\n"
                                    "キーワード 検索,https://a.fr/k/,1,30,4\n"
                                    "🙂🙂,https://a.fr/,0,20,9\n")
        code, out, err = H.run_main(cluster_queries, ["--gsc", csv])
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(sorted(c["lead"] for c in data["clusters"]), ["café crème recette", "キーワード 検索"])
        self.assertEqual(data["counts"]["unsplit_queries"], 1)
        self.assertIn("1 queries could not be split into words and were left out", err)

    def test_seed_topics_counts_unsplit(self):
        out = seed_topics.build("café", ["café crème recette", "キーワード 検索", "???"])
        self.assertEqual(out["unique_ideas"], 2)
        self.assertEqual(out["unsplit_ideas"], 1)
        self.assertTrue(out["warnings"])


def hub_site():
    hub = page("/hub/", "Email deliverability", paragraphs=["All about deliverability."],
               links=[("/a/", "spf")], inlinks=[("/a/", "hub")])
    a = page("/a/", "Spf guide", links=[("/hub/", "hub")], inlinks=[("/hub/", "spf")])
    b = page("/b/", "Dkim guide", inlinks=[("/x/", "dkim")])
    return {"start": S + "/", "discovery": True, "skipped_cap": 0, "pages": [hub, a, b]}


def hub_map():
    return {"rows": [{"cluster_id": 1, "lead": "email deliverability", "page": S + "/hub/", "flags": {}},
                     {"cluster_id": 2, "lead": "spf guide", "page": S + "/a/", "flags": {}},
                     {"cluster_id": 3, "lead": "dkim guide", "page": S + "/b/", "flags": {}}]}


class RelativeHubUrl(unittest.TestCase):
    def test_hub_is_not_its_own_spoke(self):
        out = audit(hub_site(), hub_map(),
                    {"parents": [{"name": "Deliverability", "hub_url": "/hub/", "cluster_ids": [1, 2, 3]}]})
        entry = out["hub_spoke"][0]
        self.assertEqual(entry["spokes"], 2)
        self.assertEqual(entry["hub_url"], S + "/hub/")
        for key in ("spokes_missing_link_to_hub", "hub_missing_link_to_spoke"):
            for m in entry[key]:
                self.assertNotEqual(C.url_key(m["source"]), C.url_key(m["target"]))
        for c in out["link_candidates"]:
            if c.get("source") and c.get("target"):
                self.assertNotEqual(C.url_key(c["source"]), C.url_key(c["target"]))
        self.assertEqual(entry["counts"]["to_hub_missing"], 1)    # /b/ only
        self.assertEqual(entry["counts"]["from_hub_missing"], 1)  # hub -> /b/ only

    def test_quoted_ids_count(self):
        out = audit(hub_site(), hub_map(),
                    {"parents": [{"name": "Deliverability", "hub_url": "/hub/", "cluster_ids": ["1", "2", "3"]}]})
        self.assertEqual(out["hub_spoke"][0]["spokes"], 2)


class MalformedHierarchy(unittest.TestCase, PlainFail):
    CASES = [
        ('{"parents": [{"name": "A", "hub_url": null, "cluster_ids": 5}]}', "cluster_ids must be a list"),
        ('{"parents": ["oops"]}', "Parent 1"),
        ('{"parents": [{"name": "A", "hub_url": 7, "cluster_ids": [1]}]}', "hub_url"),
        ('{"parents": [{"name": "A", "cluster_ids": ["one"]}]}', "not a number"),
        ('{"parents": {"name": "A"}}', "needs"),
    ]

    def test_audit_links(self):
        for raw, msg in self.CASES:
            _, argv = write_inputs(hub_site(), hub_map(), raw_hierarchy=raw)
            code, _, err = H.run_main(audit_links, argv)
            self.assertPlainFail(code, err, msg)

    def test_audit_links_unknown_ids(self):
        _, argv = write_inputs(hub_site(), hub_map(), {"parents": [{"name": "A", "cluster_ids": [1, 99]}]})
        code, _, err = H.run_main(audit_links, argv)
        self.assertPlainFail(code, err, "not in map.json: 99")

    def test_map_topics(self):
        d = Path(H.tmpdir())
        code, _, err = H.run_main(crawl_site, ["--html-dir", str(FIX / "site_small"), "--site", "https://example.com",
                                               "--out", str(d / "site.json")])
        self.assertEqual(code, 0, err)
        code, _, err = H.run_main(cluster_queries, ["--gsc", str(FIX / "gsc_pairs.csv"), "--quiet",
                                                    "--out", str(d / "clusters.json")])
        self.assertEqual(code, 0, err)
        for raw, msg in self.CASES:
            (d / "h.json").write_text(raw)
            code, _, err = H.run_main(map_topics, ["--site", str(d / "site.json"), "--clusters", str(d / "clusters.json"),
                                                   "--hierarchy", str(d / "h.json"), "--quiet"])
            self.assertPlainFail(code, err, msg)
        (d / "h.json").write_text('{"parents": [{"name": "A", "hub_url": "/email-deliverability/", "cluster_ids": ["1"]}]}')
        code, out, err = H.run_main(map_topics, ["--site", str(d / "site.json"), "--clusters", str(d / "clusters.json"),
                                                 "--hierarchy", str(d / "h.json"), "--quiet"])
        self.assertEqual(code, 0, err)
        rows = {r["cluster_id"]: r for r in json.loads(out)["rows"]}
        self.assertEqual(rows[1]["parent"], "A")


class OrphanReliability(unittest.TestCase):
    def test_filtered_crawl_is_unreliable(self):
        site = dict(hub_site(), filters={"include": "^/blog/", "exclude": None})
        out = audit(site, hub_map())
        self.assertFalse(out["orphans"]["reliable"])
        self.assertIn("matching the filter", out["orphans"]["reason"])
        self.assertEqual(out["orphans"]["search_console_only"], [])

    def test_truncated_page_mentioned(self):
        site = hub_site()
        site["pages"][0]["truncated"] = True
        out = audit(site, hub_map())
        self.assertFalse(out["orphans"]["reliable"])
        self.assertIn("5 MB", out["orphans"]["reason"])

    def test_search_console_only_orphans(self):
        mp = hub_map()
        mp["rows"].append({"cluster_id": 4, "lead": "bimi", "page": S + "/bimi/", "impressions": 80,
                           "flags": {"page_not_crawled": True}})
        mp["rows"].append({"cluster_id": 5, "lead": "other", "page": "https://other.test/x/",
                           "flags": {"page_not_crawled": True}})
        out = audit(hub_site(), mp)
        sco = out["orphans"]["search_console_only"]
        self.assertEqual([x["url"] for x in sco], [S + "/bimi/"])
        self.assertIn("not in the sitemap", sco[0]["reason"])
        self.assertEqual(out["summary"]["search_console_only"], 1)
        capped = audit(dict(hub_site(), skipped_cap=3), mp)
        self.assertEqual(capped["orphans"]["search_console_only"], [])


class BadAddresses(unittest.TestCase, PlainFail):
    def test_space_in_site(self):
        code, _, err = H.run_cli("crawl_site.py", "--site", "my site.com")
        self.assertPlainFail(code, err, "Not a web address")

    def test_urls_file_with_no_address(self):
        d = H.tmpdir()
        code, _, err = H.run_cli("crawl_site.py", "--urls", H.write(f"{d}/u.txt", "not a url\n"))
        self.assertPlainFail(code, err, "holds a web address")

    def test_bad_include_pattern(self):
        code, _, err = H.run_cli("crawl_site.py", "--site", "https://example.com", "--include", "(")
        self.assertPlainFail(code, err, "not a valid pattern")

    def test_clean_url(self):
        self.assertEqual(C.clean_url("https://a.com/my page/"), "https://a.com/my%20page/")
        self.assertEqual(C.url_key("https://a.com/my page/"), C.url_key("https://a.com/my%20page/"))
        with self.assertRaises(Exception):
            C.clean_url("https://bad\x01host.com/")

    def test_link_with_space_does_not_stop_crawl(self):
        files = H.site_files()
        files["/"] = files["/"].replace(b"</body>", b'<p><a href="/my page/">odd</a></p></body>')
        code, out, err = H.run_main(crawl_site, ["--site", "https://example.com", "--quiet", "--delay", "0"],
                                    fetcher=H.StubFetcher(files=files))
        self.assertEqual(code, 0, err)
        self.assertNotIn("Traceback", err)


class OffSiteRedirect(unittest.TestCase, PlainFail):
    def test_start_redirects_to_other_domain(self):
        class Moved(H.StubFetcher):
            def _raw(self, url, method="GET"):
                if url.startswith("https://example.com") and url.rstrip("/").endswith("example.com"):
                    return Response(url, url, 301, {"location": "https://newbrand.test/"}, b"")
                if "newbrand.test" in url and not url.endswith("robots.txt"):
                    return Response(url, url, 200, {"content-type": "text/html"}, b"<html><title>x</title></html>")
                return super()._raw(url, method)
        code, _, err = H.run_main(crawl_site, ["--site", "https://example.com", "--quiet"], fetcher=Moved())
        self.assertPlainFail(code, err, "redirects to https://newbrand.test/")
        self.assertIn("--site https://newbrand.test/", err)


class CsvUrlList(unittest.TestCase):
    def test_first_address_per_line(self):
        lines = ['Address,Status Code', '"https://a.com/c/",200', 'https://a.com/d/', 'see https://a.com/e/ here']
        self.assertEqual(crawl_site.urls_from_lines(lines), ["https://a.com/c/", "https://a.com/d/", "https://a.com/e/"])

    def test_csv_export_crawls(self):
        d = H.tmpdir()
        f = H.write(f"{d}/u.csv", 'Address,Status Code\n"https://example.com/spf-guide/",200\n'
                                  '"https://example.com/dkim-setup/",200\n')
        code, out, err = H.run_main(crawl_site, ["--urls", f, "--quiet"], fetcher=H.StubFetcher())
        self.assertEqual(code, 0, err)
        self.assertEqual(len(json.loads(out)["pages"]), 2)


class MenusOutsideNav(unittest.TestCase):
    HTML = """<html><body class="right-sidebar"><div class="site-content has-sidebar">
      <div class="main-menu"><ul><li><a href="/a/">Alpha</a></li><li><a href="/b/">Beta</a></li></ul></div>
      <ul role="navigation"><li><a href="/c/">Gamma</a></li></ul>
      <article><p>Read the <a href="/a/">alpha guide</a> first.</p><p>Then <a href="/d/">delta</a>.</p></article>
      <div class="breadcrumbs"><a href="/">Home</a></div>
    </div></body></html>"""

    def test_menu_links_are_not_body_links(self):
        p = parse_html(self.HTML, S + "/x/")
        rec = crawl_site.page_record(p, self.HTML, 0, 200)
        body = {(C.path_of(l["href"]), l["anchor"]): l["body"] for l in rec["out_links"]}
        self.assertFalse(body[("/a/", "Alpha")])
        self.assertFalse(body[("/b/", "Beta")])
        self.assertFalse(body[("/c/", "Gamma")])
        self.assertFalse(body[("/", "Home")])
        self.assertTrue(body[("/a/", "alpha guide")])
        self.assertTrue(body[("/d/", "delta")])
        self.assertNotIn("Alpha", rec["paragraphs"])
        self.assertIn("Read the alpha guide first.", rec["paragraphs"])


class TruncatedPages(unittest.TestCase):
    def test_flag_carried_into_page_record(self):
        files = H.site_files()
        big = files["/"].replace(b"</body>", b"<!--" + b"x" * MAX_BYTES + b"--></body>")
        files["/"] = big

        class Cut(H.StubFetcher):
            def _raw(self, url, method="GET"):
                r = super()._raw(url, method)
                r.body = r.body[:MAX_BYTES]
                return r
        code, out, err = H.run_main(crawl_site, ["--site", "https://example.com", "--delay", "0"],
                                    fetcher=Cut(files=files))
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data["truncated_pages"], ["https://example.com/"])
        self.assertIn("5 MB", err)
        self.assertEqual(data["filters"], {"include": None, "exclude": None})


if __name__ == "__main__":
    unittest.main()
