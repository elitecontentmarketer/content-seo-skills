"""Polite page fetching: robots.txt aware, rate-limited, clear user agent, standard library only."""
from __future__ import annotations

import gzip
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
import zlib
from dataclasses import dataclass, field

USER_AGENT = "content-seo-skills/0.1 (+https://github.com/elitecontentmarketer/content-seo-skills)"
ROBOTS_AGENT = "content-seo-skills"
MAX_BYTES = 5_000_000


class FetchError(Exception):
    """A failure worth telling the user about in one line."""


@dataclass
class Response:
    url: str            # final URL after redirects
    requested: str      # URL asked for
    status: int
    headers: dict = field(default_factory=dict)
    body: bytes = b""
    redirects: list = field(default_factory=list)
    elapsed: float = 0.0

    @property
    def content_type(self) -> str:
        return self.headers.get("content-type", "").split(";")[0].strip().lower()

    @property
    def is_html(self) -> bool:
        return self.content_type in ("text/html", "application/xhtml+xml") or (
            not self.content_type and self.body[:200].lstrip().lower().startswith((b"<!doctype html", b"<html"))
        )

    def text(self) -> str:
        charset = "utf-8"
        ct = self.headers.get("content-type", "")
        if "charset=" in ct:
            charset = ct.split("charset=")[-1].split(";")[0].strip().strip('"') or "utf-8"
        try:
            return self.body.decode(charset, errors="replace")
        except LookupError:
            return self.body.decode("utf-8", errors="replace")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


def normalize_url(url: str) -> str:
    """Add https:// if missing, drop fragments, lowercase the host."""
    url = url.strip()
    if not url:
        raise FetchError("Empty URL.")
    if "://" not in url:
        url = "https://" + url
    p = urllib.parse.urlsplit(url)
    if p.scheme not in ("http", "https") or not p.netloc:
        raise FetchError(f"Not a web address: {url}")
    path = p.path or "/"
    return urllib.parse.urlunsplit((p.scheme, p.netloc.lower(), path, p.query, ""))


class Fetcher:
    """Fetch pages one host at a time, honouring robots.txt and a minimum delay per host."""

    def __init__(self, delay: float = 0.5, timeout: float = 20.0, respect_robots: bool = True,
                 user_agent: str = USER_AGENT, max_redirects: int = 5):
        self.delay = delay
        self.timeout = timeout
        self.respect_robots = respect_robots
        self.user_agent = user_agent
        self.max_redirects = max_redirects
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self._last: dict[str, float] = {}
        self._lock = threading.Lock()
        self._ctx = ssl.create_default_context()
        self._opener = urllib.request.build_opener(_NoRedirect, urllib.request.HTTPSHandler(context=self._ctx))

    # robots ---------------------------------------------------------------
    def robots_for(self, url: str):
        p = urllib.parse.urlsplit(url)
        key = f"{p.scheme}://{p.netloc}"
        if key not in self._robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                r = self._raw(key + "/robots.txt")
                if r.status == 200:
                    rp.parse(r.text().splitlines())
                elif r.status in (401, 403):
                    rp.disallow_all = True
                else:
                    rp.allow_all = True
            except FetchError:
                rp.allow_all = True
            self._robots[key] = rp
        return self._robots[key]

    def allowed(self, url: str) -> bool:
        if not self.respect_robots:
            return True
        return self.robots_for(url).can_fetch(ROBOTS_AGENT, url)

    # fetching -------------------------------------------------------------
    def _wait(self, host: str) -> None:
        with self._lock:
            now = time.monotonic()
            wait = self._last.get(host, 0) + self.delay - now
            self._last[host] = max(now, self._last.get(host, 0) + self.delay)
        if wait > 0:
            time.sleep(wait)

    def _raw(self, url: str, method: str = "GET") -> Response:
        host = urllib.parse.urlsplit(url).netloc
        self._wait(host)
        req = urllib.request.Request(url, method=method, headers={
            "User-Agent": self.user_agent,
            "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
            "Accept-Encoding": "gzip, deflate",
            "Accept-Language": "en",
        })
        start = time.monotonic()
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                status, headers, raw = resp.status, resp.headers, resp.read(MAX_BYTES + 1)
        except urllib.error.HTTPError as e:
            status, headers = e.code, e.headers
            try:
                raw = e.read(MAX_BYTES + 1)
            except Exception:
                raw = b""
            finally:
                e.close()
        except urllib.error.URLError as e:
            reason = getattr(e, "reason", e)
            raise FetchError(f"Could not reach {host}: {reason}") from None
        except (TimeoutError, ssl.SSLError, ConnectionError, OSError) as e:
            raise FetchError(f"Could not reach {host}: {e.__class__.__name__}") from None
        hdrs = {k.lower(): v for k, v in headers.items()} if headers else {}
        enc = hdrs.get("content-encoding", "")
        try:
            if enc == "gzip":
                raw = gzip.decompress(raw)
            elif enc == "deflate":
                raw = zlib.decompress(raw)
        except Exception:
            pass
        return Response(url=url, requested=url, status=status, headers=hdrs, body=raw[:MAX_BYTES],
                        elapsed=time.monotonic() - start)

    def get(self, url: str, check_robots: bool = True) -> Response:
        """GET a URL, following up to max_redirects redirects. Raises FetchError on network failure
        or when robots.txt blocks the URL."""
        url = normalize_url(url)
        if check_robots and not self.allowed(url):
            raise FetchError(f"robots.txt asks crawlers not to fetch {url}")
        chain = []
        current = url
        for _ in range(self.max_redirects + 1):
            r = self._raw(current)
            if r.status in (301, 302, 303, 307, 308) and "location" in r.headers:
                nxt = urllib.parse.urljoin(current, r.headers["location"])
                chain.append((current, r.status))
                if nxt == current or nxt in [c for c, _ in chain]:
                    raise FetchError(f"Redirect loop at {current}")
                if check_robots and not self.allowed(nxt):
                    raise FetchError(f"robots.txt asks crawlers not to fetch {nxt}")
                current = nxt
                continue
            r.requested = url
            r.redirects = chain
            return r
        raise FetchError(f"More than {self.max_redirects} redirects starting at {url}")
