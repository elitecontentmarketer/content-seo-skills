"""Offline tests for the keyword-density skill. Run:
    python3 -m unittest discover -s skills/keyword-density/tests -t skills/keyword-density
"""
import csv
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "scripts")
FIX = os.path.join(HERE, "fixtures")
sys.path.insert(0, SCRIPTS)

import kdlib  # noqa: E402
import fetch_pages  # noqa: E402
import check_pages  # noqa: E402
from seokit import Response, FetchError  # noqa: E402

TH = {"stuff_density": 2.0, "strong_density": 3.0, "min_words_density": 300, "run_length": 3, "spam_run": 5,
      "heading_share": 0.5, "list_items": 8,
      "title_cover": 0.8, "dist_min_words": 600, "gap_min_impr": 10, "gap_cov": 0.5}
FILLER = ("alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima mike november oscar papa "
          "quebec romeo sierra tango uniform victor whiskey xray yankee zulu").split()


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def load(path):
    return json.loads(read(path))


def write(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def run(script, *args, cwd=None):
    r = subprocess.run([sys.executable, os.path.join(SCRIPTS, script), *args], capture_output=True, text=True,
                       timeout=120, cwd=cwd, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    return r.returncode, r.stdout, r.stderr


def filler(n, offset=0):
    return [FILLER[(i + offset) % len(FILLER)] for i in range(n)]


def synth_page(blocks, title="", h1s=(), headings=None, url="https://example.com/p/"):
    heads = headings if headings is not None else [[1, h] for h in h1s]
    rec = {"url": url, "title": title, "h1s": list(h1s), "headings": heads, "meta_description": "", "slug": "p",
           "site_name": "", "blocks": list(blocks), "boilerplate_list_blocks": []}
    return fetch_pages.finish([rec], {"skipped": {}})["pages"][0]


def ids(result):
    return [f["id"] for f in result["findings"]]


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kdtest")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def path(self, name):
        return os.path.join(self.tmp, name)

    def html_dir(self, *names):
        d = tempfile.mkdtemp(dir=self.tmp)
        for n in names:
            src = os.path.join(FIX, n)
            if os.path.isdir(src):
                for f in sorted(os.listdir(src)):
                    shutil.copy(os.path.join(src, f), os.path.join(d, os.path.basename(src) + "_" + f))
            else:
                shutil.copy(src, d)
        return d

    def pipeline(self, names, gsc=None, extra_targets=()):
        d = self.html_dir(*names)
        pages, targets = self.path("pages.json"), self.path("targets.json")
        rc, _, err = run("fetch_pages.py", "--html-dir", d, "--out", pages)
        self.assertEqual(rc, 0, err)
        args = ["--pages", pages, "--out", targets] + (["--gsc", gsc] if gsc else []) + list(extra_targets)
        rc, _, err = run("pick_targets.py", *args)
        self.assertEqual(rc, 0, err)
        pf, of, rep, fixes = (self.path(x) for x in ("pf.json", "of.json", "rep.json", "fixes.csv"))
        rc, _, err = run("check_pages.py", "--pages", pages, "--targets", targets, "--out", pf, "--csv", self.path("pages.csv"))
        self.assertEqual(rc, 0, err)
        rc, _, err = run("check_overlap.py", "--pages", pages, "--targets", targets, "--out", of)
        self.assertEqual(rc, 0, err)
        rc, _, err = run("rank_findings.py", "--page-findings", pf, "--overlap-findings", of, "--targets", targets,
                         "--out", rep, "--csv", fixes)
        self.assertEqual(rc, 0, err)
        return {"pages": load(pages), "targets": load(targets), "pf": load(pf), "of": load(of), "rep": load(rep),
                "fixes": read(fixes)}


class CountingTests(unittest.TestCase):
    def test_substring_trap(self):
        toks = kdlib.tokenize("I wrote this in Seoul, where seo agencies are everywhere. Two crms here.")
        self.assertEqual([k for _, _, k in kdlib.find_phrase(toks, "seo")], ["exact"])
        self.assertEqual([k for _, _, k in kdlib.find_phrase(toks, "crm")], ["variant"])

    def test_non_overlapping(self):
        self.assertEqual(len(kdlib.find_phrase(kdlib.tokenize("kw tool kw tool kw"), "kw tool kw")), 1)
        self.assertEqual(len(kdlib.find_phrase(kdlib.tokenize("kw tool kw tool kw tool kw"), "kw tool kw")), 2)

    def test_hyphen(self):
        toks = kdlib.tokenize("This on-page list. Each on page item.")
        self.assertEqual([k for _, _, k in kdlib.find_phrase(toks, "on page")], ["exact", "exact"])

    def test_variant_counts_in_grouped_only(self):
        words = filler(97) + ["crm", "tools", "x"]
        r = check_pages.check_page(synth_page([" ".join(words)]), {"query": "crm tool", "source": "gsc"}, TH)
        self.assertEqual(r["count"]["exact_count"], 0)
        self.assertEqual(r["count"]["variant_count"], 1)
        self.assertEqual(r["count"]["exact_density"], 0.0)
        self.assertEqual(r["count"]["grouped_density"], 1.0)

    def test_denominator_includes_stop_words(self):
        r = check_pages.check_page(synth_page(["the widget and the a of " + " ".join(filler(94))]),
                                   {"query": "widget", "source": "gsc"}, TH)
        self.assertEqual(r["count"]["total_words"], 100)
        self.assertEqual(r["count"]["exact_density"], 1.0)

    def test_stemmer_keeps_unrelated_words_apart(self):
        self.assertNotEqual(kdlib.stem("seoul"), kdlib.stem("seo"))
        self.assertEqual(kdlib.stem("tools"), "tool")
        self.assertEqual(kdlib.stem("categories"), "category")
        self.assertEqual(kdlib.stem("boxes"), "box")


class FramingAndStuffingTests(unittest.TestCase):
    def page_with_density(self, total, hits, word="widget"):
        words = filler(total - hits)
        step = max(1, len(words) // (hits + 1))
        for i in range(hits):
            words.insert((i + 1) * step + i, word)
        return synth_page([" ".join(words)])

    def test_low_density_is_never_a_finding(self):
        r = check_pages.check_page(self.page_with_density(1000, 2), {"query": "widget", "source": "gsc"}, TH)
        self.assertEqual(r["count"]["grouped_density"], 0.2)
        self.assertNotIn("stuff_density", ids(r))

    def test_short_page_high_density_no_finding(self):
        r = check_pages.check_page(self.page_with_density(250, 7), {"query": "widget", "source": "gsc"}, TH)
        self.assertEqual(r["count"]["grouped_density"], 2.8)
        self.assertNotIn("stuff_density", ids(r))

    def test_rule6_word_floor(self):
        r = check_pages.check_page(self.page_with_density(381, 8), {"query": "widget", "source": "gsc"}, TH)
        self.assertGreater(r["count"]["grouped_density"], 2.0)
        self.assertIn("stuff_density", ids(r))
        r = check_pages.check_page(self.page_with_density(238, 5), {"query": "widget", "source": "gsc"}, TH)
        self.assertGreater(r["count"]["grouped_density"], 2.0)
        self.assertNotIn("stuff_density", ids(r))

    def test_run_of_three_fires_two_does_not(self):
        base = ["Alpha bravo charlie delta.", "Echo foxtrot golf hotel."]
        three = ["Use seo tips here.", "More seo tips now.", "Last seo tips today."]
        r = check_pages.check_page(synth_page([" ".join(base + three + base)]), {"query": "seo tips", "source": "gsc"}, TH)
        self.assertIn("stuff_run", ids(r))
        r = check_pages.check_page(synth_page([" ".join(base + three[:2] + base)]), {"query": "seo tips", "source": "gsc"}, TH)
        self.assertNotIn("stuff_run", ids(r))

    def test_headings_share(self):
        hs = [[2, "SEO tips one"], [2, "SEO tips two"], [2, "SEO tips three"], [2, "Other"]]
        p = synth_page(["Alpha bravo. " * 30] + [h for _, h in hs], headings=hs)
        self.assertIn("stuff_run", ids(check_pages.check_page(p, {"query": "seo tips", "source": "gsc"}, TH)))
        hs = [[2, "SEO tips one"], [2, "Other"]]
        p = synth_page(["Alpha bravo. " * 30] + [h for _, h in hs], headings=hs)
        self.assertNotIn("stuff_run", ids(check_pages.check_page(p, {"query": "seo tips", "source": "gsc"}, TH)))

    def test_city_list_fires_and_is_spam_policy_example(self):
        with open(os.path.join(FIX, "keyword_list.html"), encoding="utf-8") as fh:
            from seokit import parse_html
            pg = parse_html(fh.read(), "https://example.com/roof-repair/")
        rec = fetch_pages.finish([fetch_pages.record(pg)], {"skipped": {}})["pages"][0]
        r = check_pages.check_page(rec, {"query": "roof repair", "source": "gsc"}, TH)
        self.assertIn("stuff_list", ids(r))
        self.assertTrue(r["spam_policy_example"])

    def test_ordinary_feature_list_is_not_spam_example(self):
        text = ("It has fast sync, dark mode, offline notes, shared folders, two factor login, "
                "audit history, bulk export, calendar view and tags.")
        segs = kdlib.is_keyword_list(text)
        self.assertTrue(segs)
        self.assertFalse(kdlib.looks_like_term_block(segs, "note app"))


class PlacementTests(Tmp):
    def test_missing_all_three_is_severity_3(self):
        out = self.pipeline(["missing_all.html"], extra_targets=["--override", "https://example.com/email-tools/=email warmup"])
        p = [it for it in out["rep"]["all"] if it["category"] == "P"]
        self.assertEqual(p[0]["missing"], ["title", "h1", "open"])
        self.assertEqual(p[0]["severity"], 3)

    def test_one_missing_is_severity_1_and_guess_lowers(self):
        body = " ".join(filler(80))
        pg = synth_page(["widget guide " + body], title="Widget guide", h1s=["All about gadgets"])
        r = check_pages.check_page(pg, {"query": "widget guide", "source": "gsc"}, TH)
        self.assertEqual(r["placement"]["missing"], ["h1"])
        pf = {"meta": {"thresholds": TH}, "pages": [r]}
        import rank_findings
        self.assertEqual([i["severity"] for i in rank_findings.page_items(pf) if i["category"] == "P"], [1])
        pg2 = synth_page([body], title="Gadgets", h1s=["Gadgets"])
        r2 = check_pages.check_page(pg2, {"query": "widget guide", "source": "guessed"}, TH)
        self.assertEqual(len(r2["placement"]["missing"]), 3)
        sev = [i["severity"] for i in rank_findings.page_items({"meta": {"thresholds": TH}, "pages": [r2]}) if i["category"] == "P"]
        self.assertEqual(sev, [2])

    def test_plural_title_is_variant_not_finding(self):
        out = self.pipeline(["variant_ok.html"], extra_targets=["--override", "https://example.com/crm-compared/=crm tool"])
        pl = out["pf"]["pages"][0]["placement"]
        self.assertEqual(pl["title"], "variant")
        self.assertEqual(pl["missing"], [])
        self.assertIn("title", pl["natural_variants"])

    def test_first_100_word_boundary(self):
        at100 = synth_page([" ".join(filler(99) + ["widget"] + filler(50))], title="t", h1s=["h"])
        at101 = synth_page([" ".join(filler(100) + ["widget"] + filler(50))], title="t", h1s=["h"])
        self.assertEqual(check_pages.check_page(at100, {"query": "widget", "source": "gsc"}, TH)["placement"]["open"], "exact")
        self.assertIsNone(check_pages.check_page(at101, {"query": "widget", "source": "gsc"}, TH)["placement"]["open"])


class GapAndDistributionTests(unittest.TestCase):
    def test_gap_threshold(self):
        pg = synth_page([" ".join(filler(60)) + " warmup"], title="Email warmup", h1s=["Email warmup"])
        t = {"query": "email warmup", "source": "gsc",
             "secondary": [{"query": "warmup inbox placement", "impressions": 12},
                           {"query": "deliverability score checker", "impressions": 9}]}
        r = check_pages.check_page(pg, t, TH)
        gaps = [f for f in r["findings"] if f["id"] == "gap_terms"][0]["evidence"]["queries"]
        self.assertEqual([g["query"] for g in gaps], ["warmup inbox placement"])
        self.assertEqual(gaps[0]["coverage"], 0.33)

    def test_distribution(self):
        words = filler(800)
        for i in (10, 50, 120):
            words[i] = "widget"
        r = check_pages.check_page(synth_page([" ".join(words)]), {"query": "widget", "source": "gsc"}, TH)
        self.assertIn("distribution", ids(r))
        words = filler(400)
        for i in (10, 50):
            words[i] = "widget"
        r = check_pages.check_page(synth_page([" ".join(words)]), {"query": "widget", "source": "gsc"}, TH)
        self.assertNotIn("distribution", ids(r))


class OverlapTests(Tmp):
    def targets_for(self, pairs, src="gsc"):
        path = self.path("t.json")
        write(path, json.dumps({"targets": [{"url": u, "query": q, "source": src, "impressions": 100,
                                             "page_impressions": 100, "secondary": []} for u, q in pairs]}))
        return path

    def pages_from(self, *names):
        d = self.html_dir(*names)
        out = self.path("p.json")
        rc, _, err = run("fetch_pages.py", "--html-dir", d, "--out", out)
        self.assertEqual(rc, 0, err)
        return out

    def overlap(self, pages, targets, *extra):
        out = self.path("o.json")
        rc, _, err = run("check_overlap.py", "--pages", pages, "--targets", targets, "--out", out, *extra)
        self.assertEqual(rc, 0, err)
        return load(out)

    def test_same_stems_any_order_group_and_rank_3(self):
        pages = self.pages_from("two_pages_same_query")
        t = self.targets_for([("https://example.com/crm-pricing/", "crm pricing"), ("https://example.com/crm-cost/", "pricing for crms")])
        of = self.overlap(pages, t)
        self.assertEqual(len(of["same_query"]), 1)
        self.assertTrue(of["similar_body"])
        pf = self.path("pf.json")
        run("check_pages.py", "--pages", pages, "--targets", t, "--out", pf)
        write(self.path("o2.json"), json.dumps(of))
        rc, out, err = run("rank_findings.py", "--page-findings", pf, "--overlap-findings", self.path("o2.json"), "--targets", t)
        self.assertEqual(rc, 0, err)
        o = [i for i in json.loads(out)["all"] if i["category"] == "O"]
        self.assertEqual(o[0]["severity"], 3)

    def test_guessed_targets_do_not_form_group(self):
        pages = self.pages_from("two_pages_same_query")
        t = self.targets_for([("https://example.com/crm-pricing/", "crm pricing"), ("https://example.com/crm-cost/", "crm pricing")], src="guessed")
        of = self.overlap(pages, t)
        self.assertEqual(of["same_query"], [])
        self.assertEqual(len(of["possible_same_query"]), 1)

    def test_body_similarity_boundary(self):
        pages = self.pages_from("two_pages_same_query")
        t = self.targets_for([("https://example.com/crm-pricing/", "crm pricing"), ("https://example.com/crm-cost/", "crm pricing")])
        sim = self.overlap(pages, t)["same_query"][0]["pairs"][0]["body_similarity"]
        self.assertTrue(self.overlap(pages, t, "--body-sim", str(sim))["similar_body"])
        self.assertFalse(self.overlap(pages, t, "--body-sim", str(round(sim + 0.01, 2)))["similar_body"])

    def test_honest_articles_same_query_severity_1(self):
        pages = self.pages_from("two_pages_honest")
        t = self.targets_for([("https://example.com/crm-guide/", "crm guide"), ("https://example.com/crm-setup/", "guide crm")])
        of = self.overlap(pages, t)
        import rank_findings
        items = rank_findings.overlap_items(of, lambda u: 0)
        self.assertEqual([i["severity"] for i in items], [1])

    def test_templated_five_flagged_two_not(self):
        pages = self.pages_from("templated_city")
        urls = [f"https://example.com/plumber/{c}/" for c in ("leeds", "york", "derby", "hull", "bath")]
        t = self.targets_for([(u, "plumber " + u.split("/")[-2]) for u in urls])
        of = self.overlap(pages, t)
        self.assertEqual(len(of["templated"]), 1)
        self.assertEqual(of["templated"][0]["size"], 5)
        d = self.html_dir()
        for c in ("leeds", "york"):
            shutil.copy(os.path.join(FIX, "templated_city", c + ".html"), d)
        p2 = self.path("p2.json")
        run("fetch_pages.py", "--html-dir", d, "--out", p2)
        self.assertEqual(self.overlap(p2, t)["templated"], [])

    def test_single_page_no_overlap(self):
        pages = self.pages_from("clean.html")
        of = self.overlap(pages, self.targets_for([("https://example.com/crm-tools/", "crm")]))
        self.assertIn("nothing to compare", of["meta"]["note"])


class PipelineTests(Tmp):
    def test_happy_path_with_gsc(self):
        out = self.pipeline(["clean.html", "missing_all.html", "stuffed_run.html"], gsc=os.path.join(FIX, "gsc_query_page.csv"))
        tg = {t["url"]: t for t in out["targets"]["targets"]}
        crm = tg["https://example.com/crm-tools/"]
        self.assertEqual(crm["query"], "best crm for freelancers")      # branded "toolbox crm" dropped
        self.assertEqual(crm["source"], "gsc")
        self.assertEqual([s["query"] for s in crm["secondary"]], ["crm for freelancers", "freelance client tracker"])
        self.assertEqual(tg["https://example.com/seo-tips/"]["source"], "low_data")
        self.assertTrue(any(d["query"] == "toolbox crm" for d in out["targets"]["brand_drops"]))
        rep = out["rep"]
        self.assertIn("no keyword density target", rep["framing"])
        top = rep["top"]
        self.assertEqual(top[0]["url"], "https://example.com/email-tools/")   # all three places missing
        self.assertEqual(top[0]["severity"], 3)
        sev = [i["severity"] for i in rep["all"]]
        self.assertEqual(sev, sorted(sev, reverse=True))
        blob = json.dumps(out).lower() + out["fixes"].lower()
        self.assertNotIn("penalty", blob)
        self.assertNotIn("keywordstuffingscore", blob)
        self.assertNotIn("ideal density", blob)

    def test_deterministic(self):
        a = self.pipeline(["clean.html", "stuffed_run.html", "keyword_list.html"])["rep"]
        b = self.pipeline(["clean.html", "stuffed_run.html", "keyword_list.html"])["rep"]
        self.assertEqual(a, b)

    def test_category_order_within_tier(self):
        import rank_findings
        pf = {"meta": {"thresholds": TH}, "pages": []}
        def page(url, missing, signals, src="gsc", impr=0):
            fs = [{"id": s, "evidence": {}} for s in signals]
            if missing:
                fs.append({"id": "place_summary", "evidence": {"missing": missing}})
            return {"url": url, "query": "q", "source": src, "impressions": impr, "page_impressions": impr,
                    "count": {"grouped_density": 1.0, "total_words": 500}, "placement": {}, "findings": fs}
        pf["pages"] = [page("https://e.com/b", ["title", "h1"], []), page("https://e.com/a", [], ["stuff_run"]),
                       page("https://e.com/c", ["title", "h1", "open"], []), page("https://e.com/d", ["title", "h1"], [])]
        p, o = self.path("pf.json"), self.path("out.json")
        write(p, json.dumps(pf))
        rc, _, err = run("rank_findings.py", "--page-findings", p, "--out", o, "--top", "3")
        self.assertEqual(rc, 0, err)
        top = load(o)["top"]
        self.assertEqual([(t["severity"], t["category"], t["url"]) for t in top],
                         [(3, "P", "https://e.com/c"), (2, "S", "https://e.com/a"), (2, "P", "https://e.com/b")])

    def test_text_mode_without_title(self):
        rc, out, err = run("fetch_pages.py", "--text-file", os.path.join(FIX, "paste.txt"), "--query", "best crm for freelancers")
        self.assertEqual(rc, 0, err)
        d = json.loads(out)
        # the "# " line is an H1, so H1 placement is checked; only the title is not
        self.assertTrue(d["meta"]["placement_checked"])
        self.assertEqual(d["meta"]["placement_note"], "No title given, so title placement was not checked.")
        self.assertEqual(d["pages"][0]["h1s"], ["Best CRM for freelancers"])
        p = self.path("p.json")
        write(p, out)
        rc, out, err = run("pick_targets.py", "--pages", p)
        self.assertEqual(json.loads(out)["targets"][0]["source"], "user")

    def test_skips_noindex_canonical_and_js(self):
        d = self.html_dir("noindex.html", "canonical_elsewhere.html", "js_only.html", "clean.html")
        data = fetch_pages.from_html_dir(d)
        self.assertEqual(data["meta"]["skipped"]["noindex"], 1)
        self.assertEqual(data["meta"]["skipped"]["canonical_elsewhere"], 1)
        self.assertEqual([p["readable"] for p in data["pages"]], [True, False])

    def test_footer_and_repeated_blocks_not_counted(self):
        # six pages share a call-to-action paragraph: dropped as repeated boilerplate; footer never counted
        data = fetch_pages.from_html_dir(self.html_dir("boilerplate_repeat"))
        for p in data["pages"]:
            self.assertNotIn("seo audit", p["body_text"].lower())
        self.assertEqual(data["meta"]["repeated_blocks_removed"], 1)
        one = fetch_pages.from_html_dir(self.html_dir("boilerplate_repeat/p1.html"))
        self.assertEqual(one["pages"][0]["body_text"].lower().count("seo audit"), 1)

    def test_gsc_file_per_page(self):
        out = self.pipeline(["missing_all.html"], extra_targets=[
            "--gsc-file", "https://example.com/email-tools/=" + os.path.join(FIX, "gsc_ui_page_filtered.csv")])
        t = out["targets"]["targets"][0]
        self.assertEqual((t["query"], t["source"]), ("email warmup", "gsc"))


class FakeFetcher:
    """Serves canned responses; raises FetchError for anything in `errors`."""
    def __init__(self, pages=None, errors=None):
        self.pages, self.errors = pages or {}, errors or {}

    def allowed(self, url):
        return "robots.txt" not in self.errors.get(url, "")

    def robots_for(self, url):
        raise RuntimeError("no robots in tests")

    def get(self, url, check_robots=True):
        url = kdlib.norm_url(url)
        if url in self.errors:
            raise FetchError(self.errors[url])
        if url in self.pages:
            status, ctype, body = self.pages[url]
            return Response(url="https://" + url, requested=url, status=status, headers={"content-type": ctype},
                            body=body.encode())
        return Response(url="https://" + url, requested=url, status=404, headers={"content-type": "text/html"})


class FailureTests(Tmp):
    def assertOneLine(self, rc, err):
        self.assertNotEqual(rc, 0)
        self.assertNotIn("Traceback", err)
        self.assertEqual(len(err.strip().splitlines()), 1, err)

    def test_unreachable_host_cli(self):
        p = self.path("u.txt")
        write(p, "http://127.0.0.1:9/\n")
        rc, _, err = run("fetch_pages.py", "--urls", p)
        self.assertOneLine(rc, err)
        self.assertRegex(err, r"Could not reach|refused the connection|could not be found|did not answer")

    def test_403_nonhtml_robots(self):
        f = FakeFetcher(pages={"example.com/a": (403, "text/html", "no"), "example.com/b.pdf": (200, "application/pdf", "%PDF")},
                        errors={"example.com/c": "robots.txt asks crawlers not to fetch https://example.com/c"})
        for u, word in (("https://example.com/a", "403"), ("https://example.com/b.pdf", "not an HTML page"),
                        ("https://example.com/c", "robots.txt")):
            with self.assertRaises(kdlib.KdError) as cm:
                fetch_pages.from_urls([u], fetcher=f)
            self.assertIn(word, str(cm.exception))
        with self.assertRaises(kdlib.KdError) as cm:
            fetch_pages.from_urls(["https://example.com/a", "https://example.com/c"], fetcher=f)
        self.assertIn("None of the 2 URLs", str(cm.exception))

    def test_crawl_cap_reported(self):
        link = lambda n: f"<a href='/p{n}/'>p{n}</a>"  # noqa: E731
        body = "<p>" + " ".join(filler(80)) + "</p>"
        pages = {f"example.com/p{i}": (200, "text/html", f"<html><head><title>P{i}</title></head><body><h1>P{i}</h1>{body}{link(i+1)}{link(i+2)}</body></html>")
                 for i in range(1, 6)}
        pages["example.com/"] = (200, "text/html", f"<html><body><h1>Home</h1>{body}{link(1)}{link(2)}</body></html>")

        class A:
            site, max_pages, include, exclude = "https://example.com/", 2, None, None
        data = fetch_pages.from_site(A, fetcher=FakeFetcher(pages=pages))
        self.assertGreater(data["meta"]["skipped"]["skipped_cap"], 0)
        self.assertEqual(data["meta"]["pages_kept"], 2)

    def test_empty_and_wrong_csv(self):
        pages = self.path("p.json")
        run("fetch_pages.py", "--html-dir", self.html_dir("clean.html"), "--out", pages)
        for name in ("gsc_empty.csv", "gsc_wrong_columns.csv"):
            rc, _, err = run("pick_targets.py", "--pages", pages, "--gsc", os.path.join(FIX, name))
            self.assertOneLine(rc, err)

    def test_queries_only_csv_falls_back_with_pointer(self):
        pages = self.path("p.json")
        run("fetch_pages.py", "--html-dir", self.html_dir("clean.html", "missing_all.html"), "--out", pages)
        rc, out, err = run("pick_targets.py", "--pages", pages, "--gsc", os.path.join(FIX, "gsc_ui_queries_only.csv"))
        self.assertEqual(rc, 0, err)
        self.assertIn("Looker Studio", err)
        self.assertIn("MCP", err)
        d = json.loads(out)
        self.assertTrue(all(t["source"] == "guessed" for t in d["targets"]))
        self.assertEqual([q["query"] for q in d["unmatched_site_queries"]], ["email warmup", "quantum widget repair"])

    def test_short_date_range_warns_and_continues(self):
        pages = self.path("p.json")
        run("fetch_pages.py", "--html-dir", self.html_dir("two_pages_same_query"), "--out", pages)
        rc, out, err = run("pick_targets.py", "--pages", pages, "--gsc", os.path.join(FIX, "gsc_short_range.csv"))
        self.assertEqual(rc, 0, err)
        self.assertIn("10 days", err)
        self.assertTrue(json.loads(out)["meta"]["short_range"])

    def test_empty_url_file(self):
        rc, _, err = run("fetch_pages.py", "--urls", os.path.join(FIX, "urls_empty.txt"))
        self.assertOneLine(rc, err)
        self.assertIn("no URLs", err)

    def test_long_paste_and_non_utf8(self):
        p = self.path("long.txt")
        write(p, "word " * 150_001)
        rc, _, err = run("fetch_pages.py", "--text-file", p)
        self.assertOneLine(rc, err)
        rc, _, err = run("fetch_pages.py", "--text-file", os.path.join(FIX, "latin1.txt"))
        self.assertOneLine(rc, err)
        self.assertIn("UTF-8", err)

    def test_missing_input_files(self):
        rc, _, err = run("check_pages.py", "--pages", self.path("nope.json"), "--targets", self.path("nope2.json"))
        self.assertOneLine(rc, err)

    def test_help_works(self):
        for s in ("fetch_pages.py", "pick_targets.py", "check_pages.py", "check_overlap.py", "rank_findings.py"):
            rc, out, _ = run(s, "--help")
            self.assertEqual(rc, 0)
            self.assertIn("usage", out)


class FieldTestRegressions(unittest.TestCase):
    """Cases found by running the skill on real public sites."""

    def test_sentence_with_commas_is_not_a_keyword_list(self):
        s = ("Bottom-line, though, is if you want to make money from your efforts (B2B, B2C, direct mail, "
             "blogs, what have you), you are going to have to ask for the sale.")
        self.assertEqual(kdlib.is_keyword_list(s), [])

    def test_urls_are_not_list_items(self):
        s = "Here is one I would like help with: http://example.com/Home/tabid/3339/articleType/ArticleView/articleId/1010/Default.aspx"
        self.assertEqual(kdlib.is_keyword_list(s), [])

    def test_comments_hidden_and_code_are_left_out(self):
        html = ("<html><body><h1>Real title<span hidden>Stay organized with collections</span></h1>"
                "<article><p>" + " ".join(filler(60)) + "</p><pre>a, b, c, d, e, f, g, h, i, j</pre></article>"
                "<div id='comments'><ol class='comment-list'><li class='comment'><p>Reader says great post "
                "about widgets widgets widgets</p></li></ol></div></body></html>")
        from seokit import parse_html
        rec = fetch_pages.record(parse_html(html, "https://example.com/p/"), html)
        self.assertEqual(rec["h1s"], ["Real title"])
        self.assertFalse(any("Reader says" in b for b in rec["blocks"]))
        self.assertFalse(any("a, b, c" in b for b in rec["blocks"]))
        self.assertEqual(rec["comment_sections_removed"], 1)

    def test_footer_link_list_is_never_a_spam_example(self):
        cats = ", ".join(f'<a href="/c/{i}/">Category Name {i}</a>' for i in range(12))
        html = ("<html><body><h1>Widgets</h1><p>" + " ".join(filler(80)) + "</p>"
                "<footer>filed under: " + cats + "</footer></body></html>")
        from seokit import parse_html
        rec = fetch_pages.record(parse_html(html, "https://example.com/p/"), html)
        self.assertEqual(len(rec["boilerplate_link_lists"]), 1)
        page = fetch_pages.finish([rec], {"skipped": {}})["pages"][0]
        r = check_pages.check_page(page, {"query": "widgets", "source": "user"}, TH)
        block = [f for f in r["findings"] if f["id"] == "stuff_list"][0]["evidence"]["blocks"][0]
        self.assertTrue(block["mostly_links"])
        self.assertFalse(r["spam_policy_example"])

    def test_named_term_run_is_not_a_spam_example(self):
        sents = ["The Core Web Vitals set is stable.", "Each of the Core Web Vitals has a threshold.",
                 "Tools report Core Web Vitals in the field.", "Core Web Vitals change yearly.",
                 "Teams track Core Web Vitals weekly."]
        page = synth_page([" ".join(sents)] + [" ".join(filler(300))], title="Web Vitals", h1s=["Web Vitals"])
        r = check_pages.check_page(page, {"query": "web vitals", "source": "user"}, TH)
        run_f = [f for f in r["findings"] if f["id"] == "stuff_run"][0]
        self.assertTrue(run_f["evidence"]["named_term"])
        self.assertFalse(r["spam_policy_example"])

    def test_multi_word_brand_matches_only_as_a_whole(self):
        import pick_targets
        brands = pick_targets.brand_phrases(["Acme Content Studio", "acme"])
        self.assertFalse(pick_targets.is_branded("jasper content writing", brands))
        self.assertTrue(pick_targets.is_branded("acme content studio review", brands))
        self.assertTrue(pick_targets.is_branded("acmecontentstudio", brands))
        self.assertTrue(pick_targets.is_branded("acme pricing", brands))

    def test_long_headline_guess_narrows_to_repeated_phrase(self):
        body = "Pay per click is simple. " * 4 + " ".join(filler(100))
        g = kdlib.guess_query(["5 Steps to Pay Per Click Advertising That Works"], "", [], body)
        self.assertEqual(g, "pay per click")
        self.assertEqual(kdlib.guess_query(["Blogging Grows Up"], "", [], body), "Blogging Grows Up")

    def test_path_only_search_console_pages_match(self):
        import pick_targets
        rows = [{"page": "/a/", "query": "x", "impressions": 5}]
        pages = [{"url": "https://www.example.com/a/"}]
        self.assertEqual(pick_targets.fill_host(rows, pages)[0]["page"], "https://www.example.com/a/")

def tearDownModule():
    """Remove any compiled files left in the skill folder (they hold the local path of this machine)."""
    root = os.path.dirname(HERE)
    for dirpath, dirnames, _ in os.walk(root):
        if "__pycache__" in dirnames:
            shutil.rmtree(os.path.join(dirpath, "__pycache__"), ignore_errors=True)
            dirnames.remove("__pycache__")


import pick_targets as _pt  # noqa: E402,F401  (imported for the CSV tests below)
import rank_findings  # noqa: E402


def stuffed_run_page():
    d = tempfile.mkdtemp(prefix="kdsr")
    try:
        shutil.copy(os.path.join(FIX, "stuffed_run.html"), d)
        return fetch_pages.from_html_dir(d)["pages"][0]
    finally:
        shutil.rmtree(d, ignore_errors=True)


class UnicodeTests(Tmp):
    def test_accented_words_stay_whole(self):
        self.assertEqual(kdlib.tokenize("Café crème in Zürich"), ["café", "crème", "in", "zürich"])
        self.assertEqual(kdlib.find_phrase(kdlib.tokenize("the cr me of the crop"), "crème"), [])
        # combining accents written as two characters are the same word
        self.assertEqual(kdlib.tokenize("café"), ["café"])

    def test_accents_folded_for_matching_only(self):
        toks = kdlib.tokenize("Our café opens at nine")
        self.assertEqual([k for _, _, k in kdlib.find_phrase(toks, "cafe")], ["variant"])
        self.assertEqual([k for _, _, k in kdlib.find_phrase(toks, "café")], ["exact"])

    def test_accent_page_counts_and_language_note(self):
        data = fetch_pages.from_html_dir(self.html_dir("accents.html"))
        page = data["pages"][0]
        self.assertTrue(page["readable"])
        self.assertIn("crème", kdlib.tokenize(page["body_text"]))
        self.assertEqual(data["meta"]["non_english_pages"], [page["url"]])
        r = check_pages.check_page(page, {"query": "café crème", "source": "user"}, TH)
        self.assertGreaterEqual(r["count"]["exact_count"], 1)

    def test_cjk_page_is_readable_not_javascript(self):
        data = fetch_pages.from_html_dir(self.html_dir("cjk.html"))
        page = data["pages"][0]
        self.assertTrue(page["readable"], page["word_count"])
        self.assertEqual(data["meta"]["unreadable"], 0)
        self.assertEqual(data["meta"]["non_english_pages"], [page["url"]])
        hits = kdlib.find_phrase(kdlib.tokenize(page["body_text"]), "内容营销")
        self.assertEqual(len(hits), 3)   # the H1 and two sentences

    def test_english_page_not_flagged_as_other_language(self):
        data = fetch_pages.from_html_dir(self.html_dir("clean.html"))
        self.assertEqual(data["meta"]["non_english_pages"], [])

    def test_percent_encoded_and_decoded_urls_match(self):
        self.assertEqual(kdlib.norm_url("https://example.com/caf%C3%A9/"), kdlib.norm_url("https://example.com/café"))
        self.assertEqual(kdlib.norm_url("https://example.com/caf%c3%a9"), kdlib.norm_url("https://example.com/caf%C3%A9"))
        self.assertEqual(kdlib.norm_url("https://example.com/a%20b"), kdlib.norm_url("https://example.com/a b"))


class StemmerEdgeTests(unittest.TestCase):
    def test_che_plurals_meet(self):
        for a, b in (("caches", "cache"), ("niches", "niche"), ("beaches", "beach"), ("matches", "match")):
            self.assertEqual(kdlib.stem(a), kdlib.stem(b), (a, b))

    def test_words_never_stemmed(self):
        self.assertEqual(kdlib.stem("marketing"), "marketing")
        self.assertEqual(kdlib.stem("news"), "news")
        self.assertEqual(kdlib.find_phrase(kdlib.tokenize("our email market report"), "email marketing"), [])
        self.assertEqual(kdlib.find_phrase(kdlib.tokenize("a new seo tool"), "seo news"), [])

    def test_compound_written_as_one_word_or_two(self):
        self.assertEqual([k for _, _, k in kdlib.find_phrase(kdlib.tokenize("Start your inbox warmup today"), "warm up")],
                         ["variant"])
        self.assertEqual([k for _, _, k in kdlib.find_phrase(kdlib.tokenize("How to warm up an inbox"), "warmup")],
                         ["variant"])


class ReducedModeStuffingTests(unittest.TestCase):
    def test_stuffed_run_found_without_search_console(self):
        page = stuffed_run_page()
        target = {"query": kdlib.guess_query(page["h1s"], page["title"], ["toolbox"], page["body_text"]),
                  "source": "guessed"}
        r = check_pages.check_page(page, target, TH)
        run_f = [f for f in r["findings"] if f["id"] == "stuff_run"]
        self.assertTrue(run_f, ids(r))
        self.assertEqual(run_f[0]["evidence"]["phrase_checked"], "seo tips")
        self.assertEqual(run_f[0]["evidence"]["phrase_source"], "most repeated")
        self.assertEqual(run_f[0]["evidence"]["run_length"], 5)
        self.assertTrue(r["spam_policy_example"])

    def test_pipeline_without_data_ranks_the_run(self):
        t = Tmp("run")
        t.setUp()
        try:
            out = t.pipeline(["stuffed_run.html"])
        finally:
            t.tearDown()
        s = [it for it in out["rep"]["all"] if it["category"] == "S"]
        self.assertTrue(s)
        self.assertIn("stuff_run", s[0]["signals"])
        self.assertIn("stuff_run", out["pf"]["pages"][0]["findings"][0]["id"] + " " +
                      " ".join(f["id"] for f in out["pf"]["pages"][0]["findings"]))

    def test_stuffed_headings_found_without_search_console(self):
        d = tempfile.mkdtemp(prefix="kdsh")
        try:
            shutil.copy(os.path.join(FIX, "stuffed_headings.html"), d)
            page = fetch_pages.from_html_dir(d)["pages"][0]
        finally:
            shutil.rmtree(d, ignore_errors=True)
        r = check_pages.check_page(page, {"query": page["h1s"][0], "source": "guessed"}, TH)
        ev = [f["evidence"] for f in r["findings"] if f["id"] == "stuff_run"]
        self.assertTrue(ev, ids(r))
        self.assertEqual((ev[0]["phrase_checked"], ev[0]["headings_with_phrase"]), ("seo tips", 3))

    def test_cjk_guess_has_no_spaces(self):
        self.assertEqual(kdlib.join_tokens(["内", "容", "营", "销"]), "内容营销")
        self.assertEqual(kdlib.join_tokens(["seo", "内", "容"]), "seo 内容")

    def test_gsc_target_does_not_add_repeated_phrase(self):
        page = stuffed_run_page()
        r = check_pages.check_page(page, {"query": "slow pages", "source": "gsc"}, TH)
        self.assertNotIn("stuff_run", ids(r))

    def test_clean_page_stays_quiet_when_guessed(self):
        d = tempfile.mkdtemp(prefix="kdcl")
        try:
            shutil.copy(os.path.join(FIX, "clean.html"), d)
            page = fetch_pages.from_html_dir(d)["pages"][0]
        finally:
            shutil.rmtree(d, ignore_errors=True)
        r = check_pages.check_page(page, {"query": page["h1s"][0], "source": "guessed"}, TH)
        self.assertNotIn("stuff_run", ids(r))
        self.assertNotIn("stuff_density", ids(r))


def _pf(density, run_length=None, words=1000):
    findings = [{"id": "stuff_density", "evidence": {"grouped_density": density, "total_words": words}}]
    if run_length:
        findings.append({"id": "stuff_run", "evidence": {"run_length": run_length}})
    return {"meta": {"thresholds": dict(TH)}, "pages": [{
        "url": "https://e.com/a", "query": "kw", "source": "gsc", "impressions": 100, "page_impressions": 100,
        "count": {"grouped_density": density, "total_words": words}, "placement": {"checked": True},
        "findings": findings, "spam_policy_example": False}]}


class ThresholdTests(unittest.TestCase):
    def test_strong_density_boundary(self):
        low = rank_findings.page_items(_pf(2.9))[0]
        high = rank_findings.page_items(_pf(3.1))[0]
        self.assertEqual(low["signals"], ["stuff_density"])
        self.assertEqual(low["severity"], 2)
        self.assertIn("strong_density", high["signals"])
        self.assertEqual(high["severity"], 3)

    def test_strong_density_option(self):
        pf = _pf(3.1)
        pf["meta"]["thresholds"]["strong_density"] = 4.0
        self.assertNotIn("strong_density", rank_findings.page_items(pf)[0]["signals"])

    def test_spam_run_boundary(self):
        def page_with_run(n):
            sents = [f"The seo tips list grows, item {FILLER[i]}." for i in range(n)]
            return synth_page([" ".join(sents) + " Then " + " ".join(filler(40)) + "."])
        four = check_pages.check_page(page_with_run(4), {"query": "seo tips", "source": "gsc"}, TH)
        five = check_pages.check_page(page_with_run(5), {"query": "seo tips", "source": "gsc"}, TH)
        self.assertIn("stuff_run", ids(four))
        self.assertFalse(four["spam_policy_example"])
        self.assertTrue(five["spam_policy_example"])
        self.assertFalse(check_pages.check_page(page_with_run(5), {"query": "seo tips", "source": "gsc"},
                                                dict(TH, spam_run=6))["spam_policy_example"])

    def test_thresholds_reach_report(self):
        t = Tmp("run")
        t.setUp()
        try:
            out = t.pipeline(["clean.html", "stuffed_run.html"])
        finally:
            t.tearDown()
        th = out["rep"]["thresholds"]
        self.assertEqual(th["strong_density"], 3.0)
        self.assertEqual(th["spam_run"], 5)


class ReportKeysTests(Tmp):
    def test_context_keys_reach_report(self):
        gsc = self.path("gsc.csv")
        write(gsc, "query,page,clicks,impressions\ncrm tools,https://example.com/crm-tools/,5,300\n"
                   "lost page,https://example.com/never-crawled/,2,90\n")
        out = self.pipeline(["missing_all.html", "two_pages_honest"], gsc=gsc)
        rep = out["rep"]
        for k in ("similar_titles", "similar_h1s", "similar_body", "low_priority_context", "gsc_pages_not_crawled",
                  "non_english_pages", "truncated_pages", "capped_pages"):
            self.assertIn(k, rep)
        self.assertIn("example.com/never-crawled", [g["page"] for g in rep["gsc_pages_not_crawled"]])
        self.assertTrue(any(r.get("h1_note") or r.get("query_missing_from") for r in rep["low_priority_context"]))

    def test_similar_titles_become_light_items(self):
        of = {"similar_titles": [{"pages": ["https://e.com/b", "https://e.com/a"], "similarity": 0.9}]}
        items = rank_findings.overlap_items(of, lambda u: 0)
        self.assertEqual([(i["kind"], i["severity"], i["url"]) for i in items], [("similar_titles", 1, "https://e.com/a")])


class HtmlDirCanonicalTests(Tmp):
    def test_relative_canonical_with_og_url_is_kept(self):
        data = fetch_pages.from_html_dir(self.html_dir("relative_canonical"))
        self.assertEqual(data["meta"]["skipped"]["canonical_elsewhere"], 0)
        urls = sorted(p["url"] for p in data["pages"])
        self.assertEqual(urls, ["https://example.com/crm-other/", "https://example.com/crm-tools/"])
        self.assertNotIn("local.invalid", json.dumps(data))

    def test_relative_canonical_without_og_url_is_not_judged(self):
        data = fetch_pages.from_html_dir(self.html_dir("relative_canonical_no_og.html"))
        self.assertEqual(data["meta"]["skipped"]["canonical_elsewhere"], 0)
        self.assertEqual(data["pages"][0]["url"], "local/relative_canonical_no_og.html")
        self.assertNotIn("local.invalid", json.dumps(data))

    def test_absolute_canonical_elsewhere_still_skipped(self):
        data = fetch_pages.from_html_dir(self.html_dir("canonical_elsewhere.html", "clean.html"))
        self.assertEqual(data["meta"]["skipped"]["canonical_elsewhere"], 1)


class GscFileTests(Tmp):
    def assertOneLine(self, rc, err):
        self.assertNotEqual(rc, 0)
        self.assertNotIn("Traceback", err)
        self.assertEqual(len(err.strip().splitlines()), 1, err)

    def test_cp1252_and_utf16_exports_read(self):
        rows = kdlib.read_gsc(os.path.join(FIX, "gsc_cp1252.csv"), need=("query", "impressions"))
        self.assertEqual(rows[0]["query"], "café crème")
        rows = kdlib.read_gsc(os.path.join(FIX, "gsc_utf16.csv"), need=("query", "impressions"))
        self.assertEqual((rows[0]["query"], rows[0]["impressions"], rows[0]["ctr"]), ("café crème", 120.0, 0.025))

    def test_undecodable_file_is_one_line(self):
        p = self.path("bad.csv")
        with open(p, "wb") as fh:
            fh.write(b"query,page,impressions\n\x81\x8d\x8f,https://e.com/,3\n")
        from seokit import GscError
        with self.assertRaises(GscError) as cm:
            kdlib.read_gsc(p)
        self.assertIn("not UTF-8", str(cm.exception))

    def test_nan_and_negative_rejected_in_one_line(self):
        pages = self.path("p.json")
        run("fetch_pages.py", "--html-dir", self.html_dir("clean.html"), "--out", pages)
        for name, word in (("gsc_nan.csv", "impressions"), ("gsc_negative.csv", "negative")):
            rc, _, err = run("pick_targets.py", "--pages", pages, "--gsc", os.path.join(FIX, name))
            self.assertOneLine(rc, err)
            self.assertIn(word, err)

    def test_semicolon_export_uses_european_numbers(self):
        rows = kdlib.read_gsc(os.path.join(FIX, "gsc_semicolon.csv"))
        self.assertEqual(rows[0]["impressions"], 1200.0)
        self.assertEqual(rows[0]["position"], 4.5)
        self.assertAlmostEqual(rows[0]["ctr"], 0.045)
        self.assertAlmostEqual(rows[1]["ctr"], 0.0125)
        self.assertEqual(rows[1]["position"], 12.3)

    def test_comma_export_unchanged(self):
        p = self.path("c.csv")
        write(p, 'query,page,clicks,impressions,ctr,position\nkw,https://e.com/,3,"1,200",2.5%,4.1\nkw2,https://e.com/,1,80,"4,5%","4,5"\n')
        rows = kdlib.read_gsc(p)
        self.assertEqual(rows[0]["impressions"], 1200.0)
        self.assertEqual(rows[1]["position"], 4.5)


class InputShapeTests(Tmp):
    def assertOneLine(self, rc, err):
        self.assertNotEqual(rc, 0)
        self.assertNotIn("Traceback", err)
        self.assertEqual(len(err.strip().splitlines()), 1, err)

    def test_wrong_shape_json_is_one_line(self):
        p = self.path("p.json")
        write(p, "[1, 2]")
        for script, args in (("pick_targets.py", ["--pages", p]),
                             ("check_pages.py", ["--pages", p, "--targets", p]),
                             ("check_overlap.py", ["--pages", p, "--targets", p]),
                             ("rank_findings.py", ["--page-findings", p])):
            rc, _, err = run(script, *args)
            self.assertOneLine(rc, err)
            self.assertIn("does not look like", err)

    def test_records_without_url_are_skipped(self):
        pages = self.path("p.json")
        run("fetch_pages.py", "--html-dir", self.html_dir("clean.html"), "--out", pages)
        d = load(pages)
        d["pages"].append({"title": "no url"})
        write(pages, json.dumps(d))
        t = self.path("t.json")
        rc, _, err = run("pick_targets.py", "--pages", pages, "--out", t)
        self.assertEqual(rc, 0, err)
        self.assertIn("with no URL", err)
        rc, _, err = run("check_pages.py", "--pages", pages, "--targets", t, "--out", self.path("pf.json"))
        self.assertEqual(rc, 0, err)


class TextModeTests(Tmp):
    def test_h1_flag_and_hash_line_are_one_heading(self):
        rc, out, err = run("fetch_pages.py", "--text-file", os.path.join(FIX, "paste.txt"),
                           "--h1", "Best CRM for freelancers", "--title", "Best CRM")
        self.assertEqual(rc, 0, err)
        d = json.loads(out)
        self.assertEqual(d["pages"][0]["h1s"], ["Best CRM for freelancers"])
        self.assertNotIn("placement_note", d["meta"])

    def test_no_title_no_h1_note(self):
        p = self.path("t.txt")
        write(p, " ".join(filler(60)) + ".")
        rc, out, err = run("fetch_pages.py", "--text-file", p)
        d = json.loads(out)
        self.assertFalse(d["meta"]["placement_checked"])
        self.assertIn("No title or H1", d["meta"]["placement_note"])


class FetchEdgeTests(Tmp):
    def test_offsite_redirect_is_skipped(self):
        class F(FakeFetcher):
            def get(self, url, check_robots=True):
                body = "<html><body><h1>Elsewhere</h1><p>" + " ".join(filler(80)) + "</p></body></html>"
                if url.endswith("/a"):
                    return Response(url="https://other.example.net/x", requested=url, status=200,
                                    headers={"content-type": "text/html"}, body=body.encode())
                return Response(url="https://www.example.com/b", requested=url, status=200,
                                headers={"content-type": "text/html"}, body=body.encode())
        data = fetch_pages.from_urls(["https://example.com/a", "https://example.com/b"], fetcher=F())
        self.assertEqual(data["meta"]["skipped"]["redirected_offsite"], 1)
        self.assertEqual([p["url"] for p in data["pages"]], ["https://www.example.com/b"])

    def test_truncated_and_packed_bodies(self):
        import gzip
        from seokit.fetch import MAX_BYTES
        r = Response(url="https://e.com/", requested="https://e.com/", status=200,
                     headers={"content-type": "text/html"}, body=b"a" * MAX_BYTES)
        self.assertTrue(fetch_pages.repair_body(r).truncated)
        packed = gzip.compress(b"<html><body><p>hello world</p></body></html>" * 10)[:-12]
        r = Response(url="https://e.com/", requested="https://e.com/", status=200,
                     headers={"content-type": "text/html", "content-encoding": "gzip"}, body=packed)
        r = fetch_pages.repair_body(r)
        self.assertTrue(r.truncated)
        self.assertTrue(r.body.startswith(b"<html>"))
        small = Response(url="https://e.com/", requested="https://e.com/", status=200,
                         headers={"content-type": "text/html"}, body=b"<html></html>")
        self.assertFalse(fetch_pages.repair_body(small).truncated)

    def test_long_crawled_page_is_capped(self):
        old = fetch_pages.MAX_TEXT_WORDS
        fetch_pages.MAX_TEXT_WORDS = 100
        try:
            rec = {"url": "https://e.com/p", "title": "", "h1s": [], "headings": [], "blocks":
                   [" ".join(filler(60)), " ".join(filler(60)), " ".join(filler(60))],
                   "boilerplate_list_blocks": []}
            data = fetch_pages.finish([rec], {})
        finally:
            fetch_pages.MAX_TEXT_WORDS = old
        self.assertTrue(data["pages"][0]["capped"])
        self.assertEqual(data["pages"][0]["word_count"], 60)
        self.assertEqual(data["meta"]["capped_pages"], ["https://e.com/p"])

    def test_pdf_start_address_message(self):
        class A:
            site, max_pages, include, exclude = "https://example.com/file.pdf", 5, None, None
        f = FakeFetcher(pages={"example.com/file.pdf": (200, "application/pdf", "%PDF-1.4")})
        with self.assertRaises(kdlib.KdError) as cm:
            fetch_pages.from_site(A, fetcher=f)
        self.assertIn("not an HTML page", str(cm.exception))



if __name__ == "__main__":
    unittest.main()
