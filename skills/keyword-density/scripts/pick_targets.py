#!/usr/bin/env python3
"""Pick each page's main search query (its "primary query") from Search Console data.

Primary query = the query with the most impressions for that page over the export's date range
(28 days or more). Pages with no Search Console rows get a "guessed target" from the H1 or title.

Examples:
  python3 pick_targets.py --pages kd_run/pages.json --gsc kd_run/gsc.csv --out kd_run/targets.json
  python3 pick_targets.py --pages kd_run/pages.json --gsc-file https://example.com/a/=a_queries.csv
  python3 pick_targets.py --pages kd_run/pages.json --override https://example.com/a/="crm for freelancers"
  python3 pick_targets.py --pages kd_run/pages.json          # no Search Console data: all guessed
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import sys
import urllib.parse

sys.dont_write_bytecode = True   # no compiled files with local paths left in the skill folder
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import kdlib  # noqa: E402

NO_PAGE_MSG = ("This Search Console file has queries but no page column, so queries cannot be matched to "
               "pages. For a whole site, export query + page rows (the Looker Studio Search Console "
               "connector's URL-level table, a Google Sheets add-on, or the optional Search Console MCP "
               "server). For a few pages, export the Queries tab filtered to one page and pass it with "
               "--gsc-file URL=FILE. Falling back to guessed targets.")


def pairs(values: list, flag: str) -> list:
    out = []
    for v in values or []:
        if "=" not in v:
            raise kdlib.KdError(f"{flag} expects URL=VALUE, got {v!r}.")
        # Split on the last '=' so URLs with query strings (?p=1) still work.
        url, val = v.rsplit("=", 1)
        if not url.strip() or not val.strip():
            raise kdlib.KdError(f"{flag} expects URL=VALUE, got {v!r}.")
        out.append((url.strip(), val.strip().strip('"')))
    return out


def date_span(rows: list, start: str, end: str):
    def parse(s):
        try:
            return dt.date.fromisoformat(s[:10])
        except ValueError:
            return None
    if start and end:
        a, b = parse(start), parse(end)
        if not a or not b:
            raise kdlib.KdError("--start and --end must be dates like 2026-09-01.")
        return a, b
    dates = [parse(r["date"]) for r in rows if r.get("date")]
    dates = [d for d in dates if d]
    if dates:
        return min(dates), max(dates)
    return None


def fill_host(rows: list, pages: list) -> list:
    """Some Search Console tools return pages as paths ("/blog/post/"). Give those the checked
    site's address so they still match the crawled pages."""
    if not any((r.get("page") or "").startswith("/") for r in rows):
        return rows
    hosts = {}
    for p in pages:
        u = urllib.parse.urlsplit(p.get("url", ""))
        if u.netloc:
            base = f"{u.scheme}://{u.netloc}"
            hosts[base] = hosts.get(base, 0) + 1
    if not hosts:
        return rows
    base = max(hosts, key=hosts.get)
    return [dict(r, page=base + r["page"]) if (r.get("page") or "").startswith("/") else r for r in rows]


def aggregate(rows: list) -> dict:
    """norm page -> query -> {clicks, impressions, pos_x_impr}."""
    agg = {}
    for r in rows:
        page = kdlib.norm_url(r.get("page", ""))
        q = (r.get("query") or "").strip()
        if not q:
            continue
        d = agg.setdefault(page, {}).setdefault(q.lower(), {"query": q, "clicks": 0.0, "impressions": 0.0, "pos": 0.0})
        imp = float(r.get("impressions", 0) or 0)
        d["clicks"] += float(r.get("clicks", 0) or 0)
        d["impressions"] += imp
        d["pos"] += float(r.get("position", 0) or 0) * imp
    return agg


def brand_phrases(names: list) -> list:
    """Each brand name becomes a tuple of its word stems, matched as a whole, so a multi-word brand
    such as "Acme Content Studio" does not swallow every query that says "content"."""
    out = set()
    for n in names:
        st = tuple(kdlib.content_stems(n)) or tuple(kdlib.stems(kdlib.tokenize(n)))
        if st:
            out.add(st)
    return sorted(out)


def is_branded(query: str, brands) -> bool:
    """True when the query holds every word of one brand name, or the name written as one word
    ("acmecontentstudio")."""
    qs = set(kdlib.content_stems(query))
    squashed = "".join(kdlib.tokenize(query))
    for b in brands:
        b = (b,) if isinstance(b, str) else tuple(b)
        if set(b) <= qs:
            return True
        if len(b) > 1 and "".join(b) in squashed:
            return True
    return False


def site_queries_without_page(rows: list, pages: list, min_impr: float) -> list:
    """For a page-less (site-wide Queries) export: queries no checked page mentions at all."""
    totals = {}
    for r in rows:
        q = (r.get("query") or "").strip()
        if q:
            totals[q] = totals.get(q, 0) + float(r.get("impressions", 0) or 0)
    page_toks = [kdlib.tokenize(" ".join([p.get("title", ""), " ".join(h for _, h in p.get("headings", [])),
                                          p.get("body_text", "")])) for p in pages]
    out = []
    for q, imp in sorted(totals.items(), key=lambda kv: (-kv[1], kv[0])):
        if imp < min_impr:
            continue
        if not any(kdlib.find_phrase(t, q) for t in page_toks):
            out.append({"query": q, "impressions": int(imp)})
        if len(out) >= 50:
            break
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Choose each page's primary query from Search Console rows.")
    ap.add_argument("--pages", required=True, help="pages.json from fetch_pages.py")
    ap.add_argument("--gsc", help="CSV with query,page,clicks,impressions[,ctr,position,date] (site-wide)")
    ap.add_argument("--gsc-file", action="append", default=[], metavar="URL=FILE",
                    help="a Queries export filtered to one page; repeat per page")
    ap.add_argument("--min-impressions", type=float, default=10, help="below this the target is marked low_data (default 10)")
    ap.add_argument("--brand", default="", help="comma-separated brand names to leave out of the choice; a multi-word name matches only as a whole")
    ap.add_argument("--override", action="append", default=[], metavar="URL=QUERY", help="user-chosen query for a page; always wins")
    ap.add_argument("--days-note", default="", help="days covered by the export, for the report (e.g. 90)")
    ap.add_argument("--start", default="", help="export start date YYYY-MM-DD (optional)")
    ap.add_argument("--end", default="", help="export end date YYYY-MM-DD (optional)")
    ap.add_argument("--out", help="output JSON path (default stdout)")
    a = ap.parse_args(argv)

    data = kdlib.load_json(a.pages, "pages")
    pages = kdlib.records_with_url(data.get("pages"), "page")
    if not pages:
        raise kdlib.KdError("pages.json has no pages. Run fetch_pages.py first.")
    titles = [p.get("title", "") for p in pages]
    site_names = kdlib.detect_site_names(titles)
    site_names += [p["site_name"].lower() for p in pages if p.get("site_name")]
    site_names = sorted(set(site_names))
    brand_stems = brand_phrases([w for w in a.brand.split(",") if w.strip()] + site_names)

    meta = {"min_impressions": a.min_impressions, "gsc": "none", "site_names": site_names,
            "brand_words": [" ".join(b) for b in brand_stems], "days": a.days_note or None, "date_range": None}
    rows = []
    no_page_rows = []
    if a.gsc:
        g = kdlib.read_gsc(a.gsc, need=("query", "impressions"))
        if "page" in g[0]:
            rows += g
            meta["gsc"] = "query+page"
        elif len(pages) == 1:
            for r in g:
                r["page"] = pages[0]["url"]
            rows += g
            meta["gsc"] = "single-page export"
        else:
            kdlib.warn(NO_PAGE_MSG)
            no_page_rows = g
            meta["gsc"] = "queries only (no page column)"
    for url, path in pairs(a.gsc_file, "--gsc-file"):
        g = kdlib.read_gsc(path, need=("query", "impressions"))
        for r in g:
            r["page"] = url
        rows += g
        meta["gsc"] = "per-page exports" if meta["gsc"] in ("none", "per-page exports") else meta["gsc"] + " + per-page exports"
    span = date_span(rows or no_page_rows, a.start, a.end)
    if span:
        days = (span[1] - span[0]).days + 1
        meta["date_range"] = {"start": span[0].isoformat(), "end": span[1].isoformat(), "days": days}
        if days < 28:
            kdlib.warn(f"the Search Console data covers only {days} days; 28 days or more gives a steadier "
                       "primary query. Continuing anyway.")
            meta["short_range"] = True

    rows = fill_host(rows, pages)
    agg = aggregate(rows)
    crawled = {kdlib.norm_url(p["url"]): p for p in pages}
    overrides = {kdlib.norm_url(u): q for u, q in pairs(a.override, "--override")}
    targets, brand_drops = [], []
    for key, p in crawled.items():
        qs = agg.get(key, {})
        page_impr = sum(d["impressions"] for d in qs.values())
        ranked = sorted(qs.values(), key=lambda d: (-d["impressions"], -d["clicks"], len(d["query"]), d["query"]))
        unbranded = []
        for d in ranked:
            if is_branded(d["query"], brand_stems):
                brand_drops.append({"url": p["url"], "query": d["query"], "impressions": int(d["impressions"])})
            else:
                unbranded.append(d)
        t = {"url": p["url"], "query": "", "source": "guessed", "impressions": 0, "clicks": 0,
             "position": None, "page_impressions": int(page_impr), "secondary": []}
        if unbranded:
            top = unbranded[0]
            t.update(query=top["query"], impressions=int(top["impressions"]), clicks=int(top["clicks"]),
                     position=round(top["pos"] / top["impressions"], 1) if top["impressions"] else None,
                     source="gsc" if top["impressions"] >= a.min_impressions else "low_data")
            t["secondary"] = [{"query": d["query"], "impressions": int(d["impressions"])}
                              for d in unbranded[1:] if d["impressions"] >= 10][:25]
        else:
            if p.get("url") == "pasted-text" and data.get("meta", {}).get("query"):
                t.update(query=data["meta"]["query"], source="user")
            else:
                t["query"] = kdlib.guess_query(p.get("h1s", []), p.get("title", ""), site_names,
                                               p.get("body_text", ""))
                t["guessed_from"] = kdlib.guess_query(p.get("h1s", []), p.get("title", ""), site_names)
        if key in overrides:
            t.update(query=overrides[key], source="user")
        targets.append(t)

    gsc_keys = set(agg)
    not_crawled = sorted(({"page": k, "impressions": int(sum(d["impressions"] for d in agg[k].values()))}
                          for k in gsc_keys - set(crawled)), key=lambda d: (-d["impressions"], d["page"]))
    out = {
        "meta": dict(meta,
                     pages_with_gsc=sum(1 for t in targets if t["source"] in ("gsc", "low_data")),
                     pages_guessed=sum(1 for t in targets if t["source"] == "guessed"),
                     pages_user=sum(1 for t in targets if t["source"] == "user"),
                     anonymised_note="Search Console leaves out rare (anonymised) queries, so totals run low."
                     if rows else None),
        "targets": targets,
        "gsc_pages_not_crawled": not_crawled[:100],
        "crawled_pages_without_gsc": [t["url"] for t in targets if t["source"] == "guessed"] if rows else [],
        "brand_drops": brand_drops[:200],
        "unmatched_site_queries": site_queries_without_page(no_page_rows, pages, 10) if no_page_rows else [],
    }
    empty = [t["url"] for t in targets if not t["query"]]
    if empty:
        kdlib.warn(f"{len(empty)} page(s) have no title, H1 or Search Console query to use as a target; "
                   "they get count checks only.")
    kdlib.dump_json(out, a.out)
    return 0


if __name__ == "__main__":
    kdlib.run(main)
