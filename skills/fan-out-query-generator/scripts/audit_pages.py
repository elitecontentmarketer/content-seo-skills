#!/usr/bin/env python3
"""Fetch each mapped page, check it can appear in AI search features, and split it into sections
(rules 9, 10, 11, 20, 23 in references/rules.md).

Examples:
  python3 audit_pages.py --pages-from targets.json --out pages.json
  python3 audit_pages.py --urls urls.txt --max-pages 100 --out pages.json
  python3 audit_pages.py --text-dir pasted/ --out pages.json

Pasted pages: one .txt or .md file per page, first line "URL: https://...", headings as
Markdown "#" lines. Use this for pages that only show their text after JavaScript runs.
"""
from __future__ import annotations

import argparse
import http.client
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import fanout_common as fc  # noqa: E402
from seokit import text as sktext  # noqa: E402
from seokit.extract import parse_html  # noqa: E402
from seokit.fetch import FetchError  # noqa: E402

STEP = "⁣STEP⁣"
META_RE = re.compile(r"<meta\b[^>]*>", re.I)
ATTR_RE = re.compile(r"""([a-zA-Z_:-]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""")
SCRIPT_RE = re.compile(r"<script\b(?![^>]*ld\+json)[^>]*>", re.I)
MOUNT_RE = re.compile(r"""<div\b[^>]*\bid\s*=\s*["'](?:root|app|__next)["']""", re.I)
OL_RE = re.compile(r"<ol\b[^>]*>.*?</ol>", re.I | re.S)
LI_RE = re.compile(r"<li\b([^>]*)>", re.I)
# Invisible marker put inside every real <h1>-<h4> before parsing, so a table of contents or a
# "related posts" list that repeats a heading's words is never mistaken for the heading itself.
HMARK = "\u2063HEAD\u2063"
HEAD_TAG_RE = re.compile(r"(<h[1-4]\b[^>]*>)", re.I)
HARD_CAP = 500
# Lists of links to other posts. Their titles repeat topic words, so leaving them in would let
# another article's headline count as evidence that this page answers a question.
RELATED_RE = re.compile(r"^related\b|^more\s+(?:articles?|posts?|reading|stories|guides|resources|deals|tools)\b|"
                        r"^(?:you\s+(?:may|might)\s+also\s+(?:like|enjoy)|recommended\s+(?:reading|articles?|posts?)|"
                        r"read\s+(?:next|more)|keep\s+reading|further\s+reading|popular\s+posts?|latest\s+posts?|"
                        r"recent\s+posts?|more\s+from\b)", re.I)


def _attrs(tag: str) -> dict:
    return {m.group(1).lower(): (m.group(2) or m.group(3) or m.group(4) or "") for m in ATTR_RE.finditer(tag)}


def robots_directives(html: str, headers: dict) -> list:
    """Directives that apply to Google from meta robots/googlebot and X-Robots-Tag."""
    found = []
    for tag in META_RE.findall(html[:200_000]):
        a = _attrs(tag)
        if a.get("name", "").lower() in ("robots", "googlebot"):
            found += [d.strip().lower() for d in a.get("content", "").split(",") if d.strip()]
    hdr = headers.get("x-robots-tag", "")
    for part in re.split(r",(?=\s*[a-z-]+\s*:)|\n", hdr) if hdr else []:
        part = part.strip()
        m = re.match(r"^([a-z0-9_-]+)\s*:\s*(.*)$", part, re.I)
        if m and m.group(1).lower() not in ("noindex", "nosnippet", "max-snippet", "unavailable_after",
                                             "max-image-preview", "max-video-preview"):
            if m.group(1).lower() not in ("googlebot", "all"):
                continue
            part = m.group(2)
        found += [d.strip().lower() for d in part.split(",") if d.strip()]
    return found


def eligibility(final_url: str, page, directives: list) -> list:
    blockers = []
    flat = [d.replace(" ", "") for d in directives]
    if "noindex" in flat or "none" in flat:
        blockers.append("has a noindex tag (a setting that tells Google not to list the page), so it stays out of "
                        "search and AI features")
    if "nosnippet" in flat or "max-snippet:0" in flat:
        blockers.append("blocks text previews (nosnippet or max-snippet:0), so Google cannot quote it in AI features")
    if page.canonical:
        canon = _url_key(page.canonical)
        if canon != _url_key(final_url):
            blockers.append(f"names another URL as the main version (canonical points to {canon})")
    return blockers


# seokit's extractor keeps text only from p, li, td and similar blocks. Text that sits straight
# inside a <div>, <section> or <main> (React FAQ accordions, page-builder markup, the lead-in of a
# div before its first child block) would be dropped. Every such loose run of text and inline tags
# is wrapped in <p> here, so it is kept without editing the shared extractor.
TEXT_BLOCKS = {"p", "li", "td", "th", "blockquote", "dd", "dt", "figcaption", "pre",
               "h1", "h2", "h3", "h4", "h5", "h6"}
INLINE_TAGS = {"a", "abbr", "b", "bdi", "bdo", "br", "button", "cite", "code", "data", "del", "dfn", "em", "font",
               "i", "img", "ins", "kbd", "label", "mark", "q", "s", "samp", "small", "span", "strong", "sub",
               "sup", "time", "u", "var", "wbr"}
RAW_TAGS = {"script", "style", "template", "svg", "noscript", "head", "title", "textarea", "select"}
TOKEN_RE = re.compile(r"<!--.*?-->|<(/?)([a-zA-Z][a-zA-Z0-9-]*)\b[^>]*>", re.S)


def wrap_loose_text(html: str) -> str:
    out, buf = [], []
    depth, raw, pos = 0, None, 0

    def flush():
        joined = "".join(buf)
        if re.sub(r"<[^>]+>|\s|&nbsp;", "", joined):
            out.append("<p>" + joined + "</p>")
        else:
            out.append(joined)
        buf.clear()

    for m in TOKEN_RE.finditer(html):
        text, tag = html[pos:m.start()], m.group(0)
        pos = m.end()
        if raw:
            out.append(text + tag)
            if m.group(1) and (m.group(2) or "").lower() == raw:
                raw = None
            continue
        (out if depth else buf).append(text)
        if tag.startswith("<!--"):
            (out if depth else buf).append(tag)
            continue
        name, closing = m.group(2).lower(), bool(m.group(1))
        if name in INLINE_TAGS:
            (out if depth else buf).append(tag)
            continue
        flush()
        out.append(tag)
        if name in RAW_TAGS and not closing and not tag.endswith("/>"):
            raw = name
        elif name in TEXT_BLOCKS:
            depth = max(0, depth - 1) if closing else depth + 1
    (out if depth or raw else buf).append(html[pos:])
    flush()
    return "".join(out)


def visible_words(html: str) -> int:
    """Words a reader would see in the raw HTML, menus and footers included."""
    body = re.sub(r"(?is)<(script|style|svg|head|noscript|template)\b.*?</\1>", " ", html)
    return len(sktext.words(re.sub(r"<[^>]+>", " ", body)))


def mark_steps(html: str) -> str:
    html = wrap_loose_text(html)
    html = OL_RE.sub(lambda m: LI_RE.sub(lambda li: f"<li{li.group(1)}>{STEP} ", m.group(0)), html)
    return HEAD_TAG_RE.sub(lambda m: m.group(1) + HMARK, html)


def unmark(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace(HMARK, " ").replace(STEP, " ")).strip()


def clean_page(page) -> None:
    """Remove the heading marker from everything except the paragraphs the splitter reads."""
    page.headings = [(lvl, unmark(t)) for lvl, t in page.headings if unmark(t)]
    page.title = unmark(page.title)


def sections_from_page(page) -> list:
    """Split the main text at real H1-H4 tags (marked by mark_steps). A heading inside a list
    item or other block is split out of that block too."""
    # Only headings that really sit in the main text are candidates. Headings in a menu, header,
    # footer or sidebar are in page.headings but never in page.paragraphs; a mega-menu with dozens
    # of them must not push the real headings out of reach.
    marked = [unmark(piece) for para in page.paragraphs for piece in para.split(HMARK)[1:]]
    marked = [m for m in marked if m]
    heads = [(lvl, t) for lvl, t in ((lvl, unmark(t)) for lvl, t in page.headings if lvl <= 4)
             if t and any(m == t or m.startswith(t + " ") for m in marked)]
    secs = [{"heading": "Intro", "level": 0, "parts": []}]
    ptr = 0
    for para in page.paragraphs:
        pieces = para.split(HMARK)
        if pieces[0].strip():
            secs[-1]["parts"].append(pieces[0])
        for piece in pieces[1:]:
            flat = unmark(piece)
            hit = None
            for k in range(ptr, len(heads)):
                if flat == heads[k][1] or flat.startswith(heads[k][1] + " "):
                    hit = k
                    break
            if hit is None:
                if flat:
                    secs[-1]["parts"].append(piece)
                continue
            ptr = hit + 1
            secs.append({"heading": heads[hit][1], "level": heads[hit][0], "parts": []})
            rest = flat[len(heads[hit][1]):].strip()
            if rest:
                secs[-1]["parts"].append(rest)
    return _finish(secs)


def sections_from_text(lines: list) -> list:
    secs = [{"heading": "Intro", "level": 0, "parts": []}]
    for ln in lines:
        m = re.match(r"^(#{1,6})\s+(.*)$", ln)
        if m and len(m.group(1)) <= 4:
            secs.append({"heading": m.group(2).strip(), "level": len(m.group(1)), "parts": []})
        elif ln.strip():
            if re.match(r"^\s*\d+[.)]\s+", ln):
                ln = STEP + " " + re.sub(r"^\s*\d+[.)]\s+", "", ln)
            secs[-1]["parts"].append(ln.strip())
    return _finish(secs)


def _finish(secs: list) -> list:
    out = []
    for s in secs:
        if s["level"] and RELATED_RE.search(s["heading"]):
            continue
        steps = sum(p.count(STEP) for p in s["parts"])
        parts = [unmark(p) for p in s["parts"]]
        parts = [p for p in parts if p]
        if s["level"] == 0 and not parts:
            continue
        body = "\n".join(parts)
        out.append({"heading": s["heading"], "level": s["level"], "text": body,
                    "words": len(sktext.words(body)), "ordered_steps": steps})
    return out


def latest_year(primary: list, fallback: list, cap: int) -> int | None:
    """Newest year in the title, H1 and dateModified. Body text is used only when those carry no
    year, because a forecast line ("by the end of the decade") says nothing about when the page was updated.
    Years after the run year are ignored for the same reason."""
    for parts in (primary, fallback):
        years = [int(y) for c in parts for y in fc.YEAR_RE.findall(c or "")]
        years = [y for y in years if 1995 <= y <= cap]
        if years:
            return max(years)
    return None


def _date_modified(obj) -> list:
    out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in ("dateModified", "datePublished") and isinstance(v, str):
                out.append(v)
            else:
                out += _date_modified(v)
    elif isinstance(obj, list):
        for v in obj:
            out += _date_modified(v)
    return out


def status_words(code: int) -> str:
    if code == 404:
        return "page not found"
    if code == 410:
        return "page removed"
    if 300 <= code < 400:
        return "a redirect with no destination"
    if code == 429:
        return "too many requests; try again later"
    if code >= 500:
        return "the server failed"
    return "not a normal page response"


def audit_html(url: str, r, today) -> dict:
    rec = {"url": url, "final_url": r.url, "source": "fetched", "status": r.status, "eligible": True,
           "blockers": [], "notes": [], "needs_js": False}
    if r.redirects:
        rec["notes"].append(f"redirects to {r.url}; Search Console credits the final URL")
    if r.status != 200:
        rec["eligible"] = False
        if r.status in (401, 403):
            rec["blockers"].append(f"the server refused the request (HTTP {r.status}); it may block bots. Paste the page text instead")
        else:
            rec["blockers"].append(f"the page returns an error (HTTP {r.status}, {status_words(r.status)}) "
                                   "instead of the page")
        rec["sections"] = []
        return rec
    if not r.is_html:
        raise FetchError(f"{url} is not an HTML page ({r.content_type or 'unknown type'})")
    html = r.text()
    page = parse_html(mark_steps(html), r.url)
    directives = robots_directives(html, r.headers)
    rec["blockers"] = eligibility(r.url, page, directives)
    rec["eligible"] = not rec["blockers"]
    rec["canonical"] = page.canonical or None
    if not page.canonical:
        rec["notes"].append("no canonical tag; Google picks the main version itself")
    secs = sections_from_page(page)
    clean_page(page)
    words = sum(s["words"] for s in secs)
    scripts = len(SCRIPT_RE.findall(html))
    # Most modern sites load several scripts, so scripts alone do not mean the text is missing.
    # Call it a JavaScript page only when the raw HTML has hardly any visible text at all, or an
    # empty app mount point. A short page with plenty of HTML text is thin, not JavaScript.
    raw_words = visible_words(html)
    if words < 150 and (MOUNT_RE.search(html) and raw_words < 300 or (scripts >= 3 and raw_words < 200)):
        rec["needs_js"] = True
        rec["notes"].append("cannot judge: the text only appears after JavaScript runs. Paste the page text instead")
    elif words < 150 and scripts >= 3:
        rec["notes"].append("short page: if it looks longer in a browser, the rest loads by JavaScript; paste the text to check it")
    dm = _date_modified(page.jsonld)
    first600 = " ".join(s["text"] for s in secs)[:600]
    rec.update({"title": page.title, "h1": page.h1s[0] if page.h1s else "", "words": words,
                "thin": (not rec["needs_js"]) and words < 300,
                "latest_year": latest_year([page.title, " ".join(page.h1s), " ".join(dm)], [first600], today.year),
                "headings": [s["heading"] for s in secs if s["level"]], "sections": secs})
    return rec


def audit_text_file(path: str, today) -> dict:
    with open(path, encoding="utf-8", errors="replace") as fh:
        lines = fh.read().splitlines()
    url = os.path.basename(path)
    if lines and lines[0].lower().startswith("url:"):
        url = lines[0].split(":", 1)[1].strip()
        lines = lines[1:]
    secs = sections_from_text(lines)
    words = sum(s["words"] for s in secs)
    heads = [s["heading"] for s in secs if s["level"]]
    title = heads[0] if heads else ""
    first600 = " ".join(s["text"] for s in secs)[:600]
    return {"url": url, "final_url": url, "source": "pasted", "status": None, "eligible": None,
            "blockers": [], "notes": ["pasted text: indexing and snippet settings not checked"],
            "needs_js": False, "title": title, "h1": title, "words": words, "thin": words < 300,
            "latest_year": latest_year([title], [first600], today.year), "headings": heads, "sections": secs}


def _url_key(u: str) -> str:
    try:
        return fc.safe_url(u)
    except FetchError:
        return u


def merge_candidates(pages: list, threshold: float) -> list:
    sets = []
    for p in pages:
        hs = {fc.norm_query(s["heading"]) for s in p.get("sections", []) if s.get("level", 0) >= 2} - {""}
        if len(hs) >= 3:
            sets.append((p["url"], hs))
    out = []
    for i in range(len(sets)):
        for j in range(i + 1, len(sets)):
            sim = fc.jaccard(sets[i][1], sets[j][1])
            if sim >= threshold:
                out.append({"pages": [sets[i][0], sets[j][0]], "heading_similarity": round(sim, 2)})
    return out


def urls_from_targets(targets: dict) -> tuple:
    urls, fresh = [], set()
    for t in targets.get("targets", []):
        cands = [t.get("top_page")] + list((t.get("cannibalisation") or {}).get("pages", []))
        for u in cands:
            if u and u not in urls:
                urls.append(u)
        if t.get("freshness") and t.get("top_page"):
            fresh.add(t["top_page"])
    return urls, fresh


def audit(urls: list, fetcher, today, max_pages: int = 100, text_dir: str | None = None,
          fresh_pages: set | None = None, merge_threshold: float = 0.7) -> dict:
    pages, errors = [], []
    if text_dir:
        if not os.path.isdir(text_dir):
            raise fc.SkillError(f"{text_dir} is not a folder")
        files = sorted(f for f in os.listdir(text_dir) if f.lower().endswith((".txt", ".md")))
        if not files:
            raise fc.SkillError(f"no .txt or .md files in {text_dir}")
        for f in files:
            pages.append(audit_text_file(os.path.join(text_dir, f), today))
    pasted = {_url_key(p["url"]) for p in pages if "://" in p["url"]}
    urls = [u for u in urls if "://" not in u or _url_key(u) not in pasted] if pasted else urls
    skipped = max(0, len(urls) - max_pages)
    for u in urls[:max_pages]:
        # One bad line in a list (a typo, a non-web address, an odd character) is reported and
        # skipped; it never stops the other pages from being checked.
        try:
            nu = fc.safe_url(u)
            if not fetcher.allowed(nu):
                errors.append({"url": u, "problem": "robots.txt asks crawlers not to fetch this page; skipped"})
                continue
            r = fetcher.get(nu)
            pages.append(audit_html(u, r, today))
        except FetchError as e:
            errors.append({"url": u, "problem": str(e)})
        except (ValueError, UnicodeError, http.client.InvalidURL):
            errors.append({"url": u, "problem": f"Not a valid web address: {u}"})
    if not pages:
        first = errors[0]["problem"] if errors else "no pages given"
        raise fc.SkillError(f"no page could be read: {first}")
    fresh_pages = fresh_pages or set()
    for p in pages:
        y = p.get("latest_year")
        p["freshness_relevant"] = p["url"] in fresh_pages
        p["stale_year"] = bool(y and y < today.year)
    return {"run_date": today.isoformat(), "pages": pages, "errors": errors,
            "skipped_over_cap": skipped, "merge_candidates": merge_candidates(pages, merge_threshold)}


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Check pages for AI-feature eligibility and split them into sections.",
                                 epilog=__doc__.split("Examples:")[1], formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group()
    src.add_argument("--urls", help="text file of page URLs")
    src.add_argument("--pages-from", help="targets.json: checks every mapped page")
    ap.add_argument("--text-dir", help="folder of pasted page text (.txt/.md); can be combined with the others, "
                                       "and a pasted page replaces the fetched copy of the same URL")
    ap.add_argument("--max-pages", type=int, default=100, help=f"fetch at most this many (default 100, hard cap {HARD_CAP})")
    ap.add_argument("--delay", type=float, default=0.5, help="seconds between requests to one site (default 0.5)")
    ap.add_argument("--merge-threshold", type=float, default=0.7, help="heading overlap that flags two pages (default 0.7)")
    ap.add_argument("--today", help="run date YYYY-MM-DD (default: targets.json run date, else system clock)")
    ap.add_argument("--out", help="write JSON here (default stdout)")
    return ap


def main(argv=None, fetcher=None) -> int:
    a = build_parser().parse_args(argv)
    if not (a.urls or a.pages_from or a.text_dir):
        raise fc.SkillError("give --urls, --pages-from or --text-dir")
    max_pages = max(1, min(a.max_pages, HARD_CAP))
    urls, fresh, carried = [], set(), None
    if a.urls:
        urls = fc.read_lines(a.urls, "URLs")
    elif a.pages_from:
        t = fc.load_json(a.pages_from, "targets")
        carried = t.get("run_date")
        urls, fresh = urls_from_targets(t)
        if not urls:
            raise fc.SkillError("no target in targets.json is mapped to a page; pass --urls or --text-dir")
    today = fc.run_date(a.today, carried)
    out = audit(urls, fetcher or fc.SafeFetcher(delay=a.delay), today, max_pages, a.text_dir, fresh, a.merge_threshold)
    fc.write_json(out, a.out)
    print(f"{len(out['pages'])} pages checked, {len(out['errors'])} could not be read", file=sys.stderr)
    return 0


if __name__ == "__main__":
    fc.main_wrapper(main)
