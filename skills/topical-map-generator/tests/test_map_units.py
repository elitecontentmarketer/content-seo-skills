"""map_topics on hand-built inputs: gaps, cannibalisation choices, priority order, value 0."""
import json
import unittest
from pathlib import Path

try:
    from . import helpers as H
except ImportError:
    import helpers as H

import map_topics

S = "https://ex.test"


def page(path, title, h1=None):
    return {"url": S + path, "status": 200, "title": title, "h1": h1 or title, "h2s": [], "indexable": True,
            "word_count": 500, "paragraphs": [], "out_links": [], "uncrawlable": [], "inlinks": []}


def u(path, imp, share, pos, clicks=0, lead_pos=None, top3=None):
    return {"url": S + path, "impressions": imp, "clicks": clicks, "weighted_position": pos, "share": share,
            "lead_position": lead_pos if lead_pos is not None else pos, "lead_days_top3_share": top3}


def cl(i, lead, imp, urls, intent="informational"):
    return {"id": i, "lead": lead, "branded": False, "method": "url-sharing" if urls else "wording",
            "confidence": "medium", "lead_intent": intent, "intent": intent, "intent_basis": "",
            "totals": {"impressions": imp, "clicks": 0, "weighted_position": None}, "urls": urls,
            "primary_url": urls[0]["url"] if urls else None, "members": [{"query": lead, "impressions": imp}]}


class MapUnits(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        d = Path(H.tmpdir())
        site = {"start": S + "/", "discovery": True, "skipped_cap": 0, "pages": [
            page("/kr-guide/", "How to do keyword research"), page("/best-kr-tools/", "Best keyword research tools"),
            page("/a/", "How to write a content brief"), page("/b/", "Content brief guide"),
            page("/c/", "Content brief steps"), page("/md/", "Meta description"), page("/tt/", "Title tag"),
            page("/alt/", "Alt text")]}
        clusters = {"site_host": "ex.test", "clusters": [
            cl(1, "seo checklist", 1000, []),
            cl(2, "keyword research", 500, [u("/kr-guide/", 250, 0.5, 9), u("/best-kr-tools/", 250, 0.5, 12)]),
            cl(3, "content brief", 400, [u("/a/", 136, 0.34, 8, 5), u("/b/", 132, 0.33, 9, 3), u("/c/", 132, 0.33, 10, 1)]),
            cl(4, "meta description", 300, [u("/md/", 300, 1.0, 2)]),
            cl(5, "title tag", 300, [u("/tt/", 300, 1.0, 10)]),
            cl(6, "alt text", 50, [u("/alt/", 50, 1.0, 6)]),
        ]}
        (d / "site.json").write_text(json.dumps(site))
        (d / "clusters.json").write_text(json.dumps(clusters))
        (d / "values.csv").write_text("lead_query,value\nalt text,0\n")
        cls.d = d
        argv = ["--site", str(d / "site.json"), "--clusters", str(d / "clusters.json"),
                "--values", str(d / "values.csv"), "--quiet"]
        code, out, err = H.run_main(map_topics, argv)
        assert code == 0, err
        cls.out = json.loads(out)
        cls.rows = {r["lead"]: r for r in cls.out["rows"]}
        code, out2, _ = H.run_main(map_topics, argv)
        cls.out2 = json.loads(out2)

    def test_gap_with_no_page(self):
        self.assertEqual(self.rows["seo checklist"]["status"], "gap")
        self.assertIsNone(self.rows["seo checklist"]["page"])

    def test_differentiate_when_types_differ(self):
        r = self.rows["keyword research"]
        self.assertEqual(r["suggest"], "differentiate")
        self.assertEqual(r["status"], "update")
        self.assertTrue(r["needs_confirmation"])

    def test_merge_and_consolidation(self):
        r = self.rows["content brief"]
        self.assertEqual(r["status"], "merge")
        self.assertEqual(r["keep_url"], S + "/a/")  # most clicks
        self.assertTrue(r["flags"]["consolidation_candidate"])

    def test_close_band_outranks_top3(self):
        order = [r["lead"] for r in self.out["rows"]]
        self.assertLess(order.index("title tag"), order.index("meta description"))
        self.assertEqual(self.rows["meta description"]["status"], "existing")

    def test_value_zero_dropped(self):
        self.assertNotIn("alt text", self.rows)
        self.assertEqual([x["lead"] for x in self.out["dropped_low_value"]], ["alt text"])

    def test_deterministic(self):
        self.assertEqual([r["lead"] for r in self.out["rows"]], [r["lead"] for r in self.out2["rows"]])
        self.assertTrue(all("score_parts" in r for r in self.out["rows"]))


class DeepPositions(unittest.TestCase):
    """A page past position 20 is a gap only when it was crawled and does not fit the topic."""

    def test_gap_versus_update(self):
        d = Path(H.tmpdir())
        site = {"start": S + "/", "discovery": True, "skipped_cap": 0, "pages": [
            page("/warmup/", "Email warm-up schedule"), page("/news/", "Company news roundup")]}
        clusters = {"site_host": "ex.test", "clusters": [
            cl(1, "email warm-up schedule", 900, [u("/warmup/", 900, 1.0, 31)]),
            cl(2, "dmarc policy", 800, [u("/news/", 800, 1.0, 35)]),
            cl(3, "spf flattening", 700, [{"url": "/spf/", "impressions": 700, "clicks": 0, "weighted_position": 28,
                                           "share": 1.0, "lead_position": 28, "lead_days_top3_share": None}]),
            cl(4, "x", 1, []), cl(5, "y", 1, []),
        ]}
        (d / "site.json").write_text(json.dumps(site))
        (d / "clusters.json").write_text(json.dumps(clusters))
        code, out, err = H.run_main(map_topics, ["--site", str(d / "site.json"), "--clusters", str(d / "clusters.json"), "--quiet"])
        self.assertEqual(code, 0, err)
        rows = {r["lead"]: r for r in json.loads(out)["rows"]}
        self.assertEqual(rows["email warm-up schedule"]["status"], "update")
        self.assertEqual(rows["dmarc policy"]["status"], "gap")
        spf = rows["spf flattening"]
        self.assertEqual(spf["status"], "update")
        self.assertTrue(spf["flags"]["page_not_crawled"])
        self.assertEqual(spf["page"], S + "/spf/")  # a bare path is completed with the site


if __name__ == "__main__":
    unittest.main()
