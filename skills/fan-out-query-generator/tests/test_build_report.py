import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from helpers import cli, fx, load, tmpdir, write  # noqa: E402
import build_report as br  # noqa: E402


def run(*extra):
    d = tmpdir()
    out, csvp = f"{d}/r.json", f"{d}/m.csv"
    br.main(["--targets", fx("targets_small.json"), "--subqueries", fx("subqueries_small.json"),
             "--pages", fx("pages_small.json"), "--judged", fx("judged.json"),
             "--out-json", out, "--out-csv", csvp, *extra])
    with open(csvp, encoding="utf-8") as fh:
        return load(out), fh.read()


A = "https://example.com/podcast-transcription/"
B = "https://example.com/best-transcription/"


class ReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r, cls.csv = run()

    def test_coverage_excludes_cannot_judge(self):
        cov = {c["page"]: c for c in self.r["coverage_by_page"]}
        self.assertEqual(cov[A]["coverage_pct"], 25)        # (2 + 0.5) / 10
        self.assertIsNone(cov[B]["coverage_pct"])            # only cannot_judge cells
        self.assertIn("coverage %", self.csv.splitlines()[-1])

    def test_tier0_lists_blockers_js_and_unreadable(self):
        problems = " ".join(t["problem"] for t in self.r["tier0"])
        self.assertIn("JavaScript", problems)
        self.assertIn("noindex", problems)
        self.assertIn("robots.txt", problems)

    def test_priority_order(self):
        top = self.r["fix_first"]
        written = [g["priority"] for g in top if g["suggested_heading"]]
        unwritten = [g["priority"] for g in top if not g["suggested_heading"]]
        self.assertEqual(written, sorted(written, reverse=True))
        self.assertEqual(unwritten, sorted(unwritten, reverse=True))
        # gaps with a written fix come before gaps the agent has not written up yet
        flags = [bool(g["suggested_heading"]) for g in top]
        self.assertEqual(flags, sorted(flags, reverse=True))
        self.assertEqual(top[0]["parent_impressions"], 4200)
        self.assertTrue(all(g["action"].startswith("add a section to ") for g in top))
        weights = {g["subquery_id"]: g["priority"] for grp in self.r["fix_groups"] for g in grp["gaps"]}
        self.assertEqual(weights["t1-s4"], 4200 * 0.7)       # contextual variation weight
        self.assertEqual(weights["t1-s2"], 2100)             # partial weight

    def test_skip_goes_to_skipped(self):
        skipped = {s["subquery_id"] for s in self.r["skipped"]}
        self.assertEqual(skipped, {"t1-s3", "t3-s1"})

    def test_evidence_gate_demotes(self):
        self.assertEqual([d["subquery_id"] for d in self.r["demoted"]], ["t1-s9"])

    def test_clusters_without_gsc(self):
        cl = {c["head_term"]: c for c in self.r["clusters"]}
        self.assertEqual(cl["court"]["size"], 3)
        self.assertFalse(cl["court"]["new_page_candidate"])
        self.assertIn("no Search Console file", cl["court"]["reason"])
        self.assertEqual(cl["speaker"]["size"], 2)
        self.assertIn("fewer than 3", cl["speaker"]["reason"])
        self.assertEqual(self.r["new_page_candidates"], [])

    def test_check_first(self):
        kinds = {c["kind"] for c in self.r["check_first"]}
        self.assertTrue({"competing_pages", "thin"} <= kinds)

    def test_rerun_ninety_days(self):
        self.assertEqual(self.r["rerun_on"], "2027-03-03")

    def test_no_exact_phrase_advice(self):
        import json
        blob = json.dumps(self.r).lower() + self.csv.lower()
        for bad in ("target this exact phrase", "exact-match", "llms.txt", "schema markup", "chunk"):
            self.assertNotIn(bad, blob)


class DemandTests(unittest.TestCase):
    def test_cluster_with_demand_becomes_candidate(self):
        d = tmpdir()
        g = write(d, "g.csv", "query,page,impressions\ncourt transcription services,https://example.com/court/,60\n")
        r, _ = run("--gsc", g)
        cl = {c["head_term"]: c for c in r["clusters"]}
        self.assertTrue(cl["court"]["new_page_candidate"])
        self.assertEqual(cl["court"]["other_page_impressions"], 60)
        self.assertFalse(cl["speaker"]["new_page_candidate"])

    def test_cluster_without_enough_demand_stays_section(self):
        d = tmpdir()
        g = write(d, "g.csv", "query,page,impressions\ncourt transcription services,https://example.com/court/,30\n")
        r, _ = run("--gsc", g)
        cl = {c["head_term"]: c for c in r["clusters"]}
        self.assertFalse(cl["court"]["new_page_candidate"])
        self.assertIn("needs 50", cl["court"]["reason"])


class FailureTests(unittest.TestCase):
    def args(self, judged):
        return ["--targets", fx("targets_small.json"), "--subqueries", fx("subqueries_small.json"),
                "--pages", fx("pages_small.json"), "--judged", judged]

    def test_bad_status(self):
        d = tmpdir()
        r = cli("build_report.py", *self.args(write(d, "j.json", '{"cells": [{"subquery_id": "t1-s1", "status": "great"}]}')))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("use one of", r.stderr)
        self.assertEqual(len(r.stderr.strip().splitlines()), 1)

    def test_empty_judged(self):
        d = tmpdir()
        r = cli("build_report.py", *self.args(write(d, "j.json", '{"cells": []}')))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no 'cells'", r.stderr)

    def test_judged_not_object(self):
        d = tmpdir()
        r = cli("build_report.py", *self.args(write(d, "j.json", "[1, 2]")))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("JSON object", r.stderr)


if __name__ == "__main__":
    unittest.main()
