#!/usr/bin/env python3
"""Score every query in a Search Console export (or a pasted keyword list) for AI Overview
likelihood, drop branded and tiny queries, and pick the queries most worth a live check.

    python3 aio_prepare.py --queries gsc_queries.csv --brand "acme,acme inc" --period-days 90 \\
        --out prepared.json --requests-out requests.json

Inputs: a Search Console CSV/JSON with a query column (query,clicks,impressions,ctr,position; a
page column is fine, rows are aggregated per query), or a plain text file with one keyword per
line (impressions unknown, so the tiny-query filter is skipped and the output says so).

No network. requests.json holds ready-to-send SERP request parameters; the agent sends them only
after the user approves. The cost estimate is the worst case ($0.006 per query).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from aio_common import (AioError, COST_PER_QUERY_USD, LOCATION_CODES, read_gsc, read_text, run,  # noqa: E402
                        write_json)
import aio_likelihood as lk  # noqa: E402
from seokit import gsc, text as tx  # noqa: E402

SEED = 20261203
DFS_ENDPOINT = "/v3/serp/google/organic/live/advanced"


def _ctr_curve():
    with open(os.path.join(HERE, "data", "ctr_curve.json"), encoding="utf-8") as fh:
        d = json.load(fh)
    return {int(k): v for k, v in d["by_position"].items()}, d["beyond_10"]


CURVE, BEYOND = _ctr_curve()


def expected_ctr(position: float) -> float:
    if not position or position <= 0:
        return BEYOND
    p = int(round(position))
    return CURVE.get(max(1, p), BEYOND)


def read_input(src: str):
    """Return (rows, mode). mode is 'gsc' or 'paste'."""
    text = read_text(src)
    if not text.strip():
        raise AioError("The queries file is empty.")
    try:
        rows = read_gsc(text, is_text=True)
        if "query" not in rows[0]:
            raise AioError("The Search Console file has no query column. Export the Queries tab "
                           "(or query+page), not the Pages tab.")
        return rows, "gsc"
    except gsc.GscError as e:
        if "Could not find Search Console columns" not in str(e):
            raise
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    looks_tabular = src.lower().endswith((".csv", ".tsv")) or any(ln.count(",") >= 2 or "\t" in ln
                                                                   for ln in lines[:5])
    if looks_tabular:
        raise AioError("This looks like a CSV, but no query/clicks/impressions header was found. "
                       "Check the first line of the file.")
    return [{"query": ln} for ln in lines], "paste"


def aggregate(rows: list) -> list:
    agg = {}
    for r in rows:
        q = (r.get("query") or "").strip()
        if not q:
            continue
        key = re.sub(r"\s+", " ", q.lower())
        a = agg.setdefault(key, {"query": q, "clicks": 0.0, "impressions": 0.0, "_pos": 0.0, "pages": {},
                                 "has_metrics": False})
        imp = float(r.get("impressions", 0) or 0)
        if "impressions" in r or "clicks" in r:
            a["has_metrics"] = True
        a["clicks"] += float(r.get("clicks", 0) or 0)
        a["impressions"] += imp
        a["_pos"] += float(r.get("position", 0) or 0) * max(imp, 1e-9)
        if r.get("page"):
            a["pages"][r["page"]] = a["pages"].get(r["page"], 0.0) + imp
    out = []
    for a in agg.values():
        imp = a["impressions"]
        a["position"] = round(a.pop("_pos") / imp, 2) if imp > 0 else None
        a["ctr"] = round(a["clicks"] / imp, 4) if imp > 0 else None
        pages = sorted(a["pages"], key=lambda p: -a["pages"][p])
        a["pages"] = pages
        a["top_page"] = pages[0] if pages else None
        out.append(a)
    return out


def _norm_tokens(s: str) -> list:
    return tx.words(re.sub(r"[^\w\s'-]", " ", s.lower()).replace("-", " "))


def brand_match(query: str, brands: list):
    """Return the matching brand term, or None. Case- and punctuation-insensitive, also matches the
    brand written without spaces (acme inc = acmeinc)."""
    qt = _norm_tokens(query)
    joined = set()
    for n in (1, 2, 3):
        for i in range(len(qt) - n + 1):
            joined.add("".join(qt[i:i + n]))
    for b in brands:
        bt = _norm_tokens(b)
        if not bt:
            continue
        n = len(bt)
        if any(qt[i:i + n] == bt for i in range(len(qt) - n + 1)) or "".join(bt) in joined:
            return b
    return None


def pick_check_list(kept: list, budget: int, validate: int, paste: bool):
    """Return (main, validation, v_size). Main = High/Medium by traffic at stake; validation is a
    stratified random sample across all buckets with a fixed seed."""
    budget = max(0, budget)
    if budget >= 30:
        v = min(max(validate, 10), budget)
    else:
        v = 0
    cands = [q for q in kept if q["bucket"] in ("High", "Medium")]
    if paste:
        cands.sort(key=lambda q: (-q["score"], q["query"]))
    else:
        cands.sort(key=lambda q: (-q["traffic_at_stake"], -q["score"], q["query"]))
    main = cands[: budget - v]
    chosen = {q["query"] for q in main}
    rng = random.Random(SEED)
    pools = {}
    for b in ("High", "Medium", "Low"):
        pool = sorted([q for q in kept if q["bucket"] == b and q["query"] not in chosen], key=lambda q: q["query"])
        rng.shuffle(pool)
        pools[b] = pool
    val = []
    while len(val) < v and any(pools.values()):
        for b in ("High", "Medium", "Low"):
            if pools[b] and len(val) < v:
                val.append(pools[b].pop())
    return main, val, v


def build_requests(queries: list, provider: str, country: str, language: str, device: str, loc: int) -> dict:
    out = {"provider": provider, "count": len(queries)}
    if provider in ("dataforseo", "both"):
        out["dataforseo"] = {
            "endpoint": DFS_ENDPOINT,
            "note": "Send each task with the MCP api_request tool (noAiMode: true so the full ai_overview "
                    "item comes back) or the DataForSEO CLI. Save each raw response as one JSON file.",
            "tasks": [{"keyword": q["query"], "location_code": loc, "language_code": language,
                       "device": device, "depth": 20, "load_async_ai_overview": True} for q in queries],
        }
    if provider in ("serpapi", "both"):
        out["serpapi"] = {
            "endpoint": "https://serpapi.com/search.json",
            "note": "If the response's ai_overview holds a page_token, request it at once (it expires "
                    "within a minute) and save {\"initial\": ..., \"followup\": ...} as one file.",
            "tasks": [{"engine": "google", "q": q["query"], "gl": country, "hl": language,
                       "device": device, "num": 20} for q in queries],
        }
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--queries", required=True, help="Search Console CSV/JSON, or a text file of keywords, or -")
    ap.add_argument("--brand", default="", help='comma-separated brand terms, e.g. "acme,acme inc"')
    ap.add_argument("--min-impressions", type=float, default=100, help="floor per 90 days (default 100)")
    ap.add_argument("--period-days", type=int, default=90, help="days the export covers (default 90)")
    ap.add_argument("--check-budget", type=int, default=50, help="max queries to check live (default 50)")
    ap.add_argument("--validate-sample", type=int, default=20, help="validation queries when budget >= 30")
    ap.add_argument("--topics", help="JSON {query: topic} written by the agent (rule 9)")
    ap.add_argument("--country", default="us")
    ap.add_argument("--language", default="en")
    ap.add_argument("--device", default="desktop", choices=["desktop", "mobile"])
    ap.add_argument("--location-code", type=int, help="DataForSEO location code if the country is not built in")
    ap.add_argument("--provider", default="dataforseo", choices=["dataforseo", "serpapi", "both"])
    ap.add_argument("--out", help="prepared JSON (default stdout)")
    ap.add_argument("--requests-out", help="write request parameters for the check list here")
    a = ap.parse_args()

    if a.period_days <= 0:
        raise AioError("--period-days must be a positive number of days.")
    country = a.country.strip().lower()
    loc = a.location_code or LOCATION_CODES.get(country)
    if loc is None:
        raise AioError(f"No built-in location code for country '{a.country}'. Pass --location-code.")

    rows, mode = read_input(a.queries)
    paste = mode == "paste"
    queries = aggregate(rows)
    if not paste and not any(q["has_metrics"] for q in queries):
        paste = True
    warnings, notes = [], []
    if len(rows) == 1000:
        warnings.append("Export looks capped (exactly 1,000 rows); the long tail is missing. Use the Search "
                        "Console MCP route or several filtered exports for a full picture.")
    brands = [b.strip() for b in a.brand.split(",") if b.strip()]
    if not brands:
        warnings.append("No brand given, branded queries kept.")
        print("Warning: no brand given, branded queries kept.", file=sys.stderr)
    floor = math.ceil(a.min_impressions * a.period_days / 90)
    if paste:
        notes.append("Pasted list: impressions unknown, so the tiny-query filter (rule 12) was skipped and "
                     "the check list is ordered by score.")

    topics = lk.load_topics(a.topics)
    if topics is None:
        notes.append("No topics file given: topics guessed from keywords (weak). The agent should assign "
                     "topics and re-run with --topics.")
    dropped = {"branded": [], "tiny": []}
    kept = []
    for q in queries:
        term = brand_match(q["query"], brands) if brands else None
        if term:
            dropped["branded"].append({"query": q["query"], "term": term, "impressions": q["impressions"]})
            continue
        if not paste and q["impressions"] < floor:
            dropped["tiny"].append({"query": q["query"], "impressions": q["impressions"]})
            continue
        s = lk.score_with_topics(q["query"], topics)
        rec = {k: v for k, v in q.items() if k != "has_metrics"}
        if paste:
            for k in ("clicks", "impressions", "ctr", "position"):
                rec[k] = None
        rec.update(s)
        rec["traffic_at_stake"] = (round(q["impressions"] * (1 - expected_ctr(q["position"] or 0)), 1)
                                   if not paste else None)
        rec["check"] = None
        kept.append(rec)

    if not kept:
        raise AioError("No queries left after the brand and impression filters. Lower --min-impressions "
                       "or check the --brand terms.")
    main_list, val, v = pick_check_list(kept, a.check_budget, a.validate_sample, paste)
    for q in main_list:
        q["check"] = "priority"
    for q in val:
        q["check"] = "validation"
    check = main_list + val
    if v == 0:
        notes.append("Live budget under 30 queries: no validation sample, so the likelihood buckets stay untested.")
    cost = round(len(check) * COST_PER_QUERY_USD, 3)
    print(f"Check list: {len(check)} queries. Estimated worst-case cost: ${cost:.3f} "
          f"(${COST_PER_QUERY_USD} per query).", file=sys.stderr)

    counts = {"rows_read": len(rows), "queries_read": len(queries), "kept": len(kept),
              "dropped_branded": len(dropped["branded"]), "dropped_tiny": len(dropped["tiny"])}
    for b in ("High", "Medium", "Low"):
        counts[b] = sum(1 for q in kept if q["bucket"] == b)
    kept.sort(key=lambda q: (-q["score"], -(q["impressions"] or 0), q["query"]))
    out = {
        "input": {"mode": "paste" if paste else "gsc", "source": os.path.basename(a.queries),
                  "period_days": a.period_days},
        "settings": {"brand": brands, "impression_floor": None if paste else floor,
                     "impression_floor_note": "rule of thumb: 100 impressions per 90 days, scaled",
                     "thresholds": {"high": lk.HIGH, "medium": lk.MEDIUM},
                     "thresholds_note": "bucket thresholds are rules of thumb; the score is a ranking aid, "
                                        "not a probability",
                     "country": country, "language": a.language, "device": a.device, "location_code": loc,
                     "check_budget": a.check_budget, "seed": SEED},
        "counts": counts,
        "queries": kept,
        "dropped": dropped,
        "check_list": [q["query"] for q in check],
        "validation_sample_size": v,
        "buckets_tested": v > 0,
        "estimated_cost_usd": cost,
        "caveats": lk.CAVEATS,
        "warnings": warnings,
        "notes": notes,
    }
    write_json(out, a.out)
    if a.requests_out:
        write_json(build_requests(check, a.provider, country, a.language, a.device, loc), a.requests_out)
    return 0


if __name__ == "__main__":
    run(main)
