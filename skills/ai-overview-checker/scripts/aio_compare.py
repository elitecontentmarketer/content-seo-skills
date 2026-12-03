#!/usr/bin/env python3
"""Compare two equal Search Console periods (query+page) and sort every row into: ranking loss,
demand changed, click loss at steady rank (the only bucket where an AI Overview is a candidate
cause), and the rest. Then rank pages by clicks lost on likely-AI-Overview searches.

    python3 aio_compare.py --before before.csv --after after.csv --before-days 90 --after-days 90 \\
        --prepared prepared.json [--observations observations.json] [--eligibility eligibility.json] \\
        [--ai-report ai_report.csv] [--out compare.json] [--csv-out pages.csv]

Period lengths come from the user (or a sidecar file <csv>.json with {"days": 90, "start": "YYYY-MM-DD"}).
Unequal lengths are refused, because the comparison would not be fair.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from aio_prepare import brand_match  # noqa: E402
from aio_common import AioError, load_json, normalise_url, read_gsc, run, write_csv, write_json  # noqa: E402
from seokit import gsc  # noqa: E402

NOISE_MIN_CLICKS = 10
NOISE_SHARE = 0.10
EXPORT_CAP = 1000

LABEL_TEXT = {
    "observed": "confirmed AI Overview (observed)",
    "probable": "probable (inferred)",
    "possible": "possible",
    "absent_seen": "no AI Overview seen in this check",
    "unclear": "click loss, cause unclear",
}
AI_RANKED = ("observed", "probable")


def _sidecar(path: str) -> dict:
    p = path + ".json"
    if os.path.exists(p):
        d = load_json(p)
        return d if isinstance(d, dict) else {}
    return {}


def read_period(path: str) -> dict:
    rows = read_gsc(path, need=("query", "page"))
    out = {}
    for r in rows:
        key = (r["query"].strip().lower(), normalise_url(r["page"]))
        a = out.setdefault(key, {"query": r["query"].strip(), "page": r["page"].strip(),
                                 "clicks": 0.0, "impressions": 0.0, "_pos": 0.0})
        imp = float(r.get("impressions", 0) or 0)
        a["clicks"] += float(r.get("clicks", 0) or 0)
        a["impressions"] += imp
        a["_pos"] += float(r.get("position", 0) or 0) * max(imp, 1e-9)
    for a in out.values():
        a["position"] = round(a.pop("_pos") / a["impressions"], 2) if a["impressions"] > 0 else None
        a["ctr"] = round(a["clicks"] / a["impressions"], 4) if a["impressions"] > 0 else None
    return out


def classify(b: dict, a: dict, pos_tol: float, demand_tol: float, min_imp: float) -> tuple:
    bi, ai = b["impressions"], a["impressions"]
    bc, ac = b["clicks"], a["clicks"]
    if bi == 0 and ai == 0:
        return "too_small", "no impressions in either period"
    if bi == 0:
        return "new_query", "no impressions before"
    if ai == 0:
        return "lost_query", "no impressions after"
    if max(bi, ai) < min_imp:
        return "too_small", f"under {min_imp:g} impressions in both periods"
    dpos = (a["position"] or 0) - (b["position"] or 0)
    # A ranking drop comes first: falling from position 24 to 40 also cuts impressions, so that
    # impression change is a symptom of the ranking loss, not a change in demand.
    if dpos >= pos_tol and ac < bc:
        return "ranking_loss", f"position {b['position']:g} to {a['position']:g}"
    if abs(ai / bi - 1) > demand_tol:
        return "demand_changed", f"impressions changed {ai / bi - 1:+.0%}: CTR comparison unreliable"
    if dpos <= -pos_tol:
        return "ranking_gain", f"position {b['position']:g} to {a['position']:g}"
    lost = bc - ac
    if abs(dpos) < pos_tol and lost >= max(NOISE_MIN_CLICKS, NOISE_SHARE * bc):
        return "click_loss_steady_rank", (f"lost {lost:g} clicks at steady rank ({b['position']:g} to "
                                          f"{a['position']:g}) and steady demand")
    return "steady", "no meaningful click change"


def label_for(query: str, prepared: dict, dropped: set, obs: dict) -> tuple:
    key = query.strip().lower()
    o = obs.get(key)
    if o and not o["conditions"].get("stale"):
        c = o["conditions"]
        where = f"{c.get('checked_at')}, {(c.get('country') or '').upper()}, {c.get('device')}"
        if o["status"] == "present":
            return "observed", [f"AI Overview seen in a live check ({where})"]
        if o["status"] == "absent":
            return "absent_seen", [f"no AI Overview seen in a live check ({where}); not proof of none"]
    ev = []
    if o and o["conditions"].get("stale"):
        ev.append("live check is older than 30 days; ignored")
    elif o and o["status"] == "unknown":
        ev.append("live check failed (unknown); using the likelihood score")
    q = prepared.get(key)
    if not q:
        ev.append("query was filtered out before scoring (branded or tiny)" if key in dropped
                  else "query not in the prepared list")
        return "unclear", ev
    ev.append(f"{q['bucket']} likelihood: " + "; ".join(q.get("evidence", [])[:2]))
    return {"High": "probable", "Medium": "possible"}.get(q["bucket"], "unclear"), ev


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--before", required=True)
    ap.add_argument("--after", required=True)
    ap.add_argument("--before-days", type=int)
    ap.add_argument("--after-days", type=int)
    ap.add_argument("--before-start", help="first day of the before period, YYYY-MM-DD (for the 16-month check)")
    ap.add_argument("--now", help="today's date YYYY-MM-DD (for tests)")
    ap.add_argument("--prepared", required=True)
    ap.add_argument("--observations")
    ap.add_argument("--eligibility")
    ap.add_argument("--ai-report", help="Search Console generative AI report export (page level)")
    ap.add_argument("--position-tol", type=float, default=1.0)
    ap.add_argument("--demand-tol", type=float, default=0.30)
    ap.add_argument("--min-impressions", type=float,
                    help="smallest row worth judging (default 100 per 90 days, scaled to the period length)")
    ap.add_argument("--out")
    ap.add_argument("--csv-out", help="pages table as CSV")
    a = ap.parse_args()

    sb, sa = _sidecar(a.before), _sidecar(a.after)
    bd = a.before_days or sb.get("days")
    ad = a.after_days or sa.get("days")
    if not bd or not ad:
        raise AioError("Give the length of each period with --before-days and --after-days "
                       "(a CSV cannot tell which dates it covers).")
    if int(bd) != int(ad):
        raise AioError(f"The two periods are {bd} and {ad} days; use equal lengths so the comparison is fair.")
    notes, warnings = [], []
    if a.min_impressions is None:
        a.min_impressions = max(1.0, round(100 * int(bd) / 90))
    start = a.before_start or sb.get("start")
    now = dt.date.fromisoformat(a.now) if a.now else dt.date.today()
    if start:
        try:
            s = dt.date.fromisoformat(start)
        except ValueError:
            raise AioError("--before-start must be a date like 2026-06-01.") from None
        if (now.year - s.year) * 12 + (now.month - s.month) > 16:
            warnings.append("The before period starts more than 16 months ago; Search Console keeps only "
                            "16 months, so that data may be incomplete.")

    before, after = read_period(a.before), read_period(a.after)
    prep = load_json(a.prepared)
    prepared = {q["query"].strip().lower(): q for q in prep.get("queries", [])}
    brands = list(prep.get("settings", {}).get("brand") or [])
    dropped = {d["query"].strip().lower() for k in ("branded", "tiny") for d in prep.get("dropped", {}).get(k, [])}
    obs = {}
    if a.observations:
        for o in load_json(a.observations).get("observations", []):
            if o.get("query"):
                obs[o["query"].strip().lower()] = o

    zero = {"clicks": 0.0, "impressions": 0.0, "position": None, "ctr": None}
    rows = []
    for key in sorted(set(before) | set(after)):
        b = before.get(key) or dict(zero, query=after[key]["query"], page=after[key]["page"])
        af = after.get(key) or dict(zero, query=b["query"], page=b["page"])
        bterm = brand_match(b["query"], brands) if brands else None
        if bterm:
            bucket, why = "branded", f"branded query (matches '{bterm}'), left out of the AI Overview analysis"
        else:
            bucket, why = classify(b, af, a.position_tol, a.demand_tol, a.min_impressions)
        row = {"query": b["query"], "page": af["page"] if key in after else b["page"], "page_key": key[1],
               "clicks_before": b["clicks"], "clicks_after": af["clicks"],
               "impressions_before": b["impressions"], "impressions_after": af["impressions"],
               "position_before": b["position"], "position_after": af["position"],
               "ctr_before": b["ctr"], "ctr_after": af["ctr"],
               "clicks_lost": max(0.0, b["clicks"] - af["clicks"]), "bucket": bucket, "evidence": [why],
               "ai_label": None, "ai_label_text": None, "label": "observed"}
        if bucket == "click_loss_steady_rank":
            lab, ev = label_for(b["query"], prepared, dropped, obs)
            row["ai_label"], row["ai_label_text"] = lab, LABEL_TEXT[lab]
            row["label"] = "observed" if lab in ("observed", "absent_seen") else "likely" if lab != "unclear" else "unknown"
            row["evidence"] += ev
        rows.append(row)

    # pages ---------------------------------------------------------------
    elig = {}
    if a.eligibility:
        for p in load_json(a.eligibility).get("pages", []):
            elig[normalise_url(p["url"])] = p
            if p.get("final_url"):
                elig.setdefault(normalise_url(p["final_url"]), p)
    ai = {}
    ai_rows = 0
    if a.ai_report:
        for r in read_gsc(a.ai_report, need=("page", "impressions")):
            ai_rows += 1
            k = normalise_url(r["page"])
            ai[k] = ai.get(k, 0.0) + float(r.get("impressions", 0) or 0)
        if ai_rows == EXPORT_CAP:
            warnings.append("The generative AI report export has exactly 1,000 rows, so it is capped; "
                            "the tail is missing and a page absent from it may still have AI impressions.")
    pages = {}
    for r in rows:
        p = pages.setdefault(r["page_key"], {
            "page": r["page"], "clicks_before": 0.0, "clicks_after": 0.0, "ai_clicks_lost": 0.0,
            "possible_clicks_lost": 0.0, "unclear_clicks_lost": 0.0, "queries_observed": 0, "queries_probable": 0,
            "high_or_observed_queries": 0, "cited": 0, "domain_cited_other_page": 0, "not_cited": 0,
            "citation_unknown": 0,
            "eligible": None, "eligibility_problems": [], "ai_impressions": None, "action": None, "top_queries": []})
        p["clicks_before"] += r["clicks_before"]
        p["clicks_after"] += r["clicks_after"]
        lab = r["ai_label"]
        if lab in AI_RANKED:
            p["ai_clicks_lost"] += r["clicks_lost"]
            p["queries_" + lab] += 1
            p["top_queries"].append(r["query"])
        elif lab == "possible":
            p["possible_clicks_lost"] += r["clicks_lost"]
        elif lab == "unclear":
            p["unclear_clicks_lost"] += r["clicks_lost"]
        qk = r["query"].strip().lower()
        o = obs.get(qk)
        if (prepared.get(qk, {}).get("bucket") == "High") or (o and o["status"] == "present"):
            p["high_or_observed_queries"] += 1
        if o and o["status"] == "present":
            uc = o.get("user_citation")
            cited_here = uc == "cited" and normalise_url(o.get("user_page_cited") or "") == r["page_key"]
            if cited_here:
                p["cited"] += 1
            elif uc in ("cited", "domain_cited_other_page"):
                p["domain_cited_other_page"] += 1
            elif uc == "not_cited":
                p["not_cited"] += 1
            else:  # hidden redirect links: cannot tell, never counted as "not cited"
                p["citation_unknown"] += 1
    for k, p in pages.items():
        e = elig.get(k)
        if e:
            p["eligible"] = e.get("eligible")
            p["eligibility_problems"] = e.get("problems", [])
        if a.ai_report:
            imp = ai.get(k)
            p["ai_impressions"] = imp if imp is not None else (None if ai_rows == EXPORT_CAP else 0.0)
            fell = p["clicks_after"] < p["clicks_before"]
            if imp and fell:
                p["action"] = "keep AI visibility, add a reason to click"
            elif p["ai_impressions"] == 0 and p["high_or_observed_queries"] >= 2:
                p["action"] = "candidate: answer the question more directly"
        p["top_queries"] = p["top_queries"][:5]
        for f in ("clicks_before", "clicks_after", "ai_clicks_lost", "possible_clicks_lost", "unclear_clicks_lost"):
            p[f] = round(p[f], 1)
    plist = sorted(pages.values(), key=lambda p: (-p["ai_clicks_lost"], -p["possible_clicks_lost"],
                                                   -(p["clicks_before"] - p["clicks_after"]), p["page"]))
    top = [p for p in plist if p["ai_clicks_lost"] > 0][:5]

    buckets = {}
    for r in rows:
        buckets[r["bucket"]] = buckets.get(r["bucket"], 0) + 1
    labels = {}
    for r in rows:
        if r["ai_label"]:
            labels[r["ai_label"]] = labels.get(r["ai_label"], 0) + 1
    notes.append("Only 'click_loss_steady_rank' rows can point to an AI Overview. Low-likelihood rows there are "
                 "listed as 'cause unclear', never as AI.")
    notes.append(f"Noise floor (rule of thumb): a row counts as a click loss only when it lost at least "
                 f"{NOISE_MIN_CLICKS} clicks and at least {NOISE_SHARE:.0%} of its earlier clicks.")
    notes.append("The generative AI report is joined on page only; it never tells us which queries showed an overview.")
    out = {"period_days": int(bd), "buckets": buckets, "labels": labels, "top_pages": top, "pages": plist,
           "rows": rows, "warnings": warnings, "notes": notes,
           "totals": {"rows": len(rows), "ai_clicks_lost": round(sum(p["ai_clicks_lost"] for p in plist), 1)}}
    write_json(out, a.out)
    if a.csv_out:
        readable = {True: "yes", False: "no", None: "not checked", "unknown": "unknown"}
        table = [dict(p, eligible=readable.get(p["eligible"], p["eligible"])) for p in plist]
        write_csv(table, ["page", "ai_clicks_lost", "possible_clicks_lost", "unclear_clicks_lost", "clicks_before",
                          "clicks_after", "queries_observed", "queries_probable", "cited", "domain_cited_other_page",
                          "not_cited", "citation_unknown", "eligible", "eligibility_problems", "ai_impressions", "action", "top_queries"],
                  a.csv_out)
    return 0


if __name__ == "__main__":
    run(main)
