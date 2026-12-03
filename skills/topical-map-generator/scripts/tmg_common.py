#!/usr/bin/env python3
"""Helpers shared by the topical-map-generator scripts: light stemming, query normalising, intent
and page-type patterns, uncrawlable-link detection, reading a folder of Search Console exports,
and URL keys that ignore www and trailing-slash differences.

This file is not a command. Run crawl_site.py, cluster_queries.py, map_topics.py, audit_links.py,
compare_exports.py or seed_topics.py instead. Some of these helpers are candidates for
shared/seokit (see the skill's notes); they live here so the skill installs on its own.
"""
from __future__ import annotations

import argparse
import csv
from collections import Counter, defaultdict
import json
import math
import re
import sys
import urllib.parse
from html.parser import HTMLParser
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True  # no __pycache__ (with local paths inside) left in the skill folder
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from seokit import text as T  # noqa: E402
from seokit.gsc import read_rows, GscError  # noqa: E402,F401


# ---------------------------------------------------------------- errors and output
def fail(msg: str, code: int = 2) -> None:
    """Print one plain line to stderr and stop. Used for every expected failure."""
    print(msg.strip().splitlines()[0] if msg.strip() else "Something went wrong.", file=sys.stderr)
    raise SystemExit(code)


def warn(msg: str, quiet: bool = False) -> None:
    if not quiet:
        print("note: " + msg, file=sys.stderr)


def write_json(obj, out: str | None) -> None:
    data = json.dumps(obj, indent=2, ensure_ascii=False)
    if out:
        try:
            Path(out).write_text(data + "\n", encoding="utf-8")
        except OSError as e:
            fail(f"Could not write {out}: {e.strerror}")
    else:
        sys.stdout.write(data + "\n")


def load_json(path: str, what: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        fail(f"Could not find the {what} file: {path}")
    except OSError as e:
        fail(f"Could not open the {what} file {path}: {e.strerror}")
    except ValueError as e:
        fail(f"The {what} file {path} is not valid JSON ({e.msg} at line {e.lineno}).")
    if not isinstance(data, dict):
        fail(f"The {what} file {path} does not have the expected shape (a JSON object).")
    return data


# ---------------------------------------------------------------- words
def stem(word: str) -> str:
    """Light, deterministic suffix stripper so 'tools'/'tool' and 'setting'/'set' match."""
    w = word.lower()
    if len(w) <= 3 or not w.isalpha():
        return w
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    if w.endswith("sses"):
        w = w[:-2]
    elif w.endswith(("ches", "shes", "xes", "zes")):
        w = w[:-2]
    elif w.endswith("s") and not w.endswith(("ss", "us", "is")):
        w = w[:-1]
    if w.endswith("ing") and len(w) > 5:
        w = w[:-3]
    elif w.endswith("ed") and len(w) > 4:
        w = w[:-2]
    else:
        return w
    if len(w) > 2 and w[-1] == w[-2] and w[-1] not in "lsz":
        w = w[:-1]
    return w


_PUNCT = re.compile(r"[^\w\s']+", re.U)
# Phrasal verbs that searchers write both split and joined ("set up" / "setup").
_COMPOUNDS = re.compile(r"\b(set|warm|sign|log|check|back|follow|look|start|roll|break|clean|opt|pop|build)"
                        r" (up|in|out|on|down)\b")


def normalize_query(q: str) -> str:
    """Lowercase, hyphens and slashes to spaces, strip punctuation, drop a leading article."""
    s = (q or "").lower().replace("’", "'")
    s = re.sub(r"[-_/|]+", " ", s)
    s = _PUNCT.sub(" ", s)
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"^(the|a|an) ", "", s)
    s = _COMPOUNDS.sub(r"\1\2", s)
    return s


# Words in any script: accented Latin ("café crème"), Cyrillic, CJK and so on. seokit.text matches
# ASCII letters only, which splits "café" into "caf" and drops non-Latin queries entirely, so the
# topic map uses its own tokeniser.
WORD_RE = re.compile(r"[^\W_]+(?:['’][^\W_]+)?(?:-[^\W_]+)*", re.U)


def words(text: str) -> list:
    return [w.lower().replace("’", "'") for w in WORD_RE.findall(text or "")]


def content_words(text: str) -> list:
    return [w for w in words(text) if w not in T.STOPWORDS and not w.isdigit()]


def contains_phrase(haystack: str, phrase: str) -> bool:
    """Whole-word, case-insensitive phrase match with flexible whitespace and hyphens (any script)."""
    toks = words(phrase)
    if not toks:
        return False
    pattern = r"(?<![^\W_])" + r"[\s\-]+".join(re.escape(t) for t in toks) + r"(?![^\W_])"
    return re.search(pattern, (haystack or "").lower().replace("’", "'"), re.U) is not None


def stems(text: str) -> list:
    return [stem(w) for w in words(normalize_query(text))]


def stem_key(q: str) -> str:
    """Key for close variants of one query (plural/singular, punctuation)."""
    return " ".join(stems(q))


def content_stems(text: str) -> set:
    return {stem(w) for w in content_words(normalize_query(text))}


def stem_coverage(haystack: str, phrase: str) -> float:
    """Share of the phrase's content words (stemmed) found anywhere in haystack, 0..1."""
    need = content_stems(phrase) or set(stems(phrase))
    if not need:
        return 0.0
    have = set(stems(haystack))
    return len(need & have) / len(need)


def stem_phrase_in(haystack: str, phrase: str) -> bool:
    """True when the phrase's words appear in order, side by side, in haystack (stemmed)."""
    p = stems(phrase)
    h = stems(haystack)
    if not p or len(p) > len(h):
        return False
    n = len(p)
    return any(h[i:i + n] == p for i in range(len(h) - n + 1))


def wording_match(member: str, lead: str, threshold: float = 2 / 3) -> bool:
    """Wording method: member contains the lead phrase, or covers two thirds of its content words."""
    return stem_phrase_in(member, lead) or stem_coverage(member, lead) >= threshold - 1e-9


def key_stem(text: str, df) -> str | None:
    """The lead's most distinctive word: the content stem that appears in the fewest queries, among
    those that appear in at least two (a word only the lead uses is a modifier such as "example").
    In "grammarly black friday" it is "grammarly", so "semrush black friday" does not join."""
    st = [x for x in content_stems(text) if df.get(x, 0) >= 2]
    if len(content_stems(text)) < 2 or not st:
        return None
    return min(st, key=lambda x: (df.get(x, 0), x))


def wording_match_keyed(member: str, lead: str, df) -> bool:
    """wording_match, plus the member must carry the lead's most distinctive word."""
    if stem_phrase_in(member, lead):
        return True
    k = key_stem(lead, df)
    if k is not None and k not in content_stems(member):
        return False
    return wording_match(member, lead)


def matching_sentence(paragraph: str, phrase: str, coverage: float = 0.8) -> str | None:
    """The first sentence of a paragraph that carries the phrase (or most of its words)."""
    need = content_stems(phrase)
    for s in T.sentences(paragraph) or [paragraph]:
        if stem_phrase_in(s, phrase):
            return s
        if len(need) >= 2 and stem_coverage(s, phrase) >= coverage:
            return s
    return None


# ---------------------------------------------------------------- intent and page type
INTENT_PATTERNS = [
    ("transactional", ["price", "pricing", "cost", "costs", "buy", "discount", "coupon", "free trial", "download"]),
    ("commercial", ["best", "top", "vs", "versus", "alternative", "alternatives", "review", "reviews",
                    "compare", "comparison"]),
    ("informational", ["how", "what", "why", "guide", "tutorial", "examples", "ideas", "template", "templates"]),
]


def intent_of(query: str, brands: list | None = None, domain: str = "") -> tuple:
    """(intent, basis) from the query wording. 'unclear' goes to the agent; it is never defaulted."""
    q = normalize_query(query)
    for b in brands or []:
        if b and contains_phrase(q, b):
            return "navigational", f"brand term '{b}'"
    if domain:
        d = domain.lower().removeprefix("www.")
        if d and (d in q.replace(" ", "") or d.split(".")[0] == q.replace(" ", "")):
            return "navigational", "site name"
    for intent, pats in INTENT_PATTERNS:
        for p in pats:
            if contains_phrase(q, p):
                return intent, f"contains '{p}'"
    return "unclear", "no pattern word"


PAGE_TYPES = [
    ("comparison", re.compile(r"\b(vs|versus|alternatives?|compared?|comparison)\b", re.I)),
    ("list", re.compile(r"\b(best|top \d+|top)\b|\b\d+\s+(ways|tools|ideas|examples|tips|apps)\b", re.I)),
    ("review", re.compile(r"\breviews?\b", re.I)),
    ("definition", re.compile(r"\b(what is|what are|explained|meaning|definition)\b", re.I)),
    ("how-to", re.compile(r"\b(how to|how do|steps?|guide|tutorial|checklist|setup|set up)\b", re.I)),
    ("tool", re.compile(r"\b(calculator|generator|checker|analy[sz]er|template)\b", re.I)),
]


def page_type(title: str = "", h1: str = "", url: str = "") -> str:
    path = urllib.parse.urlsplit(url or "").path.replace("-", " ").replace("/", " ")
    blob = " ".join([title or "", h1 or "", path])
    for name, rx in PAGE_TYPES:
        if rx.search(blob):
            return name
    return "other"


# ---------------------------------------------------------------- URLs
def url_key(u: str, base: str | None = None) -> str:
    """Comparable form of a URL: no scheme, no www, no trailing slash, no fragment."""
    u = (u or "").strip()
    if base and not re.match(r"^[a-z]+://", u, re.I):
        u = urllib.parse.urljoin(base, u)
    p = urllib.parse.urlsplit(u)
    host = p.netloc.lower()
    host = host[4:] if host.startswith("www.") else host
    # One spelling per path: "/my page/", "/my%20page/" and "/caf%C3%A9/" vs "/café/" compare equal.
    path = urllib.parse.quote(urllib.parse.unquote(p.path or "/"), safe="/:@!$&'()*+,;=~-._")
    path = re.sub(r"/{2,}", "/", path)
    path = path.rstrip("/").rstrip(".") or "/"  # "/post." is a mistyped link to "/post"
    return host + path + ("?" + p.query if p.query else "")


def clean_url(u: str) -> str:
    """normalize_url plus the checks it lacks: a host with spaces or control characters is not a web
    address, and spaces in the path are percent-encoded (Python's HTTP client refuses them raw).
    Raises seokit FetchError with a plain message."""
    from seokit.fetch import FetchError, normalize_url
    raw = (u or "").strip()
    url = normalize_url(raw)
    p = urllib.parse.urlsplit(url)
    if re.search(r"[\s\x00-\x1f\x7f]", p.netloc) or not re.match(r"^[^\s/]+$", p.netloc):
        raise FetchError(f"Not a web address: {raw}")
    if re.search(r"[\x00-\x1f\x7f]", url):
        raise FetchError(f"Not a web address: {raw}")
    path = urllib.parse.quote(p.path, safe="/%:@!$&'()*+,;=~-._")
    query = urllib.parse.quote(p.query, safe="=&%:@!$'()*+,;/?~-._")
    return urllib.parse.urlunsplit((p.scheme, p.netloc, path, query, ""))


def host_of(u: str) -> str:
    h = urllib.parse.urlsplit(u if "://" in u else "https://" + u).netloc.lower()
    return h[4:] if h.startswith("www.") else h


def path_of(u: str) -> str:
    return urllib.parse.urlsplit(u).path or "/"


# ---------------------------------------------------------------- numbers
def nearest_rank(values: list, pct: float) -> float:
    if not values:
        return 0.0
    v = sorted(values)
    idx = max(0, min(len(v) - 1, math.ceil(pct * len(v)) - 1))
    return v[idx]


def pct_ranks(values: dict) -> dict:
    """key -> share of items whose value is <= this one (0..1]."""
    vals = sorted(values.values())
    n = len(vals) or 1
    out = {}
    for k, v in values.items():
        lo, hi = 0, len(vals)
        while lo < hi:
            mid = (lo + hi) // 2
            if vals[mid] <= v:
                lo = mid + 1
            else:
                hi = mid
        out[k] = lo / n
    return out


# ---------------------------------------------------------------- greedy grouping (no chaining)
def greedy_groups(order: list, joins, candidates=None) -> list:
    """Biggest unassigned item becomes the lead; others join only if they match the LEAD.
    Members are never compared with each other, so A~B and B~C does not pull C in with A."""
    rank = {q: i for i, q in enumerate(order)}
    assigned: set = set()
    groups = []
    for lead in order:
        if lead in assigned:
            continue
        assigned.add(lead)
        members = [lead]
        pool = order if candidates is None else sorted(set(candidates(lead)) & rank.keys(), key=rank.__getitem__)
        for q in pool:
            if q in assigned:
                continue
            if joins(lead, q):
                members.append(q)
                assigned.add(q)
        groups.append((lead, members))
    return groups


# ---------------------------------------------------------------- uncrawlable links
_NAV_JS = re.compile(r"(location|window\.open|href|navigate)", re.I)


_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
# Menus built without <nav>: role="navigation" (or banner/contentinfo for header/footer), or a class
# or id token that names a menu ("main-nav", "menu", "site-footer", "sidebar", "breadcrumbs").
# Tokens are matched whole, and layout modifiers such as "right-sidebar" or "has-sidebar" (theme
# classes often set on the page wrapper) are ignored, so a whole page is never treated as a menu.
_MENU_ROLES = {"navigation", "banner", "contentinfo"}
_MENU_TOKEN = re.compile(r"^(?:[a-z0-9]+[-_])?(?:nav|navbar|navigation|menu|footer|sidebar|breadcrumbs?)"
                         r"(?:[-_](?:nav|menu|wrap|wrapper|container|inner|area|links|list|bar))?$", re.I)
_LAYOUT_PREFIX = re.compile(r"^(?:has|no|with|left|right|is|show|hide|hidden|sticky|mobile|toggle)[-_]", re.I)


def is_menu_element(tag: str, attrs: dict) -> bool:
    if tag in ("html", "body", "main", "article"):
        return False
    if (attrs.get("role") or "").strip().lower() in _MENU_ROLES:
        return True
    for tok in ((attrs.get("class") or "") + " " + (attrs.get("id") or "")).split():
        if _MENU_TOKEN.match(tok) and not _LAYOUT_PREFIX.match(tok):
            return True
    return False


class _LinkScan(HTMLParser):
    def __init__(self, base: str):
        super().__init__(convert_charrefs=True)
        self.base = base
        self.pending: list = []
        self.uncrawlable: list = []
        self.img_no_alt: set = set()
        self.skip = 0
        self.open: list = []          # open elements: (tag, is_menu)
        self.menu = 0                 # how many open elements are menus
        self.anchor_flags: dict = defaultdict(list)  # url_key -> [in_menu, ...] in document order

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v if v is not None else "") for k, v in attrs}
        if tag not in _VOID:
            m = is_menu_element(tag, a)
            self.open.append((tag, m))
            self.menu += m
        if tag == "a":
            h = (a.get("href") or "").strip()
            if h and not h.lower().startswith(("javascript:", "mailto:", "tel:", "data:", "#")):
                full = urllib.parse.urldefrag(urllib.parse.urljoin(self.base, h))[0]
                self.anchor_flags[url_key(full)].append(self.menu > 0)
        if tag in ("script", "style", "noscript", "template"):
            self.skip += 1
            return
        if tag == "img":
            for p in reversed(self.pending):
                if p["tag"] == "a":
                    p["imgs"].append(a.get("alt", "").strip())
                    break
            return
        if tag in ("br", "meta", "link", "input", "hr", "source"):
            return
        for p in self.pending:
            if p["tag"] == tag:
                p["depth"] += 1
        if tag == "a":
            self.pending.append({"tag": "a", "depth": 0, "text": [], "imgs": [], "attrs": a})
        elif tag in ("span", "div", "button", "li", "p", "td", "img") and (
                _NAV_JS.search(a.get("onclick", "")) or a.get("data-href")):
            reason = "onclick" if a.get("onclick") else "data-href"
            self.pending.append({"tag": tag, "depth": 0, "text": [], "imgs": [], "attrs": a, "reason": reason})

    def handle_endtag(self, tag):
        if any(t == tag for t, _ in self.open):
            while self.open:
                t, m = self.open.pop()
                self.menu -= m
                if t == tag:
                    break
        if tag in ("script", "style", "noscript", "template"):
            self.skip = max(0, self.skip - 1)
            return
        for i in range(len(self.pending) - 1, -1, -1):
            p = self.pending[i]
            if p["tag"] != tag:
                continue
            if p["depth"] > 0:
                p["depth"] -= 1
                return
            self.pending.pop(i)
            self._finish(p)
            return

    def handle_data(self, data):
        if self.skip:
            return
        for p in self.pending:
            p["text"].append(data)

    def _finish(self, p):
        text = re.sub(r"\s+", " ", "".join(p["text"])).strip()
        a = p["attrs"]
        if p["tag"] != "a":
            self.uncrawlable.append({"tag": p["tag"], "text": text, "reason": p["reason"]})
            return
        href = a.get("href")
        onclick = a.get("onclick", "")
        if href is None or "href" not in a:
            if text or onclick:
                self.uncrawlable.append({"tag": "a", "text": text, "reason": "no_href"})
            return
        h = href.strip()
        if h.lower().startswith("javascript:"):
            self.uncrawlable.append({"tag": "a", "text": text, "reason": "javascript_href"})
            return
        if h in ("", "#") and onclick:
            self.uncrawlable.append({"tag": "a", "text": text, "reason": "onclick"})
            return
        if not text and p["imgs"] and not any(p["imgs"]) and not h.startswith(("#", "mailto:", "tel:")):
            full = urllib.parse.urldefrag(urllib.parse.urljoin(self.base, h))[0]
            self.img_no_alt.add(url_key(full))

    def close(self):
        super().close()
        while self.pending:
            self._finish(self.pending.pop())


def scan_links(html: str, base: str) -> tuple:
    """(uncrawlable link-likes, set of url_keys linked only by an image with no alt text,
    url_key -> [in_menu flag per <a>, in document order]). The menu flags catch menus that are not
    inside nav/header/footer/aside/form tags (role="navigation", class="menu" and the like)."""
    s = _LinkScan(base)
    try:
        s.feed(html or "")
        s.close()
    except Exception:  # malformed markup: keep what was found
        pass
    return s.uncrawlable, s.img_no_alt, dict(s.anchor_flags)


# ---------------------------------------------------------------- Search Console files
def _looks_like_page(v) -> bool:
    return isinstance(v, str) and bool(re.match(r"^(https?://|/)", v.strip()))


def _mcp_json_rows(data) -> list:
    """Rows from a Search Console MCP/API response saved as JSON: {"rows": [{"keys": [...], ...}]}.
    The order of `keys` follows the dimensions requested, so query and page are told apart by
    shape (a page starts with http or /), not by position. CTR may be "4.5%"."""
    if isinstance(data, dict):
        data = data.get("rows") or data.get("data") or []
    if not isinstance(data, list):
        raise GscError("The Search Console JSON has no list of rows.")
    out = []
    for item in data:
        if not isinstance(item, dict):
            continue
        row = {}
        keys = item.get("keys") if isinstance(item.get("keys"), list) else []
        if not keys and isinstance(item.get("key"), str):  # one-dimension responses use "key"
            keys = [item["key"]]
        rest = []
        for v in keys:
            if _looks_like_page(v) and "page" not in row:
                row["page"] = v.strip()
            elif isinstance(v, str) and re.match(r"^\d{4}-\d{2}-\d{2}$", v) and "date" not in row:
                row["date"] = v
            else:
                rest.append(v)
        if rest:
            row["query"] = str(rest[0]).strip()
        for k, v in item.items():
            kl = k.strip().lower()
            if kl in ("keys", "key"):
                continue
            canon = {"imp": "impressions", "impr": "impressions", "pos": "position"}.get(kl, kl)
            if canon in ("clicks", "impressions", "ctr", "position"):
                s = str(v).strip().replace(",", "")
                try:
                    x = float(s.rstrip("%")) if s else 0.0
                except ValueError:
                    raise GscError(f"Column {canon} has a value that is not a number: {v!r}") from None
                if canon == "ctr" and (s.endswith("%") or x > 1):
                    x /= 100
                row[canon] = x
            elif canon in ("query", "page", "date", "country", "device") and isinstance(v, str) and canon not in row:
                row[canon] = v.strip()
        if row:
            out.append(row)
    if not out:
        raise GscError("The Search Console file has no data rows.")
    return out


def read_gsc(path: str) -> list:
    """Read one Search Console file: a CSV export, or the JSON an MCP server returned (saved as is).
    Swaps query and page back if a file has them the wrong way round."""
    try:
        with open(path, encoding="utf-8-sig") as fh:
            head = fh.read(2048).lstrip()
    except OSError as e:
        raise GscError(f"Could not open {path}: {e.strerror}") from None
    try:
        if head.startswith(("{", "[")):
            try:
                with open(path, encoding="utf-8-sig") as fh:
                    data = json.load(fh)
            except ValueError as e:
                raise GscError(f"The Search Console JSON could not be read: {e}") from None
            rows = _mcp_json_rows(data)
        else:
            rows = read_rows(path)
    except ValueError as e:  # a bad number deep in the file
        raise GscError(f"{Path(path).name} has a value that could not be read as a number ({e}).") from None
    sample = rows[:200]
    q_pages = sum(1 for r in sample if _looks_like_page(r.get("query")))
    p_pages = sum(1 for r in sample if _looks_like_page(r.get("page")))
    if sample and q_pages > len(sample) / 2 and p_pages < len(sample) / 2:
        for r in rows:
            r["query"], r["page"] = r.get("page", ""), r.get("query", "")
    return rows


def merge_page_variants(rows: list) -> int:
    """Search Console lists one page under several addresses: with and without the trailing slash,
    with a #fragment (jump links from a table of contents), or with www. Fold them into one address
    per page so a page is never counted as competing with itself. Returns how many extra addresses
    were folded away."""
    weight: dict = defaultdict(Counter)
    raw: dict = defaultdict(set)
    for r in rows:
        pg = (r.get("page") or "").strip()
        if pg:
            k = url_key(pg)
            raw[k].add(pg)
            weight[k][pg.split("#", 1)[0]] += float(r.get("impressions") or 0) + 1e-6
    rep = {k: max(c, key=lambda v: (c[v], v.endswith("/"), v)) for k, c in weight.items()}
    for r in rows:
        pg = (r.get("page") or "").strip()
        if pg:
            r["page"] = rep[url_key(pg)]
    return sum(len(v) - 1 for v in raw.values())


def read_gsc_dir(folder: str, site_url: str | None = None) -> list:
    """Read every CSV/JSON in a folder. A file without a page column takes its page from the
    filename: page__<path>.csv, with '__' standing for '/', and page__home.csv for the home page."""
    d = Path(folder)
    if not d.is_dir():
        raise GscError(f"{folder} is not a folder.")
    files = sorted(p for p in d.iterdir() if p.suffix.lower() in (".csv", ".json", ".tsv"))
    if not files:
        raise GscError(f"No .csv or .json files in {folder}.")
    out = []
    for f in files:
        rows = read_gsc(str(f))
        if "page" not in rows[0]:
            m = re.match(r"^page__(.*)\.(csv|json|tsv)$", f.name, re.I)
            if not m:
                raise GscError(f"{f.name} has no page column and its name does not start with page__, "
                               "so the page it belongs to is unknown.")
            slug = m.group(1).strip("_")
            path = "/" if slug.lower() in ("", "home", "index") else "/" + slug.replace("__", "/").strip("/") + "/"
            url = urllib.parse.urljoin(site_url, path) if site_url else path
            for r in rows:
                r["page"] = url
        out.extend(rows)
    return out


def load_hierarchy(path: str, site_start: str = "") -> dict:
    """Read and check hierarchy.json, which the agent edits by hand. Each parent needs a list of
    cluster ids (numbers; "3" is read as 3) and a hub_url that is text or null. A relative hub_url
    ("/email-deliverability/") is completed with the site address, so the hub is never mistaken for
    one of its own spokes. Any problem stops with one plain line naming the parent."""
    data = load_json(path, "hierarchy")
    parents = data.get("parents")
    shape = '{"parents": [{"name": ..., "hub_url": ..., "cluster_ids": [...]}]}'
    if not isinstance(parents, list):
        fail(f"The hierarchy file {path} needs {shape}.")
    out = []
    for n, par in enumerate(parents, 1):
        if not isinstance(par, dict):
            fail(f"Parent {n} in {path} is {json.dumps(par)[:40]}, not an object like {shape[13:-2]}.")
        label = f"Parent {n} ('{par.get('name')}')" if par.get("name") else f"Parent {n}"
        name = par.get("name")
        if name is not None and not isinstance(name, str):
            fail(f"{label} in {path}: name must be text.")
        ids = par.get("cluster_ids", [])
        if not isinstance(ids, list):
            fail(f"{label} in {path}: cluster_ids must be a list such as [1, 2], not {json.dumps(ids)[:40]}.")
        clean = []
        for i in ids:
            if isinstance(i, bool):
                fail(f"{label} in {path}: cluster id {json.dumps(i)} is not a number.")
            if isinstance(i, int):
                clean.append(i)
            elif isinstance(i, float) and i.is_integer():
                clean.append(int(i))
            elif isinstance(i, str) and i.strip().isdigit():
                clean.append(int(i.strip()))
            else:
                fail(f"{label} in {path}: cluster id {json.dumps(i)[:40]} is not a number.")
        hub = par.get("hub_url")
        if hub is not None and not isinstance(hub, str):
            fail(f"{label} in {path}: hub_url must be a web address in quotes, or null.")
        hub = hub.strip() if isinstance(hub, str) else None
        if hub:
            if site_start and not re.match(r"^[a-z]+://", hub, re.I):
                hub = urllib.parse.urljoin(site_start, hub)
            elif not re.match(r"^https?://", hub, re.I):
                fail(f"{label} in {path}: hub_url {hub!r} is not a full web address.")
        out.append(dict(par, name=name, cluster_ids=clean, hub_url=hub or None))
    return dict(data, parents=out)


def read_lines(path: str, what: str) -> list:
    try:
        with open(path, encoding="utf-8-sig") as fh:
            lines = fh.read().splitlines()
    except OSError as e:
        fail(f"Could not open the {what} file {path}: {e.strerror}")
    out = []
    for line in lines:
        s = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", line).strip()
        if s and not s.startswith("#"):
            out.append(s)
    return out


def read_values(path: str) -> dict:
    """values.csv: lead_query,value (0-3). Returns stem_key(lead) -> int."""
    try:
        with open(path, encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
    except OSError as e:
        fail(f"Could not open the values file {path}: {e.strerror}")
    if not rows:
        fail(f"The values file {path} has no rows. Columns: lead_query,value")
    cols = {c.strip().lower(): c for c in rows[0].keys() if c}
    if "lead_query" not in cols or "value" not in cols:
        fail(f"The values file needs columns lead_query,value; it has: {', '.join(rows[0].keys())}")
    out = {}
    for r in rows:
        q = (r.get(cols["lead_query"]) or "").strip()
        v = (r.get(cols["value"]) or "").strip()
        if not q:
            continue
        if v not in ("0", "1", "2", "3"):
            fail(f"Value for '{q}' must be 0, 1, 2 or 3, not {v!r}.")
        out[stem_key(q)] = int(v)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.parse_args(argv)
    print("tmg_common.py holds helpers only. Run one of the other scripts; each has --help.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
