"""Offline stand-in for seokit.fetch.Fetcher, used by the tests. No network."""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from seokit.fetch import FetchError, Response, normalize_url  # noqa: E402

FIX = os.path.join(HERE, "fixtures")


def fixture(name: str) -> bytes:
    with open(os.path.join(FIX, name), "rb") as fh:
        return fh.read()


class StubFetcher:
    """routes: url -> dict(status, file|body, headers, redirect_to). blocked: urls robots.txt blocks."""

    def __init__(self, routes: dict, blocked=()):
        self.routes = {normalize_url(k): v for k, v in routes.items()}
        self.blocked = {normalize_url(u) for u in blocked}
        self.calls = []

    def allowed(self, url: str) -> bool:
        return normalize_url(url) not in self.blocked

    def get(self, url: str, check_robots: bool = True) -> Response:
        url = normalize_url(url)
        self.calls.append(url)
        if check_robots and not self.allowed(url):
            raise FetchError(f"robots.txt asks crawlers not to fetch {url}")
        chain = []
        spec = self.routes.get(url)
        while spec is not None and spec.get("redirect_to"):
            chain.append((url, spec.get("status", 301)))
            url = normalize_url(spec["redirect_to"])
            spec = self.routes.get(url)
        if spec is None:
            raise FetchError(f"Could not reach {url}: no route in test")
        body = spec.get("body")
        if body is None:
            body = fixture(spec["file"]) if spec.get("file") else b""
        headers = {"content-type": "text/html; charset=utf-8"}
        headers.update({k.lower(): v for k, v in (spec.get("headers") or {}).items()})
        r = Response(url=url, requested=url, status=spec.get("status", 200), headers=headers,
                     body=body if isinstance(body, bytes) else body.encode())
        r.redirects = chain
        return r


SITE = {
    "https://example.com/podcast-transcription/": {"file": "page_good.html"},
    "https://example.com/best-transcription/": {"file": "page_overlap.html"},
    "https://example.com/podcast-transcription-guide/": {"file": "page_thin.html"},
}
