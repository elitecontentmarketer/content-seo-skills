#!/usr/bin/env python3
"""Snapshot a site for the topical map: titles, H1/H2s, body paragraphs, internal links with anchor
text, uncrawlable link-likes, and who links to each page.

Three ways in:
  crawl_site.py --site https://example.com            crawl politely (robots.txt, sitemap, 500-page cap)
  crawl_site.py --site https://example.com --urls urls.txt   fetch only the listed URLs
  crawl_site.py --html-dir saved_pages/ [--site https://example.com]   parse saved .html files offline

With --urls or --html-dir there is no link discovery, so orphan checks are skipped later.
Output: JSON (site.json) to --out or stdout.
"""
from __future__ import annotations

import argparse
import http.client
import re
import sys
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True  # no __pycache__ (with local paths inside) left in the skill folder
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from seokit import Fetcher, FetchError, normalize_url, parse_html  # noqa: E402
from seokit.crawl import crawl, DEFAULT_MAX_PAGES  # noqa: E402
from seokit.fetch import MAX_BYTES  # noqa: E402
import tmg_common as C  # noqa: E402


class CaptureFetcher:
    """Wraps a Fetcher so the raw HTML of every page is kept (needed for uncrawlable links and menu
    detection), pages cut off at the size limit are remembered, and a malformed address (a space
    in the host, a control character) becomes a plain FetchError instead of a traceback."""

    def __init__(self, inner):
        self.inner = inner
        self.html: dict = {}
        self.cache: dict = {}
        self.truncated: set = set()

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def allowed(self, url):
        try:
            return self.inner.allowed(C.clean_url(url))
        except (FetchError, http.client.InvalidURL, ValueError):
            return True  # let get() record it as an error page instead of stopping the crawl

    def get(self, url, check_robots=True):
        try:
            url = C.clean_url(url)
        except FetchError:
            raise
        except ValueError:
            raise FetchError(f"Not a web address: {url}") from None
        if url in self.cache:
            return self.cache.pop(url)
        try:
            r = self.inner.get(url, check_robots=check_robots)
        except (http.client.InvalidURL, ValueError):
            raise FetchError(f"Not a web address: {url}") from None
        if r.status == 200 and r.is_html:
            self.html[C.url_key(r.url)] = r.text()
            if len(r.body) >= MAX_BYTES:
                self.truncated.add(C.url_key(r.url))
        return r

    def remember(self, url, response):
        self.cache[C.clean_url(url)] = response


def page_record(page, html: str, depth, status, truncated: bool = False) -> dict:
    uncrawlable, img_no_alt, menu_flags = C.scan_links(html, page.url)
    menu_flags = {k: list(v) for k, v in menu_flags.items()}
    out_links = []
    for l in page.internal_links():
        flags = menu_flags.get(C.url_key(l.href))
        in_menu = flags.pop(0) if flags else False
        out_links.append({
            "href": l.href, "anchor": l.anchor, "body": not (l.in_boilerplate or in_menu), "rel": l.rel,
            "in_paragraph": l.in_paragraph,
            "image_no_alt": (not l.anchor) and C.url_key(l.href) in img_no_alt,
        })
    # Menu items built from <li> tags land in the paragraphs too; drop the ones that are only a menu
    # link's text, so link sentences are never suggested inside a menu (rule 21).
    menu_text = {re.sub(r"\s+", " ", l["anchor"]).strip().lower() for l in out_links if not l["body"] and l["anchor"]}
    paragraphs = [t for t in page.paragraphs if t.strip().lower() not in menu_text]
    robots = (page.meta_robots or "").lower()
    canonical = page.canonical or ""
    canon_elsewhere = bool(canonical) and C.url_key(canonical) != C.url_key(page.url)
    return {
        "url": page.url, "status": status, "depth": depth,
        "title": page.title, "h1": (page.h1s[0] if page.h1s else ""),
        "h2s": [t for lvl, t in page.headings if lvl == 2],
        "meta_robots": page.meta_robots, "canonical": canonical,
        "indexable": status == 200 and "noindex" not in robots and not canon_elsewhere,
        "word_count": page.word_count,
        "paragraphs": paragraphs,
        "out_links": out_links,
        "uncrawlable": uncrawlable,
        "truncated": truncated,
        "inlinks": [],
    }


def add_inlinks(pages: list, redirects: dict) -> None:
    by_key = {C.url_key(p["url"]): p for p in pages}
    alias = {C.url_key(a): C.url_key(b) for a, b in redirects.items()}
    for p in pages:
        src = C.url_key(p["url"])
        seen = set()
        for l in p["out_links"]:
            t = C.url_key(l["href"])
            t = alias.get(t, t)
            if t == src or t not in by_key:
                continue
            sig = (t, l["anchor"], l["body"])
            if sig in seen:
                continue
            seen.add(sig)
            by_key[t]["inlinks"].append({"from": p["url"], "anchor": l["anchor"], "body": l["body"]})


def site_url(value: str) -> str:
    try:
        return C.clean_url(value)
    except FetchError as e:
        C.fail(str(e))


def from_crawl(args, fetcher) -> dict:
    start = site_url(args.site)
    f = CaptureFetcher(fetcher or Fetcher(delay=args.delay))
    host = urllib.parse.urlsplit(start).netloc
    if not f.allowed(start):
        C.fail(f"robots.txt on {host} asks crawlers not to fetch the start page, so nothing was crawled. "
               "Use saved pages with --html-dir, or ask the site owner.")
    try:
        r = f.get(start)
    except FetchError as e:
        C.fail(str(e))
    if C.host_of(r.url) != C.host_of(start):
        C.fail(f"{start} redirects to {r.url}; run again with --site {r.url}.")
    if r.status in (401, 403):
        C.fail(f"{start} returned HTTP {r.status}: the site blocks automated visits. Save the pages and use --html-dir.")
    if r.status >= 400:
        C.fail(f"{start} returned HTTP {r.status}, so the crawl could not start.")
    if not r.is_html:
        C.fail(f"{start} is not an HTML page ({r.content_type or 'unknown type'}); give the site's home page.")
    f.remember(start, r)
    res = crawl(start, max_pages=args.max_pages, use_sitemap=not args.no_sitemap, fetcher=f,
                include=args.include, exclude=args.exclude, progress=not args.quiet)
    if not res.pages:
        C.fail(f"No HTML pages could be read from {start}.")
    pages = [page_record(p, f.html.get(C.url_key(p.url), ""), res.depth.get(p.url), getattr(p, "status", 200),
                         C.url_key(p.url) in f.truncated)
             for p in res.pages]
    add_inlinks(pages, res.redirects)
    errors = [{"url": u, "status": s} for u, s in res.statuses.items() if s != 200]
    return {"start": start, "mode": "crawl", "discovery": True, "skipped_cap": res.skipped_cap,
            "filters": {"include": args.include, "exclude": args.exclude},
            "truncated_pages": sorted(p["url"] for p in pages if p["truncated"]),
            "blocked": res.blocked, "errors": errors, "pages": pages}


_URL_IN_LINE = re.compile(r"https?://[^\s,\"'<>]+", re.I)


def urls_from_lines(lines: list) -> list:
    """One URL per line, from a plain list or a CSV export (`"https://a.com/c/",200`): take the first
    http(s) address on each line, else the whole line. A CSV header (no address, and a comma or a
    known column name) is skipped."""
    out = []
    for i, line in enumerate(lines):
        m = _URL_IN_LINE.search(line)
        if m:
            out.append(m.group(0))
            continue
        if i == 0 and ("," in line or "\t" in line or re.fullmatch(r"(?i)\s*(address|url|urls|page|pages|loc)\s*", line)):
            continue
        out.append(line.strip().strip('"'))
    return out


def from_urls(args, fetcher) -> dict:
    urls = urls_from_lines(C.read_lines(args.urls, "URL list"))
    if not urls:
        C.fail(f"The URL list {args.urls} is empty.")
    f = CaptureFetcher(fetcher or Fetcher(delay=args.delay))
    pages, errors, blocked = [], [], []
    skipped = max(0, len(urls) - args.max_pages)
    for u in urls[: args.max_pages]:
        try:
            u = C.clean_url(u)
        except FetchError as e:
            errors.append({"url": u, "status": str(e)})
            continue
        if not f.allowed(u):
            blocked.append(u)
            continue
        try:
            r = f.get(u)
        except FetchError as e:
            errors.append({"url": u, "status": f"error: {e}"})
            continue
        if r.status != 200 or not r.is_html:
            errors.append({"url": u, "status": r.status})
            continue
        page = parse_html(r.text(), normalize_url(r.url))
        pages.append(page_record(page, r.text(), None, 200, C.url_key(r.url) in f.truncated))
    if not pages:
        bad = sum(1 for e in errors if str(e["status"]).startswith("Not a web address"))
        if bad == len(urls[: args.max_pages]):
            C.fail(f"No line in {args.urls} holds a web address (for example https://example.com/page/).")
        C.fail("None of the listed URLs returned an HTML page.")
    add_inlinks(pages, {})
    start = site_url(args.site) if args.site else "{0.scheme}://{0.netloc}/".format(urllib.parse.urlsplit(pages[0]["url"]))
    return {"start": start, "mode": "urls", "discovery": False, "skipped_cap": skipped,
            "truncated_pages": sorted(p["url"] for p in pages if p["truncated"]),
            "blocked": blocked, "errors": errors, "pages": pages}


def from_html_dir(args) -> dict:
    d = Path(args.html_dir)
    if not d.is_dir():
        C.fail(f"{args.html_dir} is not a folder.")
    files = sorted(p for p in d.rglob("*") if p.suffix.lower() in (".html", ".htm"))
    if not files:
        C.fail(f"No .html files in {args.html_dir}.")
    site = site_url(args.site) if args.site else None
    pages = []
    for fp in files[: args.max_pages]:
        html = fp.read_text(encoding="utf-8", errors="replace")
        if site:
            rel = fp.relative_to(d).with_suffix("").as_posix()
            rel = re.sub(r"(^|/)index$", "", rel)
            url = urllib.parse.urljoin(site, "/" + (rel + "/" if rel else ""))
        else:
            probe = parse_html(html, "https://unknown.invalid/")
            if not probe.canonical or "unknown.invalid" in probe.canonical:
                C.fail(f"Cannot tell the address of {fp.name}: add --site so file names give the URL.")
            url = probe.canonical
        page = parse_html(html, url)
        pages.append(page_record(page, html, None, 200))
    add_inlinks(pages, {})
    start = site or "{0.scheme}://{0.netloc}/".format(urllib.parse.urlsplit(pages[0]["url"]))
    return {"start": start, "mode": "html-dir", "discovery": False,
            "skipped_cap": max(0, len(files) - args.max_pages), "blocked": [], "errors": [], "pages": pages}


def build_parser():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--site", help="site home page, e.g. https://example.com")
    ap.add_argument("--max-pages", type=int, default=DEFAULT_MAX_PAGES, help="page cap (default 500)")
    ap.add_argument("--include", help="only crawl URL paths matching this regex")
    ap.add_argument("--exclude", help="skip URL paths matching this regex")
    ap.add_argument("--no-sitemap", action="store_true", help="do not seed the crawl from the sitemap")
    ap.add_argument("--urls", help="text/CSV file, one URL per line (the first http(s) address on each line is used): fetch only these")
    ap.add_argument("--html-dir", help="folder of saved .html pages to parse offline")
    ap.add_argument("--delay", type=float, default=0.5, help="seconds between requests (default 0.5)")
    ap.add_argument("--out", help="write JSON here (default stdout)")
    ap.add_argument("--quiet", action="store_true", help="no progress notes on stderr")
    return ap


def main(argv=None, fetcher=None) -> int:
    args = build_parser().parse_args(argv)
    if args.max_pages < 1:
        C.fail("--max-pages must be at least 1.")
    for flag, rx in (("--include", args.include), ("--exclude", args.exclude)):
        if rx:
            try:
                re.compile(rx)
            except re.error as e:
                C.fail(f"{flag} {rx!r} is not a valid pattern ({e}).")
    if args.html_dir:
        data = from_html_dir(args)
    elif args.urls:
        data = from_urls(args, fetcher)
    elif args.site:
        data = from_crawl(args, fetcher)
    else:
        C.fail("Give --site, --urls or --html-dir. Run with --help for examples.")
    if data["skipped_cap"]:
        C.warn(f"page cap reached: {data['skipped_cap']} more URLs were not fetched, so orphan results "
               "will be marked unreliable.", args.quiet)
    if (data.get("filters") or {}).get("include") or (data.get("filters") or {}).get("exclude"):
        C.warn("the crawl was limited with --include/--exclude, so links from other sections are unknown and "
               "orphan results will be marked unreliable.", args.quiet)
    if data.get("truncated_pages"):
        C.warn(f"{len(data['truncated_pages'])} page(s) were larger than the 5 MB read limit and were cut off, "
               "so links near their end may be missing.", args.quiet)
    C.write_json(data, args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
