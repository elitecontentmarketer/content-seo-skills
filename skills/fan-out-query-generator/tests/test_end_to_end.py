import glob
import json
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from helpers import SCRIPTS, SKILL, fx, load, tmpdir  # noqa: E402
import audit_pages  # noqa: E402
import build_report  # noqa: E402
import check_subqueries  # noqa: E402
import plan_targets  # noqa: E402
import score_coverage  # noqa: E402
import stubfetch  # noqa: E402


def read(p: str) -> str:
    with open(p, encoding="utf-8") as fh:
        return fh.read()


def pipeline() -> tuple:
    d = tmpdir()
    p = {k: f"{d}/{k}.json" for k in ("targets", "subq", "pages", "cand", "judged", "report")}
    plan_targets.main(["--gsc", fx("gsc_query_page.csv"), "--exclude-brand", "acme", "--today", "2026-12-03",
                       "--out", p["targets"]])
    check_subqueries.main(["--targets", p["targets"], "--subqueries", fx("drafts_good.json"), "--out", p["subq"]])
    audit_pages.main(["--pages-from", p["targets"], "--out", p["pages"]],
                     fetcher=stubfetch.StubFetcher(stubfetch.SITE))
    score_coverage.main(["--subqueries", p["subq"], "--pages", p["pages"], "--targets", p["targets"], "--out", p["cand"]])
    cand = load(p["cand"])
    for c in cand["cells"]:      # stand-in for the agent: accept every candidate as-is
        c["status"] = c["candidate"].rstrip("?").replace("not_checked", "cannot_judge")
    with open(p["judged"], "w") as fh:
        json.dump(cand, fh)
    build_report.main(["--targets", p["targets"], "--subqueries", p["subq"], "--pages", p["pages"],
                       "--judged", p["judged"], "--gsc", fx("gsc_query_page.csv"),
                       "--out-json", p["report"], "--out-csv", f"{d}/m.csv"])
    outs = {k: read(v) for k, v in p.items()}
    outs["csv"] = read(f"{d}/m.csv")
    return outs


class EndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.a = pipeline()
        cls.b = pipeline()

    def test_deterministic(self):
        for k in self.a:
            self.assertEqual(self.a[k], self.b[k], k)

    def test_report_shape(self):
        r = json.loads(self.a["report"])
        self.assertEqual(r["rerun_on"], "2027-03-03")
        self.assertTrue(r["fix_first"])
        self.assertTrue(any(c["kind"] == "competing_pages" for c in r["check_first"]))
        self.assertTrue(any(c["kind"] == "over_split" for c in r["check_first"]))

    def test_no_private_data_in_outputs(self):
        blob = "\n".join(self.a.values())
        self.assertIsNone(re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", blob))
        self.assertIsNone(re.search(r"(AIza[0-9A-Za-z_\-]{20,}|sk-[A-Za-z0-9]{20,}|api[_-]?key)", blob, re.I))


class Static(unittest.TestCase):
    def scripts(self):
        return [p for p in glob.glob(os.path.join(SCRIPTS, "*.py"))]

    def test_no_hardcoded_year_in_scripts(self):
        for p in self.scripts():
            src = read(p)
            self.assertIsNone(re.search(r"(?<![\d.])20[1-3]\d(?![\d])", src), os.path.basename(p))

    def test_skill_md_length(self):
        lines = read(os.path.join(SKILL, "SKILL.md")).splitlines()
        self.assertLess(len(lines), 300)

    def test_no_schema_llms_or_chunking_advice(self):
        for p in self.scripts():
            src = read(p).lower()
            for bad in ("llms.txt", "schema.org", "faqpage", "chunk"):
                self.assertNotIn(bad, src, os.path.basename(p))
        for line in read(os.path.join(SKILL, "SKILL.md")).lower().splitlines():
            if re.search(r"llms\.txt|schema|structured data|chunk", line):
                self.assertRegex(line, r"\b(not|no|never|don't|nothing|skip)\b", line)


if __name__ == "__main__":
    unittest.main()
