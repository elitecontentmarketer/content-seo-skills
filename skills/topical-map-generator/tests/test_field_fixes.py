"""Cases found in a field test: MCP JSON as saved, page address variants, brand words in wording
clusters, unchecked spokes, weak-page candidates, closest page for ideas, position wording."""
import json
import unittest
from pathlib import Path

try:
    from . import helpers as H
except ImportError:
    import helpers as H

import audit_links
import cluster_queries
import compare_exports
import seed_topics
import tmg_common as C

E = "https://example.com"


def write(d, name, obj):
    p = Path(d) / name
    p.write_text(obj if isinstance(obj, str) else json.dumps(obj))
    return str(p)


class McpJson(unittest.TestCase):
    def test_page_query_order_and_percent_ctr(self):
        d = H.tmpdir()
        rows = {"rows": [
            {"keys": [E + "/spf-guide/", "spf record"], "clicks": 3, "impressions": 100, "ctr": 0.03, "position": 7},
            {"keys": ["/dkim/", "dkim setup"], "clicks": 1, "imp": 50, "ctr": "2.00%", "pos": 9.5},
        ]}
        got = C.read_gsc(write(d, "rows.json", rows))
        self.assertEqual(got[0]["query"], "spf record")
        self.assertEqual(got[0]["page"], E + "/spf-guide/")
        self.assertEqual(got[1]["page"], "/dkim/")
        self.assertAlmostEqual(got[1]["ctr"], 0.02)
        self.assertEqual(got[1]["impressions"], 50)
        self.assertEqual(got[1]["position"], 9.5)

    def test_single_key_is_a_query(self):
        d = H.tmpdir()
        got = C.read_gsc(write(d, "q.json", {"rows": [{"key": "spf record", "clicks": 1, "imp": 9, "ctr": "1%", "pos": 3}]}))
        self.assertEqual(got[0]["query"], "spf record")
        self.assertNotIn("page", got[0])

    def test_swapped_csv_columns_are_fixed(self):
        d = H.tmpdir()
        csv = "query,page,clicks,impressions\n" + "".join(f"{E}/p{i}/,topic {i},1,10\n" for i in range(5))
        got = C.read_gsc(write(d, "s.csv", csv))
        self.assertEqual(got[0]["query"], "topic 0")
        self.assertEqual(got[0]["page"], E + "/p0/")

    def test_bad_number_is_a_plain_error(self):
        d = H.tmpdir()
        code, _, err = H.run_main(cluster_queries, ["--gsc", write(d, "b.json", {"rows": [
            {"keys": ["a b", "/x/"], "clicks": 1, "impressions": "lots"}]})])
        self.assertNotEqual(code, 0)
        self.assertIn("not a number", err)
        self.assertNotIn("Traceback", err)

    def test_paths_completed_with_site(self):
        d = H.tmpdir()
        rows = {"rows": [{"keys": ["spf record", "/spf/"], "clicks": 1, "impressions": 40, "position": 5},
                         {"keys": ["spf records", "/spf/"], "clicks": 0, "impressions": 20, "position": 6}]}
        code, out, err = H.run_main(cluster_queries, ["--gsc", write(d, "r.json", rows), "--site", E, "--quiet"])
        self.assertEqual(code, 0, err)
        res = json.loads(out)
        self.assertEqual(res["site_host"], "example.com")
        self.assertEqual(res["clusters"][0]["primary_url"], E + "/spf/")


class PageVariants(unittest.TestCase):
    def test_fragments_and_slashes_fold(self):
        rows = [{"query": "a", "page": E + "/post/", "impressions": 90},
                {"query": "a", "page": E + "/post", "impressions": 5},
                {"query": "a", "page": E + "/post/#heading-1", "impressions": 5},
                {"query": "a", "page": E + "/post.", "impressions": 1}]
        self.assertEqual(C.merge_page_variants(rows), 3)
        self.assertEqual({r["page"] for r in rows}, {E + "/post/"})

    def test_no_self_competition(self):
        d = H.tmpdir()
        csv = ("query,page,clicks,impressions,position\n"
               f"ai hallucination rate,{E}/stats/,5,500,6\n"
               f"ai hallucination rate,{E}/stats/#heading-1,1,300,6\n"
               f"ai hallucination rate,{E}/stats,1,200,6\n")
        code, out, err = H.run_main(cluster_queries, ["--gsc", write(d, "v.csv", csv), "--quiet"])
        self.assertEqual(code, 0, err)
        urls = json.loads(out)["clusters"][0]["urls"]
        self.assertEqual([u["url"] for u in urls], [E + "/stats/"])


class WordingKeys(unittest.TestCase):
    def test_brand_word_keeps_clusters_apart(self):
        d = H.tmpdir()
        qs = ["grammarly black friday", "grammarly coupon", "semrush black friday", "semrush pricing",
              "namecheap black friday", "namecheap renewal", "grammarly black friday sale"]
        csv = "Top queries,Clicks,Impressions\n" + "".join(f"{q},1,{100 - i}\n" for i, q in enumerate(qs))
        code, out, err = H.run_main(cluster_queries, ["--gsc", write(d, "w.csv", csv), "--quiet"])
        self.assertEqual(code, 0, err)
        g = next(c for c in json.loads(out)["clusters"] if c["lead"] == "grammarly black friday")
        self.assertEqual({m["query"] for m in g["members"]}, {"grammarly black friday", "grammarly black friday sale"})


class LinksHonesty(unittest.TestCase):
    def test_unchecked_spokes_and_weak_kind(self):
        d = H.tmpdir()

        def pg(path, links=(), inl=()):
            return {"url": E + path, "status": 200, "title": path, "h1": path, "h2s": [], "indexable": True,
                    "word_count": 100, "paragraphs": [], "uncrawlable": [],
                    "out_links": [{"href": E + t, "anchor": t, "body": True, "rel": ""} for t in links],
                    "inlinks": [{"from": E + f, "anchor": "x", "body": True} for f in inl]}
        site = {"start": E + "/", "discovery": True, "skipped_cap": 0, "pages": [
            pg("/", ["/hub/"]), pg("/hub/", ["/a/"], ["/"]), pg("/a/", ["/hub/"], ["/hub/"])]}
        mp = {"rows": [{"cluster_id": 1, "lead": "a", "page": E + "/a/"},
                       {"cluster_id": 2, "lead": "b", "page": E + "/b/"}]}
        hier = {"parents": [{"name": "Hub", "hub_url": E + "/hub/", "cluster_ids": [1, 2]}]}
        code, out, err = H.run_main(audit_links, ["--site", write(d, "s.json", site), "--map", write(d, "m.json", mp),
                                                  "--hierarchy", write(d, "h.json", hier)])
        self.assertEqual(code, 0, err)
        res = json.loads(out)
        hub = res["hub_spoke"][0]
        self.assertEqual(hub["spokes_not_crawled"], [E + "/b/"])
        self.assertEqual(res["summary"]["spokes_not_checked"], 1)
        kinds = {c["kind"] for c in res["link_candidates"] if c.get("target") in (E + "/hub/", E + "/a/")}
        self.assertNotIn("orphan", kinds)


class SeedClosest(unittest.TestCase):
    def test_closest_page_offered(self):
        d = H.tmpdir()
        site = {"start": E + "/", "pages": [
            {"url": E + "/", "title": "Email delivery service API", "h1": "", "indexable": True},
            {"url": E + "/ip/", "title": "Introducing IP allowlisting", "h1": "", "indexable": True}]}
        ideas = write(d, "i.txt", "ip allowlisting for email api\nhow to send email\n")
        code, out, err = H.run_main(seed_topics, ["--seed", "email", "--ideas", ideas, "--site", write(d, "s.json", site)])
        self.assertEqual(code, 0, err)
        row = next(r for r in json.loads(out)["rows"] if r["lead"].startswith("ip"))
        self.assertFalse(row["has_page"])
        self.assertEqual(row["closest_page"], E + "/ip/")


class UncrawledTop3(unittest.TestCase):
    def test_top3_on_uncrawled_page_is_existing(self):
        import map_topics
        d = H.tmpdir()
        site = {"start": E + "/", "discovery": True, "skipped_cap": 10, "pages": [
            {"url": E + "/", "status": 200, "title": "Home", "h1": "Home", "h2s": [], "indexable": True,
             "word_count": 10, "paragraphs": [], "out_links": [], "uncrawlable": [], "inlinks": []}]}
        cl = {"site_host": "example.com", "clusters": [
            {"id": i, "lead": lead, "branded": False, "method": "url-sharing", "confidence": "medium",
             "lead_intent": "unclear", "intent": "unclear", "intent_basis": "",
             "totals": {"impressions": imp, "clicks": 0, "weighted_position": pos},
             "urls": [{"url": E + path, "impressions": imp, "clicks": 0, "weighted_position": pos, "share": 1.0,
                       "lead_position": pos, "lead_days_top3_share": None}],
             "primary_url": E + path, "members": [{"query": lead, "impressions": imp}]}
            for i, (lead, path, imp, pos) in enumerate([("book writing platform", "/book/", 300, 1.2),
                                                        ("spf record", "/spf/", 200, 9.0)], 1)]}
        code, out, err = H.run_main(map_topics, ["--site", write(d, "s.json", site), "--clusters", write(d, "c.json", cl), "--quiet"])
        self.assertEqual(code, 0, err)
        rows = {r["lead"]: r for r in json.loads(out)["rows"]}
        self.assertEqual(rows["book writing platform"]["status"], "existing")
        self.assertTrue(rows["book writing platform"]["flags"]["page_not_crawled"])
        self.assertEqual(rows["spf record"]["status"], "update")


class PositionWords(unittest.TestCase):
    def test_lower_on_page_is_worse(self):
        d = H.tmpdir()
        before = write(d, "b.csv", "query,clicks,impressions,position\nspf record,5,100,4\n")
        after = write(d, "a.csv", "query,clicks,impressions,position\nspf record,2,100,7\n")
        cl = write(d, "c.json", {"clusters": [{"id": 1, "lead": "spf record", "members": [{"query": "spf record"}]}]})
        code, out, err = H.run_main(compare_exports, ["--before", before, "--after", after, "--clusters", cl,
                                                      "--before-days", "28", "--after-days", "28", "--quiet"])
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["rows"][0]["position_moved"], "down 3.0 places (worse)")


if __name__ == "__main__":
    unittest.main()
