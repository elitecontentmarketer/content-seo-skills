import contextlib
import datetime as dt
import io
import json
import os
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers  # noqa: E402
from helpers import StubFetcher, fx, SITE, SCRIPTS  # noqa: E402

import collect_headlines as C  # noqa: E402
import score_headlines as S  # noqa: E402
import build_report as B  # noqa: E402
from pixel_width import title_px  # noqa: E402

TODAY = dt.date(2026, 12, 3)
SKILL = os.path.dirname(SCRIPTS)


def crawl_fixture():
    return C.collect_site(SITE, StubFetcher(), 500, progress=False)


def write_json(obj, td, name="h.json"):
    p = os.path.join(td, name)
    with open(p, "w") as fh:
        json.dump(obj, fh)
    return p


def run(argv):
    err, out = io.StringIO(), io.StringIO()
    with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
        code = S.main(argv)
    return code, out.getvalue(), err.getvalue()


def slug(url):
    return url.rstrip("/").rsplit("/", 1)[-1]


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.td = tempfile.mkdtemp()
        cls.headlines = write_json(crawl_fixture(), cls.td)

    def score(self, *extra):
        out = os.path.join(self.td, "f.json")
        code, _, err = run(["--headlines", self.headlines, "--brand", "Acme", "--today", "2026-12-03",
                            "--out", out, *extra])
        self.assertEqual(code, 0, err)
        with open(out) as fh:
            return json.load(fh)

    def by_slug(self, f):
        return {slug(p["url"]): p for p in f["pages"]}


class RuleTable(Base):
    EXPECT = {
        "no_title": "R01", "empty_title": "R01", "two_h1": "R04", "no_h1": "R04", "mismatch": "R05",
        "stuffed": "R08", "keyword_list": "R08", "long_83": "R06", "short_12": "R07", "bracket_keyword": "R18",
        "pipes": "R19", "year_old": "R11", "year_only_title": "R11", "eleven_tools": "R12",
        "cjk_title_english_body": "R13", "brand_twice": "R10", "half_empty": "R09", "generic_home": "R02",
    }

    def test_each_rule_fires_on_its_fixture(self):
        pages = self.by_slug(self.score("--keywords", fx("keywords.csv")))
        for name, rid in self.EXPECT.items():
            p = pages[name]
            self.assertIn(rid, p["fails"] + p["warns"] + p["info"], f"{name}: expected {rid}, got {p}")

    def test_good_page_is_silent(self):
        p = self.by_slug(self.score())["good"]
        self.assertEqual((p["fails"], p["warns"], p["info"]), ([], [], []), p)
        self.assertEqual(p["tier"], "ok")

    def test_levels(self):
        pages = self.by_slug(self.score("--keywords", fx("keywords.csv")))
        self.assertIn("R18", pages["bracket_keyword"]["fails"])      # keyword only inside brackets
        self.assertIn("R11", pages["year_old"]["fails"])
        self.assertIn("R11", pages["year_only_title"]["warns"])
        self.assertIn("R06", pages["long_83"]["fails"])
        self.assertIn("R19", pages["pipes"]["info"])

    def test_noindex_and_canonical_not_flagged(self):
        pages = self.by_slug(self.score())
        self.assertNotIn("R01", pages["noindex"]["fails"])
        self.assertNotIn("R01", pages["canonical_elsewhere"]["fails"])

    def test_no_gsc_ranking_note(self):
        f = self.score()
        self.assertIn("not a ranking by traffic upside", f["summary"]["ranking_note"])
        tiers = [p["tier"] for p in f["pages"]]
        self.assertEqual(tiers, sorted(tiers, key=lambda t: {"A": 0, "B": 1, "C": 2, "ok": 3, "excluded": 4}[t]))
        fails = [len(p["fails"]) for p in f["pages"] if p["tier"] == "C"]
        self.assertEqual(fails, sorted(fails, reverse=True))

    def test_determinism(self):
        a = json.dumps(self.score("--gsc", fx("gsc_query_page.csv")), sort_keys=True)
        b = json.dumps(self.score("--gsc", fx("gsc_query_page.csv")), sort_keys=True)
        self.assertEqual(a, b)

    def test_csv_output(self):
        p = os.path.join(self.td, "f.csv")
        self.score("--csv", p)
        with open(p) as fh:
            head = fh.readline().strip()
        self.assertEqual(head, "tier,url,impressions,top_query,fails,warns,title,h1,chars,px")

    def test_report_builds(self):
        self.score("--gsc", fx("gsc_query_page.csv"))
        md = B.build(helpers.load_json(os.path.join(self.td, "f.json")), 5)
        self.assertIn("## Top 5 fixes", md)
        self.assertIn("## Not checked", md)


class SearchConsole(Base):
    def test_top_query_and_tiers(self):
        f = self.score("--gsc", fx("gsc_query_page.csv"))
        pages = self.by_slug(f)
        self.assertEqual(pages["good"]["top_query"], "podcast hosting guide")
        self.assertNotIn("R14", pages["good"]["fails"] + pages["good"]["warns"])
        self.assertIn("R14", pages["mismatch"]["warns"])   # all words present, not as a phrase
        # 12,000-impression page with a fail ranks above the 900-impression page
        order = [slug(p["url"]) for p in f["pages"]]
        self.assertLess(order.index("mismatch"), order.index("year_old"))
        self.assertEqual(pages["mismatch"]["tier"], "A")
        self.assertIn("near_top", pages["mismatch"].get("tags", []))
        self.assertEqual(pages["stuffed"]["skipped"], "under 100 impressions")
        self.assertEqual(pages["stuffed"]["tier"], "C")
        self.assertIn("Ranked by Search Console", f["summary"]["ranking_note"])

    def test_tier_b_below_a(self):
        f = self.score("--gsc", fx("gsc_query_page.csv"))
        tiers = [p["tier"] for p in f["pages"]]
        if "B" in tiers and "A" in tiers:
            self.assertLess(max(i for i, t in enumerate(tiers) if t == "A"), min(i for i, t in enumerate(tiers) if t == "B"))

    def test_url_variants_join(self):
        f = self.score("--gsc", fx("gsc_url_variants.csv"))
        self.assertEqual(self.by_slug(f)["good"]["impressions"], 1000)
        self.assertEqual(f["url_mismatch"]["gsc_only"], [])

    def test_branded_top_query_skipped(self):
        p = self.by_slug(self.score("--gsc", fx("gsc_branded.csv")))["good"]
        self.assertEqual(p["top_query"], "podcast hosting for teams")

    def test_ties_broken_by_clicks(self):
        p = self.by_slug(self.score("--gsc", fx("gsc_ties.csv")))["good"]
        self.assertEqual(p["top_query"], "podcast hosting guide")

    def test_mcp_json_shape(self):
        p = self.by_slug(self.score("--gsc", fx("gsc_json.json")))["good"]
        self.assertEqual(p["impressions"], 700)

    def test_under_floor_is_skipped_not_failed(self):
        p = self.by_slug(self.score("--gsc", fx("gsc_under_100.csv")))["mismatch"]
        self.assertEqual(p["skipped"], "under 100 impressions")
        self.assertNotIn("R14", p["fails"])

    def test_queries_only_file(self):
        out = os.path.join(self.td, "q.json")
        code, _, err = run(["--headlines", self.headlines, "--brand", "Acme", "--gsc", fx("gsc_ui_export.csv"), "--out", out])
        self.assertEqual(code, 0, err)
        self.assertIn("cannot be paired", err)
        f = helpers.load_json(out)
        self.assertTrue(any("cannot be paired" in x for x in f["summary"]["not_checked"]))


class QueryMatching(unittest.TestCase):
    def page(self, title, h1):
        return {"url": "https://example.com/p/", "title": title, "h1s": [h1]}

    def g(self, *qs):
        rows = [{"query": q, "impressions": i, "clicks": c, "position": 5.0} for q, i, c in qs]
        return {"queries": rows, "impressions": sum(r["impressions"] for r in rows)}

    def ids(self, title, h1, *qs):
        r = S.Result()
        S.check_queries(r, self.page(title, h1), self.g(*qs), ["Acme"])
        r.finalise()
        return r

    def test_phrase_present_passes(self):
        r = self.ids("Best Podcast Hosting 2026", "Best Podcast Hosting", ("best podcast hosting", 500, 5))
        self.assertEqual(r.fails + r.warns, [])

    def test_out_of_order_warns(self):
        r = self.ids("Hosting for Podcasts: Best Picks", "Hosting for Podcasts", ("best podcast hosting", 500, 5))
        self.assertIn("R14", r.warns)

    def test_low_coverage_fails(self):
        r = self.ids("Microphones for Podcasts", "Microphones", ("cheap usb podcast microphone stand", 500, 5))
        self.assertIn("R14", r.fails)
        self.assertIn("R15", r.fails)

    def test_r16_lists_big_query_and_ignores_noise(self):
        r = S.Result()
        res = S.check_queries(r, self.page("Podcast Hosting Guide", "Podcast Hosting Guide"),
                              self.g(("podcast hosting guide", 600, 9), ("rss feed validator", 250, 2),
                                     ("audio bitrate", 8, 0), ("podcast hosting", 140, 1)), ["Acme"])
        ignored = [q["query"] for q in res[1]]
        self.assertIn("rss feed validator", ignored)
        self.assertNotIn("audio bitrate", ignored)


class LengthAndDuplicates(unittest.TestCase):
    def check(self, title, h1=None):
        p = {"url": "https://example.com/x/", "title": title, "h1s": [h1 or title], "body": None}
        r = S.check_page(p, [], None, dt.date(2026, 12, 3))
        r.finalise()
        return r

    def test_r06_bands(self):
        self.assertIn("R06", self.check("content marketing tools for small agencies and solo writers, tested").warns)  # 67 chars, 585 px
        t71 = ("word " * 15)[:71]
        self.assertEqual(len(t71), 71)
        self.assertIn("R06", self.check(t71).fails)

    def test_r06_cjk_pixels(self):
        t = "播客托管指南" * 6   # 36 characters, every glyph a full em
        self.assertLessEqual(len(t), 60)
        self.assertGreater(title_px(t), 700)
        self.assertIn("R06", self.check(t).fails)

    def test_pixel_table(self):
        self.assertEqual(title_px("iiii"), 18)
        self.assertGreater(title_px("WWWW"), title_px("iiii"))

    def test_duplicates_grouped_once(self):
        cities = ["Austin", "Dallas", "Houston", "Denver", "Boston", "Chicago", "Seattle", "Portland", "Phoenix",
                  "Atlanta", "Miami", "Tampa", "Orlando", "Raleigh", "Nashville", "Memphis", "Detroit", "Omaha",
                  "Tulsa", "Reno"]
        pages = []
        for c in cities:
            for n in (1, 2, 3):
                pages.append({"url": f"https://example.com/{c.lower()}/page/{n}/",
                              "title": f"Plumbers in {c}: Emergency Repairs, Drain Cleaning and Water Heaters Page {n}"})
        pages.append({"url": "https://example.com/a/", "title": "Same Title Here"})
        pages.append({"url": "https://example.com/b/", "title": "Same Title Here"})
        groups = S.duplicate_groups(pages, [])
        self.assertEqual(len(groups), 21)
        exact = [g for g in groups if g["kind"] == "exact"]
        self.assertEqual(len(exact), 1)
        self.assertEqual(exact[0]["urls"], ["https://example.com/a/", "https://example.com/b/"])
        near = [g for g in groups if g["kind"] == "near"]
        self.assertTrue(all(len(g["urls"]) == 3 for g in near))
        all_urls = [u for g in groups for u in g["urls"]]
        self.assertEqual(len(all_urls), len(set(all_urls)))

    def test_template_set_rule(self):
        pages = [{"url": f"https://example.com/s/{i}/", "title": f"Item{i} | Acme Plumbing Repair Services"}
                 for i in range(35)]
        f = S.score(pages, {"source": "crawl"}, brands=["Zed"], today=dt.date(2026, 12, 3))
        self.assertEqual(f["summary"]["template_groups"], 1)
        self.assertTrue(all("R09" in p["warns"] + p["fails"] for p in f["pages"]))


class CandidatesShownPasted(Base):
    def test_candidates(self):
        f = self.score("--candidates", fx("proposed.csv"))
        c = {slug(x["url"]): x for x in f["candidates"]}
        self.assertTrue(c["long_83"]["accepted"], c["long_83"])
        self.assertIn("R06", c["long_83"]["before"]["fails"])
        self.assertEqual(c["long_83"]["after"]["fails"], [])
        self.assertFalse(c["mismatch"]["accepted"])             # adds a bracket
        self.assertIn("R18", c["mismatch"]["blocking"])
        self.assertFalse(c["short_12"]["accepted"])             # 72 characters
        self.assertIn("R06", c["short_12"]["blocking"])

    def test_candidate_unknown_url_does_not_stop_the_run(self):
        p = os.path.join(self.td, "bad_c.csv")
        helpers.write(p, "url,new_title\nhttps://example.com/missing/,New Title For Page\n"
                         "https://example.com/long_83/,Podcast Hosting Guide for Small Teams - Acme\n")
        out = os.path.join(self.td, "bad_c.json")
        code, _, err = run(["--headlines", self.headlines, "--brand", "Acme", "--candidates", p, "--out", out])
        self.assertEqual(code, 0, err)
        self.assertIn("1 proposed rewrite(s) match no page", err)
        c = {slug(x["url"]): x for x in helpers.load_json(out)["candidates"]}
        self.assertEqual(c["missing"]["error"], "no matching page in the headlines file")
        self.assertFalse(c["missing"]["accepted"])
        self.assertIn("before", c["long_83"])
        md = B.build(helpers.load_json(out), 5)
        self.assertIn("no matching page in the headlines file", md)

    def test_shown_rewrite_rate(self):
        f = self.score("--shown", fx("shown.csv"))
        rw = f["rewrites"]
        self.assertEqual(rw["compared"], 3)
        self.assertEqual(rw["count"], 1)   # pipes vs dashes alone is not a rewrite
        urls = {slug(p["url"]): p for p in rw["pages"]}
        self.assertIn("R06", urls["long_83"]["failed_rules"])
        self.assertNotIn("pipes", urls)

    def test_pasted_csv(self):
        out = os.path.join(self.td, "p.json")
        code, _, err = run(["--headlines", fx("pasted.csv"), "--out", out, "--today", "2026-12-03"])
        self.assertEqual(code, 0, err)
        f = helpers.load_json(out)
        pages = {slug(p["url"]): p for p in f["pages"]}
        self.assertIn("R02", pages["b"]["fails"])
        self.assertIn("R08", pages["c"]["fails"])
        self.assertTrue(any("no page body" in x for x in f["summary"]["not_checked"]))


class Failures(Base):
    def assertFails(self, argv, needle):
        code, _, err = run(argv)
        self.assertEqual(code, 2, err)
        self.assertEqual(len(err.strip().splitlines()), 1, err)
        self.assertNotIn("Traceback", err)
        self.assertIn(needle, err)

    def test_empty_gsc(self):
        self.assertFails(["--headlines", self.headlines, "--gsc", fx("gsc_empty.csv")], "no data rows")

    def test_gsc_no_impressions(self):
        self.assertFails(["--headlines", self.headlines, "--gsc", fx("gsc_no_impressions.csv")], "impressions")

    def test_gsc_bad_number(self):
        self.assertFails(["--headlines", self.headlines, "--gsc", fx("gsc_bad_number.csv")], "not a number")

    def test_pasted_no_title(self):
        self.assertFails(["--headlines", fx("pasted_no_title.csv")], "'title' column")

    def test_bad_today(self):
        self.assertFails(["--headlines", self.headlines, "--today", "03/12/2026"], "--today")

    def test_missing_headlines(self):
        self.assertFails(["--headlines", fx("nope.json")], "not found")


class Coverage(unittest.TestCase):
    def test_every_rule_is_accounted_for(self):
        with open(os.path.join(SKILL, "references", "rules.md"), encoding="utf-8") as fh:
            nums = [int(m) for m in re.findall(r"^(\d+)\.\s", fh.read(), re.M)]
        self.assertEqual(nums, list(range(1, 28)))
        for n in nums:
            self.assertIn(n, S.CHECKED | S.JUDGMENT_ONLY | S.UNSUPPORTED, f"rule {n} has no check")
        for n in range(1, 24):
            self.assertIn(n, S.CHECKED)
        self.assertEqual(S.UNSUPPORTED, {24, 25, 26, 27})
        self.assertFalse(S.CHECKED & S.UNSUPPORTED)
        src = helpers.read(os.path.join(SCRIPTS, "score_headlines.py"))
        for n in S.CHECKED - {22, 23}:
            self.assertIn(f'"{S.RULE_IDS[n]}"', src, f"no check emits {S.RULE_IDS[n]}")

    def test_no_folklore_word_lists(self):
        banned = re.compile(r"POWER_WORDS|EMOTIONAL_WORDS|CURIOSITY_WORDS|\b(skyrocket|unbelievable|jaw-dropping|mind-blowing)\b", re.I)
        for f in os.listdir(SCRIPTS):
            if f.endswith(".py"):
                self.assertIsNone(banned.search(helpers.read(os.path.join(SCRIPTS, f))), f)


class FieldTestRegressions(unittest.TestCase):
    """Cases found running the skill on real public sites."""

    def check(self, title, url="https://example.com/a/", h1=None, brands=("Acme",), kw=None, body=None):
        p = {"url": url, "title": title, "h1s": [h1] if h1 else None, "body": body}
        r = S.check_page(p, list(brands), kw, TODAY)
        r.finalise()
        return r

    def test_function_call_is_not_a_bracket(self):
        self.assertNotIn("R18", self.check("Embracing The CSS random() Function - Acme").warns)
        self.assertIn("R18", self.check("Snapshots Of Summer (July 2026 Edition) - Acme").warns)

    def test_brand_share_ignores_home_page_and_normal_titles(self):
        brands = ["Smashing Magazine"]
        self.assertNotIn("R10", self.check("A Practical Guide To Naming Things - Smashing Magazine", brands=brands).warns)
        self.assertNotIn("R10", self.check("Smashing Magazine - For Web Designers", url="https://example.com/",
                                           brands=brands).warns)
        self.assertIn("R10", self.check("Naming - Smashing Magazine", brands=brands).warns)

    def test_numbers_in_the_brand_are_not_checked(self):
        r = self.check("json encoder - Python 3.15.2 documentation", h1="json encoder",
                       brands=["Python 3.15.2 documentation"])
        self.assertNotIn("R20", r.warns + r.info)
        self.assertEqual(S.NUM_RE.findall("Python 3.15.2 and 9 tools, 1,200 users"), ["3.15.2", "9", "1,200"])

    def test_site_operator_query_is_skipped(self):
        self.assertTrue(S.branded("site:example.com", []))
        self.assertTrue(S.branded("acmewidget co", ["Acme Widget Co"]))
        self.assertFalse(S.branded("podcast hosting", ["Acme"]))

    def test_mcp_json_with_percent_ctr_is_one_plain_line(self):
        with tempfile.TemporaryDirectory() as td:
            g = os.path.join(td, "g.json")
            helpers.write(g, '{"rows": [{"keys": ["/a/", "x"], "clicks": 1, "imp": 200, "ctr": "0.5%", "pos": 3}]}')
            h = write_json({"pages": [{"url": "https://example.com/a/", "title": "X - Acme", "h1s": ["X"]}]}, td)
            code, _, err = run(["--headlines", h, "--gsc", g])
            # seokit now reads "0.5%" CTR strings from compact Search Console JSON
            self.assertEqual(code, 0, err)
            self.assertNotIn("Traceback", err)

    def test_swapped_keys_and_path_pages_are_repaired(self):
        with tempfile.TemporaryDirectory() as td:
            g = os.path.join(td, "g.json")
            helpers.write(g, '{"rows": [{"keys": ["/a/", "podcast hosting"], "clicks": 1, "impressions": 300, '
                             '"ctr": 0.01, "position": 4}]}')
            h = write_json({"pages": [{"url": "https://www.example.com/a/", "title": "Mics - Acme", "h1s": ["Mics"]}]}, td)
            out = os.path.join(td, "f.json")
            code, _, err = run(["--headlines", h, "--gsc", g, "--brand", "Acme", "--out", out])
            self.assertEqual(code, 0, err)
            page = helpers.load_json(out)["pages"][0]
            self.assertEqual(page["impressions"], 300)
            self.assertEqual(page["top_query"], "podcast hosting")


class ReviewRegressions(unittest.TestCase):
    """Cases from the code review: bad input, brand matching, rule severities."""

    def check(self, title, h1=None, brands=("Acme",), kw=None, body=None, url="https://example.com/a/", **extra):
        p = {"url": url, "title": title, "h1s": [h1] if h1 is not None else None, "body": body}
        p.update(extra)
        r = S.check_page(p, list(brands), kw, TODAY)
        r.finalise()
        return r

    def run_ok(self, argv):
        with tempfile.TemporaryDirectory() as td:
            out = os.path.join(td, "f.json")
            code, _, err = run(argv + ["--out", out, "--today", "2026-12-03"])
            self.assertEqual(code, 0, err)
            return helpers.load_json(out)

    def assertOneLine(self, argv, needle):
        code, _, err = run(argv)
        self.assertEqual(code, 2, err)
        self.assertNotIn("Traceback", err)
        self.assertEqual(len(err.strip().splitlines()), 1, err)
        self.assertIn(needle, err)

    # --- input files
    def test_unquoted_comma_in_title_is_joined(self):
        f = self.run_ok(["--headlines", fx("comma_in_title.csv"), "--brand", "Acme"])
        titles = {slug(p["url"]): p["title"] for p in f["pages"]}
        self.assertEqual(titles["a"], "Best Tools, Tested and Ranked")

    def test_unquoted_comma_in_keyword_is_joined(self):
        with tempfile.TemporaryDirectory() as td:
            k = os.path.join(td, "k.csv")
            helpers.write(k, "url,keyword\nhttps://example.com/a/,tools, tested\n")
            self.assertEqual(S.load_map(k, "keyword", "keywords"), {S.join_key("https://example.com/a/"): "tools, tested"})

    def test_extra_columns_in_the_middle_is_one_line(self):
        with tempfile.TemporaryDirectory() as td:
            h = os.path.join(td, "h.csv")
            helpers.write(h, "url,title,h1\nhttps://example.com/a/,Best Tools, Tested,Best Tools\n")
            self.assertOneLine(["--headlines", h], "more columns than the header")

    def test_binary_file_is_one_line(self):
        self.assertOneLine(["--headlines", fx("binary.csv")], "does not look like a text or CSV file")
        self.assertOneLine(["--headlines", fx("comma_in_title.csv"), "--keywords", fx("binary.csv")],
                           "does not look like a text or CSV file")

    def test_json_that_is_not_a_headlines_file(self):
        with tempfile.TemporaryDirectory() as td:
            for body in ("[1, 2]", '{"pages": "x"}', '{"pages": [1, 2]}'):
                h = os.path.join(td, "h.json")
                helpers.write(h, body)
                self.assertOneLine(["--headlines", h], "not a headlines file from collect_headlines.py")

    def test_semicolon_and_utf16_csv(self):
        with tempfile.TemporaryDirectory() as td:
            semi = os.path.join(td, "semi.csv")
            helpers.write(semi, "url;title\nhttps://example.com/a/;Podcast Hosting, Compared\n")
            u16 = os.path.join(td, "u16.csv")
            with open(u16, "wb") as fh:
                fh.write("url\ttitle\nhttps://example.com/a/\tPodcast Hosting Compared\n".encode("utf-16"))
            for path, want in ((semi, "Podcast Hosting, Compared"), (u16, "Podcast Hosting Compared")):
                pages, _ = S.load_headlines(path)
                self.assertEqual(pages[0]["title"], want, path)

    # --- brand matching
    def test_short_brand_is_a_whole_word(self):
        r = self.check("Workspace Tools for Teams | Ace", brands=["Ace"])
        self.assertNotIn("R10", r.fails + r.warns)
        self.assertEqual(S.strip_brand("Workspace Tools for Teams | Ace", ["Ace"]).strip(" |"), "Workspace Tools for Teams")
        self.assertFalse(S.branded("best workspace tools", ["Ace"]))
        self.assertTrue(S.branded("ace tools", ["Ace"]))
        self.assertTrue(S.branded("hub spot crm", ["HubSpot"]))
        self.assertFalse(S.branded("ac e tools", ["Ace"]))     # squashing is only for longer brands

    def test_guessed_brand_needs_enough_titles_and_a_real_name(self):
        reviews = [f"{n} - Review" for n in ("Notion", "Asana", "Trello", "Jira", "Linear", "Monday", "ClickUp",
                                             "Basecamp", "Todoist", "Wrike", "Airtable")]
        self.assertIsNone(S.guess_brand(reviews))
        self.assertIsNone(S.guess_brand([f"Page {i} - Zedco" for i in range(5)]))
        self.assertEqual(S.guess_brand([f"Topic number {i} - Zedco" for i in range(12)]), "Zedco")

    # --- rule severities
    def test_two_h1s_is_a_warning(self):
        r = self.check("Podcast Hosting Guide - Acme", h1="Podcast Hosting Guide", h1s=["Podcast Hosting Guide", "More"])
        self.assertIn("R04", r.warns)
        self.assertNotIn("R04", r.fails)
        self.assertIn("R04", self.check("Podcast Hosting Guide - Acme", h1s=[]).fails)

    def test_one_word_title_is_not_half_empty(self):
        r = self.check("Pricing | Acme")
        self.assertNotIn("R09", r.fails)
        self.assertIn("R09", r.warns)
        home = self.check("Home | Acme")
        self.assertIn("R02", home.fails)
        self.assertNotIn("R09", home.fails + home.warns)
        self.assertIn("R09", self.check("| Acme").fails)

    def test_latest_news_does_not_make_an_old_post_obsolete(self):
        r = self.check("SEO Checklist 2025", h1="SEO Checklist 2025", body="Get the latest tips. Published March 2025.")
        self.assertNotIn("R11", r.fails)
        r = self.check("SEO Checklist 2025", h1="SEO Checklist 2025", body="Last updated: June 2026. Here is the list.")
        self.assertIn("R11", r.fails)
        r = self.check("SEO Checklist 2025", h1="SEO Checklist 2026", body="A short intro.")
        self.assertIn("R11", r.warns)
        self.assertNotIn("R11", r.fails)

    def test_roundup_counts_are_found(self):
        for t in ("10 Best Podcast Hosting Platforms in 2026", "11 Best AI Writing Tools I Tested",
                  "Top 25 Email Marketing Software Picks"):
            r = self.check(t + " - Acme", list_counts=[3])
            self.assertIn("R12", r.warns, t)
        self.assertIsNone(S.COUNT_RE.search("Learn SEO in 30 days"))
        self.assertIsNone(S.COUNT_RE.search("Why Python 3 is fast"))

    def test_fold_keeps_words_that_are_not_plurals(self):
        self.assertEqual(S.fold("news"), "news")
        self.assertEqual(S.fold("series"), "series")
        self.assertEqual(S.fold("tools"), "tool")
        self.assertLess(S.coverage("New Podcast Tips", "podcast news"), 1.0)

    def test_noindex_pages_are_left_out(self):
        pages = [{"url": "https://example.com/a/", "title": "Home", "h1s": ["Home", "Two"], "indexable": False},
                 {"url": "https://example.com/b/", "title": "Podcast Hosting Guide - Acme", "h1s": ["Podcast Hosting Guide"]}]
        f = S.score(pages, {"source": "crawl"}, brands=["Acme"], today=TODAY)
        a = {slug(p["url"]): p for p in f["pages"]}["a"]
        self.assertEqual((a["tier"], a["fails"], a["warns"]), ("excluded", [], []))
        self.assertEqual(f["pages"][-1]["url"], "https://example.com/a/")
        self.assertEqual(f["summary"]["excluded"], 1)
        self.assertTrue(any("noindex or canonicalised" in x for x in f["summary"]["not_checked"]))
        self.assertNotIn("example.com/a/", B.build(f, 5).split("## All pages")[0])

    def test_not_checked_has_no_rule_ids(self):
        f = S.score([{"url": "row-1", "title": "Podcast Hosting Guide", "h1s": None, "pasted": True}],
                    {"source": "pasted"}, brands=["Acme"], today=TODAY)
        for line in f["summary"]["not_checked"]:
            self.assertIsNone(re.search(r"\bR\d\d\b", line), line)

    def test_report_names_the_r17_case(self):
        f = S.score([{"url": "https://example.com/a/", "title": "Podcast Tips - Acme", "h1s": ["Podcast Tips"]}],
                    {"source": "crawl"}, keywords={S.join_key("https://example.com/a/"): "audio editing"},
                    brands=["Acme"], today=TODAY)
        md = B.build(f, 5)
        self.assertIn("keyword not in the title", md)
        self.assertNotIn("keyword missing or late", md)


class Privacy(Base):
    def test_no_env_values_in_output(self):
        secret = "not-a-real-secret-zz9-value"
        cred = os.path.join(self.td, "cred.json")
        helpers.write(cred, '{"private_key": "%s"}' % secret)
        os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = cred
        os.environ["HEADLINE_TEST_TOKEN"] = secret
        try:
            out = os.path.join(self.td, "priv.json")
            code, so, se = run(["--headlines", self.headlines, "--gsc", fx("gsc_query_page.csv"), "--out", out])
            self.assertEqual(code, 0, se)
            blob = helpers.read(out) + so + se
            self.assertNotIn(secret, blob)
            self.assertNotIn(cred, blob)
        finally:
            os.environ.pop("GOOGLE_APPLICATION_CREDENTIALS", None)
            os.environ.pop("HEADLINE_TEST_TOKEN", None)


if __name__ == "__main__":
    unittest.main()
