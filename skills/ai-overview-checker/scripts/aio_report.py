#!/usr/bin/env python3
"""Join prepared.json, observations.json, compare.json and eligibility.json into one summary so
the write-up uses one set of numbers. Computes nothing new; it only counts and joins.

    python3 aio_report.py --prepared prepared.json [--observations observations.json] \\
        [--compare compare.json] [--eligibility eligibility.json] --out report_data.json
"""
from __future__ import annotations

import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from aio_common import AioError, load_json, run, write_json  # noqa: E402


def build(prep: dict, obs: dict | None, comp: dict | None, elig: dict | None) -> dict:
    if "queries" not in prep or "counts" not in prep:
        raise AioError("The prepared file does not look like aio_prepare.py output.")
    c = prep["counts"]
    tiles = {"queries_read": c.get("queries_read"), "kept": c.get("kept"), "high": c.get("High"),
             "medium": c.get("Medium"), "low": c.get("Low")}
    evidence_levels = {"observed": 0, "likely": len(prep["queries"]), "unknown": 0}
    out = {"tiles": tiles, "settings": prep.get("settings", {}), "dropped_counts":
           {"branded": c.get("dropped_branded", 0), "tiny": c.get("dropped_tiny", 0)},
           "caveats": list(prep.get("caveats", [])), "warnings": list(prep.get("warnings", [])),
           "notes": list(prep.get("notes", [])), "buckets_tested": prep.get("buckets_tested", False)}
    out["top_queries"] = [{"query": q["query"], "bucket": q.get("bucket"), "score": q.get("score"),
                           "evidence": q.get("evidence", []), "impressions": q.get("impressions"),
                           "clicks": q.get("clicks"), "top_page": q.get("top_page")}
                          for q in prep["queries"] if q.get("bucket") in ("High", "Medium")][:25]
    out["check_list"] = list(prep.get("check_list", []))
    out["estimated_cost_usd"] = prep.get("estimated_cost_usd")
    if obs:
        oc = obs.get("counts", {})
        tiles.update(checked_live=oc.get("checked", 0), present=oc.get("present", 0), absent=oc.get("absent", 0),
                     unknown=oc.get("unknown", 0), cited=oc.get("cited", 0),
                     citation_unknown=oc.get("citation_unknown", 0) + oc.get("site_cited_page_unknown", 0))
        seen = {(o.get("query") or "").strip().lower(): o["status"] for o in obs.get("observations", [])}
        evidence_levels["observed"] = sum(1 for s in seen.values() if s in ("present", "absent"))
        evidence_levels["unknown"] = sum(1 for s in seen.values() if s == "unknown")
        evidence_levels["likely"] = sum(1 for q in prep["queries"]
                                        if seen.get(q["query"].strip().lower()) not in ("present", "absent"))
        out["validation"] = obs.get("validation")
        out["cited_examples"] = [{"query": o["query"], "wording": o["citation_wording"],
                                  "checked_at": o["conditions"].get("checked_at")}
                                 for o in obs.get("observations", []) if o.get("citation_wording")][:10]
        out["notes"] += obs.get("notes", [])
    if elig:
        blocked = [p for p in elig.get("pages", []) if p.get("eligible") is False]
        tiles["pages_blocked"] = len(blocked)
        out["fix_first"] = [{"url": p["url"], "problems": p.get("problems", [])} for p in blocked]
        out["eligibility_warnings"] = [{"url": p["url"], "warnings": p["warnings"]}
                                       for p in elig.get("pages", []) if p.get("warnings")]
        out["pages_not_checked"] = [{"url": p["url"], "why": "; ".join(p.get("evidence", []))}
                                    for p in elig.get("pages", []) if p.get("eligible") == "unknown"]
        tiles["pages_checked"] = len(elig.get("pages", []))
    if comp:
        rows = comp.get("rows", [])
        out["buckets"] = comp.get("buckets", {})
        out["labels"] = comp.get("labels", {})
        out["rows_total"] = len(rows)
        out["top_pages"] = comp.get("top_pages", [])
        out["ai_clicks_lost_total"] = comp.get("totals", {}).get("ai_clicks_lost")
        out["not_ai"] = {"ranking_loss_rows": out["buckets"].get("ranking_loss", 0),
                         "demand_changed_rows": out["buckets"].get("demand_changed", 0),
                         "cause_unclear_rows": out["labels"].get("unclear", 0),
                         "absent_seen_rows": out["labels"].get("absent_seen", 0)}
        def _examples(bucket):
            rs = sorted((r for r in rows if r.get("bucket") == bucket), key=lambda r: -(r.get("clicks_lost") or 0))
            return [{"query": r["query"], "page": r["page"], "clicks_before": r["clicks_before"],
                     "clicks_after": r["clicks_after"], "why": "; ".join(r.get("evidence", []))}
                    for r in rs if (r.get("clicks_lost") or 0) > 0][:5]
        out["not_ai_examples"] = {"ranking_loss": _examples("ranking_loss"),
                                  "demand_changed": _examples("demand_changed")}
        out["period_days"] = comp.get("period_days")
        out["warnings"] += comp.get("warnings", [])
        out["notes"] += comp.get("notes", [])
        if sum(out["buckets"].values()) != len(rows):
            raise AioError("Bucket counts do not add up to the row count; re-run aio_compare.py.")
    out["evidence_levels"] = evidence_levels
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--prepared", required=True)
    ap.add_argument("--observations")
    ap.add_argument("--compare")
    ap.add_argument("--eligibility")
    ap.add_argument("--out", help="report data JSON (default stdout)")
    a = ap.parse_args()
    data = build(load_json(a.prepared),
                 load_json(a.observations) if a.observations else None,
                 load_json(a.compare) if a.compare else None,
                 load_json(a.eligibility) if a.eligibility else None)
    write_json(data, a.out)
    return 0


if __name__ == "__main__":
    run(main)
