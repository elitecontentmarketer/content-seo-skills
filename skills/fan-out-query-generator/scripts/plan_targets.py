#!/usr/bin/env python3
"""Pick the target queries, pre-label their intent, and map each one to the page that earns it.

Examples:
  python3 plan_targets.py --gsc query_page.csv --top 50 --exclude-brand "acme" --out targets.json
  python3 plan_targets.py --queries targets.txt --pages urls.txt --out targets.json
  python3 plan_targets.py --queries targets.txt --text-dir pasted/ --out targets.json

With a query+page Search Console CSV each query is mapped to the page with the most impressions
and two pages splitting one query are flagged (rules 3, 4, 5, 8 in references/rules.md). Without
a page column, a query is mapped to the page whose title and headings share the most words with
it, labelled "text_match", and no competing-pages claim is made.
"""
from __future__ import annotations

import argparse
import http.client
import os
import re
import sys
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import fanout_common as fc  # noqa: E402
from seokit import text as sktext  # noqa: E402
from seokit.fetch import FetchError  # noqa: E402
from seokit.extract import parse_html  # noqa: E402

# Bare "sale(s)" and "order" are left out on purpose: "sales enablement content", "b2b sales funnel"
# and "order of operations" are not purchases. Only their deal phrases count.
TRANSACTIONAL = re.compile(r"\b(?:buy|price|prices|pricing|cost|costs|coupons?|discounts?|trial|cheap|cheapest|"
                           r"promo|promos|promo\s+codes?|coupon\s+codes?|discount\s+codes?|vouchers?|deals?|"
                           r"on\s+sale|for\s+sale|sale\s+prices?|(?:black\s+friday|cyber\s+monday|flash|holiday)\s+sales?|"
                           r"order\s+now|place\s+an?\s+order|"
                           r"black\s+friday|cyber\s+monday|lifetime\s+deal|ltd|\d+%\s*off|off\s+for)\b", re.I)
COMMERCIAL = re.compile(
    r"\b(?:best|top|reviews?|vs|versus|alternatives?|compare|comparison|software|tools|apps|platforms|plugins)\b"
    r"|\bfor\s+(?:a\s+|an\s+|the\s+)?(?:small\s+|large\s+)?(?:beginners|business(?:es)?|teams?|agenc(?:y|ies)|"
    r"startups?|students?|bloggers?|marketers?|freelancers?|enterprises?|creators?|podcasters?|writers?|"
    r"ecommerce|mac|windows|iphone|android|[a-z]+ers)\b", re.I)
NAVIGATIONAL = re.compile(r"\b(?:login|log in|sign in|signin|official|download)\b", re.I)
INFORMATIONAL = re.compile(r"\b(?:what|how|why|guide|meaning|examples?|templates?|tutorials?|ideas)\b", re.I)
# "new" alone is not a freshness signal ("new york content agencies", "new business ideas"); only
# phrases that ask what changed are.
FRESH_WORDS = re.compile(r"\b(?:best|top|price|prices|pricing|cost|costs|stats|statistics|latest|update|updates|version|"
                         r"new\s+(?:version|versions|features?|release|releases|update|updates)|new\s+in\s+(?:19|20)\d{2})\b"
                         r"|\bwhat['’]?s\s+new\b", re.I)
MODIFIERS = {fc.stem(w) for w in "best top free cheap cheapest review reviews vs versus alternative alternatives compare "
             "comparison price pricing cost guide how what why tutorial example examples template templates "
             "idea ideas new latest "
             # deal words: "globex black friday" is not related to "acme black friday". "sale" is
             # dropped beforehand only when it sits next to a deal word (fc.drop_deal_sale).
             "promo code codes coupon coupons discount discounts deal deals offer offers voucher "
             "black friday cyber monday lifetime off".split()}


# "best practices" and "top tips" ask how to do something, not which product to pick.
NOT_COMMERCIAL = re.compile(r"\b(?:best|top)\s+(?:practices?|tips?|ways?|way to)\b", re.I)


def classify(query: str, brands: list) -> tuple:
    """Return (intent, candidates). Several matches give 'mixed' for the agent to settle."""
    q = NOT_COMMERCIAL.sub(" how ", query.lower().strip())
    found = []
    if TRANSACTIONAL.search(q):
        found.append("transactional")
    if COMMERCIAL.search(q):
        found.append("commercial")
    if NAVIGATIONAL.search(q) or (brands and fc.norm_query(q) in {fc.norm_query(b) for b in brands}):
        found.append("navigational")
    if INFORMATIONAL.search(q):
        found.append("informational")
    if not found:
        return "informational", []
    if len(found) == 1:
        return found[0], []
    return "mixed", found


def is_fresh(query: str, intent: str, candidates: list, year: int) -> bool:
    query = NOT_COMMERCIAL.sub(" how ", query)
    # A year counts only when it is this year or last year. A year inside a product name is a
    # product version, not a wish for recent information.
    recent_year = any(year - 1 <= int(y) <= year for y in fc.YEAR_RE.findall(query))
    if FRESH_WORDS.search(query) or recent_year:
        return True
    pool = candidates if intent == "mixed" else [intent]
    return any(i in ("commercial", "transactional") for i in pool)


def allowed_types(intent: str, candidates: list, fresh: bool, page_queries: list) -> tuple:
    pool = candidates if intent == "mixed" else [intent]
    commercial = any(i in ("commercial", "transactional") for i in pool)
    page_compare = any(fc.COMPARE_RE.search(q) for q in page_queries)
    page_price = any(fc.PRICE_RE.search(q) for q in page_queries)
    allow_comparison = commercial or page_compare
    allow_pricing = commercial or page_price
    out = []
    for t in fc.TYPES:
        if t == "comparison" and not allow_comparison:
            continue
        if t == "recency" and not fresh:
            continue
        out.append(t)
    return out, allow_comparison, allow_pricing


def head_terms(query: str) -> set:
    t = fc.terms(fc.drop_deal_sale(query))
    core = t - MODIFIERS
    return core or t


def shares_head(target: str, other: str) -> bool:
    h = head_terms(target)
    if not h:
        return False
    need = min(2, len(h))
    return len(h & fc.terms(fc.drop_deal_sale(other))) >= need


def is_branded(query: str, brands: list) -> bool:
    return any(sktext.contains_phrase(query, b) for b in brands)


# --- inputs -------------------------------------------------------------------------------

def load_gsc(path: str) -> tuple:
    rows, _ = fc.read_gsc(path, need=("query",))
    if "impressions" not in rows[0]:
        raise fc.SkillError("the Search Console file has no impressions column; export it with impressions, "
                            "or pass the queries as a plain list with --queries")
    has_page = any(r.get("page") for r in rows)
    clean = []
    for r in rows:
        q = (r.get("query") or "").strip()
        if not q:
            continue
        clean.append({"query": q, "page": (r.get("page") or "").strip(),
                      "impressions": float(r.get("impressions") or 0), "clicks": float(r.get("clicks") or 0)})
    if not clean:
        raise fc.SkillError("the Search Console file has rows but no queries in them")
    return clean, has_page


def page_index_from_urls(urls: list, fetcher) -> tuple:
    index, problems = [], []
    for u in urls:
        try:
            r = fetcher.get(fc.safe_url(u))
        except FetchError as e:
            problems.append({"url": u, "problem": str(e)})
            continue
        except (ValueError, UnicodeError, http.client.InvalidURL):
            problems.append({"url": u, "problem": f"Not a valid web address: {u}"})
            continue
        if r.status != 200 or not r.is_html:
            problems.append({"url": u, "problem": f"HTTP {r.status}" if r.status != 200 else "not an HTML page"})
            continue
        p = parse_html(r.text(), u)
        index.append({"url": u, "main": " ".join([p.title] + p.h1s + [slug_words(u)]),
                      "text": " ".join([p.title] + [h for _, h in p.headings])})
    return index, problems


def page_index_from_text_dir(path: str) -> list:
    if not os.path.isdir(path):
        raise fc.SkillError(f"{path} is not a folder")
    index = []
    for name in sorted(os.listdir(path)):
        if not name.lower().endswith((".txt", ".md")):
            continue
        with open(os.path.join(path, name), encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
        url = name
        if lines and lines[0].lower().startswith("url:"):
            url = lines[0].split(":", 1)[1].strip()
            lines = lines[1:]
        heads = [ln.lstrip("#").strip() for ln in lines if ln.startswith("#")]
        first = next((ln for ln in lines if ln.strip()), "")
        h1 = [ln.lstrip("#").strip() for ln in lines if re.match(r"#\s", ln)]
        index.append({"url": url, "main": " ".join(h1 + [first, slug_words(url)]),
                      "text": " ".join(heads + [first])})
    if not index:
        raise fc.SkillError(f"no .txt or .md files in {path}")
    return index


def slug_words(url: str) -> str:
    path = urllib.parse.urlsplit(url).path if "://" in url else ""
    return re.sub(r"[-_/.]+", " ", path)


def text_match(query: str, index: list) -> list:
    """Title, H1 and URL slug count most; other headings break ties. A page whose nav menus
    or related-post headings happen to repeat the query words should not win."""
    need = fc.terms(query)
    scored = []
    for i, p in enumerate(index):
        if not need:
            break
        main = len(need & fc.terms(p.get("main", ""))) / len(need)
        rest = len(need & fc.terms(p["text"])) / len(need)
        score = 0.7 * main + 0.3 * rest
        scored.append((score, -i, p["url"]))
    scored.sort(reverse=True)
    return [{"url": u, "match": round(s, 2)} for s, _, u in scored if s > 0][:3]


# --- planning -----------------------------------------------------------------------------

def plan(rows: list | None, queries: list | None, has_page: bool, brands: list, top: int, min_impr: float,
         split_share: float, split_min: float, index: list | None, today) -> dict:
    year = today.year
    excluded = {"branded": 0, "below_min_impressions": 0, "beyond_top_n": 0}
    agg: dict = {}
    by_page: dict = {}
    if rows is not None:
        for r in rows:
            key = fc.norm_query(r["query"])
            if not key:
                continue
            a = agg.setdefault(key, {"query": r["query"].strip(), "impressions": 0.0, "clicks": 0.0, "pages": {}})
            a["impressions"] += r["impressions"]
            a["clicks"] += r["clicks"]
            if r["page"]:
                pg = a["pages"].setdefault(r["page"], [0.0, 0.0])
                pg[0] += r["impressions"]
                pg[1] += r["clicks"]
                by_page.setdefault(r["page"], {})
                by_page[r["page"]][key] = by_page[r["page"]].get(key, 0.0) + r["impressions"]
    else:
        for q in queries:
            key = fc.norm_query(q)
            if key and key not in agg:
                agg[key] = {"query": q.strip(), "impressions": None, "clicks": None, "pages": {}}

    candidates = []
    for key in list(agg):
        a = agg[key]
        if is_branded(a["query"], brands):
            excluded["branded"] += 1
            continue
        if a["impressions"] is not None and a["impressions"] < min_impr:
            excluded["below_min_impressions"] += 1
            continue
        candidates.append(key)
    if rows is not None:
        candidates.sort(key=lambda k: (-agg[k]["impressions"], -agg[k]["clicks"], k))
    if len(candidates) > top:
        excluded["beyond_top_n"] = len(candidates) - top
        candidates = candidates[:top]
    if not candidates:
        raise fc.SkillError("no queries left after removing branded and low-impression ones; "
                            "lower --min-impressions or check --exclude-brand")

    targets = []
    for key in candidates:
        a = agg[key]
        q = a["query"]
        pages = sorted(a["pages"].items(), key=lambda kv: (-kv[1][0], -kv[1][1], kv[0]))
        rec = {"query": q, "impressions": None if a["impressions"] is None else int(round(a["impressions"])),
               "clicks": None if a["clicks"] is None else int(round(a["clicks"]))}
        intent, cands = classify(q, brands)
        fresh = is_fresh(q, intent, cands, year)
        top_page, mapping, page_list, cannibal, page_queries = None, "none", [], None, []
        if has_page and pages:
            top_page = pages[0][0]
            mapping = "gsc"
            page_list = [{"url": u, "impressions": int(round(v[0])), "clicks": int(round(v[1]))} for u, v in pages]
            page_queries = [agg[k]["query"] for k in by_page.get(top_page, {})
                            if k != key and not is_branded(agg[k]["query"], brands)]
            if len(pages) > 1:
                first, second = pages[0][1][0], pages[1][1][0]
                if first > 0 and second >= split_share * first and second >= split_min:
                    total = sum(v[0] for _, v in pages) or 1.0
                    cannibal = {"pages": [pages[0][0], pages[1][0]],
                                "shares": [round(first / total, 2), round(second / total, 2)]}
        elif index:
            matches = text_match(q, index)
            if matches:
                top_page = matches[0]["url"]
                mapping = "text_match"
                page_list = matches
        types, allow_cmp, allow_price = allowed_types(intent, cands, fresh, page_queries)
        related = []
        if rows is not None:
            for k, other in agg.items():
                if k == key or is_branded(other["query"], brands):
                    continue
                same_page = bool(top_page) and mapping == "gsc" and k in by_page.get(top_page, {})
                if same_page or shares_head(q, other["query"]):
                    related.append({"query": other["query"], "impressions": int(round(other["impressions"] or 0)),
                                    "why": "same page" if same_page else "shares the head term"})
            related.sort(key=lambda r: (-r["impressions"], r["query"]))
            related = related[:15]
        rec.update({
            "intent": intent, "intent_candidates": cands, "intent_confirmed": intent != "mixed",
            "allowed_types": types, "allow_comparison": allow_cmp, "allow_pricing": allow_price,
            "freshness": fresh, "top_page": top_page, "mapping_source": mapping, "pages": page_list,
            "cannibalisation": cannibal if mapping == "gsc" else None,
            "related_gsc": related,
        })
        if mapping == "text_match":
            rec["mapping_note"] = "mapped by text match, not by Search Console"
        elif mapping == "none" and (index or has_page):
            rec["mapping_note"] = ("no page matched this query; ask the user which page should answer it, "
                                   "or treat it as a possible new page")
        targets.append(rec)
    return {"run_date": today.isoformat(), "year": year,
            "input": "gsc_query_page" if (rows is not None and has_page) else ("gsc_queries" if rows is not None else "list"),
            "settings": {"top": top, "min_impressions": min_impr, "split_share": split_share, "split_min": split_min},
            "excluded": excluded, "targets": targets}


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Pick target queries, pre-label intent and map each to its page.",
                                 epilog=__doc__.split("Examples:")[1], formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--queries", help="text file, one target query per line")
    src.add_argument("--gsc", help="Search Console CSV/JSON (query column needed; page column enables mapping)")
    ap.add_argument("--top", type=int, default=50, help="keep the top N queries by impressions (default 50)")
    ap.add_argument("--min-impressions", type=float, default=10, help="drop queries below this (default 10)")
    ap.add_argument("--pages", help="text file of page URLs, used for text-match mapping when there is no page column")
    ap.add_argument("--text-dir", help="folder of pasted page text (.txt/.md, first line 'URL: ...') for text-match mapping")
    ap.add_argument("--exclude-brand", default="", help='comma-separated brand terms to drop, e.g. "acme,acme co"')
    ap.add_argument("--split-share", type=float, default=0.25, help="second page share of top page impressions to flag (default 0.25)")
    ap.add_argument("--split-min", type=float, default=20, help="second page needs at least this many impressions (default 20)")
    ap.add_argument("--delay", type=float, default=0.5, help="seconds between page requests (default 0.5)")
    ap.add_argument("--today", help="run date YYYY-MM-DD (default: system clock)")
    ap.add_argument("--out", help="write JSON here (default stdout)")
    return ap


def main(argv=None, fetcher=None) -> int:
    a = build_parser().parse_args(argv)
    today = fc.run_date(a.today)
    if a.top < 1:
        raise fc.SkillError("--top must be at least 1")
    brands = [b.strip() for b in a.exclude_brand.split(",") if b.strip()]
    rows, queries, has_page = None, None, False
    if a.gsc:
        rows, has_page = load_gsc(a.gsc)
    else:
        queries = fc.read_lines(a.queries, "queries")
    index, problems = None, []
    if not has_page:
        if a.text_dir:
            index = page_index_from_text_dir(a.text_dir)
        elif a.pages:
            urls = fc.read_lines(a.pages, "pages")
            index, problems = page_index_from_urls(urls, fetcher or fc.SafeFetcher(delay=a.delay))
    out = plan(rows, queries, has_page, brands, a.top, 0 if rows is None else a.min_impressions,
               a.split_share, a.split_min, index, today)
    out["page_problems"] = problems
    fc.write_json(out, a.out)
    print(f"{len(out['targets'])} target queries planned", file=sys.stderr)
    if problems:
        print(f"{len(problems)} page(s) could not be read (see page_problems): "
              + "; ".join(f"{p['url']} ({p['problem']})" for p in problems[:5]), file=sys.stderr)
    return 0


if __name__ == "__main__":
    fc.main_wrapper(main)
