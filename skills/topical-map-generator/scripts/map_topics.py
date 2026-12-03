#!/usr/bin/env python3
"""Map clusters to the site's pages and rank what to do: gaps, pages to update, competing pages to
merge or tell apart, intent mismatches, and a draft parent-topic hierarchy.

  map_topics.py --site site.json --clusters clusters.json --suggest-hierarchy hierarchy_draft.json
  map_topics.py --site site.json --clusters clusters.json --hierarchy hierarchy.json \
                --values values.csv --questions questions.txt --out map.json

Status per cluster (exactly one): existing, update, merge, new, gap.
Priority: score = impressions_pct x band x (value / 2) / effort  (weights are heuristics; see output).
No word-count targets are produced; --reference-words adds an average of your own ranking pages,
for reference only.
"""
from __future__ import annotations

import argparse
import math
import re
import sys
import urllib.parse
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True  # no __pycache__ (with local paths inside) left in the skill folder
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import tmg_common as C  # noqa: E402

STRENGTH_ORDER = {"exact": 3, "partial": 2, "ranking-only": 1, "none": 0}
EFFORT = {"existing": 1.0, "update": 1.0, "merge": 1.5, "new": 2.0, "gap": 2.0}
RULES = {"existing": [22], "update": [22, 23], "merge": [13, 14, 15], "new": [9, 22], "gap": [9, 22]}


def band_for(pos):
    if pos is None or pos > 20:
        return 0.5
    if pos < 4:
        return 0.25
    return 1.0


def strength(page: dict | None, lead: str, ranks: bool) -> str:
    if page:
        if C.stem_phrase_in(page.get("title", ""), lead) or C.stem_phrase_in(page.get("h1", ""), lead):
            return "exact"
        if C.stem_coverage(page.get("title", "") + " " + page.get("h1", ""), lead) >= 0.5:
            return "partial"
    return "ranking-only" if ranks else "none"


class SiteIndex:
    def __init__(self, site: dict):
        self.start = site.get("start", "")
        self.pages = site.get("pages") or []
        self.by_key = {C.url_key(p["url"]): p for p in self.pages}
        self.skipped_cap = site.get("skipped_cap", 0) or 0
        self.discovery = site.get("discovery", True)

    def get(self, url):
        return self.by_key.get(C.url_key(url, self.start))

    def inlinks(self, url) -> int:
        p = self.get(url)
        return len({i["from"] for i in p["inlinks"]}) if p else 0


def map_cluster(c: dict, site: SiteIndex, overlap_share: float, floor: float, thr: float) -> dict:
    lead = c["lead"]
    cands: dict = {}
    for u in c.get("urls") or []:
        k = C.url_key(u["url"], site.start)
        page = site.by_key.get(k)
        url = page["url"] if page else (urllib.parse.urljoin(site.start, u["url"]) if u["url"].startswith("/") and site.start else u["url"])
        cands[k] = dict(u, url=url, page=page, ranks=u.get("impressions", 0) > 0)
    for k, p in site.by_key.items():
        if not p.get("indexable", True) or k in cands:
            continue
        th = p.get("title", "") + " " + p.get("h1", "")
        if C.stem_phrase_in(th, lead) or C.stem_coverage(th, lead) >= 0.8:
            cands[k] = {"url": p["url"], "page": p, "ranks": False, "impressions": 0, "clicks": 0,
                        "weighted_position": None, "share": 0}
    for v in cands.values():
        v["strength"] = strength(v["page"], lead, v["ranks"])
    ranked = sorted(cands.values(), key=lambda v: (-(v.get("impressions") or 0), -STRENGTH_ORDER[v["strength"]],
                                                  -site.inlinks(v["url"]), v["url"]))
    best = ranked[0] if ranked else None
    pos = best.get("weighted_position") if best else None
    imp = c["totals"]["impressions"]
    flags = {"overlap": False, "leave_alone": False, "consolidation_candidate": False,
             "intent_mismatch": False, "maybe_missed_by_crawl": False, "page_not_crawled": False}
    suggest, keep, redirect, overlap_detail = None, None, [], []
    rules = set()

    qual = [u for u in c.get("urls") or [] if u.get("share", 0) >= overlap_share and u.get("impressions", 0) >= floor]
    if len(qual) >= 2:
        flags["overlap"] = True
        rules |= {13, 14}
        for u in qual:
            p = site.get(u["url"])
            overlap_detail.append({
                "url": p["url"] if p else u["url"], "share": u["share"], "impressions": u["impressions"],
                "clicks": u.get("clicks", 0), "lead_position": u.get("lead_position"),
                "page_type": C.page_type(p.get("title", "") if p else "", p.get("h1", "") if p else "", u["url"]),
                "inlinks": site.inlinks(u["url"]),
            })
        for u in qual:
            lp = u.get("lead_position")
            stable = u.get("lead_days_top3_share")
            if lp is not None and lp <= 3.0 and (stable is None or stable >= 0.8):
                flags["leave_alone"] = True
        types = {d["page_type"] for d in overlap_detail}
        if flags["leave_alone"]:
            suggest = "leave_alone"
        elif len(types) == 1:
            suggest = "merge"
            strongest = sorted(overlap_detail, key=lambda d: (-d["clicks"], -d["impressions"], -d["inlinks"], d["url"]))
            keep = strongest[0]["url"]
            redirect = [d["url"] for d in strongest[1:]]
            rules |= {15}
        else:
            suggest = "differentiate"
            rules |= {15}
        if len(qual) >= 3 and c.get("intent") != "mixed" and not flags["leave_alone"]:
            flags["consolidation_candidate"] = True
            rules |= {16}

    if suggest == "merge":
        status = "merge"
    elif best is None:
        status = "gap" if imp >= thr else "new"
    elif pos is not None and pos > 20:
        # A page of yours already ranks. If it was crawled and its title/H1 do not fit the topic,
        # demand has no fitting page: a gap. If it fits, or was not crawled, it is a page to improve.
        fits = best["strength"] in ("exact", "partial") or best["page"] is None
        status = "update" if fits or imp < thr else "gap"
    elif (best["strength"] == "exact" or (best["page"] is None and pos is not None)) and (pos is None or pos < 4) \
            and suggest in (None, "leave_alone"):
        # Top 3 on a page the crawl did not reach counts as existing too; page_not_crawled says so.
        status = "existing"
    else:
        status = "update"
    if status in ("new", "gap") and best is None and site.skipped_cap:
        flags["maybe_missed_by_crawl"] = True
    flags["page_not_crawled"] = bool(best and best["page"] is None)
    rules |= set(RULES[status])

    ptype = None
    if best:
        p = best["page"]
        ptype = C.page_type(p.get("title", "") if p else "", p.get("h1", "") if p else "", best["url"])
        intent = c.get("intent")
        if (intent == "commercial" and ptype in ("how-to", "definition")) or \
           (intent == "informational" and ptype in ("list", "comparison")):
            flags["intent_mismatch"] = True
            rules |= {7, 8}
    return {
        "cluster_id": c["id"], "lead": lead, "parent": None, "status": status,
        "page": best["url"] if best else None,
        "pages": [v["url"] for v in ranked],
        "match_strength": best["strength"] if best else "none",
        "impressions": imp, "clicks": c["totals"].get("clicks", 0),
        "weighted_position": pos, "cluster_weighted_position": c["totals"].get("weighted_position"),
        "intent": c.get("intent"), "lead_intent": c.get("lead_intent"), "intent_basis": c.get("intent_basis"),
        "page_type": ptype, "method": c.get("method"), "confidence": c.get("confidence"),
        "flags": flags, "suggest": suggest, "keep_url": keep, "redirect_urls": redirect,
        "overlap_detail": overlap_detail, "needs_confirmation": flags["overlap"],
        "members": [m["query"] for m in c.get("members", [])][:15],
        "rule_refs": sorted(rules),
    }


def score_rows(rows: list) -> None:
    pct = C.pct_ranks({r["cluster_id"]: r["impressions"] for r in rows})
    for r in rows:
        band = band_for(r["weighted_position"] if r["page"] else None)
        eff = EFFORT[r["status"]]
        r["score_parts"] = {"impressions_pct": round(pct[r["cluster_id"]], 4), "band": band,
                            "value": r["value"], "effort": eff}
        r["score"] = round(pct[r["cluster_id"]] * band * (r["value"] / 2) / eff, 4)
    rows.sort(key=lambda r: (-r["score"], -r["impressions"], r["lead"]))
    action = [r for r in rows if r["status"] != "existing" or r["flags"]["intent_mismatch"]
              or (r["flags"]["overlap"] and not r["flags"]["leave_alone"])]
    n = len(action)
    first = max(1, min(10, math.ceil(n * 0.10))) if n else 0
    nxt = math.ceil(n * 0.40)
    ids = {r["cluster_id"]: i for i, r in enumerate(action)}
    for r in rows:
        i = ids.get(r["cluster_id"])
        r["tier"] = "ok" if i is None else ("fix_first" if i < first else "next" if i < max(nxt, first) else "later")


def apply_hierarchy(rows: list, hierarchy: dict, cluster_ids: set) -> dict:
    """hierarchy comes from C.load_hierarchy, which has already checked its shape."""
    parents = hierarchy.get("parents")
    unknown = sorted({i for p in parents for i in p.get("cluster_ids", []) if i not in cluster_ids})
    if unknown:
        C.fail("The hierarchy refers to cluster ids that are not in clusters.json: " + ", ".join(map(str, unknown)))
    by_id = {r["cluster_id"]: r for r in rows}
    notes, hub_missing, too_big = [], [], []
    for p in parents:
        for i in p.get("cluster_ids", []):
            if i in by_id:
                by_id[i]["parent"] = p.get("name")
        if not p.get("hub_url"):
            hub_missing.append(p.get("name"))
        if len(p.get("cluster_ids", [])) > 20:
            too_big.append(p.get("name"))
    if not 5 <= len(parents) <= 10:
        notes.append(f"{len(parents)} parent topics: the convention is roughly 5-10; more is fine for broad offerings.")
    if too_big:
        notes.append("More than 20 sub-topics under: " + ", ".join(too_big) + " (consider splitting for readability).")
    return {"parents": len(parents), "no_parent": [r["cluster_id"] for r in rows if not r["parent"]],
            "hub_missing": hub_missing, "notes": notes}


# Words that say what kind of page it is, not what it is about. Grouping topics by them put an
# unrelated review page in charge of "transcription software", "webinar software" and "book
# editing software" in a field test.
GENERIC = C.content_stems("software tool tools app apps best free online top review reviews pricing price "
                          "cost alternative alternatives vs versus guide tips examples template templates "
                          "generator checker statistics stats ideas platform service services company "
                          "companies tutorial list program programs website websites site sites")


def _topic_stems(text: str) -> set:
    return C.content_stems(text) - GENERIC


def _page_topic(p: dict) -> str:
    """What the page says it is about: its H1, else its title without the " | Site name" part."""
    return p.get("h1") or re.split(r"\s[|\u2013\u2014-]\s", p.get("title", ""))[0]


def _hub_targets(p: dict, cluster_pages: set, lead_of: dict, common: set = frozenset()) -> set:
    """Cluster pages this page links to as a hub would: from inside a sentence (not a card list,
    a related-posts block or a blog index), or about a topic the page itself names."""
    own = _topic_stems(_page_topic(p)) - common
    paras = [re.sub(r"\s+", " ", t) for t in p.get("paragraphs") or []]
    out = set()
    for l in p["out_links"]:
        if not l["body"]:
            continue
        k = C.url_key(l["href"])
        if k not in cluster_pages:
            continue
        if "in_paragraph" in l:   # crawled by this version: the parser saw whether it sat in a <p>
            in_sentence = bool(l["in_paragraph"])
        else:                     # older site.json: the anchor must sit inside a longer paragraph
            anchor = re.sub(r"\s+", " ", l.get("anchor") or "").strip()
            in_sentence = bool(anchor) and any(anchor in t and len(t) >= len(anchor) + 10 for t in paras)
        if in_sentence or (own & _topic_stems(lead_of.get(k, ""))):
            out.add(k)
    return out


def suggest_hierarchy(rows: list, site: SiteIndex) -> dict:
    """Draft parents. A page in a sub-folder groups by folder; otherwise by the page that links to
    the most cluster pages from its text and is itself well linked; otherwise by the most shared
    topic word (never a word like "software" or "best")."""
    page_of = {r["cluster_id"]: r["page"] for r in rows}
    cluster_pages = {C.url_key(u) for u in page_of.values() if u}
    lead_of = {C.url_key(r["page"]): r["lead"] for r in rows if r["page"]}
    df = Counter(s for r in rows for s in _topic_stems(r["lead"]))
    # A word in a large share of all topics (say "ai" on an AI site) groups nothing useful.
    too_common = max(3, len(rows) // 10)
    common = {w for w, n in df.items() if n > too_common}
    start = C.url_key(site.start)
    score = {}
    reach = {}
    for p in site.pages:
        k = C.url_key(p["url"])
        if k == start or not p.get("indexable", True):
            continue
        targets = _hub_targets(p, cluster_pages, lead_of, common) - {k}
        if len(targets) >= 2:
            body_in = len({i["from"] for i in p["inlinks"] if i["body"]})
            score[p["url"]] = len(targets) * (1 + body_in)
            reach[p["url"]] = targets
    groups: dict = defaultdict(list)
    for r in rows:
        u = r["page"]
        key = None
        if u:
            segs = [s for s in C.path_of(u).split("/") if s]
            if len(segs) >= 2:
                p = site.get("/" + segs[0] + "/")
                key = ("path", p["url"] if p else "/" + segs[0] + "/")
            else:
                uk = C.url_key(u)
                linkers = sorted(((sc, url) for url, sc in score.items() if uk in reach[url]), reverse=True)
                own = next((sc for url, sc in score.items() if C.url_key(url) == uk), 0)
                if own and (not linkers or own >= linkers[0][0]):
                    key = ("hub", site.get(u)["url"])
                elif linkers:
                    key = ("hub", linkers[0][1])
        if key is None:
            words = sorted((w for w in _topic_stems(r["lead"]) if df[w] <= too_common), key=lambda s: (-df[s], s))
            hub = None
            if words:
                best = None
                # The hub's own headline must be mostly about this group's words, so a review of
                # one product or an About page never heads a group that shares one word with it.
                vocab = {w for q in rows if words[0] in _topic_stems(q["lead"]) for w in _topic_stems(q["lead"])}
                for p in site.pages:
                    own = _topic_stems(_page_topic(p)) - common
                    if p.get("indexable", True) and C.url_key(p["url"]) != start and words[0] in own and \
                            len(own & vocab) * 2 >= len(own):
                        cand = (len(p["inlinks"]), p["url"])
                        best = max(best, cand) if best else cand
                hub = best[1] if best else None
            if hub:
                key = ("hub", hub) if df[words[0]] > 1 else ("word", r["lead"])
            else:
                key = ("word", r["lead"])
        groups[key].append(r["cluster_id"])
    # One parent per hub: a folder page found by path and the same page found by its links merge.
    merged: dict = {}
    for (kind, val), ids in sorted(groups.items(), key=lambda kv: (kv[0][0] != "path", str(kv[0]))):
        mk = ("url", C.url_key(val, site.start)) if kind in ("hub", "path") else (kind, val)
        if mk in merged:
            merged[mk][1].extend(ids)
        else:
            merged[mk] = ((kind, val), list(ids))
    groups = {kv: ids for kv, ids in merged.values()}
    # Lone topics with no hub would each become a parent of one; park them together for the agent.
    lone = sorted(i for (kind, _), ids in groups.items() if kind == "word" and len(ids) == 1 for i in ids)
    if len(lone) > 1:
        groups = {kv: ids for kv, ids in groups.items() if not (kv[0] == "word" and len(ids) == 1)}
    else:
        lone = []
    parents = []
    for (kind, val), ids in sorted(groups.items(), key=lambda kv: (-len(kv[1]), str(kv[0]))):
        hub = val if kind in ("hub", "path") and "://" in val else None
        hub_row = next((r for r in rows if r["page"] and hub and C.url_key(r["page"]) == C.url_key(hub)), None)
        if hub_row:
            name = hub_row["lead"]
        elif hub and site.get(hub):
            name = site.get(hub).get("h1") or site.get(hub).get("title") or hub
        else:
            name = val.strip("/").replace("-", " ") if kind == "path" else val
        parents.append({"name": name[:1].upper() + name[1:] if name else "Unnamed", "hub_url": hub,
                        "cluster_ids": sorted(ids), "hub_missing": hub is None, "basis": kind})
    if lone:
        parents.append({"name": "Not grouped yet", "hub_url": None, "cluster_ids": lone, "hub_missing": True,
                        "basis": "none",
                        "note": "Each of these topics had no folder, hub page or shared word in common with another. "
                                "Move each under a parent above, start a new parent, or drop it."})
    return {"draft": True,
            "note": "Draft grouping. Rename parents in plain words, move clusters, set hub_url, then save as hierarchy.json.",
            "parents": parents}


def site_body_targets(page: dict) -> set:
    return {C.url_key(l["href"]) for l in page["out_links"] if l["body"]}


def manual_gaps(questions: list, site: SiteIndex, rows: list | None = None) -> list:
    """Customer questions with no page. A question is checked against crawled titles/H1/H2s, then
    against the Search Console queries each cluster's page already ranks for."""
    out = []
    for q in questions:
        hit = None
        for p in site.pages:
            if not p.get("indexable", True):
                continue
            blob = " ".join([p.get("title", ""), p.get("h1", "")] + p.get("h2s", []))
            if C.stem_phrase_in(blob, q) or C.stem_coverage(blob, q) >= 0.75:
                hit = p["url"]
                break
        if hit:
            continue
        ranked = next((r for r in rows or [] if r.get("page") and any(
            C.stem_coverage(m, q) >= 0.75 and C.stem_coverage(q, m) >= 0.75 for m in [r["lead"]] + r.get("members", []))), None)
        intent, _ = C.intent_of(q)
        row = {"question": q, "status": "gap (manual)", "intent": intent,
               "evidence": "customer question, no impressions", "rule_refs": [9]}
        if ranked:
            row["status"] = "check (a ranking page may answer it)"
            row["evidence"] = f"close to the Search Console query '{ranked['lead']}'"
            row["page"] = ranked["page"]
        elif site.skipped_cap:
            row["maybe_missed_by_crawl"] = True
        out.append(row)
    return out


def build_parser():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--site", required=True, help="site.json from crawl_site.py")
    ap.add_argument("--clusters", required=True, help="clusters.json from cluster_queries.py")
    ap.add_argument("--hierarchy", help="hierarchy.json (parents, hub_url, cluster_ids)")
    ap.add_argument("--values", help="values.csv: lead_query,value (0-3; 0 drops the topic; default 2)")
    ap.add_argument("--questions", help="text file of customer questions (one per line) to check for pages")
    ap.add_argument("--min-gap-impressions", type=float, help="gap threshold (default: top third of clusters)")
    ap.add_argument("--overlap-share", type=float, default=0.10, help="competing-page share threshold (default 0.10)")
    ap.add_argument("--overlap-floor", type=float, default=30, help="competing-page impression floor (default 30)")
    ap.add_argument("--reference-words", action="store_true",
                    help="add the average word count of your own ranking pages, for reference only")
    ap.add_argument("--suggest-hierarchy", help="also write a draft hierarchy JSON here")
    ap.add_argument("--out", help="write JSON here (default stdout)")
    ap.add_argument("--quiet", action="store_true", help="no notes on stderr")
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    site_raw = C.load_json(args.site, "site")
    clusters = C.load_json(args.clusters, "clusters")
    if not site_raw.get("pages"):
        C.fail(f"{args.site} has no pages. Run crawl_site.py first.")
    if not isinstance(clusters.get("clusters"), list) or not clusters["clusters"]:
        C.fail(f"{args.clusters} has no clusters. Run cluster_queries.py first.")
    site = SiteIndex(site_raw)
    sh, ch = C.host_of(site.start), clusters.get("site_host")
    if ch and sh and ch != sh:
        C.fail(f"site.json is for {sh} but clusters.json is for {ch}; run both on the same site.")
    warnings = []
    if not ch:
        if any((u.get("url") or "").startswith("/") for c in clusters["clusters"] for u in c.get("urls") or []):
            warnings.append("Search Console pages are paths without a host (for example /blog/post/); they were read as "
                            "pages on " + (site.start or "the crawled site") + ". Pass --site to cluster_queries.py to record the host.")
        else:
            warnings.append("Search Console rows carry no page URLs, so the site match could not be checked.")
    if any("impressions" not in (c.get("totals") or {}) for c in clusters["clusters"]):
        C.fail("clusters.json has no impressions, so nothing can be scored. Re-run cluster_queries.py.")
    if site.skipped_cap:
        warnings.append(f"The crawl stopped at its page cap ({site.skipped_cap} URLs not fetched): a 'new' or "
                        "'gap' may be a page the crawl missed.")
    values = C.read_values(args.values) if args.values else {}
    topical = [c for c in clusters["clusters"] if not c.get("branded")]
    imps = [c["totals"]["impressions"] for c in topical]
    thr = args.min_gap_impressions if args.min_gap_impressions is not None else C.nearest_rank(imps, 0.67)

    rows, dropped = [], []
    for c in topical:
        v = values.get(C.stem_key(c["lead"]), 2)
        if v == 0:
            dropped.append({"cluster_id": c["id"], "lead": c["lead"], "impressions": c["totals"]["impressions"],
                            "reason": "value 0 (no business value)"})
            continue
        r = map_cluster(c, site, args.overlap_share, args.overlap_floor, thr)
        r["value"] = v
        rows.append(r)
    score_rows(rows)

    out = {
        "tool": "map_topics", "site": site.start, "methods": clusters.get("methods_used"),
        "settings": {
            "gap_threshold_impressions": thr,
            "gap_threshold_basis": "--min-gap-impressions" if args.min_gap_impressions is not None
            else "67th percentile of cluster impressions (heuristic)",
            "overlap_share": args.overlap_share, "overlap_floor": args.overlap_floor,
            "leave_alone_rule": "lead query at average position 3.0 or better (and 3.5 or better on 80% of days when dated)",
            "score": "impressions_pct x band x (value/2) / effort; band 1.0 at positions 4-20, 0.5 above 20 or no page, "
                     "0.25 under 4; effort 1 update, 1.5 merge, 2 new page. Heuristic weights.",
            "tiers": "fix_first = top 10 or top 10% of rows needing action (whichever is smaller), next = up to 40%, later = rest",
        },
        "counts": dict(Counter(r["status"] for r in rows)),
        "rows": rows,
        "dropped_low_value": dropped,
        "branded_skipped": len(clusters["clusters"]) - len(topical),
        "warnings": warnings,
    }
    if args.questions:
        out["manual_gaps"] = manual_gaps(C.read_lines(args.questions, "questions"), site, out["rows"])
    if args.hierarchy:
        h = C.load_hierarchy(args.hierarchy, site.start)
        out["hierarchy_checks"] = apply_hierarchy(rows, h, {c["id"] for c in clusters["clusters"]})
    if args.reference_words:
        ranking = [site.get(r["page"]) for r in rows if r["page"] and r["weighted_position"] and r["weighted_position"] <= 10]
        wc = [p["word_count"] for p in ranking if p and p.get("word_count")]
        out["reference_avg_words"] = {"value": round(sum(wc) / len(wc)) if wc else None,
                                      "label": "average of your ranking pages, for reference only (not a target)"}
    if args.suggest_hierarchy:
        C.write_json(suggest_hierarchy(rows, site), args.suggest_hierarchy)
    for w in warnings:
        C.warn(w, args.quiet)
    C.write_json(out, args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
