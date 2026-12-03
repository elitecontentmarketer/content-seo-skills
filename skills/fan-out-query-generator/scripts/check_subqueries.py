#!/usr/bin/env python3
"""Check the sub-queries the agent drafted for each target, merge in real Search Console queries,
remove near-duplicates and cap the list (rules 2-6 in references/rules.md).

Example:
  python3 check_subqueries.py --targets targets.json --subqueries drafts.json --out subqueries.json

drafts.json shape (the agent writes it):
  {"targets": [{"query": "podcast transcription software",
                "subqueries": [{"text": "how accurate is podcast transcription", "type": "implicit need"}],
                "skipped": {"disambiguation": "the term has one meaning"}}]}
A plain {"<target query>": [ ...items... ]} object is accepted too. "source" defaults to "generated".
"""
from __future__ import annotations

import argparse
import difflib
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import fanout_common as fc  # noqa: E402

YEAR_PHRASE = re.compile(r"\s*\b(?:in|for|of|from)?\s*\b(?:19|20)\d{2}\b", re.I)


def _drafts_by_query(drafts: dict) -> dict:
    out = {}
    items = drafts.get("targets")
    if isinstance(items, list):
        for t in items:
            if not isinstance(t, dict) or not t.get("query"):
                raise fc.SkillError("each entry in drafts 'targets' needs a 'query' and a 'subqueries' list")
            out[fc.norm_query(t["query"])] = (_items(t.get("subqueries"), t["query"]), _skipped(t.get("skipped")))
    else:
        for q, v in drafts.items():
            if isinstance(v, list):
                out[fc.norm_query(q)] = (_items(v, q), {})
    if not out:
        raise fc.SkillError("the drafts file holds no sub-queries")
    return out


def _items(v, query: str) -> list:
    """Sub-queries must be a list of strings or objects; anything else is a mistake to report."""
    if v is None:
        return []
    if not isinstance(v, list):
        raise fc.SkillError(f"'subqueries' for {query!r} should be a list, not a {type(v).__name__}")
    for i, item in enumerate(v, 1):
        if not isinstance(item, (str, dict)):
            raise fc.SkillError(f"sub-query {i} for {query!r} should be text or an object with 'text' and 'type', "
                                f"not {item!r}")
    return v


def _skipped(v) -> dict:
    if v is None:
        return {}
    if not isinstance(v, dict):
        raise fc.SkillError("'skipped' should be an object of {type: reason}")
    return v


def fix_year(text: str, fresh: bool, year: int, parent: str = "") -> tuple:
    """Return (new_text, change or None). Fresh targets get the run year; others lose the year.
    A year that also appears in the parent query is part of what is being asked (a version year,
    as in a product name such as an office suite release) and is never touched."""
    keep = set(fc.YEAR_RE.findall(parent or ""))
    found = [y for y in fc.YEAR_RE.findall(text) if y not in keep]
    if not found:
        return text, None
    if fresh:
        if all(int(y) == year for y in found):
            return text, None
        new = fc.YEAR_RE.sub(lambda m: m.group(0) if m.group(0) in keep else str(year), text)
        return new, f"year changed to {year} (run year)"
    new = YEAR_PHRASE.sub(lambda m: m.group(0) if fc.YEAR_RE.search(m.group(0)).group(0) in keep else "", text)
    new = re.sub(r"\s{2,}", " ", new).strip(" ,:-")
    return new, "year removed: this query does not depend on freshness"


def _an(word: str) -> str:
    return ("an " if word[:1].lower() in "aeiou" else "a ") + word


# Words that change nothing about what is being asked. Any other extra word ("free", "ipad",
# "students") is a real qualifier, so two short queries that differ by it are not duplicates
# even when their word overlap passes the cut-off.
FILLER = {fc.stem(w) for w in "best top good great list latest".split()}
# Words that turn a query into another wording of the same search ("acme black friday deal"
# vs "acme black friday"). A Search Console query that differs from the target only by these,
# or by a typo, is the same question, not a follow-up, so it is not added as a sub-query.
# "sale" is not here: on its own it is a topic ("sales enablement"); next to a deal word it is
# removed first by fc.drop_deal_sale.
REWORD = FILLER | {fc.stem(w) for w in "deal deals discount discounts code codes coupon coupons promo "
                                       "promos offer offers voucher vouchers".split()}


def is_rewording(q: str, target: str) -> bool:
    a, b = fc.terms(fc.drop_deal_sale(q)), fc.terms(fc.drop_deal_sale(target))
    if a and not ((a ^ b) - REWORD):
        return True
    return difflib.SequenceMatcher(None, fc.norm_query(q), fc.norm_query(target)).ratio() >= 0.88


def is_dup(a: str, b: str, sim: float) -> bool:
    ca, cb = fc.terms(a), fc.terms(b)
    if ca and ca == cb:
        return True
    ta, tb = fc.all_tokens(a), fc.all_tokens(b)
    if fc.jaccard(ta, tb) < sim:
        return False
    return not ((ca ^ cb) - FILLER)


def cap_list(items: list, mx: int) -> tuple:
    if len(items) <= mx:
        return items, []
    gsc_items = [i for i in items if i["source"] == fc.FROM_GSC]
    keep = gsc_items[:mx]
    rest = [i for i in items if i not in keep]
    by_type = {t: [i for i in rest if i["type"] == t] for t in fc.TYPES}
    while len(keep) < mx and any(by_type.values()):
        for t in fc.TYPES:
            if by_type[t] and len(keep) < mx:
                keep.append(by_type[t].pop(0))
    kept_ids = {id(i) for i in keep}
    ordered = [i for i in items if id(i) in kept_ids]
    dropped = [i for i in items if id(i) not in kept_ids]
    return ordered, dropped


def check_target(t: dict, drafted: list, skipped: dict, year: int, mn: int, mx: int, sim: float) -> dict:
    allowed = set(t.get("allowed_types") or fc.TYPES)
    allow_cmp = t.get("allow_comparison", True)
    allow_price = t.get("allow_pricing", True)
    fresh = bool(t.get("freshness"))
    intent = t.get("intent", "informational")
    rejected, rewritten, warnings, needs_type, rewordings = [], [], [], [], []
    clean = []
    for raw in drafted:
        if isinstance(raw, str):
            raw = {"text": raw}
        text = re.sub(r"\s+", " ", str(raw.get("text", ""))).strip()
        src = fc.norm_source(raw.get("source", ""))
        typ = fc.norm_type(raw.get("type", ""))
        if not text:
            rejected.append({"text": "", "type": raw.get("type"), "reason": "empty sub-query"})
            continue
        if typ is None:
            rejected.append({"text": text, "type": raw.get("type"),
                             "reason": "unknown type; use one of: " + ", ".join(fc.TYPES)})
            continue
        if typ not in allowed:
            rejected.append({"text": text, "type": typ, "reason": f"'{typ}' does not fit {_an(intent)} query"})
            continue
        flags = []
        if fc.PRICE_RE.search(text) and not allow_price:
            if src == fc.GENERATED:
                rejected.append({"text": text, "type": typ, "reason": f"pricing question on {_an(intent)} query"})
                continue
            flags.append("pricing wording on a non-commercial query (kept: real Search Console query)")
        if fc.COMPARE_RE.search(text) and not allow_cmp:
            if src == fc.GENERATED:
                rejected.append({"text": text, "type": typ, "reason": f"comparison wording on {_an(intent)} query"})
                continue
            flags.append("comparison wording on a non-commercial query (kept: real Search Console query)")
        if src == fc.GENERATED:
            new, change = fix_year(text, fresh, year, t.get("query", ""))
            if change:
                rewritten.append({"from": text, "to": new, "reason": change})
                text = new
        item = {"text": text, "type": typ, "source": src}
        if raw.get("impressions") is not None:
            item["impressions"] = raw["impressions"]
        if flags:
            item["flags"] = flags
        clean.append(item)

    # Real queries first so they win any duplicate check (rule 4, rule 6).
    clean.sort(key=lambda i: 0 if i["source"] == fc.FROM_GSC else 1)
    for rel in t.get("related_gsc") or []:
        q = rel.get("query", "")
        if not q or is_dup(q, t["query"], sim):
            continue
        if is_rewording(q, t["query"]):
            rewordings.append(q)
            continue
        match = next((i for i in clean if is_dup(i["text"], q, sim)), None)
        if match is not None:
            match["source"] = fc.FROM_GSC
            match["text"] = q
            match["impressions"] = rel.get("impressions")
            continue
        overlap = fc.jaccard(fc.terms(q), fc.terms(t["query"]))
        entry = {"text": q, "source": fc.FROM_GSC, "impressions": rel.get("impressions")}
        if overlap >= 0.7:
            entry["type"] = "reformulation"
            clean.append(entry)
        else:
            needs_type.append(entry)
    clean.sort(key=lambda i: 0 if i["source"] == fc.FROM_GSC else 1)

    kept = []
    for item in clean:
        if is_dup(item["text"], t["query"], sim):
            rejected.append({"text": item["text"], "type": item["type"], "reason": "same as the target query"})
            continue
        twin = next((k for k in kept if is_dup(k["text"], item["text"], sim)), None)
        if twin is not None:
            rejected.append({"text": item["text"], "type": item["type"],
                             "reason": f"near-duplicate of '{twin['text']}'"})
            continue
        kept.append(item)
    needs_type = [n for n in needs_type if not any(is_dup(k["text"], n["text"], sim) for k in kept)]

    kept, over = cap_list(kept, mx)
    for i in over:
        rejected.append({"text": i["text"], "type": i["type"], "reason": f"over the cap of {mx}"})
    if len(kept) < mn:
        warnings.append(f"only {len(kept)} sub-queries (aim {mn}-{mx}); left short on purpose rather than padded")
    have_types = {i["type"] for i in kept}
    skipped_types = {}
    for typ in fc.TYPES:
        if typ in allowed and typ not in have_types:
            skipped_types[typ] = skipped.get(typ) or "no sensible sub-query of this type was drafted"
    return {"rejected": rejected, "rewritten": rewritten, "warnings": warnings,
            "needs_type": needs_type, "gsc_rewordings": rewordings, "skipped_types": skipped_types, "subqueries": kept}


def run(targets: dict, drafts: dict, mn: int, mx: int, sim: float, today) -> dict:
    by_q = _drafts_by_query(drafts)
    tlist = targets.get("targets")
    if not isinstance(tlist, list) or not tlist:
        raise fc.SkillError("the targets file has no 'targets' list; run plan_targets.py first")
    year = today.year
    for i, t in enumerate(tlist, 1):
        if not isinstance(t, dict) or not str(t.get("query") or "").strip():
            raise fc.SkillError(f"target {i} in the targets file has no 'query'; re-run plan_targets.py "
                                "or add the query text")
    known = {fc.norm_query(t["query"]) for t in tlist}
    unknown = [q for q in by_q if q not in known]
    out_targets = []
    for ti, t in enumerate(tlist, 1):
        drafted, skipped = by_q.get(fc.norm_query(t["query"]), ([], {}))
        res = check_target(t, drafted, skipped, year, mn, mx, sim)
        pages = []
        if t.get("top_page"):
            pages.append(t["top_page"])
        for p in (t.get("cannibalisation") or {}).get("pages", []):
            if p not in pages:
                pages.append(p)
        for si, s in enumerate(res["subqueries"], 1):
            s["id"] = f"t{ti}-s{si}"
        out_targets.append({
            "id": f"t{ti}", "query": t["query"], "intent": t.get("intent"), "freshness": t.get("freshness"),
            "impressions": t.get("impressions"), "top_page": t.get("top_page"), "pages_to_check": pages,
            "drafted": bool(drafted), **res})
    n = sum(len(t["subqueries"]) for t in out_targets)
    return {"run_date": today.isoformat(), "year": year, "sample_note": fc.SAMPLE_NOTE,
            "variance_note": fc.VARIANCE_NOTE, "settings": {"min": mn, "max": mx, "similarity": sim},
            "unknown_targets_in_drafts": unknown,
            "summary": {"targets": len(out_targets), "subqueries": n,
                        "rejected": sum(len(t["rejected"]) for t in out_targets),
                        "rewritten": sum(len(t["rewritten"]) for t in out_targets),
                        "needs_type": sum(len(t["needs_type"]) for t in out_targets),
                        "targets_without_drafts": [t["query"] for t in out_targets if not t["drafted"]]},
            "targets": out_targets}


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Check drafted sub-queries: types, intent fit, years, duplicates, cap.",
                                 epilog=__doc__.split("Example:")[1], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--targets", required=True, help="targets.json from plan_targets.py")
    ap.add_argument("--subqueries", required=True, help="drafts.json written by the agent")
    ap.add_argument("--min", type=int, default=8, help="warn below this many per target (default 8; never padded)")
    ap.add_argument("--max", type=int, default=12, help="cap per target (default 12)")
    ap.add_argument("--sim", type=float, default=0.8, help="word-overlap level that counts as a duplicate (default 0.8)")
    ap.add_argument("--today", help="run date YYYY-MM-DD (default: run date in targets.json)")
    ap.add_argument("--out", help="write JSON here (default stdout)")
    return ap


def main(argv=None) -> int:
    a = build_parser().parse_args(argv)
    if a.min < 1 or a.max < a.min:
        raise fc.SkillError("--min must be at least 1 and --max at least --min")
    targets = fc.load_json(a.targets, "targets")
    drafts = fc.load_json(a.subqueries, "drafts")
    today = fc.run_date(a.today, targets.get("run_date"))
    out = run(targets, drafts, a.min, a.max, a.sim, today)
    fc.write_json(out, a.out)
    s = out["summary"]
    print(f"{s['subqueries']} sub-queries kept, {s['rejected']} rejected, {s['needs_type']} need a type", file=sys.stderr)
    return 0


if __name__ == "__main__":
    fc.main_wrapper(main)
