import http.server
import socketserver
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from seokit import Fetcher, FetchError, crawl, fetch_page, parse_html, read_rows, GscError, text  # noqa: E402

SITE = {
    "/robots.txt": ("text/plain", "User-agent: *\nDisallow: /private/\n"),
    "/": ("text/html", """<html lang=en><head><title>Home</title><meta name=description content="Hi">
        <link rel=canonical href="/"></head><body><nav><a href="/about/">About</a></nav>
        <main><h1>Welcome</h1><p>Read <a href="/blog/post-1/">our guide to outlines</a>.</p>
        <p><a href="/blog/post-2/">click here</a> <a href="/private/x">secret</a> <a href="/old">old</a></p></main>
        <script type="application/ld+json">{"@type":"WebSite","name":"T"}</script></body></html>"""),
    "/about/": ("text/html", "<title>About</title><h1>About</h1><h1>Us</h1><p>Words here.</p><a href='/'>Home</a>"),
    "/blog/post-1/": ("text/html", "<title>Post 1</title><h1>Outlines</h1><h2>Why</h2><p>One two three.</p><a href='/blog/post-2/'>click here</a>"),
    "/blog/post-2/": ("text/html", "<title>Post 2</title><p>No heading.</p><img src=a.png>"),
    "/private/x": ("text/html", "<title>Secret</title>"),
}


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/old":
            self.send_response(301); self.send_header("Location", "/about/"); self.end_headers(); return
        if self.path not in SITE:
            self.send_response(404); self.end_headers(); return
        ct, body = SITE[self.path]
        self.send_response(200); self.send_header("Content-Type", ct + "; charset=utf-8"); self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *a):
        pass


class SeokitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = socketserver.TCPServer(("127.0.0.1", 0), H)
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown(); cls.srv.server_close()

    def test_crawl(self):
        res = crawl(self.base + "/", fetcher=Fetcher(delay=0), use_sitemap=False, progress=False)
        urls = {p.url for p in res.pages}
        self.assertEqual(urls, {self.base + u for u in ("/", "/about/", "/blog/post-1/", "/blog/post-2/")})
        self.assertIn(self.base + "/private/x", res.blocked)
        self.assertEqual(res.redirects[self.base + "/old"], self.base + "/about/")
        inl = res.inlinks()[self.base + "/blog/post-2/"]
        self.assertEqual(sorted(a for _, a, _ in inl), ["click here", "click here"])

    def test_cap(self):
        res = crawl(self.base + "/", max_pages=2, fetcher=Fetcher(delay=0), use_sitemap=False, progress=False)
        self.assertEqual(len(res.pages), 2)
        self.assertGreater(res.skipped_cap, 0)

    def test_extract(self):
        p = parse_html(SITE["/"][1], "https://ex.com/")
        self.assertEqual(p.title, "Home")
        self.assertEqual(p.h1s, ["Welcome"])
        self.assertEqual(p.canonical, "https://ex.com/")
        self.assertEqual(p.jsonld[0]["@type"], "WebSite")
        nav = [l for l in p.links if l.in_boilerplate]
        self.assertEqual([l.anchor for l in nav], ["About"])
        self.assertNotIn("About", p.text)

    def test_fetch_errors(self):
        with self.assertRaises(FetchError):
            fetch_page(self.base + "/missing", fetcher=Fetcher(delay=0))
        with self.assertRaises(FetchError):
            fetch_page("http://127.0.0.1:1/", fetcher=Fetcher(delay=0, timeout=2))
        with self.assertRaises(FetchError):
            fetch_page("notaurl://", fetcher=Fetcher(delay=0))

    def test_gsc(self):
        rows = read_rows("Top queries,Clicks,Impressions,CTR,Position\nseo tool,3,100,3%,8.2\n")
        self.assertEqual(rows[0]["query"], "seo tool")
        self.assertAlmostEqual(rows[0]["ctr"], 0.03)
        rows = read_rows('[{"keys":["q","https://x/"],"clicks":1,"impressions":9,"ctr":0.1,"position":3}]')
        self.assertEqual(rows[0]["page"], "https://x/")
        with self.assertRaises(GscError):
            read_rows("foo,bar\n1,2\n")
        with self.assertRaises(GscError):
            read_rows("query,clicks\n", need=("query",))
        with self.assertRaises(GscError):
            read_rows("query,impressions\nx,abc\n")

    def test_text(self):
        self.assertTrue(text.contains_phrase("Best AI-writing tools", "ai writing"))
        self.assertFalse(text.contains_phrase("rain", "ai"))
        self.assertEqual(text.token_coverage("seo audit guide", "free seo audit"), 2 / 3)


if __name__ == "__main__":
    unittest.main()
