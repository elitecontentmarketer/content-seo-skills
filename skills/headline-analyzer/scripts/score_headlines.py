#!/usr/bin/env python3
"""Check every title and H1 against references/rules.md and rank what to fix first.

    python3 score_headlines.py --headlines headlines.json --gsc gsc_rows.csv --out findings.json --csv findings.csv
    python3 score_headlines.py --headlines pasted.csv --keywords url_keyword.csv

Inputs: headlines.json from collect_headlines.py, or a pasted CSV (`title` required; `url`, `h1`
optional), or a .txt with one title per line. Optional: Search Console rows (query+page), target
keywords per URL, shown titles per URL, and proposed rewrites to re-check. There is no composite
score: each page gets lists of failed, warned and info rule ids. Expected problems print one plain
line and exit 2.
"""
from __future__ import annotations

import argparse
import csv
import datetime as _dt
import difflib
import io
import json
import os
import re
import statistics
import sys
import unicodedata
import urllib.parse
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from seokit import text as T  # noqa: E402
from seokit.gsc import read_rows, GscError  # noqa: E402
from pixel_width import title_px  # noqa: E402
from collect_headlines import join_key  # noqa: E402

# Rule bookkeeping (tests check every rule in references/rules.md is covered here).
CHECKED = set(range(1, 24))                  # rules with a script check (id R01..R23)
JUDGMENT_ONLY = {2, 12, 16, 21}              # rules whose other half is the agent's judgment
UNSUPPORTED = {24, 25, 26, 27}               # folklore: never scored
RULE_IDS = {n: f"R{n:02d}" for n in CHECKED}
ACCEPT_FAIL_IDS = {f"R{n:02d}" for n in list(range(1, 14)) + [17, 18]}
ACCEPT_WARN_IDS = {"R06", "R17", "R18"}

GENERIC = {"home", "homepage", "home page", "untitled", "untitled document", "blog", "profile", "about",
           "about us", "welcome", "index", "page", "new page", "default", "just another wordpress site",
           "my blog", "my site", "test", "hello world"}
SEP_SPLIT = re.compile(r"\s+[|\-–—:·•]\s+|:\s+")
SEP_CHARS = "|-–—:·•/\\>"
YEAR_RE = re.compile(r"(?<!\d)(20\d\d|2100)(?!\d)")
# A whole number; a version string such as "3.15.2" is one token, not "3.15".
NUM_RE = re.compile(r"(?<![\w.])(\d+(?:[.,]\d+)*)(?![\w]|[.,]\d)")
# An item count: a number, up to four words, then a plural head noun ("10 Best Podcast Hosting
# Platforms") or a head that has no plural ("25 Email Marketing Software Picks" stops at "Software").
# Words that end in s but are not plurals, and time units ("in 30 days"), are not item counts.
_NOT_A_HEAD = (r"(?!(?:is|was|has|its|this|does|us|as|vs|plus|less|across|perhaps|always|news|series|"
               r"seconds|minutes|hours|days|weeks|months|years|percent|times)\b)")
UNCOUNTABLE_HEADS = ("software", "hardware", "gear", "equipment", "merch", "swag", "content")
COUNT_RE = re.compile(r"(?<!\d)(\d{1,3})\s+(?:[a-z][\w'-]*\s+){0,4}?" + _NOT_A_HEAD
                      + r"([a-z][\w'-]*s|" + "|".join(UNCOUNTABLE_HEADS) + r")\b", re.I)
# A bracketed phrase. Empty pairs and a "(" glued to a word, as in "CSS random() Function", are code, not brackets.
BRACKET_RE = re.compile(r"(?<!\w)\[[^\]]+\]|(?<!\w)\([^)]+\)")
# A dated update statement ("Updated March 2026", "Last reviewed: 2026"). The bare words "latest" or
# "current" are on most pages ("subscribe for the latest news") and say nothing about the page's date.
UPDATED_RE = re.compile(r"\b(?:updated|last updated|reviewed|refreshed)\b[^.\n]{0,40}?(?<!\d)(20\d\d)(?!\d)", re.I)
# Words a site name is never made of only, so a guessed brand cannot be "Review" or "2026".
COMMON_TITLE_WORDS = {"review", "reviews", "guide", "guides", "best", "top", "blog", "news", "home", "how", "tips",
                      "tutorial", "list", "page", "pricing", "vs", "comparison", "update", "updated", "new"}
# Words the plural folding must leave alone ("news" is not the plural of "new").
NOFOLD = {"news", "series", "species", "analysis", "analyses", "always", "perhaps", "its", "yes", "bus", "gas",
          "lens", "thus", "whereas", "chaos", "canvas", "atlas", "alias", "bias", "basis", "crisis"}


class Fail(Exception):
    """Expected failure: shown as one plain line."""


# --------------------------------------------------------------------------------------------- text
def fold(w: str) -> str:
    """Fold simple English plurals so 'tools' matches 'tool'. No other stemming."""
    if w in NOFOLD:
        return w
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 4 and w.endswith("es") and w[-3] in "sxz" or w.endswith(("ches", "shes")):
        return w[:-2]
    if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
        return w[:-1]
    return w


_BRAND_RE_CACHE: dict = {}


def brand_re(b: str):
    """The brand as a whole word or phrase: 'Ace' matches 'Ace' but not the 'ace' in 'Workspace'."""
    rx = _BRAND_RE_CACHE.get(b)
    if rx is None:
        rx = _BRAND_RE_CACHE[b] = re.compile(r"(?<!\w)" + re.escape(b.strip()) + r"(?!\w)", re.I)
    return rx


def strip_brand(text: str, brands: list) -> str:
    out = text or ""
    for b in brands:
        if b and b.strip():
            out = brand_re(b).sub(" ", out)
    return out


def ctoks(text: str, brands=()) -> list:
    return [fold(w) for w in T.content_words(strip_brand(text, list(brands)))]


def norm(text: str) -> str:
    return " ".join(T.words(text))


def coverage(haystack: str, phrase: str) -> float:
    need = set(ctoks(phrase)) or {fold(w) for w in T.words(phrase)}
    if not need:
        return 0.0
    have = {fold(w) for w in T.words(haystack)}
    return len(need & have) / len(need)


def script_of(text: str):
    c = Counter()
    for ch in text or "":
        if not ch.isalpha():
            continue
        try:
            name = unicodedata.name(ch).split()[0]
        except ValueError:
            continue
        if name in ("CJK", "HIRAGANA", "KATAKANA", "HALFWIDTH", "FULLWIDTH"):
            name = "CJK"
        c[name] += 1
    return c.most_common(1)[0][0] if c else None


def is_home(url: str) -> bool:
    parts = urllib.parse.urlsplit(url or "")
    return "://" in (url or "") and parts.path.strip("/") == "" and not parts.query


def phrase_start(haystack: str, phrase: str):
    toks = T.words(phrase)
    if not toks:
        return None
    m = re.search(r"\b" + r"[\s\-]+".join(re.escape(t) for t in toks) + r"\b", haystack or "", re.I)
    return m.start() if m else None


# --------------------------------------------------------------------------------------------- inputs
def die(msg: str):
    raise Fail(msg)


def _read_text(path: str, what: str) -> str:
    """Read a text file the way spreadsheets save them: UTF-8 (with or without BOM), UTF-16 with a
    BOM ("Unicode text" from Excel), or a legacy Windows encoding. A binary file is refused."""
    if not os.path.exists(path):
        die(f"{what.capitalize()} file not found: {path}")
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError as e:
        die(f"Could not read the {what} file {path}: {e.strerror or e}.")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            text = data.decode("utf-16")
        except UnicodeError:
            die(f"The {what} file {path} says it is UTF-16 text but cannot be read as such. Save it again as CSV UTF-8.")
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeError:
            text = data.decode("cp1252", errors="replace")
    sample = text[:4096]
    odd = sum(1 for ch in sample if ord(ch) < 32 and ch not in "\t\r\n") + sample.count("\ufffd")
    if "\x00" in sample or (sample and odd / len(sample) > 0.01):
        die(f"The {what} file {path} does not look like a text or CSV file. Export it as CSV and try again.")
    if not text.strip():
        die(f"The {what} file {path} is empty.")
    return text


def _delimiter(text: str) -> str:
    """Comma, semicolon (European Excel) or tab, judged from the header line outside quotes."""
    header = re.sub(r'"[^"]*"', "", text.lstrip().splitlines()[0] if text.strip() else "")
    counts = {d: header.count(d) for d in (",", ";", "\t")}
    best = max(counts, key=lambda d: (counts[d], d == ","))
    return best if counts[best] else ","


def _read_csv(path: str, what: str, joinable=()) -> list:
    """Rows as dicts with lower-case keys. A row with more fields than the header is usually a title
    with an unquoted comma: when the header's last column is one of `joinable` (a text column such as
    title or keyword), the extra fields are joined back into it with ', '; otherwise one plain line."""
    text = _read_text(path, what)
    try:
        reader = csv.DictReader(io.StringIO(text), delimiter=_delimiter(text))
        fields = [(f or "").strip().lower() for f in (reader.fieldnames or [])]
        raw_rows = list(reader)
    except csv.Error as e:
        die(f"The {what} file {path} is not a CSV this script can read ({e}). Export it as CSV and try again.")
    if not raw_rows:
        die(f"The {what} file {path} has a header but no rows.")
    last = fields[-1] if fields else ""
    rows = []
    for n, r in enumerate(raw_rows, 2):
        extra = r.pop(None, None)
        clean = {(k or "").strip().lower(): (v or "").strip() for k, v in r.items()}
        if extra:
            if last in joinable:
                clean[last] = ", ".join([clean.get(last, "")] + [str(x).strip() for x in extra]).strip(", ")
            else:
                die(f"Row {n} of {path} has more columns than the header. Put titles that contain commas in "
                    "double quotes.")
        rows.append(clean)
    return rows


def load_headlines(path: str) -> tuple:
    """Return (pages, meta). Each page is a dict with known fields; unknown fields are None."""
    raw = _read_text(path, "headlines")
    meta = {"source": "crawl"}
    not_ours = f"{path} is JSON but not a headlines file from collect_headlines.py."
    if raw.lstrip().startswith(("{", "[")):
        try:
            data = json.loads(raw)
        except ValueError as e:
            if raw.lstrip().startswith("{"):
                die(f"{path} is not valid JSON: {e}")
            data = None
        if data is not None or raw.lstrip().startswith("{"):
            if not isinstance(data, dict) or not isinstance(data.get("pages", []), list) or \
                    not all(isinstance(p, dict) for p in data.get("pages", [])):
                die(not_ours)
            pages = []
            for p in data.get("pages", []):
                pages.append({
                    "url": str(p.get("final_url") or p.get("url") or ""), "title": str(p.get("title") or ""),
                    "h1s": [str(h) for h in p["h1s"]] if isinstance(p.get("h1s"), list) else None,
                    "h2_count": p.get("h2_count"), "h2_texts": p.get("h2_texts") or [],
                    "list_counts": p.get("list_counts"), "ordered_list_counts": p.get("ordered_list_counts") or [],
                    "body": p.get("body_lang_text"), "lang_attr": p.get("lang_attr", ""),
                    "indexable": p.get("indexable", True), "depth": p.get("depth"),
                    "schema_types": p.get("schema_types") or [],
                })
            if not pages:
                die(f"{path} has no pages in it.")
            skipped = data.get("skipped", [])
            meta.update(site=data.get("site", ""), cap_skipped=data.get("cap_skipped", 0),
                        skipped=len(skipped) if isinstance(skipped, list) else 0)
            return pages, meta
    meta["source"] = "pasted"
    if path.lower().endswith(".txt"):
        lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        return [_pasted(i, "", ln, None) for i, ln in enumerate(lines, 1)], meta
    rows = _read_csv(path, "headlines", joinable=("title",))
    if "title" not in rows[0]:
        die(f"The pasted file {path} needs a 'title' column (optional: url, h1).")
    has_h1 = "h1" in rows[0]
    return [_pasted(i, r.get("url", ""), r.get("title", ""), [r["h1"]] if has_h1 and r.get("h1") else ([] if has_h1 else None))
            for i, r in enumerate(rows, 1)], meta


def _pasted(i, url, title, h1s):
    return {"url": url or f"row-{i}", "title": title, "h1s": h1s, "h2_count": None, "h2_texts": [],
            "list_counts": None, "ordered_list_counts": [], "body": None, "lang_attr": "",
            "indexable": True, "depth": None, "schema_types": [], "pasted": True}


def _looks_like_url(v) -> bool:
    v = str(v or "").strip()
    return v.startswith(("http://", "https://", "/"))


def load_gsc(path: str, gsc_page: str = None) -> tuple:
    """Return (rows, kind) where kind is 'query_page', 'page_only' or 'query_only'."""
    try:
        rows = read_rows(path)
    except GscError as e:
        die(str(e))
    except (ValueError, TypeError, AttributeError):
        die(f"{path} is not a Search Console file this script can read. Save the rows as CSV with "
            "seokit.gsc.write_rows (columns query,page,clicks,impressions,ctr,position) and try again.")
    cols = set().union(*[r.keys() for r in rows[:50]])
    # A JSON file whose rows were pulled with dimensions [page, query] arrives with the two swapped
    # (the reader assumes query first). Put them back when every "query" looks like a URL or path.
    sample = [r for r in rows[:50] if r.get("query") and r.get("page")]
    if sample and all(_looks_like_url(r["query"]) and not _looks_like_url(r["page"]) for r in sample):
        for r in rows:
            r["query"], r["page"] = r.get("page", ""), r.get("query", "")
        print("score_headlines: the Search Console file had page and query swapped; read them the right way round.",
              file=sys.stderr)
    if "impressions" not in cols:
        die("The Search Console file has no impressions column. Export with Impressions included.")
    if gsc_page:
        for r in rows:
            r["page"] = gsc_page
        cols.add("page")
    if "query" not in cols and "page" not in cols:
        die("The Search Console file needs a query column, a page column, or both.")
    kind = "query_page" if {"query", "page"} <= cols else ("page_only" if "page" in cols else "query_only")
    return rows, kind


def fill_hosts(rows: list, pages: list, meta: dict):
    """Some exports give pages as paths ("/blog/post/"). Join them to the crawled site's host."""
    if not any(str(r.get("page", "")).startswith("/") for r in rows):
        return
    base = meta.get("site") or next((p["url"] for p in pages if "://" in p.get("url", "")), "")
    if "://" not in base:
        die("The Search Console file lists pages as paths (/blog/post/) and the headlines have no full URLs "
            "to take the site address from. Export full URLs, or add them to the page column.")
    parts = urllib.parse.urlsplit(base)
    for r in rows:
        if str(r.get("page", "")).startswith("/"):
            r["page"] = f"{parts.scheme}://{parts.netloc}{r['page']}"


def load_map(path: str, col: str, what: str) -> dict:
    rows = _read_csv(path, what, joinable=(col,))
    if "url" not in rows[0] or col not in rows[0]:
        die(f"The {what} file {path} needs columns url,{col}.")
    return {join_key(r["url"]): r[col] for r in rows if r.get("url") and r.get(col)}


def parse_today(s):
    if not s:
        return _dt.date.today()
    try:
        return _dt.date.fromisoformat(s)
    except ValueError:
        die(f"--today must look like 2026-12-03, not {s!r}.")


# --------------------------------------------------------------------------------------------- brand
MIN_TITLES_FOR_BRAND_GUESS = 10


def _could_be_brand(seg: str) -> bool:
    """A segment made only of stopwords, years, numbers or common title words ("Review", "2026",
    "Best Tools") is a shared title pattern, not a site name."""
    toks = T.words(seg)
    return bool(toks) and not all(w in T.STOPWORDS or w in COMMON_TITLE_WORDS or w.isdigit() for w in toks)


def guess_brand(titles: list):
    titles = [t for t in titles if t]
    if len(titles) < MIN_TITLES_FOR_BRAND_GUESS:
        return None
    c = Counter()
    for t in titles:
        segs = [s.strip() for s in SEP_SPLIT.split(t) if s.strip()]
        if len(segs) < 2:
            continue
        for s in {segs[0], segs[-1]}:
            c[s.lower()] += 1
    for seg, n in c.most_common():
        if n / len(titles) < 0.5:
            break
        if len(seg) > 40 or not _could_be_brand(seg):
            continue
        for t in titles:
            m = brand_re(seg).search(t)
            if m:
                return m.group(0)
    return None


# --------------------------------------------------------------------------------------------- checks
class Result:
    def __init__(self):
        self.fails, self.warns, self.info, self.details = [], [], [], {}

    def add(self, level: str, rid: str, **detail):
        bucket = {"fail": self.fails, "warn": self.warns, "info": self.info}[level]
        if rid not in bucket:
            bucket.append(rid)
        self.details.setdefault(rid, {}).update(detail, level=self._worst(rid, level))

    def _worst(self, rid, level):
        order = {"info": 0, "warn": 1, "fail": 2}
        prev = self.details.get(rid, {}).get("level", "info")
        return level if order[level] >= order[prev] else prev

    def finalise(self):
        # a rule appears once, at its worst level
        self.warns = [r for r in self.warns if r not in self.fails]
        self.info = [r for r in self.info if r not in self.fails and r not in self.warns]
        key = lambda r: int(r[1:])  # noqa: E731
        self.fails.sort(key=key); self.warns.sort(key=key); self.info.sort(key=key)


def check_page(p: dict, brands: list, keyword, today: _dt.date, site_host: str = "") -> Result:
    """Per-page rules R01, R02, R04-R13, R17-R21 (R14-R16 and R03 need more context)."""
    r = Result()
    title = (p.get("title") or "").strip()
    h1s = p.get("h1s")
    h1 = (h1s[0] if h1s else "") or ""
    body = p.get("body")
    indexable = p.get("indexable", True)

    # R01 missing title
    if not title:
        if indexable:
            r.add("fail", "R01", note="no title")
        return r
    nob = strip_brand(title, brands).strip(" " + SEP_CHARS)
    chars, px = len(title), title_px(title)
    r.details["_metrics"] = {"chars": chars, "px": px}

    # R02 generic label
    generic = False
    host = site_host or (urllib.parse.urlsplit(p["url"]).netloc.lower().removeprefix("www.") if "://" in p.get("url", "") else "")
    low = nob.lower().strip()
    if low in GENERIC or title.lower().strip() in GENERIC or (host and low in (host, host.split(".")[0])):
        r.add("fail", "R02", label=title)
        generic = True

    # R04 H1 count
    if h1s is not None:
        if len(h1s) == 0:
            r.add("fail", "R04", h1_count=0)
        elif len(h1s) > 1:
            # Google says several H1s do not hurt ranking, so this is a clarity warning, not a fail.
            r.add("warn", "R04", h1_count=len(h1s))
        elif not h1.strip():
            r.add("fail", "R04", h1_count=1, note="empty H1")

    # R05 title vs H1 overlap
    if h1:
        tt, hh = set(ctoks(title, brands)), set(ctoks(h1, brands))
        if tt and hh:
            ov = round(len(tt & hh) / min(len(tt), len(hh)), 2)
            if ov < 0.6:
                r.add("fail", "R05", overlap=ov, heuristic=True)
            elif ov < 0.8 and keyword:
                in_t, in_h = T.contains_phrase(title, keyword), T.contains_phrase(h1, keyword)
                if in_t != in_h:
                    r.add("warn", "R05", overlap=ov, keyword_only_in="title" if in_t else "h1", heuristic=True)

    # R06 length (characters and pixels)
    lvl_c = "fail" if chars > 70 else "warn" if chars > 60 else None
    lvl_p = "fail" if px > 700 else "warn" if px > 600 else None
    worst = "fail" if "fail" in (lvl_c, lvl_p) else "warn" if "warn" in (lvl_c, lvl_p) else None
    if worst:
        r.add(worst, "R06", chars=chars, px=px)

    # R07 very short (pixels too, so a compact CJK title is not called short)
    if chars < 20 and px < 200:
        r.add("warn", "R07", chars=chars)

    # R08 stuffing
    cw = [fold(w) for w in T.content_words(nob)]
    rep = [w for w, n in Counter(cw).items() if n >= 3]
    if rep:
        r.add("fail", "R08", repeated=sorted(rep))
    toks = T.words(nob)
    for n in (3, 2):
        grams = [g for g in T.ngrams(toks, n) if g.split()[0] not in T.STOPWORDS and g.split()[-1] not in T.STOPWORDS]
        for g, k in sorted(Counter(grams).items()):
            if k >= 3:
                r.add("fail", "R08", phrase=g, times=k)
            elif k == 2:
                r.add("warn", "R08", phrase=g, times=k)
    segs = [s.strip() for s in re.split(r"[,|]", nob) if s.strip()]
    if len(segs) >= 3 and all(len(T.words(s)) <= 4 for s in segs):
        seg_words = [set(fold(w) for w in T.content_words(s)) for s in segs]
        shared = any(seg_words[i] & seg_words[j] for i in range(len(segs)) for j in range(i + 1, len(segs)))
        if shared:
            r.add("fail", "R08", variant_list=segs)

    # R09 half-empty: Google's example is a title that is only a separator plus the site name.
    if not T.words(nob):
        r.add("fail", "R09", note="only the brand and separators")
    elif title[0] in SEP_CHARS or title[-1] in SEP_CHARS:
        r.add("warn", "R09", note="starts or ends with a separator")
    elif len(T.words(nob)) < 2 and script_of(nob) in (None, "LATIN") and not generic:
        # "Pricing | Acme": thin, but a label Google can still use. Our heuristic, so a warning;
        # a generic label ("Home | Acme") is already a rule 2 fail and is not counted twice.
        r.add("warn", "R09", note="one word besides the brand", heuristic=True)

    # R10 brand
    for b in brands:
        if not (b and b.strip()):
            continue
        n = len(brand_re(b).findall(title))
        if n == 0:
            continue
        if n > 1:
            r.add("fail", "R10", brand=b, times=n)
        stripped = title.strip(" " + SEP_CHARS)
        spans = [m.span() for m in brand_re(b).finditer(stripped)]
        if not any(a == 0 or e == len(stripped) for a, e in spans):
            r.add("warn", "R10", brand=b, note="brand in the middle")
        # Brand share: only when the brand outweighs the description. A home page leads with its
        # brand by design, so it is exempt.
        if len(b) / max(1, chars) > 0.4 and len(T.words(nob)) >= 1 and not is_home(p.get("url", "")):
            r.add("warn", "R10", brand=b, share=round(len(b) / chars, 2))

    # R11 years
    t_years = set(YEAR_RE.findall(title))
    h_years = set(YEAR_RE.findall(h1)) if h1 else set()
    if h1s is not None and h1:
        for y in sorted(t_years - h_years):
            r.add("warn", "R11", year=y, note="year in the title but not the H1")
        for y in sorted(h_years - t_years):
            r.add("info", "R11", year=y, note="year only in the H1")
    ctx = " ".join([h1, body or ""])
    updated = [int(m.group(1)) for m in UPDATED_RE.finditer(ctx) if int(m.group(1)) <= today.year]
    near_top = " ".join([h1, (body or "")[:300]])
    for y in sorted(t_years):
        newer = [u for u in updated if u > int(y)]
        if newer:
            r.add("fail", "R11", year=y, updated=max(newer),
                  note=f"title names {y} on a page that says it was updated in {max(newer)}")
        elif int(y) < today.year and str(today.year) in YEAR_RE.findall(near_top):
            r.add("warn", "R11", year=y, note=f"title names {y}; the H1 or top of the page shows {today.year}")

    # R12 item count vs page structure
    m = None
    for mm in COUNT_RE.finditer(title):
        if 3 <= int(mm.group(1)) <= 100:
            m = mm
            break
    if m and (p.get("list_counts") is not None or p.get("h2_count") is not None):
        n = int(m.group(1))
        cands = [c for c in (p.get("list_counts") or []) + [p.get("h2_count") or 0] if c]
        if cands:
            best = min(cands, key=lambda c: (abs(c - n), -c))
            if abs(best - n) / n > 0.2:
                r.add("warn", "R12", claimed=n, closest_on_page=best, heuristic=True)
        else:
            r.add("warn", "R12", claimed=n, closest_on_page=0, heuristic=True)

    # R13 script
    if body:
        ts, bs = script_of(title), script_of(body)
        if ts and bs and ts != bs:
            r.add("fail", "R13", title_script=ts, body_script=bs, lang_attr=p.get("lang_attr", ""))

    # R17 front-loaded keyword
    if keyword:
        pos = phrase_start(title, keyword)
        if pos is None:
            r.add("warn", "R17", keyword=keyword, note="keyword not in the title")
        elif pos > 35:
            r.add("warn", "R17", keyword=keyword, starts_at=pos, heuristic=True)

    # R18 brackets
    br = BRACKET_RE.findall(title)
    if br:
        r.add("warn", "R18", brackets=br)
        if keyword:
            outside = BRACKET_RE.sub(" ", title)
            inside = " ".join(br)
            if coverage(outside, keyword) < 1 and coverage(inside, keyword) == 1:
                r.add("fail", "R18", keyword=keyword, note="keyword only inside brackets")

    # R19 separators
    seps = re.findall(r"\s[|\-–—•·]\s|:\s", title)
    if len(seps) > 1 or "|" in title:
        r.add("info", "R19", separators=len(seps), pipe="|" in title)

    # R20 numbers backed by the page
    nums = [x for x in NUM_RE.findall(nob) if not YEAR_RE.fullmatch(x)]  # brand part ignored
    if nums:
        if h1:
            missing = [x for x in nums if x not in NUM_RE.findall(h1)]
            if missing:
                r.add("warn", "R20", missing_from_h1=missing)
        if body is not None:
            on_page = set(NUM_RE.findall(body))  # body is the first 2,000 characters of main text
            on_page |= {str(c) for c in (p.get("list_counts") or [])}
            if p.get("h2_count"):
                on_page.add(str(p["h2_count"]))
            unbacked = [x for x in nums if x not in on_page]
            if unbacked:
                r.add("info", "R20", not_found_on_page=unbacked)

    # R21 page type vs title intent
    if body is not None:
        ptype = page_type(p, h1)
        intent = title_intent(title)
        if intent and ptype != "other" and intent != ptype:
            r.add("info", "R21", page_type_guess=ptype, title_intent=intent)
    return r


def page_type(p: dict, h1: str) -> str:
    url = (p.get("url") or "").lower()
    h1l = (h1 or "").lower()
    h2s = p.get("h2_texts") or []
    types = {t.lower() for t in p.get("schema_types") or []}
    if re.search(r"(\bvs\b|-vs-|\bversus\b)", url + " " + h1l):
        return "comparison"
    numbered_h2 = sum(1 for h in h2s if re.match(r"^\s*\d+[.):]?\s", h))
    how_to = "howto" in types or bool(re.search(r"\bhow to\b", h1l)) or \
        sum(1 for h in h2s if re.match(r"^\s*step\b", h, re.I)) >= 3
    if not how_to and (numbered_h2 >= 5 or any(c >= 5 for c in p.get("ordered_list_counts") or [])):
        return "list"
    if how_to:
        return "how-to"
    if "review" in types or re.search(r"\breview\b", url + " " + h1l):
        return "review"
    if "product" in types:
        return "product"
    return "other"


def title_intent(title: str):
    t = title.lower()
    if re.search(r"\b(vs\.?|versus|compared)\b", t):
        return "comparison"
    if re.search(r"\bhow to\b|\btutorial\b|\bstep[- ]by[- ]step\b", t):
        return "how-to"
    if re.search(r"\breview\b", t):
        return "review"
    if re.search(r"\b(best|top)\b", t) or COUNT_RE.search(title):
        return "list"
    return None


# --------------------------------------------------------------------------------------------- set-level
def duplicate_groups(pages: list, brands: list) -> list:
    items = [p for p in pages if p.get("indexable", True) and (p.get("title") or "").strip()]
    exact = defaultdict(list)
    for p in items:
        exact[norm(p["title"])].append(p)
    reps = sorted(exact)
    tok = {k: set(ctoks(k, brands)) for k in reps}
    parent = {k: k for k in reps}

    def find(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    if len(reps) > 2000:
        buckets = defaultdict(list)
        for k in reps:
            buckets[" ".join(k.split()[:3])].append(k)
        groups = buckets.values()
    else:
        groups = [reps]
    for g in groups:
        for i in range(len(g)):
            a = tok[g[i]]
            if not a:
                continue
            for j in range(i + 1, len(g)):
                b = tok[g[j]]
                if not b:
                    continue
                jac = len(a & b) / len(a | b)
                near = jac >= 0.9
                if not near and jac == 1.0:
                    near = difflib.SequenceMatcher(None, g[i], g[j]).ratio() >= 0.9
                if near:
                    parent[find(g[j])] = find(g[i])
    comps = defaultdict(list)
    for k in reps:
        comps[find(k)].append(k)
    out = []
    for keys in comps.values():
        urls = sorted(p["url"] for k in keys for p in exact[k])
        if len(urls) < 2:
            continue
        kind = "exact" if len(keys) == 1 else "near"
        title = exact[sorted(keys)[0]][0]["title"]
        out.append({"kind": kind, "title": title, "urls": urls})
    out.sort(key=lambda g: (-len(g["urls"]), g["title"]))
    return out


def template_groups(pages: list) -> list:
    items = [p for p in pages if p.get("indexable", True) and (p.get("title") or "").strip()]
    out = []
    for side in ("first", "last"):
        groups = defaultdict(list)
        for p in items:
            w = T.words(p["title"])
            if len(w) < 5:
                continue
            key = " ".join(w[:4] if side == "first" else w[-4:])
            groups[key].append(p)
        for key, ps in sorted(groups.items()):
            if len(ps) < 30:
                continue
            rest = []
            for p in ps:
                w = T.words(p["title"])
                w = w[4:] if side == "first" else w[:-4]
                rest.append(len([x for x in w if x not in T.STOPWORDS and not x.isdigit()]))
            med = statistics.median(rest)
            if med < 3:
                out.append({"shared": side, "words": key, "pages": len(ps), "median_unique_words": med,
                            "urls": sorted(p["url"] for p in ps)})
    return out


# --------------------------------------------------------------------------------------------- Search Console
def gsc_by_page(rows: list, kind: str) -> dict:
    by = defaultdict(lambda: {"impressions": 0.0, "clicks": 0.0, "pos_w": 0.0, "queries": [], "raw_page": ""})
    if kind == "query_only":
        return {}
    for r in rows:
        k = join_key(r.get("page", ""))
        if not k:
            continue
        d = by[k]
        d["raw_page"] = d["raw_page"] or r.get("page", "")
        imp = r.get("impressions", 0.0)
        d["impressions"] += imp
        d["clicks"] += r.get("clicks", 0.0)
        d["pos_w"] += r.get("position", 0.0) * imp
        if kind == "query_page" and r.get("query"):
            d["queries"].append({"query": r["query"], "impressions": imp, "clicks": r.get("clicks", 0.0),
                                 "position": r.get("position", 0.0)})
    for d in by.values():
        d["position"] = round(d["pos_w"] / d["impressions"], 1) if d["impressions"] else None
        d["queries"].sort(key=lambda q: (-q["impressions"], -q["clicks"], q["query"]))
    return by


OPERATOR_RE = re.compile(r"\b(site|inurl|intitle|allintitle|allinurl|cache|related):", re.I)


def branded(q: str, brands: list) -> bool:
    """Brand searches and search-operator lookups ("site:example.com", usually the owner checking the
    index) say nothing about what the page should be titled, so they are skipped like brand queries."""
    if OPERATOR_RE.search(q.lower()):
        return True
    qtoks = T.words(q)
    for b in brands:
        if not (b and b.strip()):
            continue
        if brand_re(b).search(q):
            return True
        # "acmewidget co" or "hub spot" for a brand written another way. Only for brands long
        # enough not to collide with ordinary words, and only on whole words of the query.
        btoks = T.words(b)
        squashed = "".join(btoks)
        if len(squashed) >= 5 or len(btoks) > 1:
            for i in range(len(qtoks)):
                run = ""
                for w in qtoks[i:]:
                    run += w
                    if run == squashed:
                        return True
                    if len(run) >= len(squashed):
                        break
    return False


def check_queries(r: Result, p: dict, g: dict, brands: list):
    title = p.get("title") or ""
    h1s = p.get("h1s")
    h1 = (h1s[0] if h1s else "") or ""
    qs = [q for q in g["queries"] if not branded(q["query"], brands)]
    if not qs:
        return None
    top = qs[0]["query"]

    def test(rid, text):
        if T.contains_phrase(text, top):
            return
        cov = round(coverage(text, top), 2)
        if cov == 1.0:
            r.add("warn", rid, top_query=top, coverage=cov, note="all words present, different order")
        elif cov >= 0.5:
            r.add("warn", rid, top_query=top, coverage=cov, note="partly", heuristic=True)
        else:
            r.add("fail", rid, top_query=top, coverage=cov)

    test("R14", title)
    if h1s is not None and h1:
        test("R15", h1)
    total = g["impressions"] or 1
    words_have = set(ctoks(title + " " + h1, brands))
    squashed_have = "".join(T.words(title + " " + h1))
    ignored = []
    for i, q in enumerate(qs):
        if q["impressions"] < 10:
            continue
        if i < 5 or q["impressions"] / total >= 0.2:
            # "air table" is not ignored by a title that says "Airtable"
            if not (set(ctoks(q["query"])) & words_have) and "".join(T.words(q["query"])) not in squashed_have:
                ignored.append({"url": p["url"], "query": q["query"], "impressions": int(q["impressions"]),
                                "position": round(q["position"], 1)})
    if ignored:
        r.add("info", "R16", ignored=[q["query"] for q in ignored])
    return top, ignored


# --------------------------------------------------------------------------------------------- main scoring
def score(pages: list, meta: dict = None, gsc=None, keywords: dict = None, brands: list = None,
          shown: dict = None, candidates: list = None, min_impressions: int = 100,
          today: _dt.date = None, window_note: str = "") -> dict:
    meta = meta or {}
    today = today or _dt.date.today()
    keywords = keywords or {}
    brand_guessed = None
    if not brands:
        brand_guessed = guess_brand([p.get("title", "") for p in pages])
        brands = [brand_guessed] if brand_guessed else []
    gsc_rows, gsc_kind = gsc if gsc else ([], None)
    by_page = gsc_by_page(gsc_rows, gsc_kind) if gsc_kind else {}
    has_pages_gsc = bool(by_page)
    site_host = urllib.parse.urlsplit(meta.get("site", "")).netloc.lower().removeprefix("www.")

    dups = duplicate_groups(pages, brands)
    dup_of = {}
    for i, gr in enumerate(dups):
        for u in gr["urls"]:
            dup_of[u] = gr
    tmpl = template_groups(pages)
    tmpl_of = {}
    for gr in tmpl:
        for u in gr["urls"]:
            tmpl_of.setdefault(u, gr)

    out_pages, ignored_all = [], []
    matched_gsc = set()
    for p in pages:
        k = join_key(p["url"]) if not p.get("pasted") or "://" in p["url"] or "." in p["url"] else p["url"]
        g = by_page.get(k)
        if g:
            matched_gsc.add(k)
        top_query = None
        if g:
            qs = [q for q in g["queries"] if not branded(q["query"], brands)]
            top_query = qs[0]["query"] if qs else None
        kw = keywords.get(k) or top_query
        r = check_page(p, brands, kw, today, site_host)
        if p["url"] in dup_of:
            gr = dup_of[p["url"]]
            r.add("fail", "R03", kind=gr["kind"], others=len(gr["urls"]) - 1)
        if p["url"] in tmpl_of:
            gr = tmpl_of[p["url"]]
            r.add("warn", "R09", template=gr["words"], pages_sharing=gr["pages"], heuristic=True)
        impressions = int(g["impressions"]) if g else None
        skipped = None
        if (p.get("title") or "").strip() and p.get("indexable", True):
            if g and g["queries"]:
                if g["impressions"] >= min_impressions:
                    res = check_queries(r, p, g, brands)
                    if res:
                        ignored_all.extend(res[1])
                else:
                    skipped = f"under {min_impressions} impressions"
            elif not gsc_kind and keywords.get(k):
                # no Search Console: run R14/R15 against the user's own keyword
                kwv = keywords[k]
                fake = {"queries": [{"query": kwv, "impressions": 0, "clicks": 0, "position": 0}], "impressions": 1}
                check_queries(r, p, fake, [])  # 0 impressions, so R16 never fires here
        r.finalise()
        metrics = r.details.pop("_metrics", {"chars": len(p.get("title") or ""), "px": title_px(p.get("title") or "")})
        rec = {
            "url": p["url"], "title": p.get("title") or "", "h1": (p.get("h1s") or [""])[0] if p.get("h1s") else "",
            "chars": metrics["chars"], "px": metrics["px"], "impressions": impressions,
            "top_query": top_query, "position": g["position"] if g else None,
            "depth": p.get("depth"), "indexable": p.get("indexable", True),
            "fails": r.fails, "warns": r.warns, "info": r.info, "details": r.details,
        }
        if skipped:
            rec["skipped"] = skipped
        if rec["position"] is not None and rec["position"] <= 10 and impressions:
            rec["tags"] = ["near_top"]
        out_pages.append(rec)

    # tiers and order. Pages kept out of search on purpose (noindex, or a canonical pointing to another
    # URL) never show their title in Google, so they get no fixes.
    for rec in out_pages:
        if not rec["indexable"]:
            rec["tier"] = "excluded"
            rec["fails"], rec["warns"], rec["info"], rec["details"] = [], [], [], {}
            rec.pop("tags", None)
            continue
        bad = rec["fails"] or rec["warns"]
        imp = rec["impressions"] or 0
        if not bad:
            rec["tier"] = "ok"
        elif has_pages_gsc and imp >= min_impressions:
            rec["tier"] = "A" if rec["fails"] else "B"
        else:
            rec["tier"] = "C"
    tier_rank = {"A": 0, "B": 1, "C": 2, "ok": 3, "excluded": 4}
    if has_pages_gsc:
        key = lambda r: (tier_rank[r["tier"]], -(r["impressions"] or 0), -len(r["fails"]), -len(r["warns"]),  # noqa: E731
                         r["position"] if r["position"] is not None else 999, r["url"])
        ranking_note = "Ranked by Search Console impressions, then failed rules, then position."
    else:
        key = lambda r: (tier_rank[r["tier"]], -len(r["fails"]), -len(r["warns"]),  # noqa: E731
                         r["depth"] if r["depth"] is not None else 99, r["url"])
        ranking_note = ("No Search Console data: sorted by failed rules, then warnings, then closeness to the "
                        "home page. This is not a ranking by traffic upside.")
    out_pages.sort(key=key)

    # Queries-only file: rule 16 site-wide
    if gsc_kind == "query_only":
        all_words = set()
        for p in pages:
            all_words |= set(ctoks((p.get("title") or "") + " " + " ".join(p.get("h1s") or []), brands))
        qs = sorted((q for q in gsc_rows if q.get("query") and not branded(q["query"], brands)
                     and q.get("impressions", 0) >= 10), key=lambda q: (-q["impressions"], q["query"]))
        for q in qs[:50]:
            if not (set(ctoks(q["query"])) & all_words):
                ignored_all.append({"url": "", "query": q["query"], "impressions": int(q["impressions"]),
                                    "position": round(q.get("position", 0.0), 1)})
    ignored_all.sort(key=lambda q: (-q["impressions"], q["url"], q["query"]))

    # not checked: plain sentences, ready to show the user as they are
    nc = []
    pasted = meta.get("source") == "pasted"
    excluded = sum(1 for r in out_pages if r["tier"] == "excluded")
    if excluded:
        nc.append(f"{excluded} pages are noindex or canonicalised elsewhere, so their titles do not show in search.")
    if not gsc_kind:
        nc.append("Whether titles and H1s use the searches people really make, and an order of work by traffic: "
                  "no Search Console file." if not keywords else
                  "Searches the headlines ignore, and an order of work by traffic: no Search Console file "
                  "(titles and H1s were checked against your own keywords).")
    elif gsc_kind == "page_only":
        nc.append("Whether titles and H1s use the searches people really make: the Search Console file has pages "
                  "but no searches.")
    elif gsc_kind == "query_only":
        nc.append("Whether each page's title and H1 use its own top search: the Search Console file has searches "
                  "but no pages, so they cannot be paired (big searches were checked against the whole site).")
    if pasted and all(p.get("h1s") is None for p in pages):
        nc.append("Anything about H1s (missing, several, or disagreeing with the title): no H1 column.")
    if pasted:
        nc.append("Item counts against the page, page language and page type, and dates on the page: "
                  "no page body (give URLs to fetch instead).")
    if not keywords and not gsc_kind:
        nc.append("Where the main keyword sits in the title: no keyword list or Search Console file.")
    if shown is None:
        nc.append("How often Google rewrote your titles: nobody listed the titles Google showed.")
    nc.append("Whether each title is truly descriptive, whether the page delivers what the title promises, and "
              "whether an ignored search belongs on the page: those are read by hand, not by the script.")

    url_mismatch = {"gsc_only": [], "crawl_only": []}
    if has_pages_gsc:
        url_mismatch["gsc_only"] = [by_page[k]["raw_page"] for k in sorted(by_page, key=lambda k: (-by_page[k]["impressions"], k))
                                    if k not in matched_gsc]
        url_mismatch["crawl_only"] = sorted(r["url"] for r in out_pages if r["impressions"] is None)

    findings = {
        "summary": {
            "pages": len(pages),
            "checked": sum(1 for r in out_pages if r["indexable"]),
            "tier_a": sum(1 for r in out_pages if r["tier"] == "A"),
            "tier_b": sum(1 for r in out_pages if r["tier"] == "B"),
            "tier_c": sum(1 for r in out_pages if r["tier"] == "C"),
            "ok": sum(1 for r in out_pages if r["tier"] == "ok"),
            "excluded": excluded,
            "duplicate_groups": len(dups),
            "template_groups": len(tmpl),
            "queries_ignored": len(ignored_all),
            "not_checked": nc,
            "brand": brands,
            "brand_guessed": bool(brand_guessed),
            "ranking_note": ranking_note,
            "window": window_note,
            "min_impressions": min_impressions,
            "skipped_pages": meta.get("skipped", 0),
            "cap_skipped": meta.get("cap_skipped", 0),
        },
        "pages": out_pages,
        "duplicate_groups": dups,
        "template_groups": [{k: v for k, v in g.items()} for g in tmpl],
        "ignored_queries": ignored_all,
        "url_mismatch": url_mismatch,
    }
    if gsc_kind == "query_page":
        findings["summary"]["gsc_note"] = ("Search Console leaves out rare (anonymised) queries, so a page's "
                                           "query rows can add up to less than its real total.")
    if shown is not None:
        findings["rewrites"] = rewrites(out_pages, shown, brands)
    if candidates is not None:
        findings["candidates"] = rescore_candidates(pages, candidates, brands, keywords, by_page, today, site_host)
    return findings


def rewrites(out_pages: list, shown: dict, brands: list) -> dict:
    res = []
    compared = 0
    for rec in out_pages:
        s = shown.get(join_key(rec["url"]))
        if s is None:
            continue
        compared += 1
        a, b = norm(strip_brand(rec["title"], brands)), norm(strip_brand(s, brands))
        if a != b:
            failed = [x for x in rec["fails"] + rec["warns"] if 3 <= int(x[1:]) <= 13]
            res.append({"url": rec["url"], "title": rec["title"], "shown_title": s, "failed_rules": sorted(failed)})
    return {"count": len(res), "compared": compared,
            "rate": round(len(res) / compared, 3) if compared else None,
            "benchmarks": {"ahrefs_2021": 0.334, "zyppy_2022": 0.616}, "pages": res}


def rescore_candidates(pages, candidates, brands, keywords, by_page, today, site_host):
    index = {join_key(p["url"]): p for p in pages}
    out = []
    unmatched = 0
    for c in candidates:
        k = join_key(c["url"])
        p = index.get(k)
        if p is None:
            # One typo should not lose every other re-check.
            unmatched += 1
            nt = c.get("new_title", "")
            out.append({"url": c["url"], "new_title": nt, "new_h1": c.get("new_h1", ""), "chars": len(nt),
                        "px": title_px(nt), "accepted": False, "blocking": [],
                        "error": "no matching page in the headlines file"})
            continue
        g = by_page.get(k)
        qs = [q for q in (g["queries"] if g else []) if not branded(q["query"], brands)]
        kw = keywords.get(k) or (qs[0]["query"] if qs else None)
        new = dict(p)
        new["title"] = c.get("new_title") or p.get("title", "")
        if c.get("new_h1"):
            new["h1s"] = [c["new_h1"]]
        before = check_page(p, brands, kw, today, site_host)
        after = check_page(new, brands, kw, today, site_host)
        others = [q for q in pages if join_key(q["url"]) != k]
        if duplicate_groups(others + [new], brands) != duplicate_groups(others, brands):
            after.add("fail", "R03", note="duplicates another page's title")
        before.finalise(); after.finalise()
        bad = [x for x in after.fails if x in ACCEPT_FAIL_IDS] + [x for x in after.warns if x in ACCEPT_WARN_IDS]
        out.append({"url": p["url"], "new_title": new["title"], "new_h1": c.get("new_h1", ""),
                    "chars": len(new["title"]), "px": title_px(new["title"]),
                    "before": {"fails": before.fails, "warns": before.warns},
                    "after": {"fails": after.fails, "warns": after.warns},
                    "accepted": not bad, "blocking": sorted(set(bad), key=lambda x: int(x[1:]))})
    if unmatched:
        print(f"score_headlines: {unmatched} proposed rewrite(s) match no page in the headlines file; "
              "they are marked with an error and were not re-checked.", file=sys.stderr)
    return out


def write_csv(findings: dict, path: str):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["tier", "url", "impressions", "top_query", "fails", "warns", "title", "h1", "chars", "px"])
        for r in findings["pages"]:
            w.writerow([r["tier"], r["url"], "" if r["impressions"] is None else r["impressions"], r["top_query"] or "",
                        " ".join(r["fails"]), " ".join(r["warns"]), r["title"], r["h1"], r["chars"], r["px"]])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Check titles and H1s against the headline rules and rank fixes.")
    ap.add_argument("--headlines", required=True, help="headlines.json from collect_headlines.py, a CSV with a title column, or a .txt with one title per line")
    ap.add_argument("--gsc", help="Search Console CSV/JSON (query,page,clicks,impressions,ctr,position)")
    ap.add_argument("--gsc-page", help="page URL for a Search Console file that has no page column")
    ap.add_argument("--keywords", help="CSV url,keyword: your target keyword per page")
    ap.add_argument("--brand", action="append", help="brand / site name as it appears in titles (repeatable); guessed if absent")
    ap.add_argument("--shown", help="CSV url,shown_title: the title Google showed, checked by hand")
    ap.add_argument("--candidates", help="CSV url,new_title,new_h1: proposed rewrites to re-check")
    ap.add_argument("--window-note", default="", help='label for the Search Console date range, e.g. "last 90 days"')
    ap.add_argument("--min-impressions", type=int, default=100, help="impressions floor for Search Console rules (default 100)")
    ap.add_argument("--today", help="YYYY-MM-DD, for repeatable year checks (default: today)")
    ap.add_argument("--out", help="findings JSON (default stdout)")
    ap.add_argument("--csv", help="also write one row per page to this CSV")
    a = ap.parse_args(argv)
    try:
        today = parse_today(a.today)
        pages, meta = load_headlines(a.headlines)
        gsc = load_gsc(a.gsc, a.gsc_page) if a.gsc else None
        if gsc:
            fill_hosts(gsc[0], pages, meta)
        if gsc and gsc[1] == "query_only":
            print("score_headlines: this Search Console file has queries but no pages, so queries cannot be "
                  "paired with pages; checking the site's top queries against all titles instead.", file=sys.stderr)
        keywords = load_map(a.keywords, "keyword", "keywords") if a.keywords else None
        shown = load_map(a.shown, "shown_title", "shown-title") if a.shown else None
        cands = None
        if a.candidates:
            rows = _read_csv(a.candidates, "candidates", joinable=("new_title",))
            if "url" not in rows[0] or "new_title" not in rows[0]:
                die(f"The candidates file {a.candidates} needs columns url,new_title (optional new_h1).")
            cands = rows
        findings = score(pages, meta, gsc, keywords, a.brand, shown, cands, a.min_impressions, today, a.window_note)
    except Fail as e:
        print(f"score_headlines: {e}", file=sys.stderr)
        return 2
    if findings["summary"]["brand_guessed"]:
        print(f"score_headlines: guessed the brand as {findings['summary']['brand'][0]!r}; pass --brand to change it.",
              file=sys.stderr)
    text = json.dumps(findings, indent=2, ensure_ascii=False, sort_keys=False)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
        s = findings["summary"]
        print(f"{s['pages']} pages: {s['tier_a']} tier A, {s['tier_b']} tier B, {s['tier_c']} tier C, "
              f"{s['duplicate_groups']} duplicate groups -> {a.out}", file=sys.stderr)
    else:
        print(text)
    if a.csv:
        write_csv(findings, a.csv)
    return 0


if __name__ == "__main__":
    sys.exit(main())
