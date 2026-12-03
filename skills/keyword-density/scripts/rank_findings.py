#!/usr/bin/env python3
"""Merge per-page and cross-page findings into one ranked fix list.

Severity 3 first, then 2, then 1. Inside a tier: repetition worth a read-through (S), missing main
query (P), pages overlapping (O), missing searcher words (C); then by
severity x (1 + log10(1 + page impressions)); then by URL, so output is the same on every run.

Example:
  python3 rank_findings.py --page-findings kd_run/page_findings.json \
      --overlap-findings kd_run/overlap_findings.json --targets kd_run/targets.json \
      --top 5 --out kd_run/report_data.json --csv kd_run/fixes.csv
"""
from __future__ import annotations

import argparse
import csv
import math
import os
import statistics
import sys

sys.dont_write_bytecode = True   # no compiled files with local paths left in the skill folder
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import kdlib  # noqa: E402

CATEGORY_ORDER = {"S": 0, "P": 1, "O": 2, "C": 3}
CATEGORY_NAME = {"S": "repetition worth a read-through", "P": "main query missing from key places",
                 "O": "pages overlapping", "C": "searcher words the page lacks"}


def score(sev: int, impressions: float) -> float:
    return round(sev * (1 + math.log10(1 + max(0.0, impressions or 0))), 3)


def page_items(pf: dict) -> list:
    items = []
    for p in pf.get("pages", []):
        f = {x["id"]: x for x in p.get("findings", [])}
        impr = p.get("page_impressions") or p.get("impressions") or 0
        # S: stuffing review
        signals = [k for k in ("stuff_density", "stuff_run", "stuff_list") if k in f]
        th = pf.get("meta", {}).get("thresholds", {})
        strong = th.get("strong_density", 3.0)
        dens = max(p["count"]["grouped_density"],
                   f["stuff_density"]["evidence"].get("grouped_density", 0) if "stuff_density" in f else 0)
        if dens > strong and p["count"]["total_words"] >= th.get("min_words_density", 300):
            signals.append("strong_density")    # rule 6: a second signal, one severity step up
        if signals:
            sev = min(3, 1 + len(set(signals)))
            named = [k for k in ("stuff_density", "stuff_run") if k in f and f[k]["evidence"].get("named_term")]
            if named and "stuff_list" not in signals and \
                    all(k in named for k in signals if k in ("stuff_density", "stuff_run")):
                sev = max(1, sev - 1)   # a product or proper name repeated: worth a look, rarely a fix
            if signals == ["stuff_list"] and all(b.get("mostly_links") for b in f["stuff_list"]["evidence"]["blocks"]):
                sev = 1                 # only footer/hidden link lists (tags, navigation)
            items.append({"category": "S", "url": p["url"], "query": p["query"], "query_source": p["source"],
                          "severity": sev, "impressions": impr, "signals": signals,
                          "spam_policy_example": p.get("spam_policy_example", False),
                          "named_term": bool(named),
                          "evidence": {k: f[k]["evidence"] for k in signals if k in f},
                          "density": p["count"]["grouped_density"]})
        # P: missing placement
        if "place_summary" in f:
            missing = f["place_summary"]["evidence"]["missing"]
            sev = min(3, len(missing))
            if p["source"] == "guessed":
                sev = max(1, sev - 1)
            elif p["source"] == "low_data":
                # a top query with a handful of impressions is often a stray long-tail search:
                # report it, but below every page with real search demand
                sev = 1
            items.append({"category": "P", "url": p["url"], "query": p["query"], "query_source": p["source"],
                          "severity": sev, "impressions": impr, "missing": missing,
                          "natural_variants": p["placement"].get("natural_variants", []),
                          "evidence": f["place_summary"]["evidence"]})
        # C: coverage gaps
        if "gap_terms" in f:
            qs = f["gap_terms"]["evidence"]["queries"]
            sev = 2 if (any(q["impressions"] >= 100 for q in qs) or f["gap_terms"]["evidence"]["total"] >= 3) else 1
            items.append({"category": "C", "url": p["url"], "query": p["query"], "query_source": p["source"],
                          "severity": sev, "impressions": impr, "evidence": f["gap_terms"]["evidence"]})
    return items


def overlap_items(of: dict, impr_of) -> list:
    items = []
    th = of.get("meta", {}).get("thresholds", {})
    body_t, title_t = th.get("body_sim", 0.7), th.get("title_jaccard", 0.8)
    for g in of.get("same_query", []):
        urls = [m["url"] for m in g["pages"]]
        trusted = set(g.get("trusted_pages", urls))
        pairs = [x for x in g.get("pairs", []) if set(x["pages"]) <= trusted]
        if any(x["body_similarity"] >= body_t for x in pairs):
            sev = 3
        elif any(max(x["title_similarity"], x["h1_similarity"]) >= title_t for x in pairs):
            sev = 2
        else:
            sev = 1
        items.append({"category": "O", "kind": "same_query", "url": sorted(urls)[0], "pages": sorted(urls),
                      "query": g["pages"][0]["query"], "severity": sev,
                      "impressions": max(impr_of(u) for u in urls), "evidence": g})
    for g in of.get("templated", []):
        sev = 3 if g["size"] >= 5 else 2
        items.append({"category": "O", "kind": "templated", "url": g["pages"][0], "pages": g["pages"],
                      "query": "", "severity": sev, "impressions": max(impr_of(u) for u in g["pages"]),
                      "evidence": g})
    # rule 22: near-identical titles, a light sign that two pages may compete (pairs already in a
    # same-query group are covered there)
    grouped = {frozenset(x["pages"]) for g in of.get("same_query", []) for x in g.get("pairs", [])}
    for x in of.get("similar_titles", []):
        if frozenset(x["pages"]) in grouped:
            continue
        urls = sorted(x["pages"])
        items.append({"category": "O", "kind": "similar_titles", "url": urls[0], "pages": urls, "query": "",
                      "severity": 1, "impressions": max(impr_of(u) for u in urls), "evidence": x})
    return items


def low_priority_context(pages: list) -> list:
    """Per page: meta description or slug without the query (rule 13), missing or several H1s and
    title length (rule 11). Context only, never a fix on its own."""
    out = []
    for p in pages:
        pl = p.get("placement", {})
        f = {x["id"]: x for x in p.get("findings", [])}
        row = {}
        if "place_meta" in f:
            row["query_missing_from"] = f["place_meta"]["evidence"].get("missing", [])
        if pl.get("h1_note"):
            row["h1_note"] = pl["h1_note"]
        if pl.get("checked"):
            row["title_length"] = pl.get("title_length", 0)
        if row.get("query_missing_from") or row.get("h1_note"):
            out.append(dict({"url": p["url"], "query": p.get("query", "")}, **row))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Rank keyword-density findings into a fix list.")
    ap.add_argument("--page-findings", required=True)
    ap.add_argument("--overlap-findings", help="overlap_findings.json (skip for a single page)")
    ap.add_argument("--targets", help="targets.json, for page impressions and query sources")
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--out", help="report_data.json (default stdout)")
    ap.add_argument("--csv", help="fixes.csv with every finding")
    a = ap.parse_args(argv)

    pf = kdlib.load_json(a.page_findings, "page findings")
    of = kdlib.load_json(a.overlap_findings, "overlap findings") if a.overlap_findings else {}
    td = kdlib.load_json(a.targets, "targets") if a.targets else {}
    pf["pages"] = kdlib.records_with_url(pf.get("pages"), "page finding")
    impr = {kdlib.norm_url(t["url"]): t.get("page_impressions") or t.get("impressions") or 0
            for t in kdlib.records_with_url(td.get("targets"), "target")}
    for p in pf.get("pages", []):
        impr.setdefault(kdlib.norm_url(p["url"]), p.get("page_impressions") or p.get("impressions") or 0)

    def impr_of(u):
        return impr.get(kdlib.norm_url(u), 0)

    items = page_items(pf) + overlap_items(of, impr_of)
    for it in items:
        it["category_name"] = CATEGORY_NAME[it["category"]]
        it["score"] = score(it["severity"], it["impressions"])
    items.sort(key=lambda it: (-it["severity"], CATEGORY_ORDER[it["category"]], -it["score"], it["url"],
                               it.get("kind", "")))
    for i, it in enumerate(items, 1):
        it["rank"] = i

    pages = pf.get("pages", [])
    dens = [p["count"]["grouped_density"] for p in pages]
    srcmeta = pf.get("meta", {}).get("source_meta", {})
    counts = {c: sum(1 for it in items if it["category"] == c) for c in CATEGORY_ORDER}
    report = {
        "framing": kdlib.FRAMING,
        "pages_checked": len(pages),
        "pages_skipped": srcmeta.get("skipped", {}),
        "unreadable": pf.get("meta", {}).get("unreadable", []),
        "query_sources": {s: sum(1 for p in pages if p["source"] == s) for s in ("gsc", "low_data", "user", "guessed")},
        "gsc_meta": td.get("meta", {}),
        "counts": counts,
        "pages_with_findings": len({it["url"] for it in items if it["category"] != "O"}),
        "density_context": {"median": round(statistics.median(dens), 2) if dens else 0.0,
                            "max": max(dens) if dens else 0.0,
                            "note": "Context only. There is no target to hit."},
        "thresholds": dict(pf.get("meta", {}).get("thresholds", {}), **of.get("meta", {}).get("thresholds", {})),
        "heuristics_note": "Repetition, list, heading and similarity thresholds are this skill's heuristics, not Google's.",
        "counting": pf.get("meta", {}).get("counting", ""),
        "spam_policy_examples": sorted({it["url"] for it in items if it.get("spam_policy_example")}),
        "distribution_notes": [{"url": p["url"], "thirds": f["evidence"]["thirds"]}
                               for p in pages for f in p["findings"] if f["id"] == "distribution"],
        "possible_same_query": [[m["url"] for m in g["pages"]] for g in of.get("possible_same_query", [])],
        "unmatched_site_queries": td.get("unmatched_site_queries", []),
        "similar_titles": of.get("similar_titles", []),
        "similar_h1s": of.get("similar_h1s", []),
        "similar_body": of.get("similar_body", []),
        "low_priority_context": low_priority_context(pages),
        "gsc_pages_not_crawled": td.get("gsc_pages_not_crawled", []),
        "non_english_pages": srcmeta.get("non_english_pages", []),
        "truncated_pages": srcmeta.get("truncated_pages", []),
        "capped_pages": srcmeta.get("capped_pages", []),
        "brand_drops": td.get("brand_drops", [])[:50],
        "top": items[:max(0, a.top)],
        "all_count": len(items),
    }
    if a.csv:
        with open(a.csv, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["rank", "severity", "category", "url", "other_pages", "query", "query_source",
                        "impressions", "detail"])
            for it in items:
                if it["category"] == "S":
                    detail = "signals: " + ", ".join(it["signals"])
                elif it["category"] == "P":
                    detail = "missing from: " + ", ".join(it["missing"])
                elif it["category"] == "C":
                    detail = "; ".join(q["query"] for q in it["evidence"]["queries"])
                else:
                    detail = it.get("kind", "")
                others = " ".join(u for u in it.get("pages", []) if u != it["url"])
                w.writerow([it["rank"], it["severity"], it["category_name"], it["url"], others, it.get("query", ""),
                            it.get("query_source", ""), int(it["impressions"] or 0), detail])
    report["all"] = items
    kdlib.dump_json(report, a.out)
    return 0


if __name__ == "__main__":
    kdlib.run(main)
