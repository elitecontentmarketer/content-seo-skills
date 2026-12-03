#!/usr/bin/env python3
"""Extra page signals the GEO checks need that seokit.extract.Page does not keep: meta robots per
bot name, <time> elements, article:*_time, byline candidates, ordered text blocks with their links,
(heading, first sentence) pairs, raw and main word counts, and app-shell hints.

Also holds the small helpers shared by geo_scan.py and geo_rank.py (dates, figures, page type,
near-duplicate fingerprints).

    python3 scripts/geo_signals.py --html saved.html --url https://example.com/post/
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
import urllib.parse
from html.parser import HTMLParser

SKIP = {"script", "style", "noscript", "template", "svg", "head"}
BOILER = {"nav", "header", "footer", "aside", "form"}
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
BLOCKS = {"p", "li", "td", "th", "blockquote", "dd", "dt", "figcaption", "pre"}
VOID = {"br", "img", "meta", "link", "input", "hr", "source", "area", "base", "col", "embed", "wbr", "track"}
SHELL_IDS = {"root", "__next", "app", "__nuxt", "svelte"}
AUTHOR_CLASS = re.compile(r"(^|[\s_-])(author|byline)([\s_-]|$)", re.I)
AUTHOR_HREF = re.compile(r"/(author|authors|people|team|contributors?)/[^/?#]+", re.I)
WORD = re.compile(r"\b[\w'’-]+\b")
# Chinese and Japanese are written without spaces, so a run of characters is not one word. Han and
# kana characters are counted separately and divided by CJK_CHARS_PER_WORD as a rough word estimate.
# Korean uses spaces between words, so it is counted like other languages.
CJK = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff66-\uff9f]")
CJK_CHARS_PER_WORD = 2
# Containers that are not the article even when they are not <aside> or <footer>: comment threads,
# related-post lists, sidebars and share bars. Matched against single class tokens and ids.
BOILER_TOKEN = re.compile(
    r"^(comments?|comment-(?:list|body|content|respond|meta|metadata|author)|comments-area|commentlist|"
    r"respond|disqus_thread|related|related-?posts?|relatedposts|jp-relatedposts|yarpp-related|crp_related|"
    r"sidebar|widget-area|site-footer|sharedaddy|share-buttons)$", re.I)
BOILER_ID = re.compile(r"^(secondary|sidebar|comments|respond|disqus_thread|related|related-posts)$", re.I)
# Browsers close an open <p> when one of these starts, and an open <li> when the next <li> starts.
# Doing the same keeps the open-element stack short on pages that never close their paragraphs.
P_CLOSERS = {"p", "div", "ul", "ol", "dl", "table", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article",
             "aside", "header", "footer", "nav", "main", "blockquote", "pre", "form", "figure", "address",
             "details", "fieldset", "menu"}
P_SCOPE = {"button", "table", "td", "th", "caption", "html", "body", "template", "object"}
LI_SCOPE = {"ul", "ol", "menu", "table", "html", "body", "template"}


# rule -> (tier, short id, plain title). Tier A: access; B: rendering; C: content shape; D: trust;
# E: informational. Page status uses A/B fails as "Blocked" and C/D fails as "Needs work".
RULES = {
    1: ("A", "indexable", "Page can be indexed (200, no noindex, sound canonical)"),
    2: ("A", "snippet_allowed", "Search engines may quote the page (no nosnippet)"),
    3: ("A", "search_bots_allowed", "AI search bots allowed by robots.txt"),
    4: ("A", "robots_sitewide", "No site-wide robots.txt block"),
    5: ("E", "training_bots", "Training bots (informational)"),
    6: ("A", "bot_probe", "No firewall or CDN block on AI search bots"),
    7: ("C", "sitemap_hygiene", "Sitemap URLs load directly"),
    8: ("B", "text_in_raw_html", "Main text is in the raw HTML"),
    9: ("B", "key_content_raw", "Key content not hidden behind clicks or scripts"),
    10: ("B", "render_resources", "Scripts and styles not blocked for Googlebot"),
    11: ("C", "sourced_figures", "Figures carry a named source"),
    12: ("C", "answer_early", "Opening answers what the title promises"),
    13: ("C", "self_contained_sections", "Sections make sense on their own"),
    14: ("C", "heading_outline", "One H1 and no skipped heading levels"),
    15: ("C", "lists_tables", "Lists or tables where they help"),
    16: ("C", "thin_duplicate", "Not thin, not a near-duplicate"),
    17: ("D", "visible_author", "Visible author"),
    18: ("D", "accurate_dates", "Dates visible and consistent"),
    19: ("D", "method_shown", "Reviews say what was tested and how"),
    20: ("D", "ai_disclosure", "AI or automation disclosed where expected"),
    21: ("D", "structured_data", "Structured data valid and matches the page"),
    22: ("E", "entity_consistency", "About page and consistent site name"),
    23: ("E", "core_web_vitals", "Core Web Vitals (field data)"),
    24: ("E", "image_alt", "Images have alt text"),
    25: ("E", "llms_txt", "llms.txt (optional)"),
}


def check(rule: int, result: str, evidence: str = "") -> dict:
    tier, rid, _ = RULES[rule]
    return {"rule": rule, "id": rid, "tier": tier, "result": result, "evidence": evidence}


def words(text: str) -> int:
    """Word count. Chinese and Japanese characters count as one word per CJK_CHARS_PER_WORD
    characters (an estimate); everything else is counted by spaces and punctuation."""
    text = text or ""
    cjk = len(CJK.findall(text))
    if not cjk:
        return len(WORD.findall(text))
    return len(WORD.findall(CJK.sub(" ", text))) + round(cjk / CJK_CHARS_PER_WORD)


def mostly_cjk(text: str) -> bool:
    """True when most of the letters are Chinese or Japanese, so word counts are estimates."""
    text = text or ""
    cjk = len(CJK.findall(text))
    letters = sum(1 for ch in text if ch.isalpha())
    return bool(letters) and cjk / letters > 0.5


def open_out(path: str):
    """Open an output file for writing, creating its folder first, so a long run never ends with a
    missing-folder error after all the work is done."""
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    return open(path, "w", encoding="utf-8", newline="")


def write_out(path: str, text: str) -> None:
    with open_out(path) as fh:
        fh.write(text)


class _Signals(HTMLParser):
    def __init__(self, base: str):
        super().__init__(convert_charrefs=True)
        self.base = base
        self.host = urllib.parse.urlsplit(base).netloc.lower().removeprefix("www.")
        self.stack: list = []
        self.skip = self.boiler = self.main = 0
        self.chars = 0
        self.visible: list = []
        self.main_text: list = []
        self.nonboiler: list = []
        self.meta_robots: dict = {}
        self.article_times: dict = {}
        self.times: list = []
        self.bylines: list = []
        self.author_links: list = []
        self.shell_ids: list = []
        self.panels_empty = 0
        self.panels = 0
        self.aria_expanded = 0
        self.about_link = False
        self.blocks: list = []
        self._block = None
        self._heading = None
        self._link = None

    # -------------------------------------------------------------- tags
    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "meta":
            self._meta(a)
        if tag in VOID:
            if tag == "br":
                self._data(" ")
            return
        if tag in P_CLOSERS:
            self._implicit_close("p", P_SCOPE)
        elif tag == "li":
            self._implicit_close("li", LI_SCOPE)
        entry = {"tag": tag, "start_chars": self.chars, "start_vis": len(self.visible), "flags": set()}
        self.stack.append(entry)
        if tag in SKIP:
            self.skip += 1
        if tag in BOILER:
            self.boiler += 1
        elif tag not in ("html", "body", "main") and (
                any(BOILER_TOKEN.match(c) for c in a.get("class", "").split()) or BOILER_ID.match(a.get("id", "").strip())):
            entry["flags"].add("boiler")
            self.boiler += 1
        if tag in ("main", "article"):
            self.main += 1
        if a.get("id", "").lower() in SHELL_IDS:
            self.shell_ids.append(a["id"])
        cls = a.get("class", "") + " " + a.get("id", "")
        if "author" in a.get("itemprop", "").lower() or (AUTHOR_CLASS.search(cls) and tag not in ("body", "html", "main", "article")):
            entry["flags"].add("byline")
        if "data-tab" in a or a.get("role", "").lower() == "tabpanel":
            entry["flags"].add("panel")
        if "aria-expanded" in a:
            self.aria_expanded += 1
        if tag == "time":
            entry["flags"].add("time")
            entry["time"] = {"datetime": a.get("datetime", ""), "itemprop": a.get("itemprop", ""),
                             "class": a.get("class", ""), "boiler": self.boiler > 0, "in_main": self.main > 0}
        if tag in HEADINGS and not self.skip:
            self._heading = (int(tag[1]), len(self.stack), [])
        if tag in BLOCKS and self._block is None and not self.skip:
            self._block = {"depth": len(self.stack), "text": [], "ext": 0, "boiler": self.boiler > 0}
        if tag == "a":
            href = a.get("href", "").strip()
            absu = urllib.parse.urljoin(self.base, href) if href and not href.startswith(("#", "javascript:", "mailto:", "tel:")) else ""
            self._link = {"href": absu, "rel": a.get("rel", "").lower(), "text": [], "start": len(self.visible)}

    def _meta(self, a):
        name = (a.get("name") or "").lower()
        prop = (a.get("property") or "").lower()
        content = (a.get("content") or "").strip()
        if name in ("robots", "googlebot", "bingbot"):
            prev = self.meta_robots.get(name, "")
            self.meta_robots[name] = (prev + "," + content.lower()).strip(",")
        if prop in ("article:published_time", "article:modified_time", "og:updated_time") and content:
            key = "published" if prop == "article:published_time" else "modified"
            self.article_times.setdefault(key, content)

    def _implicit_close(self, target: str, scope: set) -> None:
        for i in range(len(self.stack) - 1, max(-1, len(self.stack) - 65), -1):
            t = self.stack[i]["tag"]
            if t == target:
                while len(self.stack) > i:
                    self._close(self.stack.pop())
                return
            if t in scope:
                return

    def handle_endtag(self, tag):
        if not any(e["tag"] == tag for e in self.stack):
            return
        while self.stack:
            e = self.stack.pop()
            self._close(e)
            if e["tag"] == tag:
                break

    def _close(self, e):
        tag = e["tag"]
        # Only bylines and <time> elements need their own text; building it for every element made
        # parsing slow on pages with thousands of unclosed tags.
        text = " ".join(self.visible[e["start_vis"]:]).strip() if e["flags"] & {"byline", "time"} else ""
        if "byline" in e["flags"] and text and len(text) < 160:
            self.bylines.append(re.sub(r"\s+", " ", text))
        if "panel" in e["flags"]:
            self.panels += 1
            if self.chars == e["start_chars"]:
                self.panels_empty += 1
        if "time" in e["flags"]:
            t = dict(e["time"])
            t["text"] = re.sub(r"\s+", " ", text)[:80]
            self.times.append(t)
        if tag in SKIP:
            self.skip = max(0, self.skip - 1)
        if tag in BOILER or "boiler" in e["flags"]:
            self.boiler = max(0, self.boiler - 1)
        if tag in ("main", "article"):
            self.main = max(0, self.main - 1)
        if self._heading and tag in HEADINGS and len(self.stack) < self._heading[1]:
            htext = re.sub(r"\s+", " ", "".join(self._heading[2])).strip()
            if htext:
                self.blocks.append({"kind": "heading", "level": self._heading[0], "text": htext, "ext": 0,
                                    "boiler": self.boiler > 0})
            self._heading = None
        if self._block is not None and len(self.stack) < self._block["depth"]:
            btext = re.sub(r"\s+", " ", "".join(self._block["text"])).strip()
            if btext:
                self.blocks.append({"kind": "block", "level": 0, "text": btext, "ext": self._block["ext"],
                                    "boiler": self._block["boiler"]})
            self._block = None
        if tag == "a" and self._link is not None:
            href, anchor = self._link["href"], re.sub(r"\s+", " ", "".join(self._link["text"])).strip()
            if href:
                host = urllib.parse.urlsplit(href).netloc.lower().removeprefix("www.")
                if host and host != self.host and urllib.parse.urlsplit(href).scheme in ("http", "https"):
                    if self._block is not None:
                        self._block["ext"] += 1
                path = urllib.parse.urlsplit(href).path.lower()
                if "author" in self._link["rel"]:
                    self.author_links.append({"href": href, "text": anchor})
                elif host == self.host and AUTHOR_HREF.search(path):
                    self.author_links.append({"href": href, "text": anchor})
                if host == self.host and (path.rstrip("/").endswith("/about") or path.startswith("/about")):
                    self.about_link = True
            if re.match(r"^about(\s+us)?\b", anchor, re.I):
                self.about_link = True
            self._link = None

    # -------------------------------------------------------------- text
    def handle_data(self, data):
        if self.skip:
            return
        self._data(data)

    def _data(self, data):
        if self._heading is not None:
            self._heading[2].append(data)
        if self._block is not None:
            self._block["text"].append(data)
        if self._link is not None:
            self._link["text"].append(data)
        s = data.strip()
        if not s:
            return
        self.chars += len(s)
        self.visible.append(s)
        if not self.boiler:
            self.nonboiler.append(s)
            if self.main:
                self.main_text.append(s)

    def close(self):
        try:
            super().close()
        finally:
            while self.stack:
                self._close(self.stack.pop())


def first_sentence(text: str) -> str:
    m = re.match(r"(.+?[.!?])(\s|$)", text.strip())
    return (m.group(1) if m else text.strip())[:300]


def extract(html: str, url: str) -> dict:
    p = _Signals(url)
    try:
        p.feed(html or "")
        p.close()
    except Exception:  # malformed markup: keep what was parsed
        pass
    visible = " ".join(p.visible)
    has_main = bool(p.main_text)
    main_text = " ".join(p.main_text) if p.main_text else " ".join(p.nonboiler)
    content_blocks = [b for b in p.blocks if not b["boiler"]]
    sections = []
    for i, b in enumerate(content_blocks):
        if b["kind"] == "heading" and b["level"] in (2, 3):
            nxt = next((c for c in content_blocks[i + 1:] if c["kind"] in ("block", "heading")), None)
            first = first_sentence(nxt["text"]) if nxt and nxt["kind"] == "block" else ""
            sections.append({"level": b["level"], "heading": b["text"], "first_sentence": first})
    return {
        "meta_robots": p.meta_robots,
        "article_times": p.article_times,
        "times": p.times,
        "bylines": list(dict.fromkeys(p.bylines))[:10],
        "author_links": p.author_links[:10],
        "shell_ids": p.shell_ids,
        "panels": p.panels,
        "panels_empty": p.panels_empty,
        "aria_expanded": p.aria_expanded,
        "about_link": p.about_link,
        "visible_text": visible,
        "main_text": main_text,
        "has_main": has_main,
        "cjk": mostly_cjk(main_text),
        "raw_words": words(visible),
        "main_words": words(main_text),
        "blocks": [{"kind": b["kind"], "level": b["level"], "text": b["text"], "ext": b["ext"]} for b in content_blocks],
        "sections": sections,
    }


# ---------------------------------------------------------------------- dates
MONTHS = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
_MON = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
DATE_PATTERNS = [
    re.compile(r"(?P<y>\d{4})-(?P<m>\d{1,2})-(?P<d>\d{1,2})"),
    re.compile(_MON.replace("(jan", "(?P<mon>jan", 1) + r"\s+(?P<d>\d{1,2})(?:st|nd|rd|th)?,?\s+(?P<y>\d{4})", re.I),
    re.compile(r"(?P<d>\d{1,2})(?:st|nd|rd|th)?\s+" + _MON.replace("(jan", "(?P<mon>jan", 1) + r",?\s+(?P<y>\d{4})", re.I),
]
DATE_ANY = "(?:" + "|".join(
    [r"\d{4}-\d{1,2}-\d{1,2}", _MON + r"\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}", r"\d{1,2}(?:st|nd|rd|th)?\s+" + _MON + r",?\s+\d{4}"]) + ")"
LABELLED = re.compile(r"\b(published|updated|last\s+updated|last\s+modified|modified|posted|reviewed)\b(?:\s+on)?\s*:?\s*(" + DATE_ANY + ")", re.I)


def parse_date(value: str):
    """Date as written (no timezone shifting), or None. Accepts ISO stamps and 'March 5, 2026' styles."""
    if not value:
        return None
    for rx in DATE_PATTERNS:
        m = rx.search(value)
        if not m:
            continue
        try:
            y, d = int(m.group("y")), int(m.group("d"))
            mon = m.groupdict().get("mon")
            mo = MONTHS[mon.lower()[:3]] if mon else int(m.group("m"))
            return dt.date(y, mo, d)
        except (ValueError, KeyError):
            continue
    return None


def visible_dates(text: str) -> dict:
    """{'published': [date...], 'modified': [date...]} from labelled dates in visible text."""
    out = {"published": [], "modified": []}
    for m in LABELLED.finditer(text or ""):
        # A byline date is written "Updated March 5, 2026" or "last updated: ...". A lowercase
        # label mid-sentence ("Adobe's help page, updated 24 July 2026") usually describes some
        # other document, so it is ignored.
        if not (m.group(1)[0].isupper() or ":" in m.group(0)):
            continue
        label = m.group(1).lower()
        d = parse_date(m.group(2))
        if not d:
            continue
        key = "published" if label in ("published", "posted") else "modified"
        out[key].append({"label": m.group(1), "date": d})
    return out


# ---------------------------------------------------------------------- figures (rule 11)
FIGURE = re.compile(
    r"(\d[\d,.]*\s?(?:%|percent\b|per\s?cent\b))"
    r"|([$€£¥₹]\s?\d[\d,.]*)"
    r"|(\d[\d,.]*\s?(?:million|billion|trillion)\b)"
    r"|(\b\d+(?:\.\d+)?x\b)", re.I)
# "per" followed by a capitalised name ("per HubSpot", "Per Gartner,") is a source; "per Month" or
# "per User" in a price is not. "according to" and "source:" match in any case.
_PER_UNITS = r"(?i:month|year|week|day|hour|minute|second|user|seat|person|head|unit|member|license|licence|annum|cent|page|visit|click|post|word)s?\b"
SOURCED = re.compile(r"((?i:according to)\s+[A-Z0-9]|(?i:\bper)\s+(?:a\s+|the\s+)?(?!" + _PER_UNITS + r")[A-Z][\w&.-]+"
                     r"|(?i:\(source:)|(?i:\bsource:)\s|[A-Z][\w&.-]+(?:\s+[A-Z][\w&.-]+)*\s+\((?:19|20)\d{2}\))")


def figure_sentences(blocks: list) -> list:
    out = []
    for b in blocks:
        if b["kind"] != "block":
            continue
        for s in re.split(r"(?<=[.!?])\s+", b["text"]):
            if FIGURE.search(s):
                out.append({"sentence": s[:300], "sourced": bool(b["ext"]) or bool(SOURCED.search(b["text"]))})
    return out


# ---------------------------------------------------------------------- JSON-LD helpers
def jsonld_nodes(items: list) -> list:
    out = []

    def walk(x):
        if isinstance(x, list):
            for i in x:
                walk(i)
        elif isinstance(x, dict):
            if "@graph" in x:
                walk(x["@graph"])
            if "@type" in x or any(k in x for k in ("headline", "mainEntity")):
                out.append(x)
    walk(items)
    return out


def types_of(node: dict) -> set:
    t = node.get("@type", [])
    t = t if isinstance(t, list) else [t]
    return {str(x) for x in t}


def name_of(v) -> str:
    if isinstance(v, list):
        return ", ".join(filter(None, (name_of(i) for i in v)))
    if isinstance(v, dict):
        return str(v.get("name", "") or "")
    return str(v or "")


# ---------------------------------------------------------------------- page type
ARTICLE_TYPES = {"Article", "BlogPosting", "NewsArticle", "TechArticle", "Report", "ScholarlyArticle"}


def page_type(url: str, og: dict, nodes: list, headings: list) -> str:
    path = urllib.parse.urlsplit(url).path.lower()
    types = set().union(*[types_of(n) for n in nodes]) if nodes else set()
    heads = " ".join(t for _, t in headings[:6]).lower()
    if re.search(r"/(privacy|terms|cookie|legal|disclaimer|imprint|gdpr)", path):
        return "legal"
    if "Review" in types or re.search(r"/reviews?/|-review/?$", path) or re.search(r"\breview\b", heads[:120]):
        return "review"
    if "Product" in types or re.search(r"/(product|products|shop|pricing)/", path):
        return "product"
    if re.search(r"/(category|tag|tags|page/\d+|archive|search)(/|$)", path) or "CollectionPage" in types:
        return "listing"
    if types & ARTICLE_TYPES or (og.get("og:type", "").lower() == "article") or re.search(r"/(blog|news|guides?|articles?|posts?|learn|resources)/.+", path):
        return "article"
    return "other"


# ---------------------------------------------------------------------- near duplicates (rule 16)
MINHASH_N = 64


def minhash(text: str, k: int = 5) -> list | None:
    toks = re.findall(r"[a-z0-9]+", (text or "").lower())
    if len(toks) < k:
        return None
    shingles = {" ".join(toks[i:i + k]) for i in range(len(toks) - k + 1)}
    sig = []
    for seed in range(MINHASH_N):
        salt = seed.to_bytes(2, "big")
        sig.append(min(int.from_bytes(hashlib.blake2b(s.encode(), digest_size=8, salt=salt).digest(), "big")
                       for s in shingles))
    return sig


def jaccard_est(a: list, b: list) -> float:
    return sum(1 for x, y in zip(a, b) if x == y) / MINHASH_N


def dup_clusters(sigs: dict, threshold: float = 0.8) -> list:
    """sigs: url -> signature. Returns clusters (lists of urls) with estimated Jaccard >= threshold."""
    urls = [u for u, s in sigs.items() if s]
    parent = {u: u for u in urls}

    def find(u):
        while parent[u] != u:
            parent[u] = parent[parent[u]]
            u = parent[u]
        return u
    # band the signatures so only likely pairs are compared (16 bands x 4 rows)
    buckets: dict = {}
    for u in urls:
        s = sigs[u]
        for band in range(16):
            buckets.setdefault((band, tuple(s[band * 4:band * 4 + 4])), []).append(u)
    seen = set()
    for group in buckets.values():
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                a, b = group[i], group[j]
                if (a, b) in seen:
                    continue
                seen.add((a, b))
                if jaccard_est(sigs[a], sigs[b]) >= threshold:
                    parent[find(a)] = find(b)
    clusters: dict = {}
    for u in urls:
        clusters.setdefault(find(u), []).append(u)
    return sorted((sorted(c) for c in clusters.values() if len(c) > 1), key=len, reverse=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Print the extra GEO signals for one saved HTML file as JSON.")
    ap.add_argument("--html", required=True, help="path to a saved HTML file")
    ap.add_argument("--url", default="https://example.invalid/", help="the page's address, used to tell internal from external links")
    a = ap.parse_args(argv)
    try:
        with open(a.html, encoding="utf-8", errors="replace") as fh:
            html = fh.read()
    except OSError as e:
        print(f"Could not open {a.html}: {e.strerror}", file=sys.stderr)
        return 2
    sig = extract(html, a.url)
    sig.pop("visible_text")
    sig.pop("main_text")
    print(json.dumps(sig, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
