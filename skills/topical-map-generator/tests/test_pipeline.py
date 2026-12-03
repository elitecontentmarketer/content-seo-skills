"""End to end on the fixture site: crawl (stub fetcher, no network), cluster, map, audit links."""
import json
import os
import unittest
from pathlib import Path

try:
    from . import helpers as H
except ImportError:  # run from inside tests/
    import helpers as H

import crawl_site
import cluster_queries
import map_topics
import audit_links

E = "https://example.com"


class Pipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = Path(H.tmpdir())
        code, _, err = H.run_main(crawl_site, ["--site", E, "--out", str(cls.d / "site.json"), "--quiet"],
                                  fetcher=H.StubFetcher())
        assert code == 0, err
        code, _, err = H.run_main(cluster_queries, ["--gsc", str(H.FIX / "gsc_pairs.csv"), "--brand", "postlark",
                                                    "--out", str(cls.d / "clusters.json"), "--quiet"])
        assert code == 0, err
        cls.site = H.load(cls.d / "site.json")
        cls.clusters = H.load(cls.d / "clusters.json")
        cls.by_lead = {c["lead"]: c for c in cls.clusters["clusters"]}
        ids = cls.by_lead
        hier = {"parents": [
            {"name": "Email deliverability", "hub_url": E + "/email-deliverability/",
             "cluster_ids": [ids[x]["id"] for x in ("spf record", "email warm-up schedule", "bounce rate",
                                                     "dkim setup", "dmarc record", "email deliverability",
                                                     "email list cleaning")]},
            {"name": "Email tools", "hub_url": None, "cluster_ids": [ids["best email marketing software"]["id"]]}]}
        (cls.d / "hierarchy.json").write_text(json.dumps(hier))
        code, _, err = H.run_main(map_topics, [
            "--site", str(cls.d / "site.json"), "--clusters", str(cls.d / "clusters.json"),
            "--hierarchy", str(cls.d / "hierarchy.json"), "--values", str(H.FIX / "values.csv"),
            "--questions", str(H.FIX / "questions.txt"), "--reference-words",
            "--suggest-hierarchy", str(cls.d / "draft.json"), "--out", str(cls.d / "map.json"), "--quiet"])
        assert code == 0, err
        cls.map = H.load(cls.d / "map.json")
        cls.rows = {r["lead"]: r for r in cls.map["rows"]}
        code, _, err = H.run_main(audit_links, ["--site", str(cls.d / "site.json"), "--map", str(cls.d / "map.json"),
                                                "--hierarchy", str(cls.d / "hierarchy.json"),
                                                "--out", str(cls.d / "links.json")])
        assert code == 0, err
        cls.links = H.load(cls.d / "links.json")

    # crawl ---------------------------------------------------------------
    def test_crawl_snapshot(self):
        self.assertTrue(self.site["discovery"])
        self.assertEqual(len(self.site["pages"]), 14)
        pages = {p["url"]: p for p in self.site["pages"]}
        self.assertFalse(pages[E + "/thank-you/"]["indexable"])
        self.assertFalse(pages[E + "/print-version/"]["indexable"])
        self.assertTrue(pages[E + "/spf-guide/"]["indexable"])
        about = pages[E + "/about/"]
        self.assertEqual({u["reason"] for u in about["uncrawlable"]}, {"onclick", "javascript_href"})
        self.assertIn("Read more", [u["text"] for u in about["uncrawlable"]])
        home = pages[E + "/"]
        self.assertTrue(any(not l["body"] for l in home["out_links"]))  # nav links marked as not body

    # clustering ----------------------------------------------------------
    def test_clusters_share_urls_and_one_lead(self):
        spf = self.by_lead["spf record"]
        q = [m["query"] for m in spf["members"]]
        self.assertEqual(q[0], "spf record")
        self.assertIn("spf record setup", q)
        self.assertIn("how to set up spf record", q)
        self.assertNotIn("spf records", q)  # merged into "spf record" as a plural variant
        self.assertEqual(spf["members"][0]["impressions"], 1250)
        self.assertEqual(spf["method"], "url-sharing")
        for c in self.clusters["clusters"]:
            self.assertEqual(sum(1 for m in c["members"] if m["query"] == c["lead"]), 1)
            self.assertEqual(c["primary_url"], c["urls"][0]["url"])

    def test_hub_page_does_not_swallow_other_clusters(self):
        self.assertIn("email deliverability", self.by_lead)
        self.assertNotIn("email deliverability", [m["query"] for m in self.by_lead["bounce rate"]["members"]])

    def test_branded_kept_apart(self):
        branded = [c for c in self.clusters["clusters"] if c["branded"]]
        self.assertEqual(len(branded), 1)
        self.assertEqual({m["query"] for m in branded[0]["members"]}, {"postlark", "postlark login"})
        self.assertEqual(branded[0]["lead_intent"], "navigational")
        self.assertNotIn("postlark", self.rows)

    def test_intent_is_per_query(self):
        tools = self.by_lead["best email marketing software"]
        self.assertEqual(tools["lead_intent"], "commercial")
        self.assertTrue(all("intent" in m for m in tools["members"]))
        self.assertEqual(self.by_lead["dkim setup"]["lead_intent"], "unclear")

    # map -----------------------------------------------------------------
    def test_statuses(self):
        r = self.rows
        self.assertEqual(r["spf record"]["status"], "merge")
        self.assertEqual(r["spf record"]["keep_url"], E + "/spf-guide/")
        self.assertEqual(r["spf record"]["redirect_urls"], [E + "/spf-record-setup/"])
        self.assertTrue(r["spf record"]["needs_confirmation"])
        # A page titled for the topic ranks at 31: improve it, do not write a second page.
        self.assertEqual(r["email warm-up schedule"]["status"], "update")
        self.assertEqual(r["dedicated ip vs shared ip"]["status"], "update")  # under the gap threshold
        self.assertEqual(r["best email marketing software"]["status"], "update")
        self.assertEqual(r["best email marketing software"]["match_strength"], "partial")

    def test_leave_alone_when_top3_stable(self):
        b = self.rows["bounce rate"]
        self.assertTrue(b["flags"]["overlap"])
        self.assertTrue(b["flags"]["leave_alone"])
        self.assertEqual(b["suggest"], "leave_alone")
        self.assertEqual(b["status"], "existing")

    def test_small_share_and_floor_ignored(self):
        d = self.rows["email deliverability"]
        self.assertFalse(d["flags"]["overlap"])  # 6% share, and 12% share with only 20 impressions

    def test_manual_gap(self):
        q = [g["question"] for g in self.map["manual_gaps"]]
        self.assertEqual(q, ["how do I stop emails going to spam"])

    def test_values_and_tiers(self):
        top = self.map["rows"][0]
        self.assertEqual(top["lead"], "best email marketing software")  # value 3
        self.assertEqual(top["tier"], "fix_first")
        self.assertEqual(self.rows["bounce rate"]["tier"], "ok")

    def test_no_word_count_targets(self):
        text = json.dumps(self.map)
        for bad in ("target_words", "word_count_target", "min_words", "recommended_words"):
            self.assertNotIn(bad, text)
        self.assertIn("reference only", self.map["reference_avg_words"]["label"])

    def test_hierarchy_checks(self):
        h = self.map["hierarchy_checks"]
        self.assertEqual(h["hub_missing"], ["Email tools"])
        self.assertEqual(h["no_parent"], [self.by_lead["dedicated ip vs shared ip"]["id"]])
        self.assertTrue(any("5-10" in n for n in h["notes"]))
        draft = H.load(self.d / "draft.json")
        self.assertTrue(draft["draft"])
        first = draft["parents"][0]
        self.assertEqual(first["hub_url"], E + "/email-deliverability/")

    # links ---------------------------------------------------------------
    def test_orphans_weak_nav_only(self):
        o = self.links["orphans"]
        self.assertTrue(o["checked"])
        self.assertEqual(set(o["orphan"]), {E + "/warmup-tips/", E + "/old-checklist/"})
        self.assertEqual({w["url"] for w in o["weak"]}, {E + "/spf-record-setup/", E + "/email-list-cleaning/"})
        self.assertEqual([n["url"] for n in o["nav_only"]], [E + "/about/"])
        for u in (E + "/thank-you/", E + "/print-version/"):
            self.assertNotIn(u, o["orphan"])

    def test_hub_spoke_pairs(self):
        hub = next(h for h in self.links["hub_spoke"] if h["parent"] == "Email deliverability")
        self.assertEqual({m["target"] for m in hub["hub_missing_link_to_spoke"]},
                         {E + "/dmarc-explained/", E + "/warmup-tips/", E + "/email-list-cleaning/"})
        self.assertEqual([m["source"] for m in hub["spokes_missing_link_to_hub"]], [E + "/email-list-cleaning/"])
        self.assertEqual({m["source"] for m in hub["spokes_with_no_sibling_link"]},
                         {E + "/bounce-rate/", E + "/warmup-tips/"})
        tools = next(h for h in self.links["hub_spoke"] if h["parent"] == "Email tools")
        self.assertEqual(tools["problem"], "hub missing")

    def test_anchor_issues(self):
        a = self.links["anchors"]
        generic = [(x["anchor"], x["source"], x["target"]) for x in a if x["issue"] == "generic"]
        self.assertEqual(sum(1 for g in generic if g[0] == "click here"), 3)
        self.assertIn(("read more", E + "/best-email-tools/", E + "/dmarc-explained/"), generic)
        self.assertTrue(any(x["issue"] == "image_no_alt" and x["source"] == E + "/best-email-tools/" for x in a))
        rep = {(x["source"], x["target"]) for x in a if x["issue"] == "repeated"}
        self.assertEqual(rep, {(E + "/spf-guide/", E + "/dkim-setup/"), (E + "/dkim-setup/", E + "/spf-record-setup/")})
        stuffed = {x["target"] for x in a if x["issue"] == "stuffed"}
        self.assertEqual(stuffed, {E + "/email-deliverability/"})  # 6 of 7 identical exact-match anchors
        self.assertTrue(all("suggested_anchor" in x for x in a))
        self.assertEqual(len(self.links["uncrawlable"]), 2)

    def test_link_sentences(self):
        c = self.links["link_candidates"]
        got = {(x["source"], x["target"]): x for x in c if not x.get("no_natural_spot")}
        dm = got[(E + "/email-deliverability/", E + "/dmarc-explained/")]
        self.assertIn("dmarc record", dm["sentence"])
        self.assertIn((E + "/bounce-rate/", E + "/email-list-cleaning/"), got)
        spots = {(x["source"], x["target"]) for x in c if x.get("no_natural_spot")}
        self.assertIn((E + "/email-deliverability/", E + "/email-list-cleaning/"), spots)
        self.assertIn((None, E + "/old-checklist/"), spots)
        for x in got.values():  # never suggests a link that already exists
            src = next(p for p in self.site["pages"] if p["url"] == x["source"])
            self.assertNotIn(x["target"], [l["href"] for l in src["out_links"]])


if __name__ == "__main__":
    unittest.main()
