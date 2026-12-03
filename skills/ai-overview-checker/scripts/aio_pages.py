#!/usr/bin/env python3
"""Check whether pages CAN be cited in an AI Overview: reachable, not blocked for Googlebot in
robots.txt, not noindex, snippets allowed (nosnippet, max-snippet, data-nosnippet), canonical.

    python3 aio_pages.py --pages pages.csv [--limit 300] [--delay 0.5] [--out eligibility.json]
    python3 aio_pages.py --urls "https://example.com/a/,https://example.com/b/"

Fetches only through seokit's polite fetcher (robots-aware, rate-limited, clear user agent). With a
Search Console export the pages with the most impressions are checked first. The Googlebot verdict
uses aio_robots.py (Google's documented robots.txt rules), checked on every redirect hop.
Thresholds for small max-snippet (< 50) and data-nosnippet coverage (> 30% warn, > 70% fail) are
rules of thumb.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import urllib.parse
from html.parser import HTMLParser

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from aio_common import AioError, load_pages, normalise_url, run, write_json  # noqa: E402
import aio_robots  # noqa: E402
from seokit import Fetcher, FetchError  # noqa: E402
from seokit.fetch import MAX_BYTES  # noqa: E402

GOOGLEBOT = "Googlebot"
GOOGLE_MAX_REDIRECTS = 10   # Googlebot follows up to 10 redirect hops (Google Search Central)
SMALL_SNIPPET = 50
NOSNIPPET_WARN, NOSNIPPET_FAIL = 0.30, 0.70
SKIP = {"script", "style", "noscript", "template", "svg", "head", "nav", "header", "footer"}
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


class _Scan(HTMLParser):
    """Collect robots meta, canonical and the share of body words inside data-nosnippet nodes."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.robots = []          # meta robots / googlebot contents
        self.canonical = ""
        self.stack = []           # (tag, is_nosnippet, is_skip)
        self.words = 0
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "meta" and a.get("name", "").lower() in ("robots", "googlebot"):
            self.robots.append(a.get("content", "").lower())
        if tag == "link" and "canonical" in a.get("rel", "").lower().split() and not self.canonical:
            self.canonical = a.get("href", "").strip()
        if tag in VOID:
            return
        self.stack.append((tag, "data-nosnippet" in a, tag in SKIP))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID and self.stack and self.stack[-1][0] == tag:
            self.stack.pop()

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        if any(s for _, _, s in self.stack):
            return
        n = len(re.findall(r"[\w'’-]+", data))
        self.words += n
        if any(ns for _, ns, _ in self.stack):
            self.hidden += n


class AioFetcher(Fetcher):
    """seokit's polite fetcher, following redirects as far as Googlebot does, plus the raw
    robots.txt so Google's own rules can be applied to it."""

    def __init__(self, *args, **kw):
        kw.setdefault("max_redirects", GOOGLE_MAX_REDIRECTS)
        super().__init__(*args, **kw)
        self._robots_txt = {}

    def robots_txt(self, url: str):
        """Return (status, text) of the host's robots.txt; status None when it could not be fetched."""
        p = urllib.parse.urlsplit(url)
        key = f"{p.scheme}://{p.netloc}"
        if key not in self._robots_txt:
            try:
                r = self._raw(key + "/robots.txt")
                self._robots_txt[key] = (r.status, r.text() if r.status == 200 else "")
            except FetchError:
                self._robots_txt[key] = (None, "")
        return self._robots_txt[key]


def googlebot_verdict(fetcher, url: str):
    """True / False / None (cannot tell) for Googlebot under Google's documented robots.txt rules."""
    getter = getattr(fetcher, "robots_txt", None)
    if getter is None:              # a fetcher without raw robots.txt access: fall back to its parser
        return fetcher.robots_for(url).can_fetch(GOOGLEBOT, url)
    status, text = getter(url)
    return aio_robots.verdict(status, text, url)


def _directives(values: list) -> set:
    out = set()
    for v in values:
        for part in v.split(","):
            out.add(part.strip().lower())
    return out


def header_directives(value: str) -> set:
    """X-Robots-Tag may name a bot ('googlebot: noindex') or apply to all ('noindex, nosnippet')."""
    out = set()
    # Repeated X-Robots-Tag headers may arrive joined with "|" (one segment per header), so a bot
    # name in one header does not carry over to the next.
    for header in (value or "").split("|"):
        current = None
        for part in header.split(","):
            p = part.strip().lower()
            if not p:
                continue
            m = re.match(r"^([a-z0-9_-]+)\s*:\s*(.*)$", p)
            if m and not m.group(1).startswith("max-") and m.group(1) not in ("unavailable_after",):
                current = m.group(1)
                p = m.group(2).strip()
            if current in (None, "googlebot"):
                out.add(p)
    return out


def max_snippet(directives: set):
    vals = []
    for d in directives:
        m = re.match(r"max-snippet\s*:\s*(-?\d+)", d)
        if m:
            vals.append(int(m.group(1)))
    vals = [v for v in vals if v >= 0]      # -1 means "no limit"; the strictest real limit applies
    return min(vals) if vals else None


def assess(url: str, resp, googlebot_allowed, blocked_at: str | None = None) -> dict:
    """Judge one fetched page. `resp` is a seokit Response. `googlebot_allowed` is True, False or
    None (robots.txt could not be read); `blocked_at` names the redirect hop robots.txt blocks."""
    rec = {"url": url, "final_url": resp.url, "status": resp.status,
           "redirects": [f"{u} ({c})" for u, c in resp.redirects], "eligible": True,
           "problems": [], "warnings": [], "robots": "googlebot", "label": "observed", "evidence": []}
    if googlebot_allowed is False:
        if blocked_at and normalise_url(blocked_at) != normalise_url(url):
            rec["problems"].append(f"robots.txt blocks Googlebot from the page this address redirects to ({blocked_at})")
        else:
            rec["problems"].append("robots.txt blocks Googlebot from this page")
    if resp.status in (429,) or resp.status >= 500:
        rec.update(eligible="unknown", label="unknown")
        rec["evidence"].append(f"server answered {resp.status}; try again later")
        return rec
    if resp.status in (401, 403):
        rec.update(eligible="unknown", label="unknown")
        rec["evidence"].append(f"the server refused this checker (HTTP {resp.status}); many firewalls block scripts "
                               "but let Google in, so confirm with URL Inspection in Search Console")
        return rec
    if resp.status != 200:
        rec["problems"].append(f"page returns HTTP {resp.status} instead of 200 (it does not load for Google)")
        rec["eligible"] = False
        rec["evidence"] = list(rec["problems"])
        return rec
    if len(resp.body or b"") >= MAX_BYTES:
        rec["warnings"].append(f"page is larger than {MAX_BYTES // 1_000_000} MB; only the first "
                               f"{MAX_BYTES // 1_000_000} MB was read, so a noindex further down would be missed")
    if resp.redirects and normalise_url(resp.url) != normalise_url(url):
        rec["warnings"].append(f"redirects to {resp.url}: Google judges that page, not this address")
    if not resp.is_html:
        rec.update(eligible="unknown", label="unknown")
        rec["evidence"].append(f"not an HTML page ({resp.content_type or 'no content type'})")
        return rec
    scan = _Scan()
    try:
        scan.feed(resp.text())
    except Exception:  # malformed HTML: judge what was parsed
        pass
    meta = _directives(scan.robots)
    hdr = header_directives(resp.headers.get("x-robots-tag", ""))
    every = meta | hdr
    if "noindex" in every or "none" in every:
        where = "X-Robots-Tag header" if ("noindex" in hdr or "none" in hdr) else "robots meta tag"
        rec["problems"].append(f"tagged noindex ({where}): Google is told not to list it")
    if "nosnippet" in every:
        rec["problems"].append("nosnippet: Google may not quote any text from it")
    ms = max_snippet(every)
    if ms == 0:
        rec["problems"].append("max-snippet:0: Google may not quote any text from it")
    elif ms is not None and 0 < ms < SMALL_SNIPPET:
        rec["warnings"].append(f"max-snippet:{ms} allows only very short quotes (under {SMALL_SNIPPET} characters)")
    if scan.words:
        share = scan.hidden / scan.words
        rec["data_nosnippet_share"] = round(share, 2)
        if share > NOSNIPPET_FAIL:
            rec["problems"].append(f"data-nosnippet hides {share:.0%} of the main text from quotes")
        elif share > NOSNIPPET_WARN:
            rec["warnings"].append(f"data-nosnippet hides {share:.0%} of the main text from quotes")
    if scan.canonical:
        canon = normalise_url(_abs(resp.url, scan.canonical))
        if canon and canon != normalise_url(resp.url):
            rec["warnings"].append(f"canonical points to {scan.canonical}: Google may treat another page as the real one")
    if rec["problems"]:
        rec["eligible"] = False
    elif googlebot_allowed is None:
        rec.update(eligible="unknown", label="unknown")
        rec["evidence"] = ["robots.txt did not answer cleanly (server error or no answer), so whether Google may "
                           "crawl this page is unknown; confirm with URL Inspection in Search Console"]
        rec["evidence"] += rec["warnings"]
        return rec
    rec["evidence"] = rec["problems"] + rec["warnings"] or ["no blocking signal found"]
    return rec


def _abs(base: str, href: str) -> str:
    import urllib.parse
    return urllib.parse.urljoin(base, href)


def _web_address(url: str) -> str:
    """Return a fetchable http(s) URL, adding https:// to a bare host/path; "" if it is not one."""
    import urllib.parse
    u = (url or "").strip()
    if u and "://" not in u and not u.startswith("/"):
        u = "https://" + u
    p = urllib.parse.urlsplit(u)
    if p.scheme not in ("http", "https") or not p.netloc or " " in u or "." not in p.netloc:
        return ""
    return u


def _unknown(url: str, why: str) -> dict:
    return {"url": url, "eligible": "unknown", "problems": [], "warnings": [], "robots": "googlebot",
            "label": "unknown", "evidence": [why]}


def _blocked(url: str, problem: str, extra: str | None = None) -> dict:
    return {"url": url, "eligible": False, "problems": [problem], "warnings": [], "robots": "googlebot",
            "label": "observed", "evidence": [problem] + ([extra] if extra else [])}


ROBOTS_BLOCK = "robots.txt blocks Googlebot from this page"
UNREAD_ROBOTS = ("robots.txt did not answer cleanly (server error or no answer), so whether Google may crawl "
                 "this page is unknown; confirm with URL Inspection in Search Console")


def check(url: str, fetcher) -> dict:
    fixed = _web_address(url)
    if not fixed:
        return _unknown(url, "not a full web address (needs https://host/path), so it was not checked")
    url = fixed
    try:
        rp = fetcher.robots_for(url)
        # seokit marks robots.txt as "disallow all" when the server answers 401/403 to this checker.
        # Google treats a 4xx robots.txt as "no rules", so that is not a Googlebot block.
        if getattr(rp, "disallow_all", False) is True:
            return _unknown(url, "the server refused to show robots.txt to this checker, so the page was not "
                                 "fetched; confirm with URL Inspection in Search Console")
        googlebot_ok = googlebot_verdict(fetcher, url)
    except (ValueError, OSError):
        googlebot_ok = None
    try:
        crawl_ok = fetcher.allowed(url)
    except (ValueError, OSError) as e:
        return _unknown(url, f"could not read robots.txt for this address ({e})")
    if not crawl_ok:
        if googlebot_ok is False:
            return _blocked(url, ROBOTS_BLOCK)
        return _unknown(url, UNREAD_ROBOTS if googlebot_ok is None else
                        "robots.txt asks this pack's crawler not to fetch it, so it was not checked")
    try:
        resp = fetcher.get(url)
    except FetchError as e:
        msg = str(e)
        if googlebot_ok is False:
            return _blocked(url, ROBOTS_BLOCK, msg)
        if msg.startswith("Redirect loop"):
            return _blocked(url, "redirect loop: Google cannot reach a final page", msg)
        if msg.startswith("More than") and "redirects" in msg:
            return _blocked(url, f"more than {GOOGLE_MAX_REDIRECTS} redirects in a row: Google gives up before "
                                 "the final page", msg)
        return _unknown(url, msg)
    # Google applies robots.txt to every address it is sent to, so check each redirect hop too.
    blocked_at = url if googlebot_ok is False else None
    hops = [u for u, _ in (resp.redirects or [])[1:]]
    if resp.url and normalise_url(resp.url) != normalise_url(url):
        hops.append(resp.url)
    for hop in hops:
        if blocked_at:
            break
        try:
            v = googlebot_verdict(fetcher, hop)
        except (ValueError, OSError):
            v = None
        if v is False:
            googlebot_ok, blocked_at = False, hop
        elif v is None and googlebot_ok is True:
            googlebot_ok = None
    return assess(url, resp, googlebot_ok, blocked_at)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--pages", help="CSV of pages (one column, or a Search Console export with page)")
    src.add_argument("--urls", help="comma-separated URLs")
    ap.add_argument("--limit", type=int, default=300, help="max pages to check (default 300)")
    ap.add_argument("--delay", type=float, default=0.5, help="seconds between requests to one host")
    ap.add_argument("--timeout", type=float, default=20.0)
    ap.add_argument("--out", help="eligibility JSON (default stdout)")
    a = ap.parse_args()
    urls = load_pages(a.pages) if a.pages else [u.strip() for u in a.urls.split(",") if u.strip()]
    if not urls:
        raise AioError("No URLs given.")
    urls = urls[: max(1, a.limit)]
    f = AioFetcher(delay=a.delay, timeout=a.timeout)
    results = []
    for i, u in enumerate(urls, 1):
        results.append(check(u, f))
        if i % 25 == 0:
            print(f"checked {i}/{len(urls)}", file=sys.stderr)
    order = {False: 0, "unknown": 1, True: 2}
    results.sort(key=lambda r: (order.get(r["eligible"], 1), -len(r["warnings"])))
    out = {
        "counts": {"checked": len(results),
                   "cannot_be_cited": sum(1 for r in results if r["eligible"] is False),
                   "unknown": sum(1 for r in results if r["eligible"] == "unknown"),
                   "with_warnings": sum(1 for r in results if r["warnings"])},
        "pages": results,
        "notes": ["robots.txt was read with Google's documented rules (most specific group, longest match "
                  "wins, '*' and '$' supported), on the requested address and every redirect hop. Thresholds "
                  "for max-snippet and data-nosnippet are rules of thumb."],
    }
    write_json(out, a.out)
    return 0


if __name__ == "__main__":
    run(main)
