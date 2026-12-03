#!/usr/bin/env python3
"""Group Search Console queries into topic clusters, one lead query per cluster.

Evidence, strongest first:
  shared-results  the user supplied top-10 result URLs per query (--serp-json)
  url-sharing     query+page rows: queries whose impressions land on the same pages group together
  wording         queries only (a Search Console UI export): grouped by shared words; weaker

Every member is compared with the cluster's lead only, never with other members, so clusters do
not chain (A like B and B like C does not put C with A).

  cluster_queries.py --gsc gsc_rows.csv --brand "acme,acme inc" --out clusters.json
  cluster_queries.py --gsc-dir per_page_exports/ --site https://example.com
Output: JSON (clusters.json) to --out or stdout.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.parse
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True  # no __pycache__ (with local paths inside) left in the skill folder
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import tmg_common as C  # noqa: E402
from seokit.gsc import GscError  # noqa: E402

BIG_FILE = 100_000


def load_rows(args) -> list:
    try:
        rows = C.read_gsc_dir(args.gsc_dir, args.site) if args.gsc_dir else C.read_gsc(args.gsc)
    except GscError as e:
        C.fail(str(e))
    if args.site:  # some MCP servers return pages as paths (/blog/x/); complete them with the site
        base = args.site if "://" in args.site else "https://" + args.site
        for r in rows:
            pg = (r.get("page") or "").strip()
            if pg.startswith("/"):
                r["page"] = urllib.parse.urljoin(base, pg)
    folded = C.merge_page_variants(rows)
    if folded and not args.quiet:
        C.warn(f"{folded} page address variant(s) (#jump links, trailing slash, www) were counted as the page they belong to.")
    return rows


def check_columns(rows: list) -> None:
    have = set()
    for r in rows[:50]:
        have |= set(r.keys())
    if "query" not in have and "page" in have:
        C.fail("This looks like a Pages export (no query column). Export the Queries tab, or a query+page file.")
    missing = [c for c in ("query", "impressions") if c not in have]
    if missing:
        C.fail("The Search Console file is missing column(s): " + ", ".join(missing)
               + ". Columns found: " + (", ".join(sorted(have)) or "none") + ".")


def aggregate(rows: list) -> tuple:
    """(agg, unsplit). agg: stem_key -> {display, impressions, clicks, possum,
    pages{url:{...,days{date:[possum,impr]}}}}. unsplit: distinct queries that held no word at all
    (only symbols or emoji), which cannot be grouped and are reported rather than dropped silently."""
    agg: dict = {}
    shown: dict = defaultdict(Counter)
    unsplit: set = set()
    for r in rows:
        q = (r.get("query") or "").strip()
        if not q:
            continue
        k = C.stem_key(q)
        if not k:
            unsplit.add(q)
            continue
        imp = float(r.get("impressions") or 0)
        clk = float(r.get("clicks") or 0)
        pos = float(r.get("position") or 0)
        a = agg.setdefault(k, {"impressions": 0.0, "clicks": 0.0, "possum": 0.0, "posn": 0.0, "pages": {}})
        shown[k][q] += imp + 1e-6
        a["impressions"] += imp
        a["clicks"] += clk
        w = imp if imp > 0 else 0.0
        if pos:
            a["possum"] += pos * (w or 1e-6)
            a["posn"] += (w or 1e-6)
        page = (r.get("page") or "").strip()
        if page:
            p = a["pages"].setdefault(page, {"impressions": 0.0, "clicks": 0.0, "possum": 0.0, "posn": 0.0, "days": {}})
            p["impressions"] += imp
            p["clicks"] += clk
            if pos:
                p["possum"] += pos * (w or 1e-6)
                p["posn"] += (w or 1e-6)
                if r.get("date"):
                    d = p["days"].setdefault(r["date"], [0.0, 0.0])
                    d[0] += pos * (w or 1e-6)
                    d[1] += (w or 1e-6)
    for k, a in agg.items():
        a["display"] = sorted(shown[k].items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        a["position"] = round(a["possum"] / a["posn"], 2) if a["posn"] else None
    return agg, len(unsplit)


def ranking_shares(a: dict, min_share: float, max_pos: float | None = 20.0) -> dict:
    """Pages that rank for this query: at least min_share of its impressions AND an average position
    of max_pos or better. A page shown deep in the results (a small site's home page at position 60
    for many unrelated searches) is not evidence that those searches belong together. A page with
    no position data is kept, since its position cannot be judged."""
    tot = sum(p["impressions"] for p in a["pages"].values())
    if tot <= 0:
        return {}
    out = {}
    for u, p in a["pages"].items():
        if p["impressions"] / tot < min_share:
            continue
        if max_pos is not None and p["posn"] and p["possum"] / p["posn"] > max_pos + 1e-9:
            continue
        out[u] = p["impressions"] / tot
    return out


def build_clusters(rows: list, min_impr: float = 5, min_share: float = 0.10, shared_urls=None,
                   min_overlap: float = 0.5, serp: dict | None = None, brands: list | None = None,
                   site: str | None = None, max_share_pos: float | None = 20.0) -> dict:
    warnings = []
    brands = [C.normalize_query(b) for b in (brands or []) if b.strip()]
    has_page = any(r.get("page") for r in rows)
    has_date = any(r.get("date") for r in rows)
    if len(rows) > BIG_FILE:
        warnings.append(f"{len(rows):,} rows: this can take a few minutes.")
    if not has_page:
        warnings.append("No page column, so clusters are wording-based (weaker) and competing pages cannot be "
                        "measured. A query+page export (or per-page exports with --gsc-dir) fixes both.")
    agg, unsplit = aggregate(rows)
    if unsplit:
        warnings.append(f"{unsplit} queries could not be split into words and were left out.")
    if not agg and unsplit:
        C.fail(f"None of the {unsplit} queries could be split into words, so nothing could be grouped.")
    dropped = [k for k, a in agg.items() if a["impressions"] < min_impr]
    for k in dropped:
        del agg[k]
    if not agg:
        C.fail(f"No query has at least {min_impr:g} impressions. Lower --min-impressions or export a longer date range.")

    hosts = Counter()
    for a in agg.values():
        for u in a["pages"]:
            if "://" in u:
                hosts[C.host_of(u)] += a["pages"][u]["impressions"]
    site_host = hosts.most_common(1)[0][0] if hosts else (C.host_of(site) if site else None)

    order = sorted(agg, key=lambda k: (-agg[k]["impressions"], agg[k]["display"]))
    branded = {k for k in order if any(C.stem_phrase_in(agg[k]["display"], b) for b in brands)}
    shares = {k: ranking_shares(agg[k], min_share, max_share_pos) for k in order} if has_page else {}

    serp_keys: dict = {}
    if serp is not None:
        for q, urls in serp.items():
            if not isinstance(urls, list):
                C.fail(f"In the SERP file, '{q}' should map to a list of URLs.")
            serp_keys[C.stem_key(q)] = [C.url_key(u) for u in urls[:10]]
        unmatched_serp = len(set(serp_keys) - set(agg))
        unmatched_q = len([k for k in order if k not in serp_keys])
        if unmatched_serp or unmatched_q:
            warnings.append(f"SERP file: {unmatched_serp} of its queries are not in the Search Console data and "
                            f"{unmatched_q} Search Console queries have no SERP list; those use the next method.")

    groups: list = []  # (lead, members, method)

    def run(pool, method):
        if not pool:
            return
        if method == "shared-results":
            need = shared_urls or 3
            idx = defaultdict(set)
            for k in pool:
                for u in serp_keys[k]:
                    idx[u].add(k)
            joins = lambda l, q: len(set(serp_keys[l]) & set(serp_keys[q])) >= need  # noqa: E731
            cands = lambda l: set().union(*(idx[u] for u in serp_keys[l])) if serp_keys[l] else set()  # noqa: E731
        elif method == "url-sharing":
            need = shared_urls or 1
            idx = defaultdict(set)
            for k in pool:
                for u in shares[k]:
                    idx[u].add(k)

            def joins(l, q):
                common = set(shares[l]) & set(shares[q])
                if len(common) < need:
                    return False
                return sum(min(shares[l][u], shares[q][u]) for u in common) >= min_overlap - 1e-9
            cands = lambda l: set().union(*(idx[u] for u in shares[l])) if shares[l] else set()  # noqa: E731
        else:
            idx = defaultdict(set)
            for k in pool:
                for s in C.content_stems(agg[k]["display"]) or set(k.split()):
                    idx[s].add(k)
            df = Counter({st: len(ks) for st, ks in idx.items()})
            joins = lambda l, q: C.wording_match_keyed(agg[q]["display"], agg[l]["display"], df)  # noqa: E731
            cands = lambda l: set().union(*(idx[s] for s in (C.content_stems(agg[l]["display"]) or set(l.split()))))  # noqa: E731
        for lead, members in C.greedy_groups(pool, joins, cands):
            groups.append((lead, members, method))

    for is_brand in (False, True):
        pool = [k for k in order if (k in branded) == is_brand]
        rest = pool
        if serp_keys:
            run([k for k in pool if k in serp_keys], "shared-results")
            rest = [k for k in pool if k not in serp_keys]
        if has_page:
            run([k for k in rest if shares.get(k)], "url-sharing")
            run([k for k in rest if not shares.get(k)], "wording")
        else:
            run(rest, "wording")

    clusters = []
    for lead, members, method in groups:
        clusters.append(make_cluster(agg, lead, members, method, lead in branded, has_date, brands, site_host))
    clusters.sort(key=lambda c: (c["branded"], -c["totals"]["impressions"], c["lead"]))
    for i, c in enumerate(clusters, 1):
        c["id"] = i
    big_wording = [c["id"] for c in clusters if c["method"] == "wording" and len(c["members"]) > 8]
    if big_wording:
        warnings.append(f"{len(big_wording)} wording-based clusters have more than 8 queries; review them by eye.")
    methods = sorted({c["method"] for c in clusters})
    return {
        "tool": "cluster_queries",
        "site_host": site_host,
        "has_page_pairs": has_page,
        "has_dates": has_date,
        "methods_used": methods,
        "settings": {"min_impressions": min_impr, "min_url_share": min_share,
                     "shared_urls": shared_urls, "min_share_overlap": min_overlap,
                     "max_share_position": max_share_pos,
                     "note": "Thresholds are adjustable workflow settings, not Google rules."},
        "counts": {"rows": len(rows), "queries": len(agg), "dropped_low_impressions": len(dropped),
                   "unsplit_queries": unsplit,
                   "clusters": len([c for c in clusters if not c["branded"]]),
                   "branded_clusters": len([c for c in clusters if c["branded"]])},
        "warnings": warnings,
        "clusters": clusters,
    }


def make_cluster(agg, lead, members, method, branded, has_date, brands, site_host) -> dict:
    mem = []
    for k in members:
        a = agg[k]
        intent, basis = C.intent_of(a["display"], brands, site_host or "")
        mem.append({"query": a["display"], "impressions": round(a["impressions"], 2), "clicks": round(a["clicks"], 2),
                    "position": a["position"], "intent": intent, "intent_basis": basis})
    mem.sort(key=lambda m: (-m["impressions"], m["query"]))
    lead_m = next(m for m in mem if m["query"] == agg[lead]["display"])
    mem.remove(lead_m)
    mem.insert(0, lead_m)
    tot_i = sum(agg[k]["impressions"] for k in members)
    tot_c = sum(agg[k]["clicks"] for k in members)
    ps = sum(agg[k]["possum"] for k in members)
    pn = sum(agg[k]["posn"] for k in members)
    urls: dict = {}
    for k in members:
        for u, p in agg[k]["pages"].items():
            e = urls.setdefault(u, {"impressions": 0.0, "clicks": 0.0, "possum": 0.0, "posn": 0.0})
            for f in ("impressions", "clicks", "possum", "posn"):
                e[f] += p[f]
    url_rows = []
    for u, e in urls.items():
        lp = agg[lead]["pages"].get(u)
        lead_pos = round(lp["possum"] / lp["posn"], 2) if lp and lp["posn"] else None
        top3_share = None
        if has_date and lp and lp["days"]:
            days = [d[0] / d[1] for d in lp["days"].values() if d[1]]
            top3_share = round(sum(1 for x in days if x <= 3.5) / len(days), 3) if days else None
        url_rows.append({
            "url": u, "impressions": round(e["impressions"], 2), "clicks": round(e["clicks"], 2),
            "weighted_position": round(e["possum"] / e["posn"], 2) if e["posn"] else None,
            "share": round(e["impressions"] / tot_i, 4) if tot_i else 0.0,
            "lead_position": lead_pos, "lead_days_top3_share": top3_share,
        })
    url_rows.sort(key=lambda r: (-r["impressions"], r["url"]))
    top3 = [m["intent"] for m in mem[:3] if m["intent"] != "unclear"]
    intent = "mixed" if len(set(top3)) > 1 else lead_m["intent"]
    return {
        "id": 0, "lead": lead_m["query"], "branded": branded, "method": method,
        "confidence": {"shared-results": "high", "url-sharing": "medium", "wording": "low"}[method],
        "lead_intent": lead_m["intent"], "intent_basis": lead_m["intent_basis"], "intent": intent,
        "totals": {"impressions": round(tot_i, 2), "clicks": round(tot_c, 2),
                   "weighted_position": round(ps / pn, 2) if pn else None},
        "primary_url": url_rows[0]["url"] if url_rows else None,
        "urls": url_rows,
        "members": mem,
    }


def build_parser():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--gsc", help="Search Console CSV/JSON (query, page, clicks, impressions, position, date)")
    src.add_argument("--gsc-dir", help="folder of per-page exports (page column, or files named page__<path>.csv)")
    ap.add_argument("--site", help="site address (e.g. https://example.com), used to complete page paths: --gsc-dir file names, or pages saved as /path/ without the host")
    ap.add_argument("--min-impressions", type=float, default=5, help="ignore queries below this (default 5)")
    ap.add_argument("--min-url-share", type=float, default=0.10,
                    help="a page counts as ranking for a query at this share of its impressions (default 0.10)")
    ap.add_argument("--max-share-position", type=float, default=20.0,
                    help="a page counts as ranking for a query only at this average position or better (default 20)")
    ap.add_argument("--shared-urls", type=int, default=None,
                    help="URLs a query must share with the lead (default 1 with Search Console pages, 3 with --serp-json)")
    ap.add_argument("--min-share-overlap", type=float, default=0.5,
                    help="url-sharing only: impression share the two queries must have in common (default 0.5)")
    ap.add_argument("--serp-json", help='optional {"query": ["url1", ...top 10]} file you already have')
    ap.add_argument("--brand", default="", help="comma-separated brand terms (kept out of topic clusters)")
    ap.add_argument("--out", help="write JSON here (default stdout)")
    ap.add_argument("--quiet", action="store_true", help="no notes on stderr")
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.max_share_position < 1:
        C.fail("--max-share-position must be 1 or more (1 is the top result).")
    serp = None
    if args.serp_json:
        try:
            with open(args.serp_json, encoding="utf-8") as fh:
                serp = json.load(fh)
        except OSError as e:
            C.fail(f"Could not open the SERP file {args.serp_json}: {e.strerror}")
        except ValueError as e:
            C.fail(f"The SERP file {args.serp_json} is not valid JSON ({e.msg} at line {e.lineno}).")
        if not isinstance(serp, dict):
            C.fail('The SERP file should look like {"query": ["https://...", ...]}.')
    rows = load_rows(args)
    check_columns(rows)
    data = build_clusters(rows, args.min_impressions, args.min_url_share, args.shared_urls,
                          args.min_share_overlap, serp, args.brand.split(","), args.site,
                          args.max_share_position)
    for w in data["warnings"]:
        C.warn(w, args.quiet)
    C.write_json(data, args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
