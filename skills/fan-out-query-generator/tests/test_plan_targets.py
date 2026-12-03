import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from helpers import cli, fx, load, tmpdir, write  # noqa: E402
import plan_targets as pt  # noqa: E402
import stubfetch  # noqa: E402


class IntentTests(unittest.TestCase):
    CASES = {
        "podcast transcription pricing": "transactional",
        "buy transcription credits": "transactional",
        "descript coupon": "transactional",
        "best transcription software": "commercial",
        "otter vs descript": "commercial",
        "descript alternatives": "commercial",
        "transcription app for podcasters": "commercial",
        "descript login": "navigational",
        "acme": "navigational",
        "what is podcast transcription": "informational",
        "how to transcribe a podcast": "informational",
        "podcast transcription": "informational",
    }

    def test_twelve_labels(self):
        for q, want in self.CASES.items():
            self.assertEqual(pt.classify(q, ["acme"])[0], want, q)

    def test_mixed_lists_candidates(self):
        intent, cands = pt.classify("how much does the best transcription software cost", [])
        self.assertEqual(intent, "mixed")
        self.assertEqual(set(cands), {"transactional", "commercial", "informational"})

    def test_freshness(self):
        self.assertTrue(pt.is_fresh("best transcription tools", "commercial", [], 2026))
        self.assertFalse(pt.is_fresh("what is podcast transcription", "informational", [], 2026))


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.d = tmpdir()

    def run_plan(self, *extra):
        out = f"{self.d}/t.json"
        pt.main(["--gsc", fx("gsc_query_page.csv"), "--exclude-brand", "acme", "--out", out, *extra])
        return load(out)

    def test_mapping_and_cannibalisation(self):
        d = self.run_plan("--today", "2026-12-03")
        by = {t["query"]: t for t in d["targets"]}
        self.assertNotIn("acme transcribe login", by)
        self.assertNotIn("low volume query", by)
        self.assertEqual(d["excluded"]["branded"], 2)
        self.assertEqual(by["what is podcast transcription"]["top_page"], "https://example.com/podcast-transcription-guide/")
        split = by["transcribe podcast episode"]["cannibalisation"]
        self.assertEqual(split["shares"], [0.7, 0.3])          # 70/30 is flagged
        self.assertIsNone(by["best transcription software"]["cannibalisation"])   # 95/5 is not
        self.assertEqual(by["podcast transcription software"]["impressions"], 4200)
        self.assertEqual(by["podcast transcription software"]["mapping_source"], "gsc")
        self.assertIn("recency", by["best transcription software"]["allowed_types"])
        self.assertNotIn("comparison", by["what is podcast transcription"]["allowed_types"])
        self.assertTrue(len(by["podcast transcription software"]["related_gsc"]) <= 15)

    def test_year_follows_today(self):
        self.assertEqual(self.run_plan("--today", "2031-02-01")["year"], 2031)

    def test_top_n(self):
        d = self.run_plan("--today", "2026-12-03", "--top", "2")
        self.assertEqual(len(d["targets"]), 2)
        self.assertEqual(d["targets"][0]["query"], "podcast transcription software")

    def test_queries_only_export_has_no_split_claim(self):
        out = f"{self.d}/t.json"
        pt.main(["--gsc", fx("gsc_queries_only.csv"), "--exclude-brand", "acme", "--today", "2026-12-03", "--out", out])
        for t in load(out)["targets"]:
            self.assertIsNone(t["cannibalisation"])
            self.assertEqual(t["mapping_source"], "none")

    def test_text_match_mapping(self):
        q = write(self.d, "q.txt", "how much does podcast transcription cost\nwhat is podcast transcription\n")
        urls = write(self.d, "u.txt", "\n".join(stubfetch.SITE) + "\n")
        out = f"{self.d}/t.json"
        pt.main(["--queries", q, "--pages", urls, "--today", "2026-12-03", "--out", out],
                fetcher=stubfetch.StubFetcher(stubfetch.SITE))
        t = load(out)["targets"]
        self.assertEqual(t[0]["mapping_source"], "text_match")
        self.assertEqual(t[0]["top_page"], "https://example.com/podcast-transcription/")
        self.assertEqual(t[0]["mapping_note"], "mapped by text match, not by Search Console")
        self.assertIsNone(t[0]["cannibalisation"])
        self.assertIsNone(t[0]["impressions"])


class FailureTests(unittest.TestCase):
    def setUp(self):
        self.d = tmpdir()

    def assertOneLineError(self, r):
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(len(r.stderr.strip().splitlines()), 1, r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_empty_csv(self):
        self.assertOneLineError(cli("plan_targets.py", "--gsc", write(self.d, "e.csv", "")))

    def test_header_only_csv(self):
        self.assertOneLineError(cli("plan_targets.py", "--gsc", write(self.d, "h.csv", "query,impressions\n")))

    def test_missing_query_column(self):
        r = cli("plan_targets.py", "--gsc", write(self.d, "m.csv", "page,impressions\nhttps://a.com/,10\nhttps://a.com/b,4\n"))
        self.assertOneLineError(r)
        self.assertIn("query", r.stderr)

    def test_non_numeric_impressions(self):
        r = cli("plan_targets.py", "--gsc", write(self.d, "n.csv", "query,impressions\nfoo,lots\nbar,12\n"))
        self.assertOneLineError(r)
        self.assertIn("not a number", r.stderr)

    def test_percent_ctr_is_fine(self):
        r = cli("plan_targets.py", "--gsc", fx("gsc_query_page.csv"), "--today", "2026-12-03")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_bad_date(self):
        self.assertOneLineError(cli("plan_targets.py", "--gsc", fx("gsc_query_page.csv"), "--today", "03/12/2026"))

    def test_missing_file(self):
        self.assertOneLineError(cli("plan_targets.py", "--queries", f"{self.d}/nope.txt"))


if __name__ == "__main__":
    unittest.main()
