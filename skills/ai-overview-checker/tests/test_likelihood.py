import unittest

import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
from helpers import run_script, load  # noqa: F401  # noqa: E402
import aio_likelihood as lk  # noqa: E402


class TestLikelihood(unittest.TestCase):
    def test_first_word_points(self):
        self.assertEqual(lk.score("how to bake")["signals"]["first_word"], 45)
        self.assertEqual(lk.score("why is it")["signals"]["first_word"], 40)
        self.assertEqual(lk.score("where is it")["signals"]["first_word"], 35)
        self.assertEqual(lk.score("what is seo")["signals"]["first_word"], 33)
        self.assertEqual(lk.score("who owns this")["signals"]["first_word"], 25)
        # Table 4 words with their own rate (n >= 50)
        self.assertEqual(lk.score("when is easter")["signals"]["first_word"], 39)
        self.assertEqual(lk.score("is seo dead")["signals"]["first_word"], 30)
        self.assertEqual(lk.score("are dogs smart")["signals"]["first_word"], 36)
        self.assertEqual(lk.score("has google changed")["signals"]["first_word"], 43)
        self.assertEqual(lk.score("did google change")["signals"]["first_word"], 21)
        # small samples (n < 50) get the pooled question-form points, with n in the evidence
        for q in ("can dogs swim", "does seo work", "which cms", "do backlinks matter", "was it down"):
            s = lk.score(q)
            self.assertEqual(s["signals"]["first_word"], 35, q)
            self.assertTrue(any("n" in e and "too few" in e for e in s["evidence"]), q)
        self.assertEqual(lk.score("should i blog")["signals"]["first_word"], 35)

    def test_points_follow_rates(self):
        words = lk.TABLE["words"]
        ordered = sorted(words, key=lambda w: -float(words[w]["rate"].rstrip("%")))
        pts = [words[w]["points"] for w in ordered]
        self.assertEqual(pts, sorted(pts, reverse=True))

    def test_tokenisation_variants(self):
        self.assertEqual(lk.score("how-to guide")["signals"]["first_word"], 45)
        self.assertEqual(lk.score("What's a backlink")["signals"]["first_word"], 33)
        self.assertEqual(lk.score("whats a backlink")["signals"]["first_word"], 33)
        self.assertEqual(lk.score("how's it going")["signals"]["first_word"], 45)

    def test_questions_at_least_medium(self):
        for q in ("who is jane doe", "is seo dead", "did x", "who", "do it", "why?"):
            self.assertEqual(lk.score(q)["bucket"], "Medium", q)
        self.assertEqual(lk.score("did x")["signals"].get("question_floor"), lk.MEDIUM)
        self.assertEqual(lk.score("did x", "beauty")["bucket"], "Medium")   # a negative nudge cannot sink it
        self.assertEqual(lk.score("podcast hosting")["bucket"], "Low")

    def test_double_count_caveat(self):
        self.assertTrue(any("counted twice" in c for c in lk.CAVEATS))

    def test_word_count_table(self):
        expect = {1: 4, 2: 0, 3: 5, 4: 10, 5: 18, 6: 22, 8: 22}
        for n, pts in expect.items():
            q = " ".join(["word"] * n)
            self.assertEqual(lk.score(q)["signals"]["word_count"], pts, n)
        self.assertEqual(lk.score("how to write a content brief")["signals"]["word_count"], 28)

    def test_non_question_six_plus_gets_22(self):
        s = lk.score("content calendar template for small teams")
        self.assertEqual(s["score"], 22)
        self.assertEqual(s["bucket"], "Low")

    def test_one_word_never_high(self):
        for w in ["how", "why", "seo", "what?"]:
            for topic in [None, "hobbies", "science"]:
                self.assertNotEqual(lk.score(w, topic)["bucket"], "High", (w, topic))

    def test_buckets(self):
        self.assertEqual(lk.score("how to write a content brief")["bucket"], "High")
        self.assertEqual(lk.score("what is seo")["bucket"], "Medium")
        self.assertEqual(lk.score("podcast hosting")["bucket"], "Low")

    def test_intent_never_changes_score(self):
        a = lk.score("best podcast hosting platforms")
        b = lk.score("blue podcast hosting platforms")
        self.assertEqual(a["intent"], "commercial")
        self.assertEqual(b["intent"], "informational")
        self.assertEqual(a["score"], b["score"])
        self.assertNotIn("intent", a["signals"])
        self.assertIsInstance(a["intent"], str)

    def test_topic_nudge_weak_and_last(self):
        s = lk.score("knitting blog ideas for beginners", "hobbies")
        self.assertEqual(s["score"], 18 + 10)  # 5 words + hobbies
        self.assertTrue(s["topic_weak"])
        g = lk.score_with_topics("knitting blog ideas for beginners", None)
        self.assertTrue(any("guessed from keywords" in e for e in g["evidence"]))
        o = lk.score_with_topics("knitting blog ideas for beginners", {"knitting blog ideas for beginners": "science"})
        self.assertEqual(o["topic"], "science")

    def test_deterministic(self):
        self.assertEqual(lk.score("how to write a content brief"), lk.score("how to write a content brief"))

    def test_cli_paste(self):
        r = run_script("aio_likelihood.py", "--queries", "-", stdin="how to start a podcast\nseo\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('"bucket"', r.stdout)

    def test_cli_empty_fails_plainly(self):
        r = run_script("aio_likelihood.py", "--queries", "-", stdin="\n\n")
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("Traceback", r.stderr)


if __name__ == "__main__":
    unittest.main()
