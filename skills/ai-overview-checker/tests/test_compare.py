import csv
import os
import tempfile
import unittest

import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
from helpers import fx, run_script, load  # noqa: E402


class TestCompare(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def run_cmp(self, *extra, before=None, after=None, days=("90", "90")):
        out = os.path.join(self.tmp, "c.json")
        r = run_script("aio_compare.py", "--before", before or fx("gsc_before.csv"), "--after", after or fx("gsc_after.csv"),
                       "--before-days", days[0], "--after-days", days[1], "--prepared", fx("prepared_sample.json"),
                       "--out", out, "--csv-out", os.path.join(self.tmp, "pages.csv"), *extra)
        return r, (load(out) if r.returncode == 0 else None)

    def rows(self, d):
        return {r["query"]: r for r in d["rows"]}

    def test_buckets_on_planted_rows(self):
        r, d = self.run_cmp()
        self.assertEqual(r.returncode, 0, r.stderr)
        rows = self.rows(d)
        self.assertEqual(rows["podcast hosting"]["bucket"], "ranking_loss")
        self.assertEqual(rows["webinar software"]["bucket"], "demand_changed")
        self.assertEqual(rows["newsletter ideas"]["bucket"], "demand_changed")
        self.assertEqual(rows["keyword research process step by step guide"]["bucket"], "ranking_gain")
        self.assertEqual(rows["why is my blog traffic dropping"]["bucket"], "lost_query")
        self.assertEqual(rows["how to measure content roi"]["bucket"], "new_query")
        self.assertEqual(rows["what are pillar pages"]["bucket"], "steady")      # under the noise floor
        self.assertEqual(rows["how to write a content brief for freelance writers"]["bucket"], "click_loss_steady_rank")
        self.assertEqual(sum(d["buckets"].values()), len(d["rows"]))
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "pages.csv")))

    def test_labels_without_observations(self):
        _, d = self.run_cmp()
        rows = self.rows(d)
        self.assertEqual(rows["how to repurpose a webinar into blog posts"]["ai_label"], "probable")
        self.assertEqual(rows["what is a content brief"]["ai_label"], "possible")
        self.assertEqual(rows["content brief template"]["ai_label"], "unclear")   # Low never labelled AI
        self.assertEqual(rows["content brief template"]["ai_label_text"], "click loss, cause unclear")

    def test_observations_upgrade_and_downgrade(self):
        _, d = self.run_cmp("--observations", fx("observations_sample.json"))
        rows = self.rows(d)
        self.assertEqual(rows["what is a content brief"]["ai_label"], "observed")
        self.assertEqual(rows["why use internal links"]["ai_label"], "absent_seen")
        self.assertEqual(rows["how to do a content audit"]["ai_label"], "probable")   # unknown check -> score
        pages = {p["page"]: p for p in d["pages"]}
        self.assertEqual(pages["https://example.com/blog/internal-links/"]["ai_clicks_lost"], 0)
        top = [p["page"] for p in d["top_pages"]]
        self.assertEqual(top[0], "https://example.com/blog/content-brief/")
        self.assertEqual([p["ai_clicks_lost"] for p in d["top_pages"]],
                         sorted([p["ai_clicks_lost"] for p in d["top_pages"]], reverse=True))
        self.assertEqual(pages["https://example.com/blog/content-brief/"]["cited"], 1)

    def test_ai_report_join_and_actions(self):
        _, d = self.run_cmp("--ai-report", fx("ai_report.csv"))
        pages = {p["page"]: p for p in d["pages"]}
        self.assertEqual(pages["https://example.com/blog/content-brief/"]["action"],
                         "keep AI visibility, add a reason to click")
        self.assertEqual(pages["https://example.com/blog/repurpose-webinar/"]["ai_impressions"], 0)
        self.assertFalse(d["warnings"])

    def test_answer_directly_candidate(self):
        b = os.path.join(self.tmp, "b.csv")
        a = os.path.join(self.tmp, "a.csv")
        for path, clicks in ((b, 200), (a, 120)):
            with open(path, "w", newline="") as fh:
                w = csv.writer(fh)
                w.writerow(["query", "page", "clicks", "impressions", "position"])
                w.writerow(["how to start a podcast with no audience", "https://example.com/blog/start/", clicks, 4000, 3])
                w.writerow(["how long should a blog post be", "https://example.com/blog/start/", clicks, 4000, 3])
        _, d = self.run_cmp("--ai-report", fx("ai_report.csv"), before=b, after=a)
        self.assertEqual(d["pages"][0]["action"], "candidate: answer the question more directly")

    def test_capped_ai_report_warns(self):
        _, d = self.run_cmp("--ai-report", fx("ai_report_capped.csv"))
        self.assertTrue(any("1,000 rows" in w for w in d["warnings"]))
        pages = {p["page"]: p for p in d["pages"]}
        self.assertIsNone(pages["https://example.com/blog/repurpose-webinar/"]["ai_impressions"])

    def test_unequal_periods_fail(self):
        r, _ = self.run_cmp(days=("90", "28"))
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stderr.strip(),
                         "The two periods are 90 and 28 days; use equal lengths so the comparison is fair.")

    def test_missing_days_fail(self):
        r = run_script("aio_compare.py", "--before", fx("gsc_before.csv"), "--after", fx("gsc_after.csv"),
                       "--prepared", fx("prepared_sample.json"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("--before-days", r.stderr)

    def test_old_period_warns(self):
        _, d = self.run_cmp("--before-start", "2025-06-01", "--now", "2026-12-03")
        self.assertTrue(any("16 months" in w for w in d["warnings"]))
        _, d = self.run_cmp("--before-start", "2026-06-01", "--now", "2026-12-03")
        self.assertFalse(any("16 months" in w for w in d["warnings"]))

    def test_no_page_column_fails(self):
        r, _ = self.run_cmp(before=fx("gsc_before.csv"), after=fx("ai_report.csv"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("missing column", r.stderr)
        self.assertNotIn("Traceback", r.stderr)


class TestClassify(unittest.TestCase):
    def test_ranking_drop_beats_impression_drop(self):
        import aio_compare as cmp
        b = {"clicks": 40.0, "impressions": 1686.0, "position": 24.3}
        a = {"clicks": 13.0, "impressions": 451.0, "position": 40.8}
        self.assertEqual(cmp.classify(b, a, 1.0, 0.30, 31)[0], "ranking_loss")

    def test_steady_rank_demand_change_still_demand(self):
        import aio_compare as cmp
        b = {"clicks": 14.0, "impressions": 196.0, "position": 4.0}
        a = {"clicks": 82.0, "impressions": 1844.0, "position": 4.2}
        self.assertEqual(cmp.classify(b, a, 1.0, 0.30, 31)[0], "demand_changed")


if __name__ == "__main__":
    unittest.main()
