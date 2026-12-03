#!/usr/bin/env python3
"""Score every sub-query against the page that earns its parent query and quote the best passage
(rules 12, 13, 14 in references/rules.md). The statuses here are candidates ("answered?",
"partial?", "missing?"); the agent reads each quoted passage and decides.

Example:
  python3 score_coverage.py --subqueries subqueries.json --pages pages.json --out candidates.json
"""
from __future__ import annotations

import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import fanout_common as fc  # noqa: E402
from seokit import text as sktext  # noqa: E402
from seokit.fetch import FetchError, normalize_url  # noqa: E402

HOWTO_Q = re.compile(r"^\s*(?:how\s+(?:to|do\s+i|do\s+you|can\s+i|should\s+i)|steps?\s+to|ways\s+to)\b", re.I)
DEFINE_Q = re.compile(r"^\s*(?:what\s+(?:is|are)\b|define\b|definition\b|meaning\s+of\b)|\bmeaning\b|\bwhat\s+does\b.*\bmean\b", re.I)
CONTRAST = re.compile(r"\b(?:vs\.?|versus|whereas|while|but|unlike|compared|cheaper|pricier|better|worse|instead|than)\b", re.I)
MONEY = re.compile(r"[$€£¥₹]\s?\d|\b\d[\d,.]*\s?(?:usd|eur|gbp|dollars?|euros?|pounds?)\b"
                   r"|\b(?:not\s+public|contact\s+sales|custom\s+pricing|on\s+request|quote[- ]based)\b", re.I)
STEP_SENT = re.compile(r"^\s*(?:step\s+\d+|first|second|third|then|next|finally|after\s+that|\d+[.)])\b", re.I)
DEFINE_A = re.compile(r"\b(?:is|are|means|refers\s+to)\b", re.I)


def _key(u: str) -> str:
    try:
        return normalize_url(u)
    except FetchError:
        return u


WINDOW_WORDS = 220   # skill default: how far apart the words of one answer may sit


def units(page: dict, min_words: int) -> list:
    """Short sections whole; long sections as runs of neighbouring paragraphs of about
    WINDOW_WORDS words. Scoring a 900-word section whole lets words from unrelated paragraphs
    add up to a false 'answered'."""
    out = []
    for s in page.get("sections") or []:
        if not isinstance(s, dict):
            continue
        text = str(s.get("text") or "")
        nwords = s.get("words")
        if not isinstance(nwords, int):
            nwords = len(sktext.words(text))
        base = {"heading": str(s.get("heading") or "Intro"), "ordered_steps": s.get("ordered_steps") or 0}
        paras = [p for p in text.split("\n") if p.strip()]
        if nwords <= WINDOW_WORDS + 30 or len(paras) <= 1:
            out.append(dict(base, text=text, words=nwords))
            continue
        counts = [len(sktext.words(p)) for p in paras]
        for i in range(len(paras)):
            j, w = i, 0
            while j < len(paras) and (w == 0 or w + counts[j] <= WINDOW_WORDS):
                w += counts[j]
                j += 1
            out.append(dict(base, text="\n".join(paras[i:j]), words=w))
            if j == len(paras):
                break
    return out


def weights(need: set, target_terms: set) -> dict:
    """Words the sub-query shares with its parent query are on every page about the topic, so
    they count a quarter; the words that make the sub-query different carry the score."""
    if not need - target_terms:
        return {w: 1.0 for w in need}
    return {w: (0.25 if w in target_terms else 1.0) for w in need}


def unit_score(need: set, unit: dict, wt: dict | None = None) -> tuple:
    """Weighted share of the sub-query's words found in the passage; heading hits add a little.
    A heading alone tops out at 0.5, so a passage has to carry the answer."""
    if not need:
        return 0.0, set()
    wt = wt or {w: 1.0 for w in need}
    body = fc.terms(unit["text"])
    head = fc.terms(unit["heading"]) if unit["heading"] != "Intro" else set()
    found = need & body
    head_only = (need & head) - found
    both = {w for w in need & head & found if wt[w] >= 1.0}
    total = sum(wt.values())
    score = (sum(wt[w] for w in found) + 0.5 * sum(wt[w] for w in head_only)
             + 0.15 * sum(wt[w] for w in both)) / total
    return min(1.0, score), found


def excerpt(unit: dict, found: set, limit: int = 40, wt: dict | None = None) -> str:
    """Quote from the sentence holding the most of the sub-query's distinctive words (the words
    it does not share with the parent query), so the quote shows why the passage matched."""
    sents = [s for p in unit["text"].split("\n") for s in sktext.sentences(p)]
    if not sents or not found:
        return ""
    wt = wt or {}

    def hit(i):
        t = found & fc.terms(sents[i])
        return (sum(wt.get(w, 1.0) for w in t), len(t), -i)
    best = max(range(len(sents)), key=hit)
    if not found & fc.terms(sents[best]):
        return ""
    words = []
    for s in sents[best:]:
        words += s.split()
        if len(words) >= limit:
            break
    text = " ".join(words[:limit])
    return text + (" ..." if len(words) > limit else "")


def capitalised_names(text: str) -> set:
    names = set()
    for s in sktext.sentences(text):
        toks = re.findall(r"[A-Za-z][\w.+-]*", s)
        for t in toks[1:]:
            if t[0].isupper() and t not in ("I", "AI", "The", "A", "An") and len(t) > 1:
                names.add(t.rstrip("."))
    return names


def type_hints(sq: dict, unit: dict) -> list:
    """Return the format checks that failed. Each failure caps the candidate at partial?."""
    text, q = unit["text"], sq["text"]
    failed = []
    if sq["type"] == "comparison" or fc.COMPARE_RE.search(q):
        if len(capitalised_names(text)) < 2 or not CONTRAST.search(text):
            failed.append("comparison: needs two named options and a contrast")
    if fc.PRICE_RE.search(q) and not MONEY.search(text):
        failed.append("pricing: needs a price or a clear 'not public / contact sales'")
    if HOWTO_Q.search(q):
        steps = sum(1 for s in sktext.sentences(text.replace("\n", " ")) if STEP_SENT.search(s))
        if unit.get("ordered_steps", 0) < 3 and steps < 3:
            failed.append("how-to: needs a numbered list or at least three steps")
    if DEFINE_Q.search(q):
        first = (sktext.sentences(text.split("\n")[0]) or [""])[0]
        if not DEFINE_A.search(first):
            failed.append("definition: first sentence should say what it is")
    return failed


def score_one(sq: dict, page: dict, answered: float, partial: float, min_words: int,
              target_query: str = "") -> dict:
    cell = {"page": page["url"], "candidate": None, "score": 0.0, "evidence": None, "hints": []}
    if page.get("blockers"):
        cell["blocker"] = "; ".join(page["blockers"])
    if page.get("needs_js"):
        cell["candidate"] = "cannot_judge"
        cell["hints"].append("page text needs JavaScript; paste it to check")
        return cell
    if not page.get("sections"):
        cell["candidate"] = "cannot_judge"
        cell["hints"].append("no readable text on this page")
        return cell
    need = fc.terms(sq["text"])
    wt = weights(need, fc.terms(target_query))
    best, best_found, best_score = None, set(), -1.0
    for u in units(page, min_words):
        s, found = unit_score(need, u, wt)
        if (s, len(found)) > (best_score, len(best_found)):
            best, best_found, best_score = u, found, s
    cell["score"] = round(max(best_score, 0.0), 2)
    quote = excerpt(best, best_found, wt=wt) if best else ""
    if not quote:
        cell["candidate"] = "missing?"
        if best_score > 0:
            cell["hints"].append("only the heading matched; no passage to quote")
        return cell
    cell["evidence"] = {"page": page["url"], "heading": best["heading"], "excerpt": quote}
    if best_score >= answered:
        status = "answered?"
    elif best_score >= partial:
        status = "partial?"
    else:
        status = "missing?"
    if status == "answered?" and best["words"] < min_words:
        status = "partial?"
        cell["hints"].append(f"best passage is under {min_words} words")
    failed = type_hints(sq, best) if status != "missing?" else []
    if failed and status == "answered?":
        status = "partial?"
    cell["hints"] += failed
    cell["candidate"] = status
    return cell


def run(subq: dict, pages: dict, answered: float, partial: float, min_words: int, targets: dict | None) -> dict:
    by_url = {}
    for i, p in enumerate(pages.get("pages") or [], 1):
        if not isinstance(p, dict) or not p.get("url"):
            raise fc.SkillError(f"page {i} in the pages file has no 'url'; re-run audit_pages.py")
        if not isinstance(p.get("sections") or [], list):
            raise fc.SkillError(f"'sections' for {p['url']} should be a list; re-run audit_pages.py")
        by_url[_key(p["url"])] = p
        if p.get("final_url"):
            by_url.setdefault(_key(p["final_url"]), p)
    extra = {}
    if targets:
        for t in targets.get("targets") or []:
            if isinstance(t, dict) and t.get("query"):
                extra[fc.norm_query(t["query"])] = (t.get("cannibalisation") or {}).get("pages", [])
    cells, unmapped = [], []
    for i, t in enumerate(subq.get("targets") or [], 1):
        if not isinstance(t, dict) or not t.get("query"):
            raise fc.SkillError(f"target {i} in the sub-queries file has no 'query'; re-run check_subqueries.py")
        for sq in t.get("subqueries") or []:
            if not isinstance(sq, dict) or not sq.get("id") or not sq.get("text"):
                raise fc.SkillError(f"a sub-query under {t['query']!r} has no 'id' or 'text'; re-run check_subqueries.py")
            sq.setdefault("type", "")
            sq.setdefault("source", fc.GENERATED)
        check = list(t.get("pages_to_check") or ([t["top_page"]] if t.get("top_page") else []))
        for p in extra.get(fc.norm_query(t["query"]), []):
            if p not in check:
                check.append(p)
        if not check:
            unmapped.append(t["query"])
            continue
        for sq in t.get("subqueries", []):
            for url in check:
                base = {"target": t["query"], "target_id": t.get("id"), "subquery_id": sq["id"],
                        "text": sq["text"], "type": sq["type"], "source": sq["source"]}
                page = by_url.get(_key(url))
                if page is None:
                    cells.append({**base, "page": url, "candidate": "not_checked", "score": 0.0,
                                  "evidence": None, "hints": ["page missing from pages.json"]})
                    continue
                cells.append({**base, **score_one(sq, page, answered, partial, min_words, t["query"])})
    counts = {}
    for c in cells:
        counts[c["candidate"]] = counts.get(c["candidate"], 0) + 1
    return {"run_date": subq.get("run_date"),
            "thresholds": {"answered": answered, "partial": partial, "min_passage_words": min_words,
                           "note": "default cut-offs from this skill, not Google figures"},
            "counts": counts, "targets_without_page": unmapped, "cells": cells}


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Score sub-queries against page sections and quote evidence.",
                                 epilog=__doc__.split("Example:")[1], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--subqueries", required=True, help="subqueries.json from check_subqueries.py")
    ap.add_argument("--pages", required=True, help="pages.json from audit_pages.py")
    ap.add_argument("--targets", help="targets.json (adds the second page when two pages split a query)")
    ap.add_argument("--answered", type=float, default=0.6, help="word share for 'answered?' (default 0.6)")
    ap.add_argument("--partial", type=float, default=0.3, help="word share for 'partial?' (default 0.3)")
    ap.add_argument("--min-passage-words", type=int, default=40, help="shorter passages cannot count as answered (default 40)")
    ap.add_argument("--out", help="write JSON here (default stdout)")
    return ap


def main(argv=None) -> int:
    a = build_parser().parse_args(argv)
    if not (0 < a.partial < a.answered <= 1):
        raise fc.SkillError("thresholds must satisfy 0 < --partial < --answered <= 1")
    subq = fc.load_json(a.subqueries, "sub-queries")
    pages = fc.load_json(a.pages, "pages")
    targets = fc.load_json(a.targets, "targets") if a.targets else None
    if not subq.get("targets"):
        raise fc.SkillError("the sub-queries file has no targets; run check_subqueries.py first")
    if not pages.get("pages"):
        raise fc.SkillError("the pages file has no pages; run audit_pages.py first")
    out = run(subq, pages, a.answered, a.partial, a.min_passage_words, targets)
    fc.write_json(out, a.out)
    print(f"{len(out['cells'])} cells scored: " + ", ".join(f"{k} {v}" for k, v in sorted(out["counts"].items())),
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    fc.main_wrapper(main)
