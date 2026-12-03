#!/usr/bin/env python3
"""Compare two Search Console exports cluster by cluster, using the clusters you already have so
the groups do not shift between runs.

  compare_exports.py --before gsc_before.csv --after gsc_after.csv --clusters clusters.json \
                     [--map map.json] [--before-days 28 --after-days 28] --out change.json

Window length comes from the date column when present, otherwise from --before-days/--after-days.
Movement is shown per day so unequal windows compare fairly. This reports change, not cause.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True  # no __pycache__ (with local paths inside) left in the skill folder
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import tmg_common as C  # noqa: E402
from seokit.gsc import GscError  # noqa: E402


class Assigner:
    def __init__(self, clusters: list):
        self.clusters = clusters
        self.exact = {}
        for c in clusters:
            for m in c.get("members", []):
                self.exact.setdefault(C.stem_key(m["query"]), c["id"])

    def __call__(self, query: str):
        k = C.stem_key(query)
        if k in self.exact:
            return self.exact[k]
        best = None
        for c in self.clusters:
            if C.wording_match(query, c["lead"]):
                cov = C.stem_coverage(query, c["lead"])
                cand = (cov, c["totals"]["impressions"], -c["id"])
                best = max(best, (cand, c["id"])) if best else (cand, c["id"])
        return best[1] if best else None


def totals(rows: list, assign) -> tuple:
    per: dict = {}
    for r in rows:
        q = r.get("query") or ""
        cid = assign(q) if q else None
        key = cid if cid is not None else "unassigned"
        t = per.setdefault(key, {"clicks": 0.0, "impressions": 0.0, "possum": 0.0, "posn": 0.0, "queries": set()})
        imp = float(r.get("impressions") or 0)
        t["clicks"] += float(r.get("clicks") or 0)
        t["impressions"] += imp
        if r.get("position"):
            t["possum"] += float(r["position"]) * (imp or 1e-6)
            t["posn"] += imp or 1e-6
        t["queries"].add(C.stem_key(q))
    return per


def days_in(rows: list, given):
    if given:
        return float(given)
    dates = {r["date"] for r in rows if r.get("date")}
    return float(len(dates)) if dates else None


def build_parser():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--before", required=True, help="earlier Search Console export")
    ap.add_argument("--after", required=True, help="later Search Console export")
    ap.add_argument("--clusters", required=True, help="clusters.json from the first run")
    ap.add_argument("--map", help="map.json, to show which clusters the plan touched")
    ap.add_argument("--before-days", type=float, help="days in the earlier window (if no date column)")
    ap.add_argument("--after-days", type=float, help="days in the later window (if no date column)")
    ap.add_argument("--out", help="write JSON here (default stdout)")
    ap.add_argument("--quiet", action="store_true", help="no notes on stderr")
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if Path(args.before).read_bytes() == Path(args.after).read_bytes():
            C.fail("The before and after files are identical; export two different date ranges.")
    except OSError as e:
        C.fail(f"Could not open {e.filename}: {e.strerror}")
    try:
        before = C.read_gsc(args.before)
        after = C.read_gsc(args.after)
    except GscError as e:
        C.fail(str(e))
    for name, rows in (("before", before), ("after", after)):
        missing = [c for c in ("query", "impressions") if c not in rows[0]]
        if missing:
            C.fail(f"The {name} file is missing column(s): {', '.join(missing)}. Export with the Queries dimension.")
    cl = C.load_json(args.clusters, "clusters").get("clusters") or []
    if not cl:
        C.fail(f"{args.clusters} has no clusters.")
    qb = {C.stem_key(r.get("query", "")) for r in before}
    qa = {C.stem_key(r.get("query", "")) for r in after}
    if not (qb & qa):
        C.fail("The two exports share no queries, so they cannot be compared. Check they are for the same site.")
    assign = Assigner(cl)
    tb, ta = totals(before, assign), totals(after, assign)
    db, da = days_in(before, args.before_days), days_in(after, args.after_days)
    warnings = []
    if db and da:
        if abs(db - da) / max(db, da) > 0.10:
            warnings.append(f"The windows differ in length ({db:g} vs {da:g} days); figures are per day.")
        if da < 28:
            warnings.append(f"The after window is {da:g} days. Judge changes after several weeks; early lifts are soft evidence.")
    else:
        warnings.append("Window lengths unknown (no date column and no --before-days/--after-days); totals are not per day.")
        db = da = 1.0
    touched = {}
    if args.map:
        for r in C.load_json(args.map, "map").get("rows") or []:
            touched[r["cluster_id"]] = r["status"]
    rows = []
    for c in cl:
        b = tb.get(c["id"], {"clicks": 0, "impressions": 0, "possum": 0, "posn": 0})
        a = ta.get(c["id"], {"clicks": 0, "impressions": 0, "possum": 0, "posn": 0})
        pb = round(b["possum"] / b["posn"], 2) if b["posn"] else None
        pa = round(a["possum"] / a["posn"], 2) if a["posn"] else None
        rows.append({
            "cluster_id": c["id"], "lead": c["lead"], "status_in_plan": touched.get(c["id"]),
            "clicks_per_day": [round(b["clicks"] / db, 3), round(a["clicks"] / da, 3)],
            "impressions_per_day": [round(b["impressions"] / db, 3), round(a["impressions"] / da, 3)],
            "clicks_change_per_day": round(a["clicks"] / da - b["clicks"] / db, 3),
            "impressions_change_per_day": round(a["impressions"] / da - b["impressions"] / db, 3),
            "position": [pb, pa],
            "position_change": round(pa - pb, 2) if pa is not None and pb is not None else None,
            # A bigger position number is lower on the page; say it in words so nobody reads +3 as a gain.
            "position_moved": (None if pa is None or pb is None else "no change" if abs(pa - pb) < 0.5
                               else f"up {pb - pa:.1f} places (better)" if pa < pb
                               else f"down {pa - pb:.1f} places (worse)"),
        })
    rows.sort(key=lambda r: -abs(r["clicks_change_per_day"]))
    seasonality = None
    if touched:
        act = [r for r in rows if r["status_in_plan"] not in (None, "existing")]
        rest = [r for r in rows if r["status_in_plan"] in (None, "existing")]
        if act and rest:
            up = sum(1 for r in act if r["impressions_change_per_day"] > 0) >= len(act) / 2
            same = [r for r in rest if (r["impressions_change_per_day"] > 0) == up and r["impressions_change_per_day"] != 0]
            if len(same) / len(rest) >= 0.6:
                seasonality = ("Clusters the plan did not touch moved the same way, so part of the change may be "
                               "seasonal or site-wide rather than from the fixes.")
                warnings.append(seasonality)
    un = [tb.get("unassigned"), ta.get("unassigned")]
    out = {"tool": "compare_exports", "days": [db, da], "warnings": warnings, "seasonality_flag": bool(seasonality),
           "unassigned_impressions": [round(x["impressions"], 2) if x else 0 for x in un],
           "rows": rows, "note": "Shows movement, not cause."}
    for w in warnings:
        C.warn(w, args.quiet)
    C.write_json(out, args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
