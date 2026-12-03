"""Expected failures: non-zero exit, one plain line on stderr, never a traceback."""
import json
import unittest
from pathlib import Path

try:
    from . import helpers as H
except ImportError:
    import helpers as H

import crawl_site

FIX = H.FIX


class Failures(unittest.TestCase):
    def assertPlainFail(self, code, err, contains=None):
        self.assertNotEqual(code, 0)
        self.assertNotIn("Traceback", err)
        self.assertEqual(len(err.strip().splitlines()), 1, err)
        if contains:
            self.assertIn(contains, err)

    def test_empty_csv(self):
        d = H.tmpdir()
        code, _, err = H.run_cli("cluster_queries.py", "--gsc", H.write(f"{d}/e.csv", ""))
        self.assertPlainFail(code, err, "empty")

    def test_missing_impressions_names_columns(self):
        d = H.tmpdir()
        code, _, err = H.run_cli("cluster_queries.py", "--gsc", H.write(f"{d}/m.csv", "query,clicks\nseo,3\n"))
        self.assertPlainFail(code, err, "impressions")
        self.assertIn("Columns found: clicks, query", err)

    def test_non_numeric_clicks(self):
        d = H.tmpdir()
        code, _, err = H.run_cli("cluster_queries.py", "--gsc",
                                 H.write(f"{d}/n.csv", "query,clicks,impressions\nseo,lots,30\n"))
        self.assertPlainFail(code, err, "not a number")

    def test_malformed_serp_json(self):
        d = H.tmpdir()
        code, _, err = H.run_cli("cluster_queries.py", "--gsc", FIX / "gsc_queries_only.csv",
                                 "--serp-json", H.write(f"{d}/s.json", "{not json"))
        self.assertPlainFail(code, err, "not valid JSON")

    def test_non_html_start(self):
        code, _, err = H.run_main(crawl_site, ["--site", "https://example.com"],
                                  fetcher=H.StubFetcher(content_type="application/pdf"))
        self.assertPlainFail(code, err, "not an HTML page")

    def test_site_403(self):
        code, _, err = H.run_main(crawl_site, ["--site", "https://example.com"], fetcher=H.StubFetcher(status={"/": 403}))
        self.assertPlainFail(code, err, "403")

    def test_robots_disallow_all(self):
        code, _, err = H.run_main(crawl_site, ["--site", "https://example.com"],
                                  fetcher=H.StubFetcher(robots="User-agent: *\nDisallow: /\n"))
        self.assertPlainFail(code, err, "robots.txt")

    def test_urls_file_empty(self):
        d = H.tmpdir()
        code, _, err = H.run_cli("crawl_site.py", "--urls", H.write(f"{d}/u.txt", "\n# nothing\n"))
        self.assertPlainFail(code, err, "empty")

    def test_html_dir_empty(self):
        code, _, err = H.run_cli("crawl_site.py", "--html-dir", H.tmpdir(), "--site", "https://example.com")
        self.assertPlainFail(code, err, "No .html files")

    def _site_and_clusters(self, d, host="example.com"):
        site = {"start": f"https://{host}/", "discovery": True, "skipped_cap": 0, "pages": [
            {"url": f"https://{host}/a/", "title": "A", "h1": "A", "h2s": [], "indexable": True, "word_count": 1,
             "paragraphs": [], "out_links": [], "uncrawlable": [], "inlinks": []}]}
        clusters = {"site_host": "example.com", "clusters": [
            {"id": 1, "lead": "a", "branded": False, "intent": "unclear", "totals": {"impressions": 10}, "urls": [],
             "members": []}]}
        Path(d, "site.json").write_text(json.dumps(site))
        Path(d, "clusters.json").write_text(json.dumps(clusters))

    def test_host_mismatch(self):
        d = H.tmpdir()
        self._site_and_clusters(d, host="other.test")
        code, _, err = H.run_cli("map_topics.py", "--site", f"{d}/site.json", "--clusters", f"{d}/clusters.json")
        self.assertPlainFail(code, err, "same site")

    def test_hierarchy_unknown_cluster(self):
        d = H.tmpdir()
        self._site_and_clusters(d)
        H.write(f"{d}/h.json", json.dumps({"parents": [{"name": "X", "hub_url": None, "cluster_ids": [1, 99]}]}))
        code, _, err = H.run_cli("map_topics.py", "--site", f"{d}/site.json", "--clusters", f"{d}/clusters.json",
                                 "--hierarchy", f"{d}/h.json")
        self.assertPlainFail(code, err, "99")

    def test_before_after_identical(self):
        d = H.tmpdir()
        H.write(f"{d}/c.json", json.dumps({"clusters": [{"id": 1, "lead": "spf record", "members": [],
                                                         "totals": {"impressions": 1}}]}))
        code, _, err = H.run_cli("compare_exports.py", "--before", FIX / "gsc_before.csv",
                                 "--after", FIX / "gsc_before.csv", "--clusters", f"{d}/c.json")
        self.assertPlainFail(code, err, "identical")

    def test_seed_ideas_empty(self):
        d = H.tmpdir()
        code, _, err = H.run_cli("seed_topics.py", "--seed", "x", "--ideas", H.write(f"{d}/i.txt", "\n"))
        self.assertPlainFail(code, err, "empty")

    def test_help_works_everywhere(self):
        for s in ("crawl_site.py", "cluster_queries.py", "map_topics.py", "audit_links.py", "compare_exports.py",
                  "seed_topics.py", "tmg_common.py"):
            code, out, _ = H.run_cli(s, "--help")
            self.assertEqual(code, 0, s)
            self.assertIn("usage", out.lower())


if __name__ == "__main__":
    unittest.main()
