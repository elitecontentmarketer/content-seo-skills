"""A small same-site crawler. Breadth-first from a start URL (and optionally the sitemap),
robots.txt aware, capped at 500 pages by default. Standard library only.

Why not Screaming Frog: its free version cannot run from the command line (command-line
automation is a paid feature), so a skill cannot rely on it.
"""
from __future__ import annotations

import re
import sys
import urllib.parse
import xml.etree.ElementTree as ET
from collections import deque
from dataclasses import dataclass, field

from .extract import Page, parse_html
from .fetch import Fetcher, FetchError, normalize_url

DEFAULT_MAX_PAGES = 500
SKIP_EXT = re.compile(r"\.(jpe?g|png|gif|webp|svg|ico|pdf|zip|gz|mp4|mp3|wav|mov|avi|css|js|json|xml|txt|woff2?|ttf|eot|docx?|xlsx?|pptx?)$", re.I)


@dataclass
class CrawlResult:
    start: str
    pages: list = field(default_factory=list)        # Page objects for HTML 200 responses
    statuses: dict = field(default_factory=dict)     # url -> status code (or "error: ...")
    redirects: dict = field(default_factory=dict)    # url -> final url
    depth: dict = field(default_factory=dict)        # url -> clicks from start
    blocked: list = field(default_factory=list)      # urls robots.txt blocked
    skipped_cap: int = 0                             # discovered but not fetched (cap hit)

    def inlinks(self) -> dict:
        """final url -> list of (source url, anchor text) for internal links between crawled pages."""
        known = {p.url for p in self.pages}
        alias = dict(self.redirects)
        out: dict = {u: [] for u in known}
        for p in self.pages:
            for l in p.internal_links():
                target = alias.get(_key(l.href), _key(l.href))
                if target in out and target != p.url:
                    out[target].append((p.url, l.anchor, l.in_boilerplate))
        return out


def _key(url: str) -> str:
    try:
        return normalize_url(url)
    except FetchError:
        return url


def _same_site(a: str, b: str) -> bool:
    ha = urllib.parse.urlsplit(a).netloc.lower().removeprefix("www.")
    hb = urllib.parse.urlsplit(b).netloc.lower().removeprefix("www.")
    return ha == hb


def sitemap_urls(fetcher: Fetcher, start: str, limit: int = 5000) -> list:
    """URLs from robots.txt Sitemap lines or /sitemap.xml, following sitemap indexes one level deep."""
    root = "{0.scheme}://{0.netloc}".format(urllib.parse.urlsplit(start))
    candidates = []
    try:
        rp = fetcher.robots_for(start)
        candidates = list(rp.site_maps() or [])
    except Exception:
        pass
    if not candidates:
        candidates = [root + "/sitemap.xml", root + "/sitemap_index.xml"]
    urls, seen = [], set()
    queue = deque(candidates)
    while queue and len(urls) < limit and len(seen) < 50:
        sm = queue.popleft()
        if sm in seen:
            continue
        seen.add(sm)
        try:
            r = fetcher.get(sm, check_robots=False)
        except FetchError:
            continue
        if r.status != 200:
            continue
        try:
            tree = ET.fromstring(r.body)
        except ET.ParseError:
            continue
        tag = tree.tag.split("}")[-1]
        locs = [e.text.strip() for e in tree.iter() if e.tag.split("}")[-1] == "loc" and e.text]
        if tag == "sitemapindex":
            queue.extend(locs)
        else:
            urls.extend(u for u in locs if _same_site(u, start))
    return urls[:limit]


def crawl(start: str, max_pages: int = DEFAULT_MAX_PAGES, use_sitemap: bool = True,
          fetcher: Fetcher | None = None, include: str | None = None, exclude: str | None = None,
          progress: bool = True, seeds: list | None = None) -> CrawlResult:
    """Crawl one site. include/exclude are regexes matched against the URL path. `seeds` are URLs
    fetched first (e.g. the pages with most Search Console impressions), so a capped crawl spends
    its budget on the pages that matter."""
    fetcher = fetcher or Fetcher()
    start = normalize_url(start)
    res = CrawlResult(start=start)
    inc = re.compile(include) if include else None
    exc = re.compile(exclude) if exclude else None

    def wanted(u: str) -> bool:
        path = urllib.parse.urlsplit(u).path
        if SKIP_EXT.search(path):
            return False
        if inc and not inc.search(path):
            return False
        if exc and exc.search(path):
            return False
        return _same_site(u, start)

    queue: deque = deque([(start, 0)])
    queued = {start}
    for u in seeds or []:
        try:
            k = normalize_url(u)
        except FetchError:
            continue
        if k not in queued and wanted(k):
            queue.append((k, 1))
            queued.add(k)
    if use_sitemap:
        for u in sitemap_urls(fetcher, start):
            k = _key(u)
            if k not in queued and wanted(k):
                queue.append((k, 1))
                queued.add(k)

    fetched = 0
    while queue:
        url, depth = queue.popleft()
        if fetched >= max_pages:
            res.skipped_cap = len(queue) + 1
            break
        if not fetcher.allowed(url):
            origin = "{0.scheme}://{0.netloc}".format(urllib.parse.urlsplit(url))
            st = fetcher.robots_status.get(origin)
            if st == "error" or (isinstance(st, int) and st >= 500):
                try:
                    fetcher.get(url)   # raises the plain reason (site unreachable / server error)
                except FetchError as e:
                    res.statuses[url] = f"error: {e}"
                fetched += 1
                continue
            res.blocked.append(url)
            continue
        try:
            r = fetcher.get(url)
        except FetchError as e:
            res.statuses[url] = f"error: {e}"
            fetched += 1
            continue
        fetched += 1
        final = _key(r.url)
        res.statuses[url] = r.status
        if final != url:
            res.redirects[url] = final
            if final in {p.url for p in res.pages} or not _same_site(final, start):
                continue
            res.statuses[final] = r.status
        res.depth.setdefault(final, depth)
        if progress and fetched % 25 == 0:
            print(f"  crawled {fetched} pages...", file=sys.stderr)
        if r.status != 200 or not r.is_html:
            continue
        page = parse_html(r.text(), final)
        page.status, page.headers = r.status, r.headers
        res.pages.append(page)
        nofollow = "nofollow" in page.meta_robots or "nofollow" in page.x_robots_tag
        if nofollow:
            continue
        for link in page.internal_links():
            k = _key(link.href)
            if k not in queued and wanted(k) and "nofollow" not in link.rel.lower():
                queued.add(k)
                queue.append((k, depth + 1))
    return res


def fetch_page(url: str, fetcher: Fetcher | None = None) -> Page:
    """Fetch and parse a single page. Raises FetchError with a plain message on failure."""
    fetcher = fetcher or Fetcher()
    r = fetcher.get(url)
    if r.status >= 400:
        raise FetchError(f"{url} returned HTTP {r.status}")
    if not r.is_html:
        raise FetchError(f"{url} is not an HTML page ({r.content_type or 'unknown type'})")
    page = parse_html(r.text(), _key(r.url))
    page.status, page.headers = r.status, r.headers
    return page
