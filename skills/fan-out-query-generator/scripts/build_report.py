#!/usr/bin/env python3
"""Turn the agent's confirmed statuses into a ranked fix list, a coverage matrix and a re-check date
(rules 8, 14-17, 20-23 in references/rules.md). It ranks and groups; it never writes fixes itself.

Example:
  python3 build_report.py --targets targets.json --subqueries subqueries.json --pages pages.json \\
      --judged judged.json --gsc query_page.csv --out-json report.json --out-csv matrix.csv

judged.json (the agent writes it, usually by copying candidates.json and editing each cell):
  {"cells": [{"subquery_id": "t1-s3", "page": "https://example.com/a/", "status": "missing",
              "evidence": null,
              "fix": {"page": "https://example.com/a/", "suggested_heading": "What it costs per episode",
                      "answer_in_one_line": "[your current price range]",
                      "first_hand_material": "your own plan screenshots"}}]}
Statuses: answered, partial, missing, cannot_judge. Use "skip" as first_hand_material when there
is nothing original to add. "evidence" may also be a plain quote string and "fix" a plain heading.
An answered or partial cell keeps its status only when its excerpt is copied from that page's text
(case and spacing ignored, a trailing "..." allowed) and is at most 40 words; otherwise it is
counted as missing and listed under "demoted" with the reason (rule 14).
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import fanout_common as fc  # noqa: E402
from seokit.fetch import FetchError, normalize_url  # noqa: E402

STATUSES = ("answered", "partial", "missing", "cannot_judge")
STATUS_WEIGHT = {"missing": 1.0, "partial": 0.5}
TYPE_WEIGHT = {"next step": 0.7, "contextual variation": 0.7}
STALE_NOTE = ("A year in a title helps only when the page was really updated that year. Change the year "
              "when you change the facts, not to look fresh.")
MEASURE_NOTE = ("To see whether a change helped, compare the page in Search Console's Performance report "
                "for the four weeks before and after the edit. Google counts AI Overviews and AI Mode "
                "appearances there, and where Search Console shows generative AI reporting for your site you "
                "can see them on their own. Nothing here guarantees that an AI answer will cite or link to "
                "your page.")


def _key(u: str) -> str:
    try:
        return normalize_url(u)
    except FetchError:
        return u or ""


def load_judged(path: str) -> list:
    data = fc.load_json(path, "judged")
    cells = data.get("cells")
    if not isinstance(cells, list) or not cells:
        raise fc.SkillError("the judged file has no 'cells' list; copy candidates.json and set each status")
    for i, c in enumerate(cells, 1):
        if not isinstance(c, dict):
            raise fc.SkillError(f"cell {i} in the judged file should be an object with subquery_id, page and status, "
                                f"not {c!r}")
        sid = c.get("subquery_id") or f"number {i}"
        ev = c.get("evidence")
        if isinstance(ev, str):
            c["evidence"] = {"excerpt": ev} if ev.strip() else None
        elif ev is not None and not isinstance(ev, dict):
            raise fc.SkillError(f"cell {sid}: 'evidence' should be an object with 'excerpt' and 'heading' (or a quote), "
                                f"not {ev!r}")
        fix = c.get("fix")
        if isinstance(fix, str):
            c["fix"] = {"suggested_heading": fix} if fix.strip() else None
        elif fix is not None and not isinstance(fix, dict):
            raise fc.SkillError(f"cell {sid}: 'fix' should be an object with page, suggested_heading, "
                                f"answer_in_one_line and first_hand_material, not {fix!r}")
        st = str(c.get("status") or c.get("candidate") or "").rstrip("?").strip()
        if st == "not_checked":
            st = "cannot_judge"
        if st not in STATUSES:
            raise fc.SkillError(f"cell {c.get('subquery_id')} has status {c.get('status')!r}; use one of "
                                + ", ".join(STATUSES))
        c["status"] = st
    return cells


_QUOTES = str.maketrans({"\N{LEFT SINGLE QUOTATION MARK}": "'", "\N{RIGHT SINGLE QUOTATION MARK}": "'",
                         "\N{LEFT DOUBLE QUOTATION MARK}": '"', "\N{RIGHT DOUBLE QUOTATION MARK}": '"',
                         "\N{NO-BREAK SPACE}": " ", "\N{EN DASH}": "-", "\N{EM DASH}": "-"})
MAX_EXCERPT_WORDS = 40


def _norm_text(s: str) -> str:
    return re.sub(r"\s+", " ", str(s or "").translate(_QUOTES)).strip().lower()


def excerpt_problem(excerpt: str, page: dict | None) -> str | None:
    """Rule 14: a quote must be copied from the page, at most 40 words. Returns why not, or None."""
    q = _norm_text(excerpt)
    q = re.sub(r"\s*(?:\.\.\.|\N{HORIZONTAL ELLIPSIS})$", "", q).strip().strip('"').strip()
    q = re.sub(r"^(?:\.\.\.|\N{HORIZONTAL ELLIPSIS})\s*", "", q)
    if not q:
        return "no excerpt"
    if len(q.split()) > MAX_EXCERPT_WORDS:
        return f"excerpt is over {MAX_EXCERPT_WORDS} words"
    if page is None:
        return "excerpt not found on the page (the page is not in pages.json)"
    for sec in page.get("sections") or []:
        if not isinstance(sec, dict):
            continue
        if q in _norm_text(sec.get("text", "")) or q in _norm_text(f"{sec.get('heading', '')} {sec.get('text', '')}"):
            return None
    return "excerpt not found on the page"


def demand_rows(path: str | None) -> list | None:
    if not path:
        return None
    rows, _ = fc.read_gsc(path, need=("query", "impressions"))
    return [{"terms": fc.terms(r.get("query", "")), "page": _key(r.get("page", "")) if r.get("page") else "",
             "impressions": float(r.get("impressions") or 0)} for r in rows]


def cluster_gaps(missing: list, targets_by_id: dict, rows: list | None, min_impr: float) -> list:
    extras = []
    freq: dict = {}
    for m in missing:
        t_terms = fc.terms(targets_by_id[m["target_id"]]["query"])
        ex = fc.terms(m["text"]) - t_terms or fc.terms(m["text"])
        extras.append(ex)
        for w in ex:
            freq[w] = freq.get(w, 0) + 1
    groups: dict = {}
    for m, ex in zip(missing, extras):
        head = min(ex, key=lambda w: (-freq[w], w)) if ex else "(none)"
        groups.setdefault((head, m["type"]), []).append(m)
    out = []
    for (head, typ), members in sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        pages = sorted({m["page"] for m in members})
        c = {"head_term": head, "type": typ, "size": len(members), "pages": pages,
             "subqueries": [m["text"] for m in members], "new_page_candidate": False}
        if len(members) < 3:
            c["reason"] = "fewer than 3 related gaps: add them as sections"
        elif rows is None:
            c["reason"] = "no Search Console file given, so demand could not be checked: add them as sections"
        else:
            keys = {_key(p) for p in pages}
            demand = sum(r["impressions"] for r in rows if head in r["terms"] and r["page"] not in keys)
            c["other_page_impressions"] = int(round(demand))
            if demand >= min_impr:
                c["new_page_candidate"] = True
                c["reason"] = (f"{int(round(demand))} Search Console impressions for related queries land on "
                               f"other pages (threshold {int(min_impr)}): worth weighing a dedicated page")
            else:
                c["reason"] = (f"only {int(round(demand))} impressions for related queries on other pages "
                               f"(needs {int(min_impr)}): add them as sections")
        out.append(c)
    return out


def build(targets: dict, subq: dict, pages: dict, cells: list, rows: list | None,
          quarter_days: int, min_cluster: float, today) -> tuple:
    targets_list = targets.get("targets") or []
    for i, t in enumerate(targets_list, 1):
        if not isinstance(t, dict) or not t.get("query"):
            raise fc.SkillError(f"target {i} in the targets file has no 'query'; re-run plan_targets.py")
    tq = {fc.norm_query(t["query"]): t for t in targets_list}
    sq_by_id, targets_by_id, order = {}, {}, []
    for i, t in enumerate(subq.get("targets") or [], 1):
        if not isinstance(t, dict) or not t.get("id") or not t.get("query"):
            raise fc.SkillError(f"target {i} in the sub-queries file has no 'id' or 'query'; re-run check_subqueries.py")
        for s in t.get("subqueries") or []:
            if not isinstance(s, dict) or not s.get("id") or not s.get("text"):
                raise fc.SkillError(f"a sub-query under {t['query']!r} has no 'id' or 'text'; re-run check_subqueries.py")
            s.setdefault("type", "")
            s.setdefault("source", fc.GENERATED)
        targets_by_id[t["id"]] = {**t, **{k: v for k, v in tq.get(fc.norm_query(t["query"]), {}).items()
                                           if k in ("impressions", "cannibalisation", "mapping_source", "top_page")}}
        for s in t.get("subqueries", []):
            sq_by_id[s["id"]] = {**s, "target_id": t["id"]}
            order.append(s["id"])
    page_by_key = {}
    for i, p in enumerate(pages.get("pages") or [], 1):
        if not isinstance(p, dict) or not p.get("url"):
            raise fc.SkillError(f"page {i} in the pages file has no 'url'; re-run audit_pages.py")
        page_by_key[_key(p["url"])] = p
        if p.get("final_url"):
            page_by_key.setdefault(_key(p["final_url"]), p)
    warnings, demoted = [], []
    clean = []
    for c in cells:
        sq = sq_by_id.get(c.get("subquery_id"))
        if sq is None:
            warnings.append(f"judged cell {c.get('subquery_id')!r} matches no sub-query; ignored")
            continue
        ev = c.get("evidence") or {}
        excerpt = (ev.get("excerpt") or "").strip() if isinstance(ev, dict) else ""
        status = c["status"]
        if status in ("answered", "partial"):
            # Rule 14: no quote, no credit. The quote must be copied from that page's text, not
            # paraphrased or invented, and stay within 40 words.
            why = excerpt_problem(excerpt, page_by_key.get(_key(c.get("page") or ""))) if excerpt else "no excerpt"
            if why:
                demoted.append({"subquery_id": sq["id"], "text": sq["text"], "page": c.get("page"), "was": status,
                                "reason": why})
                status = "missing"
        clean.append({"subquery_id": sq["id"], "target_id": sq["target_id"], "text": sq["text"],
                      "type": sq["type"], "source": sq["source"], "page": c.get("page") or "",
                      "status": status, "excerpt": excerpt, "heading": ev.get("heading") if ev else None,
                      "fix": c.get("fix")})

    # Coverage by page (rule 15): answered + half of partial over scored cells; cannot_judge excluded.
    cov: dict = {}
    for c in clean:
        d = cov.setdefault(c["page"], {"answered": 0, "partial": 0, "missing": 0, "cannot_judge": 0})
        d[c["status"]] += 1
    coverage = []
    for page, d in cov.items():
        scored = d["answered"] + d["partial"] + d["missing"]
        pct = round(100 * (d["answered"] + 0.5 * d["partial"]) / scored) if scored else None
        coverage.append({"page": page, "coverage_pct": pct, **d})
    coverage.sort(key=lambda x: (x["coverage_pct"] is None, x["coverage_pct"] or 0, x["page"]))

    # Tier 0: pages that cannot be used or read at all.
    tier0 = []
    for p in pages.get("pages", []):
        if p.get("needs_js"):
            tier0.append({"page": p["url"], "problem": "text only appears after JavaScript runs; paste the page text to check it"})
        if p.get("eligible") is False:
            for b in p.get("blockers", []):
                tier0.append({"page": p["url"], "problem": b + " (cannot appear in AI features until fixed)"})
    for e in pages.get("errors", []):
        tier0.append({"page": e.get("url"), "problem": e.get("problem")})

    # Tier 1: gaps ranked by parent impressions x status weight x type weight.
    any_impr = any(t.get("impressions") for t in targets_by_id.values())
    gaps, skipped, no_fix = [], [], []
    for c in clean:
        if c["status"] not in STATUS_WEIGHT:
            continue
        t = targets_by_id[c["target_id"]]
        on_top = _key(c["page"]) == _key(t.get("top_page") or "")
        if not on_top and not c["fix"]:
            continue
        fix = c["fix"] or {}
        impr = t.get("impressions") or 0
        base = impr if any_impr else 1
        prio = round(base * STATUS_WEIGHT[c["status"]] * TYPE_WEIGHT.get(c["type"], 1.0), 2)
        item = {"subquery_id": c["subquery_id"], "subquery": c["text"], "type": c["type"], "source": c["source"],
                "status": c["status"], "parent_query": t["query"], "parent_impressions": t.get("impressions"),
                "priority": prio, "page": fix.get("page") or c["page"],
                "action": f"add a section to {fix.get('page') or c['page']}",
                "suggested_heading": fix.get("suggested_heading"), "answer_in_one_line": fix.get("answer_in_one_line"),
                "first_hand_material": fix.get("first_hand_material"),
                "current_excerpt": c["excerpt"] or None}
        if str(fix.get("first_hand_material") or "").strip().lower() == "skip":
            skipped.append(item)
            continue
        if not c["fix"]:
            no_fix.append(c["subquery_id"])
        gaps.append(item)
    groups: dict = {}
    for g in gaps:
        groups.setdefault(g["page"], []).append(g)
    fix_groups = []
    for page, items in groups.items():
        items.sort(key=lambda g: (-g["priority"], g["subquery"]))
        fix_groups.append({"page": page, "total_priority": round(sum(i["priority"] for i in items), 2), "gaps": items})
    fix_groups.sort(key=lambda g: (-g["total_priority"], g["page"]))
    # A gap with no heading or answer written cannot be acted on, so written fixes come first.
    ranked = [g for grp in fix_groups for g in grp["gaps"]]
    top5 = ([g for g in ranked if g["suggested_heading"]] + [g for g in ranked if not g["suggested_heading"]])[:5]
    empty = [t["query"] for t in targets_by_id.values() if not t.get("subqueries")]
    if empty:
        warnings.append(f"{len(empty)} target quer{'y has' if len(empty) == 1 else 'ies have'} no sub-queries, so "
                        "nothing was checked for them: " + "; ".join(empty))
    if no_fix:
        warnings.append(f"{len(no_fix)} gap(s) have no fix written yet: " + ", ".join(sorted(no_fix)))

    # Clusters (rule 17).
    missing = [c for c in clean if c["status"] == "missing"]
    clusters = cluster_gaps(missing, targets_by_id, rows, min_cluster)
    new_pages = [c for c in clusters if c["new_page_candidate"]]

    # Check first (rules 8, 20, 23).
    check = []
    top_pages = {_key(t.get("top_page") or "") for t in targets_by_id.values() if t.get("top_page")}
    for t in targets_by_id.values():
        cb = t.get("cannibalisation")
        if cb:
            shares = " / ".join(f"{round(s * 100)}%" for s in cb["shares"])
            check.append({"kind": "competing_pages", "query": t["query"], "pages": cb["pages"],
                          "detail": f"two pages split this query's impressions ({shares}); pick one owner before adding sections"})
    text_matched = [t for t in targets_by_id.values() if t.get("mapping_source") == "text_match"]
    if text_matched:
        # One line for all of them: six identical "confirm this page" items bury the real problems.
        check.append({"kind": "text_match", "queries": [t["query"] for t in text_matched],
                      "pages": sorted({t.get("top_page") for t in text_matched if t.get("top_page")}),
                      "detail": f"{len(text_matched)} quer{'y was' if len(text_matched) == 1 else 'ies were'} matched to a "
                                "page by shared words, not by Search Console; confirm each page is the one that should answer it"})
    for p in pages.get("pages", []):
        if p.get("thin") and _key(p["url"]) in top_pages:
            check.append({"kind": "thin", "pages": [p["url"]],
                          "detail": f"only {p.get('words')} words for a page that earns a target query"})
        if p.get("stale_year") and p.get("freshness_relevant"):
            check.append({"kind": "stale_year", "pages": [p["url"]],
                          "detail": f"newest year on the page is {p.get('latest_year')}; the query expects current information"})
        for n in p.get("notes", []):
            if n.startswith("redirects to"):
                check.append({"kind": "redirect", "pages": [p["url"]], "detail": n})
    for m in pages.get("merge_candidates", []):
        check.append({"kind": "over_split", "pages": m["pages"],
                      "detail": f"headings overlap {round(m['heading_similarity'] * 100)}%; read both and decide whether to merge"})

    counts = {s: sum(1 for c in clean if c["status"] == s) for s in STATUSES}
    per_target = []
    for tid, t in targets_by_id.items():
        mine = [c for c in clean if c["target_id"] == tid and _key(c["page"]) == _key(t.get("top_page") or "")]
        per_target.append({"query": t["query"], "top_page": t.get("top_page"), "impressions": t.get("impressions"),
                           "subqueries": len(t.get("subqueries", [])),
                           **{s: sum(1 for c in mine if c["status"] == s) for s in STATUSES}})
    rerun = today + dt.timedelta(days=quarter_days)
    report = {
        "run_date": today.isoformat(), "rerun_on": rerun.isoformat(),
        "ranking": {"formula": "parent impressions x status weight x type weight",
                    "status_weight": STATUS_WEIGHT, "type_weight": {**{t: 1.0 for t in fc.TYPES}, **TYPE_WEIGHT},
                    "note": "default weights from this skill, not Google figures; keyword volume is never used"
                            + ("" if any_impr else "; no impressions given, so gaps are ordered by status and type only")},
        "summary": {"targets": len(targets_by_id), "pages_checked": len(pages.get("pages", [])),
                    "subqueries": len(order), **counts},
        "per_target": per_target, "tier0": tier0, "fix_first": top5, "fix_groups": fix_groups,
        "skipped": skipped, "check_first": check, "coverage_by_page": coverage, "clusters": clusters,
        "new_page_candidates": new_pages, "demoted": demoted, "warnings": warnings,
        "fixed_text": {"sample": fc.SAMPLE_NOTE, "variance": fc.VARIANCE_NOTE, "stale_year": STALE_NOTE,
                       "measure": MEASURE_NOTE},
    }

    # Matrix CSV (rule 15).
    cols = []
    for c in clean:
        if c["page"] not in cols:
            cols.append(c["page"])
    status_at = {(c["subquery_id"], c["page"]): c["status"] for c in clean}
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["target_query", "subquery_id", "subquery", "type", "source"] + cols)
    for sid in order:
        sq = sq_by_id[sid]
        w.writerow([targets_by_id[sq["target_id"]]["query"], sid, sq["text"], sq["type"], sq["source"]]
                   + [status_at.get((sid, p), "") for p in cols])
    pct = {c["page"]: c["coverage_pct"] for c in coverage}
    w.writerow(["coverage %", "", "", "", ""] + ["" if pct.get(p) is None else pct[p] for p in cols])
    return report, buf.getvalue()


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Rank gaps, build the coverage matrix and the re-check date.",
                                 epilog=__doc__.split("Example:")[1], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--targets", required=True, help="targets.json from plan_targets.py")
    ap.add_argument("--subqueries", required=True, help="subqueries.json from check_subqueries.py")
    ap.add_argument("--pages", required=True, help="pages.json from audit_pages.py")
    ap.add_argument("--judged", required=True, help="judged.json written by the agent")
    ap.add_argument("--gsc", help="Search Console CSV, used only to check demand before proposing a new page")
    ap.add_argument("--quarter-days", type=int, default=90, help="days until the next check (default 90)")
    ap.add_argument("--min-cluster-impressions", type=float, default=50,
                    help="impressions on other pages a gap cluster needs before a new page is proposed (default 50)")
    ap.add_argument("--today", help="run date YYYY-MM-DD (default: run date in targets.json)")
    ap.add_argument("--out-json", help="write the report JSON here (default stdout)")
    ap.add_argument("--out-csv", help="write the coverage matrix CSV here")
    return ap


def main(argv=None) -> int:
    a = build_parser().parse_args(argv)
    targets = fc.load_json(a.targets, "targets")
    subq = fc.load_json(a.subqueries, "sub-queries")
    pages = fc.load_json(a.pages, "pages")
    cells = load_judged(a.judged)
    rows = demand_rows(a.gsc)
    today = fc.run_date(a.today, targets.get("run_date"))
    report, matrix = build(targets, subq, pages, cells, rows, a.quarter_days, a.min_cluster_impressions, today)
    fc.write_json(report, a.out_json)
    if a.out_csv:
        with open(a.out_csv, "w", encoding="utf-8", newline="") as fh:
            fh.write(matrix)
    s = report["summary"]
    print(f"{s['subqueries']} sub-queries: {s['answered']} answered, {s['partial']} partial, {s['missing']} missing; "
          f"next check {report['rerun_on']}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    fc.main_wrapper(main)
