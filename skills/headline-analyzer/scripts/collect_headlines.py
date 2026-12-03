#!/usr/bin/env python3
"""Collect the title, H1s and a little page structure from a whole site or a URL list.

    python3 collect_headlines.py --site https://example.com --out headlines.json
    python3 collect_headlines.py --urls urls.txt --out headlines.json

Pages are fetched directly from the site (robots.txt respected, polite delay, 500-page cap by
default). Output is JSON for score_headlines.py. Expected problems print one plain line and exit 2.
"""
from __future__ import annotations

import argparse
import codecs
import datetime as _dt
import json
import os
import re
import sys
import urllib.parse
from html.parser import HTMLParser

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from seokit import Fetcher, FetchError, normalize_url  # noqa: E402
from seokit.crawl import crawl, DEFAULT_MAX_PAGES  # noqa: E402
from seokit.extract import parse_html  # noqa: E402

BOILERPLATE = {"nav", "header", "footer", "aside", "form"}
HOST_RE = re.compile(r"^(localhost|[a-z0-9-]+(\.[a-z0-9-]+)+)(:\d+)?$", re.I)


class Fail(Exception):
    """Expected failure: shown to the user as one line."""


# ---------------------------------------------------------------------------------------------
# List-item counts: seokit's Page has no list structure, so we re-parse each HTML body once here.
class _ListParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack: list = []      # open list frames: [tag, item_count, in_boilerplate]
        self.boiler = 0
        self.counts: list = []
        self.ordered: list = []

    def handle_starttag(self, tag, attrs):
        if tag in BOILERPLATE:
            self.boiler += 1
        elif tag in ("ol", "ul"):
            self.stack.append([tag, 0, self.boiler > 0])
        elif tag == "li" and self.stack:
            self.stack[-1][1] += 1

    def handle_endtag(self, tag):
        if tag in BOILERPLATE:
            self.boiler = max(0, self.boiler - 1)
        elif tag in ("ol", "ul") and self.stack:
            # close up to the matching list
            while self.stack:
                t, n, boiler = self.stack.pop()
                if not boiler and n:
                    self.counts.append(n)
                    if t == "ol":
                        self.ordered.append(n)
                if t == tag:
                    break


def list_structure(html: str) -> tuple:
    p = _ListParser()
    try:
        p.feed(html)
        p.close()
    except Exception:
        pass
    while p.stack:
        t, n, boiler = p.stack.pop()
        if not boiler and n:
            p.counts.append(n)
            if t == "ol":
                p.ordered.append(n)
    return p.counts, p.ordered


META_CHARSET_RE = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?\s*([a-zA-Z0-9_.:-]+)""", re.I)


def fix_charset(r):
    """seokit reads the charset only from the Content-Type header. When the header has none, take it
    from <meta charset> (or http-equiv) in the first 2 KB, else fall back to cp1252 if the body is not
    valid UTF-8, so "Café" is not collected as "Caf\ufffd" (which skews lengths and duplicate matching)."""
    ct = r.headers.get("content-type", "")
    if "charset=" in ct.lower() or not r.body:
        return r
    found = None
    m = META_CHARSET_RE.search(r.body[:2048])
    if m:
        name = m.group(1).decode("ascii", "ignore")
        try:
            # Browsers read latin-1 and ASCII labels as Windows-1252, and so do we.
            found = "cp1252" if codecs.lookup(name).name in ("latin-1", "iso8859-1", "ascii") else name
        except LookupError:
            found = None
    if not found:
        try:
            r.body.decode("utf-8")
        except UnicodeDecodeError:
            found = "cp1252"
    if found:
        r.headers["content-type"] = (ct or "text/html") + f"; charset={found}"
    return r


class RecordingFetcher(Fetcher):
    """A Fetcher that remembers list counts and content type per final URL, so the crawl's
    Page objects can be enriched without keeping whole HTML bodies in memory."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.lists: dict = {}
        self.types: dict = {}

    def get(self, url, check_robots=True):
        r = super().get(url, check_robots=check_robots)
        if r.is_html:
            fix_charset(r)
        try:
            final = normalize_url(r.url)
        except FetchError:
            final = r.url
        self.types[final] = r.content_type
        if r.status == 200 and r.is_html:
            self.lists[final] = list_structure(r.text())
        return r


# ---------------------------------------------------------------------------------------------
def join_key(url: str) -> str:
    """Host without www, path without trailing slash, no fragment, no tracking parameters."""
    try:
        p = urllib.parse.urlsplit(url.strip() if "://" in url else "https://" + url.strip())
    except ValueError:
        return url.strip().lower()
    host = p.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=True)
         if not (k.lower().startswith("utm_") or k.lower() in ("gclid", "fbclid", "msclkid"))]
    path = p.path.rstrip("/")
    out = host + path
    if q:
        out += "?" + urllib.parse.urlencode(q)
    return out


def page_record(page, final_url: str, requested: str, status, depth, lists: tuple) -> dict:
    counts, ordered = lists or ([], [])
    h2s = [t for lvl, t in page.headings if lvl == 2]
    canonical = page.canonical or ""
    robots = page.meta_robots or ""
    noindex = "noindex" in robots or "none" in robots.split(",")
    canon_elsewhere = bool(canonical) and join_key(canonical) != join_key(final_url)
    types = []
    for obj in page.jsonld:
        if isinstance(obj, dict):
            t = obj.get("@type")
            types.extend(t if isinstance(t, list) else [t] if t else [])
            for g in obj.get("@graph", []) if isinstance(obj.get("@graph"), list) else []:
                if isinstance(g, dict) and g.get("@type"):
                    gt = g["@type"]
                    types.extend(gt if isinstance(gt, list) else [gt])
    return {
        "url": requested,
        "final_url": final_url,
        "status": status,
        "title": page.title,
        "h1s": page.h1s,
        "h2_count": len(h2s),
        "h2_texts": h2s[:60],
        "list_counts": counts,
        "ordered_list_counts": ordered,
        "lang_attr": page.lang,
        "body_lang_text": page.text[:2000],
        "canonical": canonical,
        "noindex": noindex,
        "indexable": not noindex and not canon_elsewhere,
        "schema_types": sorted({str(t) for t in types}),
        "depth": depth,
    }


def collect_site(site: str, fetcher: RecordingFetcher, max_pages: int, include=None, exclude=None,
                 use_sitemap=True, progress=True) -> dict:
    try:
        start = normalize_url(site)
    except FetchError as e:
        raise Fail(str(e))
    if not HOST_RE.match(urllib.parse.urlsplit(start).netloc):
        raise Fail(f"Not a web address: {site}")
    try:
        res = crawl(start, max_pages=max_pages, use_sitemap=use_sitemap, fetcher=fetcher,
                    include=include, exclude=exclude, progress=progress)
    except re.error as e:
        raise Fail(f"--include/--exclude is not a valid pattern: {e}")
    except FetchError as e:
        raise Fail(str(e))
    pages, skipped = [], []
    page_urls = {p.url for p in res.pages}
    for p in res.pages:
        pages.append(page_record(p, p.url, p.url, getattr(p, "status", 200), res.depth.get(p.url),
                                 fetcher.lists.get(p.url)))
    for u in res.blocked:
        skipped.append({"url": u, "reason": "robots.txt asks crawlers not to fetch it"})
    for u, st in res.statuses.items():
        if u in page_urls or u in res.redirects:
            continue
        if isinstance(st, str):
            skipped.append({"url": u, "reason": st.replace("error: ", "")})
        elif st >= 400:
            skipped.append({"url": u, "reason": f"returned HTTP {st}"})
        elif st == 200:
            skipped.append({"url": u, "reason": f"not an HTML page ({fetcher.types.get(u) or 'unknown type'})"})
    if not pages:
        first = skipped[0]["reason"] if skipped else "no pages found"
        if start in res.blocked:
            raise Fail(f"robots.txt asks crawlers not to fetch {start}, so nothing was checked.")
        raise Fail(f"No HTML pages could be read from {start}: {first}.")
    pages.sort(key=lambda r: ((r["depth"] if r["depth"] is not None else 99), r["final_url"]))
    skipped.sort(key=lambda r: r["url"])
    return {"site": start, "pages": pages, "skipped": skipped, "cap_skipped": res.skipped_cap,
            "max_pages": max_pages}


def read_url_file(path: str) -> tuple:
    """Return (urls, bad_lines). A line that is not a web address (a spreadsheet header such as
    "Address", a stray note) is skipped and reported, so one bad line does not stop a long list."""
    if not os.path.exists(path):
        raise Fail(f"URL file not found: {path}")
    with open(path, encoding="utf-8-sig", errors="replace") as fh:
        lines = [(i, ln.strip()) for i, ln in enumerate(fh, 1)]
    urls, bad = [], []
    for i, ln in lines:
        if not ln or ln.startswith("#"):
            continue
        try:
            u = normalize_url(ln)
        except FetchError:
            u = None
        if u is None or " " in ln or not HOST_RE.match(urllib.parse.urlsplit(u).netloc):
            bad.append({"line": i, "text": ln[:80]})
            continue
        if u not in urls:
            urls.append(u)
    if not urls:
        if bad:
            raise Fail(f"Line {bad[0]['line']} of {path} is not a web address ({bad[0]['text']}), "
                       f"and no line in the file is.")
        raise Fail(f"The URL file {path} has no URLs in it.")
    return urls, bad


def collect_urls(urls: list, fetcher: RecordingFetcher, max_pages: int, progress=True) -> dict:
    pages, skipped = [], []
    for n, u in enumerate(urls[:max_pages], 1):
        try:
            r = fetcher.get(u)
        except FetchError as e:
            skipped.append({"url": u, "reason": str(e)})
            continue
        if r.status >= 400:
            skipped.append({"url": u, "reason": f"returned HTTP {r.status}"})
            continue
        if not r.is_html:
            skipped.append({"url": u, "reason": f"not an HTML page ({r.content_type or 'unknown type'})"})
            continue
        final = normalize_url(r.url)
        page = parse_html(r.text(), final)
        pages.append(page_record(page, final, u, r.status, None, fetcher.lists.get(final)))
        if progress and n % 25 == 0:
            print(f"  fetched {n} pages...", file=sys.stderr)
    if not pages:
        first = skipped[0]["reason"] if skipped else "no pages"
        raise Fail(f"None of the URLs could be read. First problem: {first}")
    return {"site": "", "pages": pages, "skipped": skipped,
            "cap_skipped": max(0, len(urls) - max_pages), "max_pages": max_pages}


def main(argv=None, fetcher=None) -> int:
    ap = argparse.ArgumentParser(description="Collect titles, H1s and page structure from a site or URL list.")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--site", help="start URL; crawls the site (sitemap + links)")
    src.add_argument("--urls", help="text file, one URL per line")
    ap.add_argument("--max-pages", type=int, default=DEFAULT_MAX_PAGES, help="page cap (default 500)")
    ap.add_argument("--include", help="only crawl URL paths matching this regex")
    ap.add_argument("--exclude", help="skip URL paths matching this regex")
    ap.add_argument("--no-sitemap", action="store_true", help="follow links only, ignore the sitemap")
    ap.add_argument("--delay", type=float, default=0.5, help="seconds between requests (default 0.5)")
    ap.add_argument("--out", help="output JSON file (default stdout)")
    ap.add_argument("--quiet", action="store_true", help="no progress lines")
    a = ap.parse_args(argv)
    fetcher = fetcher or RecordingFetcher(delay=a.delay)
    try:
        if a.max_pages < 1:
            raise Fail("--max-pages must be at least 1.")
        if a.site:
            out = collect_site(a.site, fetcher, a.max_pages, a.include, a.exclude, not a.no_sitemap,
                               progress=not a.quiet)
        else:
            urls, bad = read_url_file(a.urls)
            if bad:
                print(f"collect_headlines: skipped {len(bad)} line(s) that are not web addresses, first: "
                      f"line {bad[0]['line']} ({bad[0]['text']})", file=sys.stderr)
            out = collect_urls(urls, fetcher, a.max_pages, progress=not a.quiet)
            out["skipped"] = [{"url": f"line {b['line']}: {b['text']}", "reason": "not a web address"}
                              for b in bad] + out["skipped"]
    except Fail as e:
        print(f"collect_headlines: {e}", file=sys.stderr)
        return 2
    out = {"fetched_at": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), **out}
    text = json.dumps(out, indent=2, ensure_ascii=False)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
        msg = f"{len(out['pages'])} pages collected, {len(out['skipped'])} skipped"
        if out.get("cap_skipped"):
            msg += f", {out['cap_skipped']} not fetched because the {out['max_pages']}-page cap was hit"
        print(msg + f" -> {a.out}", file=sys.stderr)
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
