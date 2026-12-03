#!/usr/bin/env python3
"""Build the page set for the keyword-density checks: main-content text, title, headings and the
first 100 words of every page, from a site crawl, a URL list, a folder of saved HTML, or pasted text.

Examples:
  python3 fetch_pages.py --site https://example.com --max-pages 300 --out kd_run/pages.json
  python3 fetch_pages.py --urls urls.txt --out kd_run/pages.json
  python3 fetch_pages.py --html-dir saved_pages/ --out kd_run/pages.json
  python3 fetch_pages.py --text-file draft.txt --title "My title" --h1 "My H1" --query "crm for freelancers"
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import urllib.parse
import zlib
from collections import Counter
from html.parser import HTMLParser

sys.dont_write_bytecode = True   # no compiled files with local paths left in the skill folder
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from seokit import Fetcher, FetchError, crawl, parse_html, normalize_url  # noqa: E402
from seokit.fetch import MAX_BYTES  # noqa: E402
import kdlib  # noqa: E402

MIN_READABLE_WORDS = 50
MAX_TEXT_WORDS = 150_000
REPEAT_SHARE = 0.30
REPEAT_MIN_PAGES = 5
DEFAULT_MAX = 300


def first_n_words(blocks: list, n: int = 100) -> str:
    """The original text up to and including the n-th word."""
    out, left = [], n
    for b in blocks:
        b = kdlib.nfkc(b)          # token_spans() offsets refer to the normalised text
        spans = kdlib.token_spans(b)
        if not spans:
            continue
        if len(spans) <= left:
            out.append(b)
            left -= len(spans)
        else:
            out.append(b[:spans[left - 1][1]])
            left = 0
        if left <= 0:
            break
    return " ".join(out)


def slug_of(url: str) -> str:
    path = urllib.parse.urlsplit(url).path.rstrip("/")
    return urllib.parse.unquote(path.rsplit("/", 1)[-1]) if path else ""


LINK_LIST_SHARE = 0.8
NON_ASCII_SHARE = 0.2


def repair_body(r):
    """Mark responses cut at the 5 MB read limit, and unpack a compressed body the fetcher could not
    (a compressed page over the limit arrives cut short, which a one-shot unzip refuses)."""
    r.truncated = False
    enc = (r.headers.get("content-encoding") or "").lower()
    body = r.body or b""
    packed = (enc == "gzip" and body[:2] == b"\x1f\x8b") or (enc == "deflate" and body[:1] == b"\x78")
    if packed:
        try:
            d = zlib.decompressobj(16 + zlib.MAX_WBITS if enc == "gzip" else zlib.MAX_WBITS)
            r.body = d.decompress(body, MAX_BYTES)
            r.truncated = True
        except zlib.error:
            pass
    elif len(body) >= MAX_BYTES:
        r.truncated = True
    return r


def record(page, html: str = "", truncated: bool = False) -> dict:
    """Turn a seokit Page into the JSON record the checks read. Reader-comment sections are left
    out (they are other people's words). Repeated-boilerplate removal and the first-100-words cut
    happen later in finish(), once all pages are known."""
    comments = hidden = 0
    if html:
        stripped, comments, hidden = kdlib.strip_unread_sections(html)
        if comments or hidden:
            bare = parse_html(stripped, page.url)
            page.paragraphs = bare.paragraphs
            page.headings = bare.headings
    heads = [[lvl, t] for lvl, t in page.headings]
    lists = [(b, share) for b, share in kdlib.hidden_blocks_with_links(html) if kdlib.is_keyword_list(b)] if html else []
    return {
        "url": page.url,
        "lang": (page.lang or "").strip(),
        "truncated": bool(truncated),
        "title": page.title,
        "h1s": page.h1s,
        "headings": heads,
        "meta_description": page.meta_description,
        "slug": slug_of(page.url),
        "site_name": page.og.get("og:site_name", ""),
        "blocks": list(page.paragraphs),
        "boilerplate_list_blocks": [b for b, _ in lists],
        # footer/hidden lists that are mostly links: navigation or tag lists, never a spam-policy example
        "boilerplate_link_lists": [b for b, share in lists if share >= LINK_LIST_SHARE],
        "comment_sections_removed": comments,
    }


def skip_reason(page, url_hint: str = "") -> str:
    robots = (page.meta_robots or "").lower()
    if "noindex" in robots or "none" in robots.split(","):
        return "noindex"
    if page.canonical:
        try:
            if kdlib.norm_url(page.canonical) != kdlib.norm_url(url_hint or page.url):
                return "canonical_elsewhere"
        except Exception:
            pass
    return ""


def finish(records: list, meta: dict) -> dict:
    """Drop repeated boilerplate blocks, compute body text, word counts and the first 100 words."""
    n = len(records)
    repeated, repeated_heads = set(), set()
    if n >= REPEAT_MIN_PAGES:
        seen = Counter()
        for r in records:
            for b in set(r["blocks"]):
                seen[b] += 1
        heading_texts = {h for r in records for _, h in r["headings"]}
        repeated = {b for b, c in seen.items() if c / n > REPEAT_SHARE and b not in heading_texts}
        # Subheadings (H2-H6) on most pages are sidebar, footer or newsletter template, not the
        # page's own outline: drop them so they neither count as words nor dilute the heading check.
        hseen = Counter()
        for r in records:
            for h in {h for lvl, h in r["headings"] if int(lvl) >= 2}:
                hseen[h] += 1
        repeated_heads = {h for h, c in hseen.items() if c / n > REPEAT_SHARE}
    for r in records:
        raw_words = len(kdlib.tokenize("\n".join(r["blocks"])))
        if raw_words > MAX_TEXT_WORDS:
            # a very long page is cut at the same word cap as pasted text, and the report says so
            kept, left = [], MAX_TEXT_WORDS
            for b in r["blocks"]:
                n = len(kdlib.tokenize(b))
                if n > left:
                    break
                kept.append(b)
                left -= n
            r["blocks"] = kept
            r["capped"] = True
        r["headings"] = [[lvl, h] for lvl, h in r["headings"] if not (int(lvl) >= 2 and h in repeated_heads)]
        r["blocks"] = [b for b in r["blocks"] if b not in repeated and b not in repeated_heads]
        heads = {h for _, h in r["headings"]}
        body_blocks = [b for b in r["blocks"] if b not in heads]
        r["body_text"] = "\n".join(r["blocks"])
        r["word_count"] = len(kdlib.tokenize(r["body_text"]))
        r["first_100_words"] = first_n_words(body_blocks, 100)
        # judged before repeated-block removal: a page that loses text to shared boilerplate is not JS-built
        r["readable"] = raw_words >= MIN_READABLE_WORDS
    meta["repeated_blocks_removed"] = len(repeated)
    meta["repeated_headings_removed"] = len(repeated_heads)
    meta["pages_with_comments_removed"] = sum(1 for r in records if r.get("comment_sections_removed"))
    meta["pages_kept"] = n
    meta["unreadable"] = sum(1 for r in records if not r["readable"])
    meta["truncated_pages"] = [r["url"] for r in records if r.get("truncated")]
    meta["capped_pages"] = [r["url"] for r in records if r.get("capped")]
    meta["max_words_per_page"] = MAX_TEXT_WORDS
    # stop words and the stemmer are English-only, so counts on other languages are approximate
    meta["non_english_pages"] = [r["url"] for r in records if is_non_english(r)]
    return {"meta": meta, "pages": records}


def is_non_english(r: dict) -> bool:
    lang = (r.get("lang") or "").lower()
    if lang:
        return not lang.startswith("en")
    return kdlib.non_ascii_share(kdlib.tokenize(r.get("body_text", ""))) > NON_ASCII_SHARE


def empty_skipped() -> dict:
    return {"noindex": 0, "canonical_elsewhere": 0, "blocked_robots": 0, "non_html": 0, "errors": 0,
            "redirected_offsite": 0}


def from_site(args, fetcher=None) -> dict:
    if args.max_pages > DEFAULT_MAX:
        kdlib.warn(f"crawling up to {args.max_pages} pages; this takes a while and adds load to the site.")
    fetcher = fetcher or Fetcher()
    raw_html, cut = {}, set()
    orig_get = fetcher.get

    def get_and_keep(url, check_robots=True):
        r = repair_body(orig_get(url, check_robots=check_robots))
        if r.status == 200 and r.is_html:
            raw_html[kdlib.norm_url(r.url)] = r.text()
            if r.truncated:
                cut.add(kdlib.norm_url(r.url))
        return r
    fetcher.get = get_and_keep  # keep raw HTML for the footer/hidden-text pass
    res = crawl(args.site, max_pages=args.max_pages, fetcher=fetcher, include=args.include,
                exclude=args.exclude, progress=True)
    skipped = empty_skipped()
    skipped["blocked_robots"] = len(res.blocked)
    errors = [u for u, s in res.statuses.items() if isinstance(s, str) or (isinstance(s, int) and s >= 400)]
    skipped["errors"] = len(errors)
    got = {p.url for p in res.pages}
    finals = set(res.redirects.values())
    skipped["non_html"] = sum(1 for u, s in res.statuses.items()
                              if s == 200 and u not in got and u not in res.redirects and u not in finals)
    skipped["skipped_cap"] = res.skipped_cap
    if not res.pages:
        first = next((s for s in res.statuses.values() if isinstance(s, str)), None)
        if res.blocked and not res.statuses:
            raise kdlib.KdError(f"robots.txt asks crawlers not to fetch {args.site}, so nothing was checked.")
        if first:
            raise kdlib.KdError(first[len("error: "):] if first.startswith("error: ") else first)
        codes = sorted({s for s in res.statuses.values() if isinstance(s, int)})
        if codes == [200]:
            raise kdlib.KdError(f"The start address {args.site} is not an HTML page (it is a PDF or another "
                                "file type). Give the address of a web page on the site.")
        raise kdlib.KdError(f"No HTML pages could be read from {args.site} (status codes: {codes or 'none'}).")
    records = []
    for p in res.pages:
        why = skip_reason(p)
        if why:
            skipped[why] += 1
            continue
        key = kdlib.norm_url(p.url)
        records.append(record(p, raw_html.get(key, ""), key in cut))
    meta = {"source": "site", "start": res.start, "max_pages": args.max_pages, "skipped": skipped}
    if res.skipped_cap:
        kdlib.warn(f"stopped at the {args.max_pages}-page cap; about {res.skipped_cap} more URLs were found but not checked.")
    return finish(records, meta)


def read_url_file(path: str) -> list:
    try:
        with open(path, encoding="utf-8-sig") as fh:
            lines = fh.read().splitlines()
    except OSError as e:
        raise kdlib.KdError(f"Could not open the URL list {path}: {e.strerror}") from None
    except UnicodeDecodeError:
        raise kdlib.KdError(f"The URL list {path} is not UTF-8 text.") from None
    urls = []
    for ln in lines:
        ln = ln.strip()
        if ln and not ln.startswith("#"):
            urls.append(ln.split()[0])
    if not urls:
        raise kdlib.KdError(f"The URL list {path} has no URLs in it (one URL per line).")
    return urls


def from_urls(urls: list, fetcher=None) -> dict:
    fetcher = fetcher or Fetcher()
    skipped = empty_skipped()
    records, problems = [], []
    seen = set()
    for i, u in enumerate(urls, 1):
        try:
            url = normalize_url(u)
        except FetchError as e:
            skipped["errors"] += 1
            problems.append(str(e))
            continue
        key = kdlib.norm_url(url)
        if key in seen:
            continue
        seen.add(key)
        try:
            r = repair_body(fetcher.get(url))
        except FetchError as e:
            msg = str(e)
            skipped["blocked_robots" if "robots.txt" in msg else "errors"] += 1
            problems.append(msg)
            continue
        if r.status >= 400:
            skipped["errors"] += 1
            problems.append(f"{url} returned HTTP {r.status}" + (" (the site refused the request)" if r.status in (401, 403) else ""))
            continue
        if not r.is_html:
            skipped["non_html"] += 1
            problems.append(f"{url} is not an HTML page ({r.content_type or 'unknown type'})")
            continue
        if bare_host(r.url) != bare_host(url):
            # only the site being checked is fetched and judged; a redirect to another host is not
            skipped["redirected_offsite"] += 1
            problems.append(f"{url} redirects to another site ({urllib.parse.urlsplit(r.url).netloc}), so it was not checked")
            continue
        html = r.text()
        page = parse_html(html, normalize_url(r.url))
        why = skip_reason(page)
        if why:
            skipped[why] += 1
            continue
        records.append(record(page, html, r.truncated))
        if i % 25 == 0:
            print(f"  fetched {i} of {len(urls)}...", file=sys.stderr)
    if not records:
        if problems:
            raise kdlib.KdError(problems[0] if len(problems) == 1 else
                                f"None of the {len(urls)} URLs could be checked. First problem: {problems[0]}")
        raise kdlib.KdError("Every URL was skipped (noindex, or its canonical points to another URL).")
    meta = {"source": "urls", "requested": len(urls), "skipped": skipped, "problems": problems[:50]}
    return finish(records, meta)


def from_html_dir(path: str) -> dict:
    if not os.path.isdir(path):
        raise kdlib.KdError(f"{path} is not a folder.")
    files = sorted(f for f in os.listdir(path) if f.lower().endswith((".html", ".htm")))
    if not files:
        raise kdlib.KdError(f"No .html files found in {path}.")
    skipped = empty_skipped()
    records = []
    for f in files:
        full = os.path.join(path, f)
        with open(full, "rb") as fh:
            raw = fh.read()
        html = raw.decode("utf-8", errors="replace")
        page = parse_html(html, "https://local.invalid/" + f)
        og = page.og.get("og:url", "").strip()
        og = og if is_absolute(og) else ""
        href = raw_canonical(html)
        if is_absolute(href):
            canon = href
        elif href and og:
            canon = urllib.parse.urljoin(og, href)    # a relative canonical, read against the page's own address
        else:
            canon = ""                                # nothing absolute to compare: keep the page
        own = og or canon
        page.canonical = canon
        if own:
            page.url = own
            why = skip_reason(page, own)
            if why:
                skipped[why] += 1
                continue
        else:
            page.url = "local/" + f
            page.canonical = ""
        records.append(record(page, html))
    if not records:
        raise kdlib.KdError("Every saved page was skipped (noindex, or its canonical points to another URL).")
    return finish(records, {"source": "html_dir", "folder": os.path.basename(os.path.normpath(path)), "skipped": skipped})


def bare_host(url: str) -> str:
    host = urllib.parse.urlsplit(url).netloc.lower().split("@")[-1]
    return host[4:] if host.startswith("www.") else host


def is_absolute(url: str) -> bool:
    p = urllib.parse.urlsplit(url or "")
    return p.scheme in ("http", "https") and bool(p.netloc)


class _CanonParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.href = None

    def handle_starttag(self, tag, attrs):
        if tag == "link" and self.href is None:
            a = {k.lower(): (v or "") for k, v in attrs}
            if "canonical" in a.get("rel", "").lower().split():
                self.href = a.get("href", "").strip()

    handle_startendtag = handle_starttag


def raw_canonical(html: str) -> str:
    """The canonical link's href exactly as written (it may be relative)."""
    p = _CanonParser()
    try:
        p.feed(html or "")
        p.close()
    except Exception:
        pass
    return p.href or ""


def from_text(path: str, title: str, h1: str, query: str) -> dict:
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as e:
        raise kdlib.KdError(f"Could not open {path}: {e.strerror}") from None
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise kdlib.KdError(f"{path} is not UTF-8 text. Save it as UTF-8 (most editors offer this under Save As) and try again.") from None
    if not text.strip():
        raise kdlib.KdError(f"{path} is empty.")
    if len(kdlib.tokenize(text)) > MAX_TEXT_WORDS:
        raise kdlib.KdError(f"The pasted text is longer than {MAX_TEXT_WORDS:,} words. Split it into separate pages and check each one.")
    headings, blocks = [], []
    h1 = (h1 or "").strip()
    if h1:
        headings.append([1, h1])
    for chunk in re.split(r"\n\s*\n", text):
        for line in chunk.splitlines():
            m = re.match(r"^\s*(#{1,6})\s+(.+?)\s*#*\s*$", line)
            if m:
                lvl, htext = len(m.group(1)), m.group(2)
                # the same H1 given with --h1 and as a "# " line is one heading, not two
                if not (lvl == 1 and h1 and htext.strip().lower() == h1.lower()):
                    headings.append([lvl, htext])
                blocks.append(htext)
                chunk = chunk.replace(line, "", 1)
        chunk = re.sub(r"\s+", " ", chunk).strip()
        if chunk:
            blocks.append(chunk)
    rec = {"url": "pasted-text", "title": title or "", "h1s": [h for lvl, h in headings if lvl == 1],
           "headings": headings, "meta_description": "", "slug": "", "site_name": "", "blocks": blocks,
           "boilerplate_list_blocks": [], "boilerplate_link_lists": [], "comment_sections_removed": 0}
    has_h1 = any(lvl == 1 for lvl, _ in headings)
    meta = {"source": "text", "skipped": empty_skipped(), "query": query or "",
            "placement_checked": bool(title or has_h1)}
    if not title and not has_h1:
        meta["placement_note"] = "No title or H1 given, so placement in the title and H1 was not checked."
    elif not title:
        meta["placement_note"] = "No title given, so title placement was not checked."
    elif not has_h1:
        meta["placement_note"] = "No H1 given, so H1 placement was not checked."
    out = finish([rec], meta)
    out["pages"][0]["readable"] = out["pages"][0]["word_count"] > 0
    out["meta"]["unreadable"] = 0 if out["pages"][0]["readable"] else 1
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Build pages.json for the keyword-density checks.")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--site", help="start URL; the sitemap is read first, then links")
    src.add_argument("--urls", help="text file with one URL per line")
    src.add_argument("--html-dir", help="folder of saved .html pages")
    src.add_argument("--text-file", help="plain text of one page (lines starting with # are headings)")
    ap.add_argument("--max-pages", type=int, default=DEFAULT_MAX, help="crawl cap (default 300; ask the user before going higher)")
    ap.add_argument("--include", help="only crawl URL paths matching this regex")
    ap.add_argument("--exclude", help="skip URL paths matching this regex")
    ap.add_argument("--title", default="", help="with --text-file: the page title")
    ap.add_argument("--h1", default="", help="with --text-file: the main heading")
    ap.add_argument("--query", default="", help="with --text-file: the search query the page targets")
    ap.add_argument("--out", help="output JSON path (default stdout)")
    a = ap.parse_args(argv)
    if a.max_pages < 1:
        raise kdlib.KdError("--max-pages must be at least 1.")
    for rx in (a.include, a.exclude):
        if rx:
            try:
                re.compile(rx)
            except re.error as e:
                raise kdlib.KdError(f"The pattern {rx!r} is not a valid regular expression: {e}") from None
    if a.site:
        data = from_site(a)
    elif a.urls:
        data = from_urls(read_url_file(a.urls))
    elif a.html_dir:
        data = from_html_dir(a.html_dir)
    else:
        data = from_text(a.text_file, a.title, a.h1, a.query)
    unreadable = data["meta"].get("unreadable", 0)
    if unreadable:
        kdlib.warn(f"{unreadable} page(s) had fewer than {MIN_READABLE_WORDS} words of readable text "
                   "(probably built by JavaScript) and will not be checked.")
    kdlib.dump_json(data, a.out)
    return 0


if __name__ == "__main__":
    kdlib.run(main)
