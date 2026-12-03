#!/usr/bin/env python3
"""Check internal links against the topical map: orphan and weak pages, hub/spoke links, links
search engines cannot follow, weak anchor text, and ready-to-paste link sentences.

  audit_links.py --site site.json --map map.json --hierarchy hierarchy.json --out links.json

Hub/spoke checks use body links only (navigation and footer links are listed but do not count).
No target number of links is set anywhere; the check is only that the topic's pages connect.
"""
from __future__ import annotations

import argparse
import re
import sys
import urllib.parse
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True  # no __pycache__ (with local paths inside) left in the skill folder
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import tmg_common as C  # noqa: E402

GENERIC = {"click here", "here", "read more", "learn more", "more", "this", "this post", "this article", "link",
           "see more", "continue reading", "find out more", "view", "check it out", "click", "go", "details"}


def norm_anchor(a: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s'-]", " ", (a or "").lower())).strip()


class Site:
    def __init__(self, site: dict):
        self.raw = site
        self.start = site.get("start", "")
        self.pages = site.get("pages") or []
        self.by_key = {C.url_key(p["url"]): p for p in self.pages}

    def get(self, url):
        return self.by_key.get(C.url_key(url, self.start)) if url else None

    def body_targets(self, page) -> set:
        return {C.url_key(l["href"]) for l in page["out_links"] if l["body"]}

    def all_targets(self, page) -> set:
        return {C.url_key(l["href"]) for l in page["out_links"]}


def crawl_filtered(site: Site) -> bool:
    f = site.raw.get("filters") or {}
    return bool(f.get("include") or f.get("exclude"))


def orphans(site: Site) -> dict:
    reasons = []
    if not site.raw.get("discovery", True):
        return {"checked": False, "reason": "Pages came from a URL list or saved files, so there is no full link "
                "graph; the orphan check needs a crawl from the home page.", "orphan": [], "weak": [], "nav_only": [],
                "search_console_only": []}
    if site.raw.get("skipped_cap"):
        reasons.append(f"The crawl hit its page cap ({site.raw['skipped_cap']} URLs not fetched), so links from "
                       "those pages are unknown and some orphans may be false alarms.")
    if crawl_filtered(site):
        reasons.append("The crawl only covered paths matching the filter, so links from other sections are unknown; "
                       "some orphans may be false alarms.")
    cut = [p["url"] for p in site.pages if p.get("truncated")]
    if cut:
        reasons.append(f"{len(cut)} page(s) were cut off at the 5 MB read limit, so links near their end are "
                       "unknown; some orphans or weak pages may be false alarms.")
    reason = " ".join(reasons) or None
    start = C.url_key(site.start)
    out = {"checked": True, "reliable": reason is None, "reason": reason, "orphan": [], "weak": [], "nav_only": [],
           "search_console_only": []}
    for p in site.pages:
        if not p.get("indexable", True) or C.url_key(p["url"]) == start:
            continue
        body_src = {i["from"] for i in p["inlinks"] if i["body"]}
        any_src = {i["from"] for i in p["inlinks"]}
        if not any_src:
            out["orphan"].append(p["url"])
        elif not body_src:
            out["nav_only"].append({"url": p["url"], "nav_links_from": len(any_src)})
        elif len(body_src) == 1:
            out["weak"].append({"url": p["url"], "linked_from": sorted(body_src)[0]})
    return out


def resolve_hub(site: Site, hub_url):
    """A hub_url typed by hand may be relative ("/email-deliverability/"); complete it with the site."""
    return urllib.parse.urljoin(site.start, hub_url) if hub_url and site.start else hub_url


def search_console_only(site: Site, mp: dict) -> list:
    """Pages Google shows for a topic that the full crawl never reached. A crawl finds pages through
    links and the sitemap, so such a page has no link from any crawled page and is not in the
    sitemap: a likely orphan the link graph alone cannot see."""
    host = C.host_of(site.start)
    out, seen = [], set()
    for r in mp.get("rows") or []:
        u = r.get("page")
        if not u or not (r.get("flags") or {}).get("page_not_crawled"):
            continue
        full = urllib.parse.urljoin(site.start, u) if site.start else u
        k = C.url_key(full)
        if C.host_of(full) != host or k in seen or k in site.by_key:
            continue
        seen.add(k)
        out.append({"url": full, "cluster_id": r.get("cluster_id"), "lead": r.get("lead"),
                    "impressions": r.get("impressions"),
                    "reason": "Google shows this page, but no crawled page links to it and it is not in the sitemap"})
    return out


def hub_spoke(site: Site, mp: dict, hierarchy: dict) -> tuple:
    rows = mp.get("rows") or []
    page_of = {r["cluster_id"]: r["page"] for r in rows}
    result, missing = [], []
    for par in hierarchy.get("parents") or []:
        name = par.get("name")
        hub_url = resolve_hub(site, par.get("hub_url"))
        spokes = []
        for cid in par.get("cluster_ids", []):
            u = page_of.get(cid)
            if u and (not hub_url or C.url_key(u, site.start) != C.url_key(hub_url)) \
                    and C.url_key(u, site.start) not in {C.url_key(s, site.start) for s in spokes}:
                spokes.append(u)
        entry = {"parent": name, "hub_url": hub_url, "spokes": len(spokes)}
        hub = site.get(hub_url)
        if not hub_url:
            entry["problem"] = "hub missing"
            result.append(entry)
            continue
        if not hub:
            entry["problem"] = "hub not crawled"
            result.append(entry)
            continue
        hub_t = site.body_targets(hub)
        hk = C.url_key(hub["url"])
        to_hub, from_hub, sibling, unseen = [], [], [], []
        for s in spokes:
            sp = site.get(s)
            if not sp:
                unseen.append(s)
                continue
            sk = C.url_key(sp["url"])
            st = site.body_targets(sp)
            if hk not in st:
                to_hub.append({"source": sp["url"], "target": hub["url"]})
            if sk not in hub_t:
                from_hub.append({"source": hub["url"], "target": sp["url"]})
            sibs = [x for x in spokes if C.url_key(x) != sk]
            if sibs and not (st & {C.url_key(x) for x in sibs}):
                sibling.append({"source": sp["url"], "candidates": [site.get(x)["url"] if site.get(x) else x for x in sibs]})
        entry.update({"spokes_missing_link_to_hub": to_hub, "hub_missing_link_to_spoke": from_hub,
                      "spokes_with_no_sibling_link": sibling,
                      "spokes_not_crawled": unseen,
                      "counts": {"to_hub_missing": len(to_hub), "from_hub_missing": len(from_hub),
                                 "no_sibling": len(sibling), "not_checked": len(unseen)}})
        if unseen:
            entry["note"] = (f"{len(unseen)} of {len(spokes)} spoke pages were not in the crawl, so their links "
                             "were not checked. Raise --max-pages or crawl that folder with --include.")
        for m in to_hub:
            missing.append(dict(m, kind="spoke_to_hub", parent=name))
        for m in from_hub:
            missing.append(dict(m, kind="hub_to_spoke", parent=name))
        for m in sibling:
            missing.append({"source": m["source"], "targets": m["candidates"], "kind": "sibling", "parent": name})
        result.append(entry)
    return result, missing


def anchors(site: Site, mp: dict, extra: set) -> list:
    generic = GENERIC | extra
    issues, seen = [], set()
    lead_of = {C.url_key(r["page"]): r["lead"] for r in mp.get("rows") or [] if r.get("page")}
    by_text = defaultdict(set)
    target_anchors = defaultdict(list)

    def add(kind, src, l):
        sig = (kind, src, C.url_key(l["href"]), l["anchor"])
        if sig not in seen:
            seen.add(sig)
            issues.append({"issue": kind, "anchor": l["anchor"], "source": src, "target": l["href"],
                           "in_body": l["body"], "suggested_anchor": ""})

    for p in site.pages:
        for l in p["out_links"]:
            a = norm_anchor(l["anchor"])
            if l.get("image_no_alt"):
                add("image_no_alt", p["url"], l)
            elif not a:
                add("empty", p["url"], l)
            elif a in generic:
                add("generic", p["url"], l)
            if l["body"] and a and a not in generic:
                by_text[a].add(C.url_key(l["href"]))
            if l["body"]:
                target_anchors[C.url_key(l["href"])].append((p["url"], a, l))
    for p in site.pages:
        for l in p["out_links"]:
            a = norm_anchor(l["anchor"])
            if l["body"] and a and len(by_text.get(a, ())) >= 2:
                add("repeated", p["url"], l)
    for tk, lst in target_anchors.items():
        lead = lead_of.get(tk)
        srcs = {s for s, _, _ in lst}
        if not lead or len(srcs) < 5:
            continue
        exact = [x for x in lst if x[1] == C.normalize_query(lead) or x[1] == norm_anchor(lead)]
        if len(exact) / len(lst) > 0.70:
            for s, _, l in exact:
                add("stuffed", s, l)
    return issues


def candidates(site: Site, mp: dict, missing: list, orphan_urls: list, hierarchy: dict, weak_urls=()) -> list:
    lead_of = {C.url_key(r["page"]): r["lead"] for r in mp.get("rows") or [] if r.get("page")}
    for par in hierarchy.get("parents") or []:
        if par.get("hub_url"):
            lead_of.setdefault(C.url_key(resolve_hub(site, par["hub_url"])), par.get("name") or "")

    def phrase_for(url):
        p = site.get(url)
        k = C.url_key(url)
        if k in lead_of and lead_of[k]:
            return lead_of[k]
        return (p.get("h1") or p.get("title") or "") if p else ""

    per_source = defaultdict(int)
    used_par = set()
    done = set()
    out = []

    def try_source(src_url, tgt_url, kind):
        src, tgt = site.get(src_url), site.get(tgt_url)
        if not src or not tgt:
            return False
        sk, tk = C.url_key(src["url"]), C.url_key(tgt["url"])
        if sk == tk or (sk, tk) in done or tk in site.all_targets(src) or per_source[sk] >= 3:
            return False
        phrase = phrase_for(tgt["url"])
        if not phrase:
            return False
        for i, para in enumerate(src.get("paragraphs") or []):
            if (sk, i) in used_par:
                continue
            sent = C.matching_sentence(para, phrase)
            if sent:
                used_par.add((sk, i))
                per_source[sk] += 1
                done.add((sk, tk))
                out.append({"source": src["url"], "target": tgt["url"], "sentence": sent,
                            "matched_phrase": phrase, "kind": kind, "suggested_anchor": ""})
                return True
        return False

    for m in missing:
        if m["kind"] == "sibling":
            if not any(try_source(m["source"], t, "sibling") for t in m["targets"]):
                out.append({"source": m["source"], "target": None, "kind": "sibling", "no_natural_spot": True})
        elif not try_source(m["source"], m["target"], m["kind"]):
            if (C.url_key(m["source"]), C.url_key(m["target"])) not in done:
                out.append({"source": m["source"], "target": m["target"], "kind": m["kind"], "no_natural_spot": True})
    for kind, urls in (("orphan", orphan_urls), ("weak", weak_urls)):
        for o in urls:
            ok = any(C.url_key(t) == C.url_key(o) for (_, t) in done)
            if not ok:
                for p in site.pages:
                    if p.get("indexable", True) and try_source(p["url"], o, kind):
                        ok = True
                        break
            if not ok:
                out.append({"source": None, "target": o, "kind": kind, "no_natural_spot": True})
    return out


def build_parser():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--site", required=True, help="site.json from crawl_site.py")
    ap.add_argument("--map", required=True, help="map.json from map_topics.py")
    ap.add_argument("--hierarchy", help="hierarchy.json (parents with hub_url and cluster_ids)")
    ap.add_argument("--generic-anchors", help="text file of extra generic anchors, one per line")
    ap.add_argument("--out", help="write JSON here (default stdout)")
    ap.add_argument("--quiet", action="store_true", help="no notes on stderr")
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    raw = C.load_json(args.site, "site")
    if not raw.get("pages"):
        C.fail(f"{args.site} has no pages. Run crawl_site.py first.")
    mp = C.load_json(args.map, "map")
    site = Site(raw)
    hierarchy = C.load_hierarchy(args.hierarchy, site.start) if args.hierarchy else {"parents": []}
    known = {r.get("cluster_id") for r in mp.get("rows") or []} | \
            {d.get("cluster_id") for d in mp.get("dropped_low_value") or []}
    unknown = sorted({i for p in hierarchy["parents"] for i in p["cluster_ids"] if i not in known})
    if unknown:
        C.fail("The hierarchy refers to cluster ids that are not in map.json: " + ", ".join(map(str, unknown))
               + ". Re-run map_topics.py with this hierarchy, or fix the ids.")
    extra = {norm_anchor(x) for x in C.read_lines(args.generic_anchors, "generic anchors")} if args.generic_anchors else set()
    orph = orphans(site)
    if orph["checked"] and not site.raw.get("skipped_cap") and not crawl_filtered(site):
        orph["search_console_only"] = search_console_only(site, mp)
    hs, missing = hub_spoke(site, mp, hierarchy)
    orphan_urls = orph["orphan"] if orph["checked"] else []
    weak_urls = [w["url"] for w in orph["weak"]] if orph["checked"] else []
    uncrawl = [dict(u, page=p["url"]) for p in site.pages for u in p.get("uncrawlable") or []]
    anc = anchors(site, mp, extra)
    cands = candidates(site, mp, missing, orphan_urls, hierarchy, weak_urls)
    out = {
        "tool": "audit_links", "site": site.start,
        "summary": {
            "orphans": len(orph["orphan"]), "weak": len(orph["weak"]), "nav_only": len(orph["nav_only"]),
            "search_console_only": len(orph.get("search_console_only") or []),
            "missing_hub_spoke_links": len([m for m in missing if m["kind"] != "sibling"]),
            "spokes_without_sibling_link": len([m for m in missing if m["kind"] == "sibling"]),
            "spokes_not_checked": sum(e.get("counts", {}).get("not_checked", 0) for e in hs),
            "uncrawlable_links": len(uncrawl), "anchor_issues": len(anc),
            "link_sentences": len([c for c in cands if not c.get("no_natural_spot")]),
            "no_natural_spot": len([c for c in cands if c.get("no_natural_spot")]),
        },
        "orphans": orph, "hub_spoke": hs, "uncrawlable": uncrawl, "anchors": anc, "link_candidates": cands,
        "notes": ["Hub/spoke checks count body links only.",
                  "No target number of internal links is set; the check is that topic pages connect."],
    }
    C.write_json(out, args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
