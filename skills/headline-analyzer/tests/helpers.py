"""Shared test helpers: an offline stub site built from tests/fixtures/html."""
import os
import sys
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
FIX = os.path.join(HERE, "fixtures")
HTML = os.path.join(FIX, "html")
SCRIPTS = os.path.join(os.path.dirname(HERE), "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from seokit.fetch import Response  # noqa: E402
from collect_headlines import RecordingFetcher  # noqa: E402

SITE = "https://example.com"
PAGES = sorted(f[:-5] for f in os.listdir(HTML) if f.endswith(".html"))


def index_html():
    links = "".join(f'<li><a href="/{p}/">{p}</a></li>' for p in PAGES)
    links += '<li><a href="/doc.pdf/">pdf</a></li><li><a href="/forbidden/">x</a></li>'
    return ("<!doctype html><html lang='en'><head><title>Acme - Guides for Small Content Teams</title></head>"
            f"<body><main><h1>Guides for Small Content Teams</h1><ul>{links}</ul></main></body></html>")


class StubFetcher(RecordingFetcher):
    """Serves fixture files instead of the network. Optional overrides: path -> (status, type, body)."""

    def __init__(self, overrides=None, robots=True):
        super().__init__(delay=0)
        self.overrides = overrides or {}
        self.robots = robots
        self.requests = []

    def _raw(self, url, method="GET"):
        self.requests.append(url)
        path = urllib.parse.urlsplit(url).path
        if path in self.overrides:
            st, ct, body = self.overrides[path]
            return Response(url=url, requested=url, status=st, headers={"content-type": ct}, body=body)
        if path == "/robots.txt":
            if not self.robots:
                return Response(url=url, requested=url, status=404, headers={}, body=b"")
            with open(os.path.join(HTML, "robots.txt"), "rb") as fh:
                return Response(url=url, requested=url, status=200, headers={"content-type": "text/plain"}, body=fh.read())
        if path == "/":
            return Response(url=url, requested=url, status=200, headers={"content-type": "text/html; charset=utf-8"},
                            body=index_html().encode())
        if path == "/doc.pdf/":
            with open(os.path.join(HTML, "non_html.pdf"), "rb") as fh:
                return Response(url=url, requested=url, status=200, headers={"content-type": "application/pdf"}, body=fh.read())
        if path == "/forbidden/":
            return Response(url=url, requested=url, status=403, headers={"content-type": "text/html"}, body=b"no")
        name = path.strip("/")
        f = os.path.join(HTML, name + ".html")
        if name and os.path.exists(f):
            with open(f, "rb") as fh:
                return Response(url=url, requested=url, status=200, headers={"content-type": "text/html; charset=utf-8"},
                                body=fh.read())
        return Response(url=url, requested=url, status=404, headers={"content-type": "text/html"}, body=b"not found")


def fx(name):
    return os.path.join(FIX, name)


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def load_json(path):
    import json
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def write(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
