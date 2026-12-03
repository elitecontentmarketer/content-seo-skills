"""Polite page fetching: robots.txt aware, rate-limited, clear user agent, standard library only."""
from __future__ import annotations

import gzip
import re
import http.client
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from dataclasses import dataclass, field

from .robots import Robots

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

    @property
    def x_robots_tag(self) -> str:
        return self.headers.get("x-robots-tag", "").lower()

    def text(self) -> str:
        charset = ""
        ct = self.headers.get("content-type", "")
        m = re.search(r"charset\s*=\s*[\"']?([\w\-]+)", ct, re.I)
        if m:
            charset = m.group(1)
        if not charset:
            m = re.search(rb"<meta[^>]+charset\s*=\s*[\"']?\s*([a-zA-Z0-9_\-]+)", self.body[:4096], re.I)
            charset = m.group(1).decode("ascii", "ignore") if m else "utf-8"
        try:
            return self.body.decode(charset, errors="replace")
        except LookupError:
            return self.body.decode("utf-8", errors="replace")


def _plain_reason(host: str, reason) -> str:
    r = str(reason)
    if isinstance(reason, socket.gaierror) or "nodename nor servname" in r or "Name or service not known" in r:
        return f"{host} could not be found. Check the address is spelled right and the site is online."
    if isinstance(reason, ssl.SSLError) or "CERTIFICATE" in r.upper():
        return f"{host} has a security certificate problem, so the page could not be loaded safely."
    if isinstance(reason, (TimeoutError, socket.timeout)) or "timed out" in r:
        return f"{host} did not answer in time."
    if "refused" in r.lower():
        return f"{host} refused the connection."
    return f"Could not reach {host} ({reason.__class__.__name__})."


def url_key(url: str) -> str:
    """One comparable key per page: lowercase host without www or trailing dot, no fragment,
    no trailing slash (except the root), query kept. Use it to join Search Console rows to crawled
    pages, since Search Console lists http/https, www/non-www and slash variants separately."""
    u = url.strip()
    if "://" not in u and not u.startswith("/"):
        u = "https://" + u
    p = urllib.parse.urlsplit(u)
    host = (p.hostname or "").rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    path = p.path or "/"
    if len(path) > 1:
        path = path.rstrip("/")
    return host + path + ("?" + p.query if p.query else "")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


def normalize_url(url: str) -> str:
    """Add https:// if missing, drop fragments, lowercase the host."""
    url = original = url.strip()
    if not url:
        raise FetchError("Empty URL.")
    if "://" not in url:
        url = "https://" + url
    try:
        p = urllib.parse.urlsplit(url)
        p.port  # raises ValueError on a bad port
    except ValueError:
        raise FetchError(f"Not a web address: {original}") from None
    if p.scheme not in ("http", "https") or not p.hostname or any(c.isspace() for c in p.netloc):
        raise FetchError(f"Not a web address: {original}")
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
        self._robots: dict = {}
        self.robots_status: dict = {}   # origin -> HTTP status of robots.txt, or 'error'
        self._last: dict[str, float] = {}
        self._lock = threading.Lock()
        self._ctx = ssl.create_default_context()
        self._opener = urllib.request.OpenerDirector()
        for h in (urllib.request.HTTPHandler(), urllib.request.HTTPSHandler(context=self._ctx), _NoRedirect(),
                  urllib.request.HTTPDefaultErrorHandler(), urllib.request.HTTPErrorProcessor()):
            self._opener.add_handler(h)   # http(s) only: no file://, ftp:// or data: handlers

    # robots ---------------------------------------------------------------
    def robots_for(self, url: str):
        p = urllib.parse.urlsplit(url)
        key = f"{p.scheme}://{p.netloc}"
        if key not in self._robots:
            # RFC 9309 / Google: 2xx = parse; 4xx (incl. 401/403) = no rules; 5xx or unreachable =
            # treat as "disallow everything" for now.
            try:
                r = self.get(key + "/robots.txt", check_robots=False)
                self.robots_status[key] = r.status
                if 200 <= r.status < 300:
                    rp = Robots(r.text())
                elif 400 <= r.status < 500:
                    rp = Robots(allow_all=True)
                else:
                    rp = Robots("User-agent: *\nDisallow: /")
            except FetchError as e:
                self.robots_status[key] = "error"
                self._robots_error = getattr(self, "_robots_error", {})
                self._robots_error[key] = str(e)
                rp = Robots("User-agent: *\nDisallow: /")
            self._robots[key] = rp
        return self._robots[key]

    def allowed(self, url: str, agent: str = ROBOTS_AGENT) -> bool:
        """True if robots.txt lets `agent` fetch url. Pass agent="Googlebot" to ask about Google."""
        if not self.respect_robots and agent == ROBOTS_AGENT:
            return True
        try:
            url = normalize_url(url)
        except FetchError:
            return False
        return self.robots_for(url).can_fetch(agent, url)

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
        if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
            raise FetchError(f"Not a web address: {url}")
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
            raise FetchError(_plain_reason(host, getattr(e, "reason", e))) from None
        except (http.client.InvalidURL, ValueError, UnicodeError):
            raise FetchError(f"Not a web address: {url}") from None
        except (TimeoutError, socket.timeout):
            raise FetchError(f"{host} took longer than {int(self.timeout)} seconds to answer.") from None
        except (ssl.SSLError, ConnectionError, OSError, http.client.HTTPException) as e:
            raise FetchError(_plain_reason(host, e)) from None
        hdrs = {}
        if headers:
            for k in set(k.lower() for k in headers.keys()):
                vals = headers.get_all(k) if hasattr(headers, "get_all") else [headers.get(k)]
                hdrs[k] = ", ".join(v for v in (vals or []) if v is not None)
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
            p = urllib.parse.urlsplit(url)
            key = f"{p.scheme}://{p.netloc}"
            st = self.robots_status.get(key)
            if st == "error":
                raise FetchError(getattr(self, "_robots_error", {}).get(key, f"Could not reach {p.netloc}"))
            if isinstance(st, int) and st >= 500:
                raise FetchError(f"{p.netloc} answered robots.txt with a server error ({st}), which asks crawlers "
                                 "to stay away for now. Try again later.")
            raise FetchError(f"robots.txt asks crawlers not to fetch {url}")
        chain = []
        current = url
        for _ in range(self.max_redirects + 1):
            r = self._raw(current)
            if r.status in (301, 302, 303, 307, 308) and "location" in r.headers:
                try:
                    joined = urllib.parse.urljoin(current, r.headers["location"].strip())
                    if urllib.parse.urlsplit(joined).scheme.lower() not in ("http", "https"):
                        raise FetchError("not http")
                    nxt = normalize_url(joined)
                except (FetchError, ValueError):
                    raise FetchError(f"{current} redirects to an address that is not a web page.") from None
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
