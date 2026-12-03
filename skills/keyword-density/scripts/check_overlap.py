#!/usr/bin/env python3
"""Cross-page checks: pages aimed at the same query, near-identical titles or H1s, near-identical
body text, and groups of templated pages that differ only by a name (a city, a product).

Example:
  python3 check_overlap.py --pages kd_run/pages.json --targets kd_run/targets.json --out kd_run/overlap_findings.json
"""
from __future__ import annotations

import argparse
import math
import os
import sys
import urllib.parse
from collections import Counter, defaultdict

sys.dont_write_bytecode = True   # no compiled files with local paths left in the skill folder
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import kdlib  # noqa: E402

TRUSTED = ("gsc", "low_data", "user")
MAX_TEMPLATE_GROUP = 80


def first_paragraph(p: dict) -> str:
    heads = {h for _, h in p.get("headings", [])}
    for b in p.get("blocks", []):
        if b not in heads and len(kdlib.tokenize(b)) >= 5:
            return b[:300]
    return ""


def similar_pairs(sets: dict, threshold: float) -> list:
    """Pairs of keys whose sets have Jaccard >= threshold, found with prefix filtering so large sites
    stay fast: two sets that similar must share one of their rarest few words."""
    freq = Counter(w for s in sets.values() for w in s)
    index = defaultdict(list)
    found = {}
    for key in sorted(sets):
        s = sets[key]
        if not s:
            continue
        ordered = sorted(s, key=lambda w: (freq[w], w))
        prefix = len(s) - math.ceil(threshold * len(s)) + 1
        cands = set()
        for w in ordered[:prefix]:
            cands.update(index[w])
            index[w].append(key)
        for other in cands:
            j = kdlib.jaccard(s, sets[other])
            if j >= threshold:
                found[tuple(sorted((key, other)))] = round(j, 2)
    return sorted((a, b, j) for (a, b), j in found.items())


def path_group(url: str):
    path = urllib.parse.urlsplit(url if "://" in url else "https://" + url).path
    parts = [x for x in path.split("/") if x]
    if len(parts) < 1:
        return None
    return (parts[0] if len(parts) > 1 else "", len(parts))


def title_template(title: str, title_counts: Counter) -> str:
    toks = kdlib.tokenize(title)
    return " ".join("<KW>" if title_counts[t] == 1 else t for t in toks)


class DSU:
    def __init__(self):
        self.p = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[max(ra, rb)] = min(ra, rb)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Cross-page overlap checks for the keyword-density skill.")
    ap.add_argument("--pages", required=True)
    ap.add_argument("--targets", required=True)
    ap.add_argument("--title-jaccard", type=float, default=0.8)
    ap.add_argument("--body-sim", type=float, default=0.7)
    ap.add_argument("--template-sim", type=float, default=0.9)
    ap.add_argument("--template-min-group", type=int, default=3)
    ap.add_argument("--out", help="overlap_findings.json (default stdout)")
    a = ap.parse_args(argv)

    pages = [p for p in kdlib.records_with_url(kdlib.load_json(a.pages, "pages").get("pages"), "page")
             if p.get("readable", True)]
    tdata = kdlib.load_json(a.targets, "targets")
    tmap = {kdlib.norm_url(t["url"]): t for t in kdlib.records_with_url(tdata.get("targets"), "target")}
    meta = {"thresholds": {"title_jaccard": a.title_jaccard, "body_sim": a.body_sim,
                           "template_sim": a.template_sim, "template_min_group": a.template_min_group},
            "heuristics_note": "Similarity thresholds are this skill's heuristics, not Google's.",
            "pages": len(pages)}
    empty = {"meta": meta, "same_query": [], "possible_same_query": [], "similar_titles": [],
             "similar_h1s": [], "similar_body": [], "templated": []}
    if len(pages) < 2:
        meta["note"] = "Only one page, so there is nothing to compare."
        kdlib.dump_json(empty, a.out)
        return 0

    by_url = {p["url"]: p for p in pages}
    site_names = kdlib.detect_site_names([p.get("title", "") for p in pages])
    tgt = {u: tmap.get(kdlib.norm_url(u), {}) for u in by_url}
    body_tokens = {u: kdlib.tokenize(p.get("body_text", "")) for u, p in by_url.items()}
    body_sh = {}

    def bsh(u):
        if u not in body_sh:
            body_sh[u] = kdlib.shingles(body_tokens[u], 5)
        return body_sh[u]

    # rule 22: similar titles and H1s
    title_sets = {u: set(kdlib.content_stems(kdlib.strip_site_name(p.get("title", ""), site_names))) for u, p in by_url.items()}
    h1_sets = {u: set(kdlib.content_stems(" ".join(p.get("h1s", [])))) for u, p in by_url.items()}
    sim_titles = similar_pairs(title_sets, a.title_jaccard)
    sim_h1s = similar_pairs(h1_sets, a.title_jaccard)
    pair_title = {(x, y): j for x, y, j in sim_titles}
    pair_h1 = {(x, y): j for x, y, j in sim_h1s}

    # rule 21: same primary query (order-insensitive stem set)
    groups = defaultdict(list)
    for u, t in tgt.items():
        if t.get("query"):
            groups[kdlib.stem_key(t["query"])].append(u)
    same, possible = [], []
    for key, urls in sorted(groups.items()):
        if len(urls) < 2 or not key:
            continue
        urls = sorted(urls)
        trusted = [u for u in urls if tgt[u].get("source") in TRUSTED]
        members = [{"url": u, "query": tgt[u].get("query"), "source": tgt[u].get("source"),
                    "impressions": tgt[u].get("impressions", 0), "h1s": by_url[u].get("h1s", [])[:2],
                    "first_paragraph": first_paragraph(by_url[u])} for u in urls]
        pair_info = []
        for i in range(len(urls)):
            for j in range(i + 1, len(urls)):
                x, y = urls[i], urls[j]
                pair_info.append({"pages": [x, y], "body_similarity": round(kdlib.jaccard(bsh(x), bsh(y)), 2),
                                  "title_similarity": pair_title.get((x, y), round(kdlib.jaccard(title_sets[x], title_sets[y]), 2)),
                                  "h1_similarity": pair_h1.get((x, y), round(kdlib.jaccard(h1_sets[x], h1_sets[y]), 2))})
        entry = {"key": " ".join(key), "pages": members, "pairs": pair_info}
        if len(trusted) >= 2:
            entry["trusted_pages"] = trusted
            same.append(entry)
        else:
            possible.append(entry)

    # rule 23: similar body text, only for candidate pairs already linked by query or title
    cand = set()
    for g in same + possible:
        us = [m["url"] for m in g["pages"]]
        cand.update((us[i], us[j]) for i in range(len(us)) for j in range(i + 1, len(us)))
    cand.update((x, y) for x, y, _ in sim_titles)
    cand.update((x, y) for x, y, _ in sim_h1s)
    sim_body = []
    for x, y in sorted(cand):
        if len(body_tokens[x]) < 5 or len(body_tokens[y]) < 5:
            continue
        j = kdlib.jaccard(bsh(x), bsh(y))
        if j >= a.body_sim:
            sim_body.append({"pages": [x, y], "similarity": round(j, 2)})

    # rule 24: templated groups
    title_counts = Counter(t for p in pages for t in set(kdlib.tokenize(p.get("title", ""))))
    cand_groups = defaultdict(set)
    for u, p in by_url.items():
        pg = path_group(u)
        if pg:
            cand_groups[("path", pg[0], pg[1])].add(u)
        tt = title_template(p.get("title", ""), title_counts)
        if "<KW>" in tt:
            cand_groups[("title", tt)].add(u)
    templated, flagged = [], set()
    for gkey, urls in sorted(cand_groups.items(), key=lambda kv: (-len(kv[1]), str(kv[0]))):
        urls = sorted(urls)
        if len(urls) < a.template_min_group or frozenset(urls) in flagged:
            continue
        sample = urls[:MAX_TEMPLATE_GROUP]
        h1_counts = Counter(t for u in sample for t in set(kdlib.tokenize(" ".join(by_url[u].get("h1s", [])))))
        common_h1 = {t for t, c in h1_counts.items() if c / len(sample) >= 0.5}
        masked = {}
        for u in sample:
            mask = set(kdlib.content_stems(tgt[u].get("query", "")))
            mask |= {kdlib.stem(t) for t in kdlib.tokenize(" ".join(by_url[u].get("h1s", []))) if t not in common_h1}
            mask |= {kdlib.stem(t) for t in kdlib.tokenize(by_url[u].get("title", "")) if title_counts[t] == 1}
            toks = ["<KW>" if kdlib.stem(t) in mask else t for t in body_tokens[u]]
            masked[u] = kdlib.shingles(toks, 5)
        dsu = DSU()
        for i in range(len(sample)):
            for j in range(i + 1, len(sample)):
                if kdlib.jaccard(masked[sample[i]], masked[sample[j]]) >= a.template_sim:
                    dsu.union(sample[i], sample[j])
        clusters = defaultdict(list)
        for u in sample:
            clusters[dsu.find(u)].append(u)
        for members in clusters.values():
            if len(members) >= a.template_min_group and frozenset(members) not in flagged:
                flagged.add(frozenset(members))
                templated.append({"group": gkey[0] + ":" + "/".join(str(x) for x in gkey[1:]),
                                  "pages": sorted(members), "size": len(members),
                                  "example_titles": [by_url[u].get("title", "") for u in sorted(members)[:3]]})

    out = dict(empty, same_query=same, possible_same_query=possible,
               similar_titles=[{"pages": [x, y], "similarity": j} for x, y, j in sim_titles],
               similar_h1s=[{"pages": [x, y], "similarity": j} for x, y, j in sim_h1s],
               similar_body=sim_body, templated=templated)
    kdlib.dump_json(out, a.out)
    return 0


if __name__ == "__main__":
    kdlib.run(main)
