#!/usr/bin/env python3
"""No-data fallback: group ideas the user collected (People Also Ask, autocomplete, customer and
sales-call questions, forum questions, titles of pages that rank for the seed) into topic groups.

  seed_topics.py --seed "email deliverability" --ideas ideas.txt [--site site.json] --out seed_map.json

Every row is marked "user-supplied, unproven": none of it is measured demand. The number of groups
is whatever the ideas support; there is no fixed grid.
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

BANNER = "None of this is measured demand yet; connect Search Console after publishing and re-run."


def build(seed: str, ideas: list, site: dict | None = None) -> dict:
    uniq = {}
    unsplit = 0
    for i in ideas:
        k = C.stem_key(i)
        if not k:
            unsplit += 1
            continue
        if k not in uniq:
            uniq[k] = i.strip()
    warnings = [f"{unsplit} ideas could not be split into words and were left out."] if unsplit else []
    order = sorted(uniq, key=lambda k: (-C.stem_coverage(uniq[k], seed), len(uniq[k]), uniq[k].lower()))
    idx = {}
    for k in order:
        for s in C.content_stems(uniq[k]) or set(k.split()):
            idx.setdefault(s, set()).add(k)
    cands = lambda l: set().union(*(idx.get(s, set()) for s in (C.content_stems(uniq[l]) or set(l.split()))))  # noqa: E731
    df = {st: len(ks) for st, ks in idx.items()}
    groups = C.greedy_groups(order, lambda l, q: C.wording_match_keyed(uniq[q], uniq[l], df), cands)
    pages = [p for p in (site or {}).get("pages", []) if p.get("indexable", True)]
    rows = []
    for rank, (lead, members) in enumerate(groups, 1):
        intent, basis = C.intent_of(uniq[lead])
        m_intents = sorted({C.intent_of(uniq[m])[0] for m in members})
        known = [i for i in m_intents if i != "unclear"]
        if intent == "unclear" and len(known) == 1:
            intent, basis = known[0], "from the other ideas in the group"
        row = {"rank": rank, "lead": uniq[lead], "members": [uniq[m] for m in members], "intent": intent,
               "member_intents": m_intents,
               "intent_basis": basis, "closeness_to_seed": round(C.stem_coverage(uniq[lead], seed), 3),
               "evidence": "user-supplied, unproven"}
        if site is not None:
            hit, close = None, (0.0, None)
            for m in [lead] + [x for x in members if x != lead]:
                for p in pages:
                    th = p.get("title", "") + " " + p.get("h1", "")
                    cov = C.stem_coverage(th, uniq[m])
                    if C.stem_phrase_in(th, uniq[m]) or cov >= 0.8:
                        hit = p["url"]
                        break
                    if cov > close[0] and C.path_of(p["url"]).strip("/"):  # the home page is rarely the answer
                        close = (cov, p["url"])
                if hit:
                    break
            row["has_page"] = bool(hit)
            row["page"] = hit
            if not hit and close[0] >= 0.4:
                # Wording overlap only: the agent opens the page and decides whether it answers the group.
                row["closest_page"] = close[1]
                row["closest_page_word_overlap"] = round(close[0], 2)
        rows.append(row)
    return {"tool": "seed_topics", "seed": seed, "banner": BANNER, "ideas_in": len(ideas),
            "unique_ideas": len(uniq), "unsplit_ideas": unsplit, "warnings": warnings,
            "groups": len(rows), "rows": rows,
            "note": "Order is closeness to the seed wording, not demand. has_page checks titles and H1s by wording; when it is "
                    "false but closest_page is set, open that page and decide. Agent additions must be tagged 'agent idea'."}


def build_parser():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seed", required=True, help="the topic, e.g. 'email deliverability'")
    ap.add_argument("--ideas", required=True, help="text file, one idea or question per line")
    ap.add_argument("--site", help="site.json from crawl_site.py, to mark which groups already have a page")
    ap.add_argument("--out", help="write JSON here (default stdout)")
    ap.add_argument("--quiet", action="store_true", help="no notes on stderr")
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if not args.seed.strip():
        C.fail("--seed is empty; give the topic in a few words.")
    ideas = C.read_lines(args.ideas, "ideas")
    if not ideas:
        C.fail(f"The ideas file {args.ideas} is empty. Paste questions or suggestions, one per line.")
    site = C.load_json(args.site, "site") if args.site else None
    data = build(args.seed, ideas, site)
    if not data["unique_ideas"]:
        C.fail("None of the ideas could be split into words, so nothing could be grouped.")
    for w in data["warnings"]:
        C.warn(w, args.quiet)
    C.write_json(data, args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
