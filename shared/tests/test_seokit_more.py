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



class LinkInParagraph(unittest.TestCase):
    def test_link_in_p_vs_card(self):
        from seokit import parse_html
        html = ('<main><p>Read our <a href="/a/">guide to SPF</a> first.</p>'
                '<div class="card"><h3><a href="/b/">Card title</a></h3></div><ul><li><a href="/c/">Item</a></li></ul></main>')
        links = {l.href.rsplit("/", 2)[-2]: l.in_paragraph for l in parse_html(html, "https://e.com/").links}
        self.assertEqual(links, {"a": True, "b": False, "c": False})

if __name__ == "__main__":
    unittest.main()


class CodexRound1(unittest.TestCase):
    def H(self, s):
        return parse_html(s, "https://e.test/")

    def test_robots_encoding_and_groups(self):
        R = Robots
        self.assertTrue(R("User-agent: *\nDisallow: /a%2Ab").can_fetch("x", "https://e.test/axxb"))
        self.assertFalse(R("User-agent: *\nDisallow: /?q=a").can_fetch("x", "https://e.test/?q=%61"))
        self.assertFalse(R("User-agent: x\nUnknown: z\nUser-agent: y\nDisallow: /").can_fetch("x", "https://e.test/"))
        self.assertTrue(R("User-agent: *\nAllow: /é*\nDisallow: /*ab").can_fetch("x", "https://e.test/éab"))
        self.assertTrue(R("User-agent: *\nDisallow: /a%24").can_fetch("x", "https://e.test/a"))

    def test_html_repairs(self):
        self.assertIn("Main content here", self.H("<head><title>T</title><body><h1>Main</h1><p>Main content here</p>").text)
        self.assertIn("Main content here", self.H('<p class="nav">Menu<p>Main content here').text)
        self.assertEqual(self.H("<ul><li>One<li>Two</ul>").paragraphs, ["One", "Two"])
        self.assertEqual([t for _, t in self.H("<h2>First<h2>Second</h2>").headings], ["First", "Second"])
        self.assertIn("Main content here", self.H("<p>before</p><wbr hidden><p>Main content here</p>").text)
        self.assertIn("Main content here", self.H('<p>Before</p><a href="http://[">bad</a><p>Main content here</p>').text)
        self.assertIn("Article introduction here", self.H("<article><header><p>Article introduction here</p></header><p>Body</p></article>").text)
        self.assertEqual(self.H("<h2>C#</h2>").headings, [(2, "C#")])
        self.assertEqual(self.H('<h2>Setup<a class="anchor" href="#s">#</a></h2>').headings, [(2, "Setup")])
        self.assertEqual(self.H("<table><tr><td>a<td>b<tr><td>c</table>").paragraphs, ["a", "b", "c"])

    def test_charset(self):
        from seokit.fetch import Response
        r = Response(url="u", requested="u", status=200, headers={"content-type": "text/html; Charset=windows-1252"}, body=b"<p>caf\xe9</p>")
        self.assertIn("café", r.text())
        r = Response(url="u", requested="u", status=200, headers={}, body=b'<meta charset = "windows-1252"><p>caf\xe9</p>')
        self.assertIn("café", r.text())

    def test_numbers(self):
        from seokit.gsc import _num
        self.assertAlmostEqual(_num("0,125%", "ctr"), 0.00125)
        self.assertAlmostEqual(_num("1.234,56", "impressions"), 1234.56)
        self.assertEqual(_num("1.234", "impressions"), 1234)
        self.assertAlmostEqual(_num("3.25", "position"), 3.25)
        with self.assertRaises(GscError):
            _num("inf", "clicks")

    def test_gsc_shapes(self):
        self.assertEqual(len(read_rows('[{"query":"a","clicks":1},{"clicks":2}]', need=("query",))), 1)
        with self.assertRaises(GscError):
            read_rows('{"dimensions":1,"rows":[{"keys":["cats"]}]}')
        with self.assertRaises(GscError):
            read_rows('[{"keys":["cats","2026-01-01","https://e.test/"],"clicks":2}]')
        rows = read_rows('[{"keys":["cats","2026-01-01","https://e.test/"],"clicks":2}]', dimensions=["query", "date", "page"])
        self.assertEqual((rows[0]["query"], rows[0]["date"], rows[0]["page"]), ("cats", "2026-01-01", "https://e.test/"))


class RedirectSafety(unittest.TestCase):
    def test_file_redirect_refused(self):
        import http.server, socketserver, threading
        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(302); self.send_header("Location", "file:///etc/hosts"); self.end_headers()
            def log_message(self, *a):
                pass
        srv = socketserver.TCPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            with self.assertRaises(FetchError):
                Fetcher(delay=0).get(f"http://127.0.0.1:{srv.server_address[1]}/x", check_robots=False)
        finally:
            srv.shutdown(); srv.server_close()


class CodexRound2(unittest.TestCase):
    def test_round2(self):
        p = parse_html('<base href="https://cdn.test/docs/"><a href="page">Link</a>', "https://e.test/")
        self.assertEqual(p.links[0].href, "https://cdn.test/docs/page")
        self.assertEqual(parse_html('<head><template><div>Hidden template content</div></template></head><body><p>Body</p></body>', "https://e.test/").text, "Body")
        self.assertEqual(parse_html('<p hidden>Hidden<hr>Visible body words', "https://e.test/").text, "Visible body words")
        self.assertEqual(parse_html('<main><header role="navigation"><p>Menu links here</p></header><p>Body</p></main>', "https://e.test/").text, "Body")
        with self.assertRaises(GscError):
            read_rows('[{"keys":[["cats"]],"clicks":1}]', dimensions=["query"], need=("query",))
        rows = read_rows('[{"clicks":2},{"query":"a","clicks":1}]', need=("query",))
        self.assertEqual([r["query"] for r in rows], ["a"])

    def test_mailto_redirect(self):
        from unittest.mock import patch
        from seokit.fetch import Response
        f = Fetcher(delay=0)
        resp = lambda u: Response(u, u, 302, {"location": "mailto:alice@example.test"}) if u == "https://e.test/" else Response(u, u, 200)
        with patch.object(f, "_raw", side_effect=resp):
            with self.assertRaises(FetchError):
                f.get("https://e.test/", check_robots=False)
