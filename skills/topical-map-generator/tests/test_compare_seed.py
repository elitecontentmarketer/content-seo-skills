"""compare_exports and seed_topics."""
import json
import unittest
from pathlib import Path

try:
    from . import helpers as H
except ImportError:
    import helpers as H

import cluster_queries
import compare_exports
import crawl_site
import seed_topics


class Compare(unittest.TestCase):
    def test_stable_clusters_and_window_warning(self):
        d = Path(H.tmpdir())
        code, _, err = H.run_main(cluster_queries, ["--gsc", str(H.FIX / "gsc_pairs.csv"), "--brand", "postlark",
                                                    "--out", str(d / "c.json"), "--quiet"])
        self.assertEqual(code, 0, err)
        cl = H.load(d / "c.json")
        code, out, err = H.run_main(compare_exports, [
            "--before", str(H.FIX / "gsc_before.csv"), "--after", str(H.FIX / "gsc_after.csv"),
            "--clusters", str(d / "c.json"), "--before-days", "28", "--after-days", "35"])
        self.assertEqual(code, 0, err)
        res = json.loads(out)
        self.assertEqual({r["cluster_id"] for r in res["rows"]}, {c["id"] for c in cl["clusters"]})
        self.assertTrue(any("differ in length" in w for w in res["warnings"]))
        spf_id = next(c["id"] for c in cl["clusters"] if c["lead"] == "spf record")
        spf = next(r for r in res["rows"] if r["cluster_id"] == spf_id)
        # 1625 impressions over 5 days in the fixture x28 before; the new variant "spf records setup" joins too
        self.assertGreater(spf["impressions_per_day"][1], spf["impressions_per_day"][0])
        self.assertEqual(res["unassigned_impressions"], [0, 0])
        self.assertIn("not cause", res["note"])


class Seed(unittest.TestCase):
    def test_rows_unproven_and_grouped(self):
        code, out, err = H.run_main(seed_topics, ["--seed", "email deliverability", "--ideas", str(H.FIX / "ideas.txt")])
        self.assertEqual(code, 0, err)
        res = json.loads(out)
        self.assertTrue(res["banner"].startswith("None of this is measured demand"))
        self.assertTrue(all(r["evidence"] == "user-supplied, unproven" for r in res["rows"]))
        self.assertTrue(all("impressions" not in r and "score" not in r for r in res["rows"]))
        spf = next(r for r in res["rows"] if "spf" in r["lead"])
        self.assertGreaterEqual(len(spf["members"]), 2)  # "spf record example" and its plural merge
        self.assertEqual(res["rows"][0]["closeness_to_seed"], 1.0)

    def test_two_ideas_at_most_two_groups(self):
        code, out, err = H.run_main(seed_topics, ["--seed", "email", "--ideas", str(H.FIX / "ideas_two.txt")])
        self.assertEqual(code, 0, err)
        self.assertLessEqual(json.loads(out)["groups"], 2)

    def test_has_page_with_site(self):
        d = Path(H.tmpdir())
        code, _, err = H.run_main(crawl_site, ["--html-dir", str(H.FIX / "site_small"), "--site", "https://example.com",
                                               "--out", str(d / "s.json")])
        self.assertEqual(code, 0, err)
        code, out, err = H.run_main(seed_topics, ["--seed", "email deliverability", "--ideas", str(H.FIX / "ideas.txt"),
                                                  "--site", str(d / "s.json")])
        res = json.loads(out)
        warm = next(r for r in res["rows"] if "warm" in r["lead"])
        self.assertTrue(warm["has_page"])
        spam = next(r for r in res["rows"] if "spam" in r["lead"])
        self.assertFalse(spam["has_page"])


if __name__ == "__main__":
    unittest.main()
