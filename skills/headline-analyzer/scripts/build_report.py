#!/usr/bin/env python3
"""Turn findings.json into a Markdown report skeleton (tables only; the agent writes the sentences).

    python3 build_report.py --findings findings.json --top 5 --out report.md
"""
from __future__ import annotations

import argparse
import json
import os
import sys

RULE_NAMES = {
    "R01": "no title", "R02": "generic title", "R03": "duplicate title", "R04": "H1 count",
    "R05": "title and H1 disagree", "R06": "too long", "R07": "very short", "R08": "repeated words",
    "R09": "half-empty or template title", "R10": "brand placement", "R11": "year problem",
    "R12": "item count does not match page", "R13": "title language differs from page",
    "R14": "top query missing from title", "R15": "top query missing from H1", "R16": "big query ignored",
    "R17": "keyword missing or late in the title", "R18": "brackets", "R19": "separators", "R20": "number not backed",
    "R21": "title promise vs page type",
}


def esc(s) -> str:
    return str(s if s is not None else "").replace("|", "\\|").replace("\n", " ")


# Plain names for the order-of-work groups; the letters stay in findings.json for the agent only.
TIER_NAMES = {"A": "traffic and a clear problem", "B": "traffic, smaller issues", "C": "little or no traffic data",
              "ok": "fine as it is", "excluded": "kept out of search"}


def rule_name(i, p=None) -> str:
    """Plain name for a rule; for R17 say which case it is, since 'missing' is worse than 'late'."""
    if i == "R04" and p:
        d = (p.get("details") or {}).get("R04") or {}
        n = d.get("h1_count")
        if d.get("note") == "empty H1":
            return "empty H1"
        if n == 0:
            return "no H1"
        if n and n > 1:
            return f"{n} H1s on the page"
    if i == "R17" and p:
        d = (p.get("details") or {}).get("R17") or {}
        if d.get("note") == "keyword not in the title":
            return "keyword not in the title"
        if d.get("starts_at") is not None:
            return f"keyword starts at character {d['starts_at']}"
    return RULE_NAMES.get(i, i)


def names(ids, p=None) -> str:
    return ", ".join(rule_name(i, p) for i in ids)


def build(f: dict, top: int) -> str:
    s = f["summary"]
    L = ["# Title and H1 check", ""]
    if s['tier_a'] or s['tier_b']:
        L.append(f"Pages: {s['pages']} | with traffic and a clear problem: {s['tier_a']} | "
                 f"with traffic and smaller issues: {s['tier_b']} | little or no traffic data: {s.get('tier_c', 0)} | "
                 f"fine as they are: {s.get('ok', 0)} | duplicate groups: {s['duplicate_groups']} | "
                 f"ignored searches: {s['queries_ignored']}")
    else:
        # No traffic data: the traffic groups cannot exist, so say it plainly.
        L.append(f"Pages: {s['pages']} | with something to fix: {s.get('tier_c', 0)} | "
                 f"fine as they are: {s.get('ok', 0)} | duplicate groups: {s['duplicate_groups']}")
    if s.get("excluded"):
        L.append(f"Left out: {s['excluded']} pages are noindex or canonicalised elsewhere, so their titles "
                 "do not show in search.")
    if s.get("window"):
        L.append(f"Search Console window: {s['window']}")
    L += ["", s["ranking_note"], ""]
    if s.get("cap_skipped"):
        L += [f"Crawl cap reached: {s['cap_skipped']} pages were not fetched.", ""]
    fix = [p for p in f["pages"] if p["tier"] in ("A", "B", "C")]
    L += [f"## Top {min(top, len(fix))} fixes", ""]
    for i, p in enumerate(fix[:top], 1):
        imp = f"{p['impressions']:,} impressions" if p.get("impressions") is not None else "no Search Console data"
        pos = f", average position {p['position']}" if p.get("position") is not None else ""
        L.append(f"{i}. {p['url']} ({imp}{pos})")
        L.append(f"   - Title: {p['title'] or '(none)'} ({p['chars']} characters, {p['px']} px)")
        L.append(f"   - H1: {p['h1'] or '(none)'}")
        if p.get("top_query"):
            L.append(f"   - Top query: {p['top_query']}")
        if p["fails"]:
            L.append(f"   - Problems: {names(p['fails'], p)}")
        if p["warns"]:
            L.append(f"   - Worth a look: {names(p['warns'], p)}")
        L.append("   - WHY / PROPOSED CHANGE: (agent writes)")
    L += ["", "## All pages", "", "| Group | URL | Impressions | Top query | Problems | Worth a look | Title | Chars |",
          "|---|---|---|---|---|---|---|---|"]
    for p in f["pages"]:
        L.append(f"| {TIER_NAMES.get(p['tier'], p['tier'])} | {esc(p['url'])} | {esc(p.get('impressions'))} | "
                 f"{esc(p.get('top_query'))} | {esc(names(p['fails'], p))} | {esc(names(p['warns'], p))} | "
                 f"{esc(p['title'])} | {p['chars']} |")
    L += ["", "## Duplicate titles", ""]
    if f["duplicate_groups"]:
        for g in f["duplicate_groups"]:
            L.append(f"- {g['kind']}: \"{esc(g['title'])}\" on {len(g['urls'])} pages: " + ", ".join(g["urls"][:10])
                     + (" ..." if len(g["urls"]) > 10 else ""))
    else:
        L.append("- None found.")
    for g in f.get("template_groups", []):
        L.append(f"- template: {g['pages']} pages share the {g['shared']} words \"{g['words']}\" "
                 f"with a median of {g['median_unique_words']} unique words left")
    L += ["", "## Queries your headlines ignore", ""]
    if f["ignored_queries"]:
        L += ["| Page | Query | Impressions | Position |", "|---|---|---|---|"]
        for q in f["ignored_queries"][:100]:
            L.append(f"| {esc(q['url'] or '(site-wide)')} | {esc(q['query'])} | {q['impressions']} | {q['position']} |")
    else:
        L.append("- None found (or no Search Console file).")
    if f.get("rewrites"):
        rw = f["rewrites"]
        L += ["", "## Titles Google rewrote", "",
              f"{rw['count']} of {rw['compared']} checked by hand"
              + (f" ({rw['rate']:.0%})" if rw.get("rate") is not None else "")
              + ". Studies found 33.4% (Ahrefs 2021) and 61.6% (Zyppy 2022)."]
        for r in rw["pages"]:
            L.append(f"- {r['url']}: wrote \"{esc(r['title'])}\", Google showed \"{esc(r['shown_title'])}\""
                     + (f" (problems: {names(r['failed_rules'])})" if r["failed_rules"] else ""))
    if f.get("candidates"):
        L += ["", "## Proposed rewrites (re-checked)", "", "| URL | New title | Chars | Accepted | Blocking |",
              "|---|---|---|---|---|"]
        for c in f["candidates"]:
            why = c.get("error") or names(c["blocking"])
            L.append(f"| {esc(c['url'])} | {esc(c['new_title'])} | {c['chars']} | {'yes' if c['accepted'] else 'no'} | "
                     f"{esc(why)} |")
    L += ["", "## Not checked", ""] + [f"- {x}" for x in s["not_checked"]]
    if s.get("gsc_note"):
        L.append(f"- {s['gsc_note']}")
    return "\n".join(L) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Build a Markdown report skeleton from findings.json.")
    ap.add_argument("--findings", required=True, help="findings.json from score_headlines.py")
    ap.add_argument("--top", type=int, default=5, help="how many top fixes to list (default 5)")
    ap.add_argument("--out", help="output Markdown file (default stdout)")
    a = ap.parse_args(argv)
    if not os.path.exists(a.findings):
        print(f"build_report: findings file not found: {a.findings}", file=sys.stderr)
        return 2
    try:
        with open(a.findings, encoding="utf-8") as fh:
            f = json.load(fh)
        md = build(f, a.top)
    except (ValueError, KeyError, TypeError) as e:
        print(f"build_report: {a.findings} is not a findings file from score_headlines.py ({e.__class__.__name__}).",
              file=sys.stderr)
        return 2
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(md)
    else:
        print(md, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
