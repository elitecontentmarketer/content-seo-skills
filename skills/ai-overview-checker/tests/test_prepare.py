import json
import os
import tempfile
import unittest

import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
from helpers import fx, run_script, load  # noqa: E402
import aio_prepare as ap  # noqa: E402


class TestPrepare(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def out(self, name):
        return os.path.join(self.tmp, name)

    def prep(self, *extra, src=None):
        r = run_script("aio_prepare.py", "--queries", src or fx("gsc_queries.csv"), "--out", self.out("p.json"),
                       "--requests-out", self.out("r.json"), *extra)
        return r

    def write(self, name, text, encoding="utf-8"):
        p = self.out(name)
        with open(p, "w", encoding=encoding, newline="") as fh:
            fh.write(text)
        return p

    def test_happy_path_ui_headers_and_aggregation(self):
        r = self.prep("--brand", "zentrofy", "--check-budget", "30", "--validate-sample", "15")
        self.assertEqual(r.returncode, 0, r.stderr)
        d = load(self.out("p.json"))
        q = {x["query"]: x for x in d["queries"]}
        brief = q["what is a content brief"]
        self.assertEqual(len(brief["pages"]), 2)          # duplicate across pages aggregated
        self.assertGreater(brief["impressions"], 900)
        self.assertTrue(0 < brief["ctr"] < 1)               # "4.5%" style CTR parsed
        self.assertEqual(d["counts"]["dropped_branded"], 4)
        self.assertIn("Estimated worst-case cost", r.stderr)
        self.assertEqual(d["estimated_cost_usd"], round(30 * 0.006, 3))
        self.assertTrue(d["caveats"])

    def test_brand_match_spaces_case_punct(self):
        self.assertEqual(ap.brand_match("Zentro Fy pricing", ["zentrofy"]), "zentrofy")
        self.assertEqual(ap.brand_match("ACME, Inc. login", ["acme inc"]), "acme inc")
        self.assertEqual(ap.brand_match("acmeinc review", ["acme inc"]), "acme inc")
        self.assertIsNone(ap.brand_match("replace the ace", ["acme"]))

    def test_missing_brand_warns_and_keeps(self):
        r = self.prep()
        self.assertEqual(r.returncode, 0)
        self.assertIn("no brand given", r.stderr)
        d = load(self.out("p.json"))
        self.assertEqual(d["counts"]["dropped_branded"], 0)
        self.assertIn("zentrofy login", [x["query"] for x in d["queries"]])

    def test_floor_scales_with_period(self):
        self.prep()
        d = load(self.out("p.json"))
        self.assertEqual(d["settings"]["impression_floor"], 100)
        tiny = [x["query"] for x in d["dropped"]["tiny"]]
        self.assertIn("tiny query one", tiny)                       # 60 impressions < 100
        self.prep("--period-days", "28")
        d = load(self.out("p.json"))
        self.assertEqual(d["settings"]["impression_floor"], 32)    # ceil(100*28/90)
        kept = [x["query"] for x in d["queries"]]
        self.assertIn("tiny query one", kept)                       # 60 >= 32
        self.assertIn("tiny query two words", kept)                 # 33 >= 32

    def test_paste_mode_skips_tiny_rule(self):
        p = self.write("k.txt", "how to start a podcast\nseo\nwhat is a content brief\n")
        r = self.prep(src=p)
        self.assertEqual(r.returncode, 0, r.stderr)
        d = load(self.out("p.json"))
        self.assertEqual(d["input"]["mode"], "paste")
        self.assertIsNone(d["settings"]["impression_floor"])
        self.assertTrue(any("tiny-query filter (rule 12) was skipped" in n for n in d["notes"]))
        self.assertEqual(d["counts"]["kept"], 3)

    def test_check_list_budget_validation_seed(self):
        self.prep("--brand", "zentrofy", "--check-budget", "30", "--validate-sample", "15")
        d1 = load(self.out("p.json"))
        self.assertEqual(len(d1["check_list"]), 30)
        val = [q for q in d1["queries"] if q["check"] == "validation"]
        self.assertEqual(len(val), 15)
        self.assertEqual({q["bucket"] for q in val}, {"High", "Medium", "Low"})
        self.prep("--brand", "zentrofy", "--check-budget", "30", "--validate-sample", "15")
        self.assertEqual(load(self.out("p.json"))["check_list"], d1["check_list"])
        req = load(self.out("r.json"))
        t = req["dataforseo"]["tasks"][0]
        self.assertEqual((t["depth"], t["load_async_ai_overview"], t["location_code"]), (20, True, 2840))

    def test_validation_minimum_ten(self):
        self.prep("--brand", "zentrofy", "--check-budget", "30", "--validate-sample", "3")
        self.assertEqual(load(self.out("p.json"))["validation_sample_size"], 10)

    def test_small_budget_untested(self):
        self.prep("--check-budget", "12")
        d = load(self.out("p.json"))
        self.assertEqual(d["validation_sample_size"], 0)
        self.assertFalse(d["buckets_tested"])
        self.assertLessEqual(len(d["check_list"]), 12)
        self.assertTrue(all(q["bucket"] in ("High", "Medium") for q in d["queries"] if q["check"]))

    def test_serpapi_requests(self):
        self.prep("--provider", "serpapi", "--check-budget", "5")
        req = load(self.out("r.json"))
        self.assertIn("serpapi", req)
        self.assertNotIn("dataforseo", req)
        self.assertEqual(req["serpapi"]["tasks"][0]["gl"], "us")

    # failures --------------------------------------------------------------
    def assertPlainFail(self, r, needle):
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn(needle, r.stderr)
        self.assertEqual(len(r.stderr.strip().splitlines()), 1, r.stderr)

    def test_empty_file(self):
        self.assertPlainFail(self.prep(src=self.write("e.csv", "")), "empty")

    def test_header_only(self):
        self.assertPlainFail(self.prep(src=self.write("h.csv", "query,clicks,impressions\n")), "no data rows")

    def test_pages_export_without_query(self):
        p = self.write("p.csv", "page,clicks,impressions\nhttps://example.com/a/,1,200\n")
        self.assertPlainFail(self.prep(src=p), "no query column")

    def test_non_numeric_metric(self):
        p = self.write("n.csv", "query,clicks,impressions\nhow to x,abc,200\n")
        self.assertPlainFail(self.prep(src=p), "not a number")

    def test_unknown_country(self):
        r = run_script("aio_prepare.py", "--queries", fx("gsc_queries.csv"), "--country", "zz")
        self.assertPlainFail(r, "--location-code")

    def test_semicolon_bom_thousands(self):
        text = "﻿query;clicks;impressions;ctr;position\nhow to write a content brief;120;\"1,234\";9.7%;4.2\nwhat is seo;5;300;1.7%;8\n"
        p = self.write("s.csv", text)
        r = self.prep(src=p, *())
        self.assertEqual(r.returncode, 0, r.stderr)
        q = {x["query"]: x for x in load(self.out("p.json"))["queries"]}
        self.assertEqual(q["how to write a content brief"]["impressions"], 1234)

    def test_capped_export_warns(self):
        lines = ["query,clicks,impressions"] + [f"how to do thing {i},1,500" for i in range(1000)]
        p = self.write("c.csv", "\n".join(lines) + "\n")
        self.prep("--check-budget", "5", src=p)
        self.assertTrue(any("capped" in w for w in load(self.out("p.json"))["warnings"]))


if __name__ == "__main__":
    unittest.main()
