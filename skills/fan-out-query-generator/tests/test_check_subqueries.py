import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from helpers import cli, fx, load, tmpdir, write  # noqa: E402
import check_subqueries as cs  # noqa: E402
import fanout_common as fc  # noqa: E402
import plan_targets as pt  # noqa: E402

D = tmpdir()
TARGETS = f"{D}/targets.json"
pt.main(["--gsc", fx("gsc_query_page.csv"), "--exclude-brand", "acme", "--today", "2026-12-03", "--out", TARGETS])


def run(drafts_path, *extra):
    out = f"{D}/sq.json"
    cs.main(["--targets", TARGETS, "--subqueries", drafts_path, "--out", out, *extra])
    return {t["query"]: t for t in load(out)["targets"]}, load(out)


class BadDraftTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.by, cls.full = run(fx("drafts_bad.json"))

    def reasons(self, q):
        return {r["text"]: r["reason"] for r in self.by[q]["rejected"]}

    def test_unknown_type_rejected(self):
        r = self.reasons("what is podcast transcription")
        self.assertIn("unknown type", r["podcast transcription faq"])
        self.assertIn("unknown type", r["podcast transcription prices"])

    def test_pricing_dropped_on_definition_query(self):
        r = self.reasons("what is podcast transcription")
        self.assertIn("pricing question", r["how much does podcast transcription cost"])
        self.assertIn("comparison wording", r["otter vs descript"])

    def test_year_rewritten_when_fresh_stripped_when_not(self):
        fresh = self.by["podcast transcription software"]["rewritten"][0]
        self.assertEqual(fresh["to"], "best podcast transcription software 2026")
        info = self.by["what is podcast transcription"]["rewritten"][0]
        self.assertEqual(info["to"], "podcast transcription guide")

    def test_plural_duplicate_dropped(self):
        r = self.reasons("what is podcast transcription")
        self.assertIn("near-duplicate", r["podcast transcription tools for beginners"])

    def test_under_min_warns_without_padding(self):
        t = self.by["what is podcast transcription"]
        self.assertEqual(len(t["subqueries"]), 2)
        self.assertTrue(any("not padded" in w or "rather than padded" in w for w in t["warnings"]))
        self.assertIn("implicit need", t["skipped_types"])

    def test_fixed_disclaimers(self):
        self.assertEqual(self.full["sample_note"], fc.SAMPLE_NOTE)
        self.assertEqual(self.full["variance_note"], fc.VARIANCE_NOTE)

    def test_every_kept_item_has_a_valid_type_and_source(self):
        for t in self.by.values():
            for s in t["subqueries"]:
                self.assertIn(s["type"], fc.TYPES)
                self.assertIn(s["source"], (fc.FROM_GSC, fc.GENERATED))


class MergeAndCapTests(unittest.TestCase):
    def test_gsc_beats_generated(self):
        d = tmpdir()
        drafts = write(d, "d.json", """{"podcast transcription software": [
          {"text": "transcribe podcast episodes", "type": "next step"},
          {"text": "how much does podcast transcription cost", "type": "implicit need"}]}""")
        by, _ = run(drafts)
        items = by["podcast transcription software"]["subqueries"]
        texts = {s["text"]: s for s in items}
        self.assertIn("transcribe podcast episode", texts)       # the real query text wins
        self.assertEqual(texts["transcribe podcast episode"]["source"], fc.FROM_GSC)
        self.assertEqual(texts["transcribe podcast episode"]["type"], "next step")
        self.assertNotIn("transcribe podcast episodes", texts)

    def test_cap_keeps_type_spread(self):
        d = tmpdir()
        items = [{"text": f"podcast transcription for {w}", "type": "contextual variation"}
                 for w in ["lawyers", "teachers", "doctors", "coaches", "churches", "journalists",
                           "researchers", "students", "therapists", "realtors"]]
        items += [{"text": "why transcripts help podcast seo", "type": "implicit need"},
                  {"text": "podcast transcription versus captions", "type": "disambiguation"},
                  {"text": "turn a transcript into show notes", "type": "next step"}]
        import json
        drafts = write(d, "d.json", json.dumps({"podcast transcription software": items}))
        by, _ = run(drafts, "--max", "8")
        kept = by["podcast transcription software"]["subqueries"]
        self.assertEqual(len(kept), 8)
        types = {s["type"] for s in kept}
        self.assertTrue({"implicit need", "disambiguation", "next step", "contextual variation"} <= types)
        self.assertTrue(any("over the cap" in r["reason"] for r in by["podcast transcription software"]["rejected"]))

    def test_ids_are_stable(self):
        a = run(fx("drafts_good.json"))[1]
        b = run(fx("drafts_good.json"))[1]
        self.assertEqual(a, b)
        self.assertEqual(a["targets"][0]["subqueries"][0]["id"], "t1-s1")


class FailureTests(unittest.TestCase):
    def test_bad_json(self):
        d = tmpdir()
        r = cli("check_subqueries.py", "--targets", TARGETS, "--subqueries", write(d, "x.json", "{not json"))
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(len(r.stderr.strip().splitlines()), 1)

    def test_empty_drafts(self):
        d = tmpdir()
        r = cli("check_subqueries.py", "--targets", TARGETS, "--subqueries", write(d, "x.json", "{}"))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no sub-queries", r.stderr)

    def test_targets_without_list(self):
        d = tmpdir()
        r = cli("check_subqueries.py", "--targets", write(d, "t.json", "{}"), "--subqueries", fx("drafts_good.json"))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("plan_targets.py", r.stderr)


if __name__ == "__main__":
    unittest.main()
