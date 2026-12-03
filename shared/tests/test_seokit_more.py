import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from seokit import Fetcher, FetchError, GscError, Robots, normalize_url, parse_html, read_rows, text, url_key, write_rows  # noqa: E402


class RobotsTests(unittest.TestCase):
    def test_longest_match_wins(self):
        r = Robots("User-agent: *\nAllow: /\nDisallow: /_next/\n")
        self.assertTrue(r.can_fetch("x", "https://a.com/blog/"))
        self.assertFalse(r.can_fetch("x", "https://a.com/_next/data"))

    def test_allow_beats_equal_disallow_and_wildcards(self):
        r = Robots("User-agent: *\nDisallow: /p\nAllow: /p\nDisallow: /*.pdf$\n")
        self.assertTrue(r.can_fetch("x", "https://a.com/page"))
        self.assertFalse(r.can_fetch("x", "https://a.com/f/doc.pdf"))
        self.assertTrue(r.can_fetch("x", "https://a.com/f/doc.pdf?x=1"))

    def test_bom_and_specific_agent(self):
        r = Robots("﻿User-agent: GPTBot\nDisallow: /\n\nUser-agent: *\nDisallow:\n")
        self.assertFalse(r.can_fetch("GPTBot", "https://a.com/"))
        self.assertTrue(r.can_fetch("Googlebot", "https://a.com/"))

    def test_grouped_agents(self):
        r = Robots("User-agent: a\nUser-agent: b\nDisallow: /x\n")
        self.assertFalse(r.can_fetch("b", "https://a.com/x"))
        self.assertTrue(r.can_fetch("c", "https://a.com/x"))


class ExtractTests(unittest.TestCase):
    def test_hidden_menu_div_text_headerlink(self):
        html = """<body><div class="mega-menu"><h3>Products</h3></div>
        <div hidden><p>secret words here now</p></div><p style="display:none">gone gone gone</p>
        <main><h1>Guide<a class="headerlink" href="#g">¶</a></h1>
        <div class="faq">This answer sits directly in a div element.</div>
        <ul><li><h3>Step one</h3>Do the thing first.</li></ul></main>
        <footer><h2>Company</h2></footer></body>"""
        p = parse_html(html, "https://a.com/")
        self.assertEqual(p.h1s, ["Guide"])
        self.assertIn((3, "Products"), p.boilerplate_headings)
        self.assertIn((2, "Company"), p.boilerplate_headings)
        self.assertIn((3, "Step one"), p.headings)
        self.assertNotIn("secret", p.text)
        self.assertNotIn("gone", p.text)
        self.assertIn("This answer sits directly in a div element.", p.text)
        self.assertIn("Do the thing first.", p.text)

    def test_noindex_sources(self):
        p = parse_html('<meta name="googlebot" content="noindex">', "https://a.com/")
        self.assertTrue(p.noindex)
        p = parse_html("<p>x</p>", "https://a.com/")
        p.headers = {"x-robots-tag": "noindex, nofollow"}
        self.assertTrue(p.noindex)


class FetchTests(unittest.TestCase):
    def test_bad_addresses_raise_fetcherror(self):
        for bad in ("my site.com", "http://", "not a url", "https://a.com:99999/"):
            with self.assertRaises(FetchError):
                Fetcher(delay=0).get(bad)
        self.assertFalse(Fetcher(delay=0).allowed("not a url"))

    def test_url_key(self):
        self.assertEqual(url_key("https://www.A.com./blog/#x"), "a.com/blog")
        self.assertEqual(url_key("http://a.com"), "a.com/")
        self.assertEqual(url_key("a.com/x/?q=1"), "a.com/x?q=1")
        self.assertEqual(normalize_url("A.com"), "https://a.com/")


class GscTests(unittest.TestCase):
    def test_compact_json_percent_and_order(self):
        rows = read_rows('{"rows":[{"keys":["/a/","q"],"imp":5,"ctr":"0.27%","pos":3}]}')
        self.assertEqual(rows[0]["page"], "/a/")
        self.assertEqual(rows[0]["query"], "q")
        self.assertAlmostEqual(rows[0]["ctr"], 0.0027)
        rows = read_rows('[{"keys":["seo tips","x"],"clicks":1}]', dimensions=("page", "query"))
        self.assertEqual(rows[0]["page"], "seo tips")

    def test_single_key_and_write_rows(self):
        rows = read_rows('[{"key":"https://a.com/p","clicks":2,"impressions":10}]')
        self.assertEqual(rows[0]["page"], "https://a.com/p")
        import io, contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            write_rows([{"keys": ["q1", "https://a.com/"], "clicks": 1, "impressions": 4}])
        self.assertIn("q1,https://a.com/", buf.getvalue())

    def test_numbers_and_errors(self):
        rows = read_rows("Query;Clicks;Impressions;CTR;Position\nx;1;1.234;4,5%;3,2\n")
        self.assertAlmostEqual(rows[0]["ctr"], 0.045)
        self.assertAlmostEqual(rows[0]["position"], 3.2)
        rows = read_rows("query,impressions\nx,\"1,234\"\n")
        self.assertEqual(rows[0]["impressions"], 1234)
        with self.assertRaises(GscError):
            read_rows("   \n")
        with self.assertRaises(GscError):
            read_rows("query,impressions\nx,-5\n")

    def test_non_utf8_file(self):
        import tempfile, os
        with tempfile.NamedTemporaryFile("wb", suffix=".csv", delete=False) as f:
            f.write("query,clicks\ncaf\xe9,1\n".encode("cp1252"))
        try:
            self.assertEqual(read_rows(f.name)[0]["query"], "café")
        finally:
            os.unlink(f.name)


class TextTests(unittest.TestCase):
    def test_unicode_words(self):
        self.assertEqual(text.words("Café crème — São Paulo"), ["café", "crème", "são", "paulo"])
        self.assertTrue(text.contains_phrase("Guía de SEO para café", "café"))


if __name__ == "__main__":
    unittest.main()
