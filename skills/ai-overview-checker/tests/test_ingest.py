import json
import os
import tempfile
import unittest

import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
from helpers import fx, run_script, load  # noqa: E402
import aio_ingest as ing  # noqa: E402
from aio_common import normalise_url, AioError  # noqa: E402
import datetime as dt

PAGES = {normalise_url(u): u for u in ["https://example.com/blog/content-brief/", "https://example.com/blog/a/"]}
PREP = {}


def dfs(name):
    return ing.parse_dataforseo(load(fx("raw", "dataforseo", name)))


def sap(name):
    return ing.parse_serpapi(load(fx("raw", "serpapi", name)))


def obs(rec, now="2026-12-03", prepared=None):
    return ing.observe(rec, PAGES, "example.com", dt.date.fromisoformat(now), prepared or PREP)


class TestStatus(unittest.TestCase):
    def test_dataforseo_present_cited_rank(self):
        o = obs(dfs("dataforseo_present.json"))
        self.assertEqual(o["status"], "present")
        self.assertEqual(o["label"], "observed")
        self.assertEqual(o["user_citation"], "cited")
        self.assertEqual(o["user_rank"], 14)
        self.assertTrue(o["cited_outside_top10"])
        self.assertEqual(o["citation_wording"], "cited, ranking 14")
        self.assertEqual(len(o["cited"]), 2)
        joined = json.dumps(o).lower()
        self.assertNotIn("warning", joined)          # informational, never a warning

    def test_dataforseo_absent_needs_async(self):
        self.assertEqual(dfs("dataforseo_absent_async_on.json")["status"], "absent")
        off = dfs("dataforseo_absent_async_off.json")
        self.assertEqual(off["status"], "unknown")
        self.assertIn("load_async_ai_overview", off["reason"])

    def test_dataforseo_echo_missing_is_unknown(self):
        d = load(fx("raw", "dataforseo", "dataforseo_absent_async_on.json"))
        del d["tasks"][0]["data"]["load_async_ai_overview"]
        self.assertEqual(ing.parse_dataforseo(d)["status"], "unknown")

    def test_dataforseo_error_unknown(self):
        r = dfs("dataforseo_error.json")
        self.assertEqual(r["status"], "unknown")
        self.assertIn("40501", r["reason"])
        self.assertEqual(obs(r)["user_citation"], "n/a")

    def test_domain_cited_other_page(self):
        self.assertEqual(obs(dfs("dataforseo_domain_other.json"))["user_citation"], "domain_cited_other_page")

    def test_not_cited(self):
        o = obs(sap("serpapi_token_followed.json"))
        self.assertEqual(o["status"], "present")
        self.assertEqual(o["user_citation"], "not_cited")

    def test_serpapi_cases(self):
        self.assertEqual(sap("serpapi_inline.json")["status"], "present")
        self.assertEqual(sap("serpapi_token_followed.json")["status"], "present")
        self.assertEqual(sap("serpapi_token_expired.json")["status"], "unknown")
        self.assertEqual(sap("serpapi_token_unfollowed.json")["status"], "unknown")
        self.assertEqual(sap("serpapi_absent.json")["status"], "absent")

    def test_stale_boundary(self):
        r = dfs("dataforseo_absent_async_on.json")       # checked 2026-12-02
        self.assertFalse(obs(r, "2027-01-01")["conditions"]["stale"])   # 30 days
        r = dfs("dataforseo_absent_async_on.json")
        self.assertTrue(obs(r, "2027-01-02")["conditions"]["stale"])    # 31 days

    def test_missing_conditions_rejected(self):
        d = load(fx("raw", "dataforseo", "dataforseo_present.json"))
        del d["tasks"][0]["data"]["device"]
        with self.assertRaises(AioError):
            obs(ing.parse_dataforseo(d))
        d = load(fx("raw", "dataforseo", "dataforseo_present.json"))
        del d["tasks"][0]["result"][0]["datetime"]
        with self.assertRaises(AioError):
            obs(ing.parse_dataforseo(d))


class TestErrorsAreUnknown(unittest.TestCase):
    AUTH = {"version": "0.1", "status_code": 40100, "status_message": "You are not authorized to access this resource.",
            "tasks": None}

    def test_auth_error_keeps_reason_and_settings(self):
        rec = ing.parse_dataforseo(self.AUTH)
        self.assertEqual(rec["status"], "unknown")
        self.assertIn("40100", rec["reason"])
        o = ing.observe(rec, PAGES, "example.com", dt.date(2026, 12, 3), {}, (),
                        {"country": "us", "language": "en", "device": "desktop"})
        self.assertEqual(o["label"], "unknown")
        self.assertEqual(o["conditions"]["country"], "us")
        self.assertTrue(any("40100" in e for e in o["evidence"]))

    def test_cli_good_file_survives_a_401(self):
        d = tempfile.mkdtemp()
        with open(fx("raw", "dataforseo", "dataforseo_present.json")) as fh, \
                open(os.path.join(d, "1.json"), "w") as out:
            out.write(fh.read())
        with open(os.path.join(d, "2.json"), "w") as out:
            json.dump(self.AUTH, out)
        o = os.path.join(d, "obs.json")
        r = run_script("aio_ingest.py", "--raw", d, "--provider", "dataforseo", "--prepared",
                       fx("prepared_sample.json"), "--pages", fx("pages.csv"), "--now", "2026-12-03", "--out", o)
        self.assertEqual(r.returncode, 0, r.stderr)
        res = load(o)
        self.assertEqual(res["counts"]["present"], 1)
        self.assertEqual(res["counts"]["unknown"], 1)


class TestNormalise(unittest.TestCase):
    def test_cases(self):
        want = "example.com/blog/post"
        for u in ["https://www.example.com/blog/post/", "http://example.com/blog/post",
                  "https://EXAMPLE.com/blog/post/?utm_source=x&utm_medium=y", "https://example.com/blog/post/#top",
                  "https://example.com/blog/post/index.html", "https://example.com/blog/post/?gclid=1&fbclid=2"]:
            self.assertEqual(normalise_url(u), want, u)
        self.assertEqual(normalise_url("https://example.com/p/?id=3&utm_source=x"), "example.com/p?id=3")


class TestValidation(unittest.TestCase):
    def test_hit_rates_and_too_few(self):
        rows = []
        for i in range(6):
            rows.append({"check": "validation", "bucket": "High", "status": "present" if i < 4 else "absent"})
        rows += [{"check": "validation", "bucket": "Low", "status": "absent"}] * 2
        rows += [{"check": "validation", "bucket": "Low", "status": "unknown"}] * 5
        rows += [{"check": "priority", "bucket": "Medium", "status": "present"}] * 9
        v = ing.validation(rows)
        self.assertEqual(v["High"], {"present": 4, "checked": 6, "verdict": "enough to read"})
        self.assertEqual(v["Low"]["checked"], 2)
        self.assertEqual(v["Low"]["verdict"], "too few to judge")
        self.assertEqual(v["Medium"]["checked"], 0)


class TestCli(unittest.TestCase):
    def test_cli_happy(self):
        out = os.path.join(tempfile.mkdtemp(), "o.json")
        r = run_script("aio_ingest.py", "--raw", fx("raw", "dataforseo"), "--provider", "dataforseo",
                       "--prepared", fx("prepared_sample.json"), "--pages", fx("pages.csv"),
                       "--now", "2026-12-03", "--out", out)
        self.assertEqual(r.returncode, 0, r.stderr)
        d = load(out)
        self.assertEqual(d["counts"]["present"] + d["counts"]["absent"] + d["counts"]["unknown"], d["counts"]["checked"])
        self.assertIn("High", d["validation"])

    def test_cli_empty_dir_fails(self):
        r = run_script("aio_ingest.py", "--raw", tempfile.mkdtemp(), "--provider", "dataforseo",
                       "--prepared", fx("prepared_sample.json"), "--pages", fx("pages.csv"))
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("Traceback", r.stderr)

    def test_cli_bad_json_fails(self):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "x.json"), "w") as fh:
            fh.write("{not json")
        r = run_script("aio_ingest.py", "--raw", d, "--provider", "serpapi",
                       "--prepared", fx("prepared_sample.json"), "--pages", fx("pages.csv"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("not valid JSON", r.stderr)


if __name__ == "__main__":
    unittest.main()


class TestGoogleRedirectLinks(unittest.TestCase):
    """DataForSEO can return google.com/goto links instead of the cited page (seen in a live run, 2026-12)."""

    def test_hidden_reference_makes_citation_unknown_not_absent(self):
        rec = dfs("dataforseo_goto_hidden.json")
        self.assertEqual(rec["status"], "present")
        self.assertNotIn("google.com", json.dumps(rec["cited"]))
        o = obs(rec)
        self.assertEqual(o["user_citation"], "unknown")
        self.assertTrue(any("redirect" in e for e in o["evidence"]))

    def test_breadcrumb_host_matches_own_site(self):
        o = obs(dfs("dataforseo_goto_own_site.json"))
        self.assertEqual(o["user_citation"], "site_cited_page_unknown")

    def test_organic_goto_has_no_url(self):
        rec = dfs("dataforseo_goto_hidden.json")
        self.assertIsNone(rec["organic"][0]["url"])
        self.assertEqual(rec["organic"][0]["host"], "other.com")


class TestGotoConverter(unittest.TestCase):
    """aio_goto.py collects hidden links; saved goto_url_converter responses resolve them."""

    def test_converter_resolves_own_page_to_cited(self):
        goto = ing.load_goto(fx("goto", "converter_own_site.json"))
        self.assertEqual(goto["CAESabc2"], "https://example.com/blog/content-brief/")  # text fragment dropped
        self.assertNotIn("CAESzzz", goto)  # a link the converter could not resolve stays hidden
        rec = ing.parse_dataforseo(load(fx("raw", "dataforseo", "dataforseo_goto_own_site.json")), goto)
        self.assertNotIn("google.com", json.dumps(rec["cited"]))
        self.assertEqual(obs(rec)["user_citation"], "cited")

    def test_failed_converter_changes_nothing(self):
        goto = ing.load_goto(fx("goto", "converter_failed.json"))
        self.assertEqual(goto, {})
        o = obs(ing.parse_dataforseo(load(fx("raw", "dataforseo", "dataforseo_goto_hidden.json")), goto))
        self.assertEqual(o["user_citation"], "unknown")

    def test_plain_mapping_and_www_form_match(self):
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "map.json")
            with open(f, "w") as fh:
                json.dump({"https://www.google.com/goto?url=CAESabc2": "https://example.com/blog/content-brief/"}, fh)
            self.assertEqual(ing.load_goto(f), {"CAESabc2": "https://example.com/blog/content-brief/"})

    def test_aio_goto_writes_batches_and_ingest_uses_them(self):
        with tempfile.TemporaryDirectory() as d:
            req = os.path.join(d, "req")
            r = run_script("aio_goto.py", "--raw", fx("raw", "dataforseo"), "--out", req)
            self.assertEqual(r.returncode, 0, r.stderr)
            body = load(os.path.join(req, "1.json"))
            links = body[0]["goto_urls"]
            self.assertEqual(len(links), len(set(links)))
            self.assertIn("https://google.com/goto?url=CAESabc2", links)
            out = os.path.join(d, "obs.json")
            r = run_script("aio_ingest.py", "--raw", fx("raw", "dataforseo", "dataforseo_goto_own_site.json"),
                           "--provider", "dataforseo", "--prepared", fx("prepared_sample.json"),
                           "--pages", fx("pages.csv"), "--now", "2026-12-03",
                           "--goto", fx("goto"), "--out", out)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(load(out)["observations"][0]["user_citation"], "cited")

    def test_no_links_is_not_an_error(self):
        with tempfile.TemporaryDirectory() as d:
            r = run_script("aio_goto.py", "--raw", fx("raw", "dataforseo", "dataforseo_present.json"),
                           "--out", os.path.join(d, "req"))
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("nothing to convert", r.stdout)
