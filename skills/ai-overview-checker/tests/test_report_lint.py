import os
import tempfile
import unittest

import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
from helpers import fx, run_script, load  # noqa: E402
import aio_lint  # noqa: E402


class TestReportData(unittest.TestCase):
    def test_join(self):
        tmp = tempfile.mkdtemp()
        c = os.path.join(tmp, "c.json")
        r = run_script("aio_compare.py", "--before", fx("gsc_before.csv"), "--after", fx("gsc_after.csv"),
                       "--before-days", "90", "--after-days", "90", "--prepared", fx("prepared_sample.json"),
                       "--observations", fx("observations_sample.json"), "--out", c)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = os.path.join(tmp, "r.json")
        r = run_script("aio_report.py", "--prepared", fx("prepared_sample.json"), "--observations",
                       fx("observations_sample.json"), "--compare", c, "--out", out)
        self.assertEqual(r.returncode, 0, r.stderr)
        d = load(out)
        self.assertEqual(sum(d["buckets"].values()), d["rows_total"])
        for k in ("observed", "likely", "unknown"):
            self.assertIn(k, d["evidence_levels"])
        self.assertEqual(d["evidence_levels"]["observed"], 3)
        self.assertEqual(d["tiles"]["checked_live"], 5)
        self.assertTrue(d["caveats"])
        self.assertEqual(d["top_pages"][0]["page"], "https://example.com/blog/content-brief/")

    def test_bad_prepared(self):
        tmp = tempfile.mkdtemp()
        p = os.path.join(tmp, "x.json")
        with open(p, "w") as fh:
            fh.write('{"rows": []}')
        r = run_script("aio_report.py", "--prepared", p)
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("Traceback", r.stderr)


class TestLint(unittest.TestCase):
    def test_golden_passes(self):
        r = run_script("aio_lint.py", "--report", fx("golden_report.md"), "--observations", fx("observations_sample.json"))
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_bad_phrases(self):
        bad = {
            "Add an llms.txt file.": "llms.txt",
            "Add AI schema to the page.": "AI schema",
            "Optimize for AI answers.": "optimize for AI",
            "AI Overviews took 23% of your clicks.": "share of the user's clicks",
            "This free check shows it.": "free",
        }
        for text, needle in bad.items():
            probs = aio_lint.lint(text, present_count=3)
            self.assertTrue(probs and needle in probs[0], text)

    def test_has_aio_needs_present(self):
        self.assertTrue(aio_lint.lint("This query has an AI Overview.", present_count=0))
        self.assertFalse(aio_lint.lint("This query has an AI Overview.", present_count=2))
        self.assertFalse(aio_lint.lint("Freelance writers are welcome.", present_count=0))
        self.assertFalse(aio_lint.lint("These are likely to show an AI Overview.", present_count=0))
        self.assertTrue(aio_lint.lint("This search shows an AI Overview.", present_count=0))

    def test_free_in_user_query_or_path_is_fine(self):
        self.assertFalse(aio_lint.lint('Lost 27 clicks on "free content calendar template".', present_count=1))
        self.assertFalse(aio_lint.lint("/blog/free-template-pack/ lost 27 clicks.", present_count=1))
        self.assertTrue(aio_lint.lint('Try this free fix on "content calendar template".', present_count=1))

    def test_wider_claim_forms(self):
        for text in ("This query is showing an AI Overview.", "There is an AI Overview on this search.",
                     "There's an AI Overview here.", "It gets an AI Overview now."):
            self.assertTrue(aio_lint.lint(text, present_count=0), text)
        for text in ("AI Overviews took 40% of your traffic.", "That is 40 percent of your clicks.",
                     "They took 12.5% of the site's visits."):
            probs = aio_lint.lint(text, present_count=3)
            self.assertTrue(probs and "share of the user's clicks" in probs[0], text)

    def test_has_aio_must_name_an_observed_query(self):
        seen = ["what is a content brief"]
        self.assertFalse(aio_lint.lint('"what is a content brief" has an AI Overview.', 1, seen))
        self.assertTrue(aio_lint.lint('"how to start a podcast" has an AI Overview.', 1, seen))
        self.assertTrue(aio_lint.lint("This search shows an AI Overview.", 1, seen))

    def test_cli_uses_observed_queries(self):
        import tempfile
        p = os.path.join(tempfile.mkdtemp(), "r.md")
        with open(p, "w") as fh:
            fh.write('"how to start a podcast" has an AI Overview.\n')
        r = run_script("aio_lint.py", "--report", p, "--observations", fx("observations_sample.json"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("names no query", r.stderr)


if __name__ == "__main__":
    unittest.main()
