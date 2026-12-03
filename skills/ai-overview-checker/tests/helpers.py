"""Shared test helpers: paths, running scripts as a user would, and an offline fetcher."""
import json
import os
import subprocess
import sys
import urllib.parse
import urllib.robotparser

TESTS = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(TESTS)
SCRIPTS = os.path.join(SKILL, "scripts")
FIX = os.path.join(TESTS, "fixtures")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from seokit import FetchError, Response  # noqa: E402
from seokit.fetch import ROBOTS_AGENT  # noqa: E402


def fx(*parts):
    return os.path.join(FIX, *parts)


def run_script(name, *args, stdin=None):
    return subprocess.run([sys.executable, os.path.join(SCRIPTS, name), *args], capture_output=True,
                          text=True, input=stdin, timeout=60)


def load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


class FakeFetcher:
    """Serves tests/fixtures/site/<name>.html for https://example.com/<name>/ with no network."""

    def __init__(self, site_dir=None):
        self.dir = site_dir or fx("site")
        rp = urllib.robotparser.RobotFileParser()
        with open(os.path.join(self.dir, "robots.txt")) as fh:
            self.robots_text = fh.read()
        rp.parse(self.robots_text.splitlines())
        self.rp = rp
        self.robots_status = 200

    def robots_for(self, url):
        return self.rp

    def robots_txt(self, url):
        """(status, text) of robots.txt, as aio_pages.AioFetcher returns it."""
        return self.robots_status, self.robots_text if self.robots_status == 200 else ""

    def allowed(self, url):
        return self.rp.can_fetch(ROBOTS_AGENT, url)

    def get(self, url):
        path = urllib.parse.urlsplit(url).path.strip("/")
        if path == "unreachable":
            raise FetchError("Could not reach example.com: timed out")
        if path == "redir-loop":
            raise FetchError(f"Redirect loop at {url}")
        if path == "redir-many":
            raise FetchError(f"More than 10 redirects starting at {url}")
        if path == "redir-gbot":            # 301 to a page robots.txt blocks for Googlebot only
            final = "https://example.com/gbot/x/"
            with open(os.path.join(self.dir, "normal.html"), "rb") as fh:
                return Response(url=final, requested=url, status=200, headers={"content-type": "text/html"},
                                body=fh.read(), redirects=[(url, 301)])
        if path == "huge":                  # exactly the fetcher's byte cap: the rest was cut off
            from seokit.fetch import MAX_BYTES
            body = (b"<html><body><p>" + b"word " * (MAX_BYTES // 5))[:MAX_BYTES]
            return Response(url=url, requested=url, status=200, headers={"content-type": "text/html"}, body=body)
        if path == "forbidden":
            return Response(url=url, requested=url, status=403, headers={"content-type": "text/html"}, body=b"no")
        if path == "server-error":
            return Response(url=url, requested=url, status=503, headers={"content-type": "text/html"}, body=b"")
        if path.endswith(".pdf"):
            with open(os.path.join(self.dir, path), "rb") as fh:
                return Response(url=url, requested=url, status=200, headers={"content-type": "application/pdf"},
                                body=fh.read())
        f = os.path.join(self.dir, path.split("/")[-1] + ".html")
        if not os.path.exists(f):
            return Response(url=url, requested=url, status=404, headers={"content-type": "text/html"}, body=b"nf")
        headers = {"content-type": "text/html; charset=utf-8"}
        side = f[:-5] + ".headers.json"
        if os.path.exists(side):
            headers.update(load(side))
        with open(f, "rb") as fh:
            return Response(url=url, requested=url, status=200, headers=headers, body=fh.read())
