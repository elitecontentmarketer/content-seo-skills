#!/usr/bin/env python3
"""Per-page checks: whole-word counts and density (as a smoke alarm only), repetition worth a
read-through, placement of the primary query in the title, H1 and first 100 words, words searchers
use that the page lacks, and where on the page the query appears.

Example:
  python3 check_pages.py --pages kd_run/pages.json --targets kd_run/targets.json \
      --out kd_run/page_findings.json --csv kd_run/pages.csv
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
from collections import Counter

sys.dont_write_bytecode = True   # no compiled files with local paths left in the skill folder
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from seokit import text as sktext  # noqa: E402
import kdlib  # noqa: E402

GUESSED_OPEN_COVER = 0.5
NAMED_SHARE = 0.8


def units(page: dict) -> list:
    """Sentences and list items of the main content, in reading order (headings left out)."""
    heads = {h for _, h in page.get("headings", [])}
    out = []
    for b in page.get("blocks", []):
        if b in heads:
            continue
        out.extend(s.strip() for s in sktext.sentences(b) if s.strip())
    return out


def has_exact(text: str, q: list) -> bool:
    return any(k == "exact" for _, _, k in kdlib.find_phrase(kdlib.tokenize(text), q))


def count_block(page: dict, query: str) -> dict:
    toks = kdlib.tokenize(page.get("body_text", ""))
    total = len(toks)
    hits = kdlib.find_phrase(toks, query) if query else []
    exact = sum(1 for h in hits if h[2] == "exact")
    variant = len(hits) - exact
    content = [t for t in toks if t not in kdlib.STOPWORDS and not t.isdigit()]
    bigrams = [g for g in sktext.ngrams(toks, 2) if g.split()[0] not in kdlib.STOPWORDS and g.split()[1] not in kdlib.STOPWORDS]
    return {
        "total_words": total,
        "exact_count": exact,
        "variant_count": variant,
        "exact_density": round(100.0 * exact / total, 2) if total else 0.0,
        "grouped_density": round(100.0 * (exact + variant) / total, 2) if total else 0.0,
        "top_words": Counter(content).most_common(10),
        "top_word_pairs": Counter(bigrams).most_common(5),
        "top_words_note": "Common words such as 'the' and 'and' are left out of the word table but counted in the total.",
        "_hits": hits,
        "_tokens": toks,
    }


def most_repeated_phrase(toks, query: str, min_hits: int = 3) -> str:
    """The most repeated two- or three-word phrase (no common word at either end) in `toks` (one
    token list, or a list of them such as one per subheading, where a phrase counts once per item),
    if it appears min_hits times or more and is not the target itself. A guessed target is a
    headline, which a stuffed page rarely repeats whole, so the repetition checks also run on it."""
    seqs = toks if toks and isinstance(toks[0], list) else [toks]

    def grams(n):
        c = Counter()
        for seq in seqs:
            found = []
            for i in range(len(seq) - n + 1):
                g = seq[i:i + n]
                if g[0] in kdlib.STOPWORDS or g[-1] in kdlib.STOPWORDS or any(w.isdigit() for w in g):
                    continue
                found.append(kdlib.join_tokens(g))
            c.update(set(found) if len(seqs) > 1 else found)
        return sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))
    bi = grams(2)
    if not bi or bi[0][1] < min_hits:
        return ""
    best, count = bi[0]
    for g, n in grams(3):
        if n < max(min_hits, 0.8 * count):
            break
        if best in g:
            best = g
            break
    if query and kdlib.stem_key(best) == kdlib.stem_key(query):
        return ""
    return best


def repetition_checks(page: dict, phrase: str, toks: list, hits: list, th: dict, extra: dict = None) -> list:
    """Rules 6 and 7 for one phrase: density as a review trigger, runs of sentences, headings."""
    q = kdlib.tokenize(phrase)
    if not q:
        return []
    extra = extra or {}
    total = len(toks)
    findings = []
    n_hits = len(hits)
    dens = round(100.0 * n_hits / total, 2) if total else 0.0
    # rule 6, 9: density only as a review trigger, never a band
    if dens > th["stuff_density"] and total >= th["min_words_density"]:
        dev = dict(extra, grouped_density=dens, total_words=total, hits=n_hits, threshold=th["stuff_density"])
        if kdlib.named_share(page.get("blocks", []), q) >= NAMED_SHARE:
            dev["named_term"] = True
        findings.append({"id": "stuff_density", "evidence": dev})

    # rule 7: runs of sentences, and headings
    if q:
        us = units(page)
        best, cur = [], []
        for s in us:
            if has_exact(s, q):
                cur.append(s)
                if len(cur) > len(best):
                    best = list(cur)
            else:
                cur = []
        sub = [h for lvl, h in page.get("headings", []) if 2 <= int(lvl) <= 6]
        sub_hits = [h for h in sub if has_exact(h, q)]
        ev = {}
        if len(best) >= th["run_length"]:
            ev["run_length"] = len(best)
            ev["sentences"] = best[:12]
            if kdlib.named_share(best, q) >= NAMED_SHARE:
                # the phrase is written as a name ("Core Web Vitals"): repeating a name is not stuffing
                ev["named_term"] = True
        if len(sub) >= 3 and len(sub_hits) / len(sub) > th["heading_share"]:
            ev["headings_with_phrase"] = len(sub_hits)
            ev["subheadings"] = len(sub)
            ev["headings"] = sub_hits[:20]
        if ev:
            findings.append({"id": "stuff_run", "evidence": dict(extra, **ev)})
    return findings


def check_page(page: dict, target: dict, th: dict) -> dict:
    query = (target or {}).get("query", "") or ""
    source = (target or {}).get("source", "guessed")
    q = kdlib.tokenize(query)
    c = count_block(page, query)
    hits, toks = c.pop("_hits"), c.pop("_tokens")
    total = c["total_words"]
    findings = repetition_checks(page, query, toks, hits, th) if q else []
    if source == "guessed":
        # rules 7, 19: with no Search Console data, also check the phrases the page repeats most,
        # in the body and across its subheadings
        subs = [kdlib.tokenize(h) for lvl, h in page.get("headings", []) if 2 <= int(lvl) <= 6]
        tried = []
        for rep in (most_repeated_phrase(toks, query), most_repeated_phrase(subs, query) if subs else ""):
            if not rep or rep in tried:
                continue
            tried.append(rep)
            have = {f["id"] for f in findings}
            extra = {"phrase_checked": rep, "phrase_source": "most repeated"}
            findings += [f for f in repetition_checks(page, rep, toks, kdlib.find_phrase(toks, rep), th, extra)
                         if f["id"] not in have]

    # rule 8: keyword lists, including footer / hidden blocks
    lists, seen = [], set()
    link_lists = set(page.get("boilerplate_link_lists", []))
    candidates = [("main", s) for s in units(page)] + [("main", b) for b in page.get("blocks", [])] + \
                 [("footer_or_hidden", b) for b in page.get("boilerplate_list_blocks", [])]
    for where, text in candidates:
        if text in seen:
            continue
        seen.add(text)
        segs = kdlib.is_keyword_list(text, th["list_items"])
        if segs:
            links = where == "footer_or_hidden" and text in link_lists
            item = {"where": where, "segments": len(segs), "text": text[:600],
                    # a list of links is navigation or a tag list: worth a look, never a spam-policy example
                    "term_block": False if links else kdlib.looks_like_term_block(segs, query)}
            if links:
                item["mostly_links"] = True
            lists.append(item)
    if lists:
        findings.append({"id": "stuff_list", "evidence": {"blocks": lists[:10]}})

    # rules 10-14, 20: placement
    placement = {"checked": bool(q)}
    title = page.get("title", "")
    h1s = page.get("h1s", [])
    if q:
        tmatch = kdlib.match_place(title, query, th["title_cover"]) if title else None
        h1match = None
        for h in h1s:
            m = kdlib.match_place(h, query, th["title_cover"])
            if m and (h1match is None or ["coverage", "variant", "exact"].index(m) > ["coverage", "variant", "exact"].index(h1match)):
                h1match = m
        open_toks = kdlib.tokenize(page.get("first_100_words", ""))[:100]
        open_hits = kdlib.find_phrase(open_toks, query)
        omatch = None
        if open_hits:
            omatch = "exact" if any(k == "exact" for _, _, k in open_hits) else "variant"
        elif source == "guessed" and kdlib.coverage(kdlib.stems(open_toks), query) >= GUESSED_OPEN_COVER:
            # a guessed target is usually the headline, which is rarely repeated word for word;
            # half its words in the opening is enough to say the opening is on topic
            omatch = "coverage"
        meta_match = kdlib.match_place(page.get("meta_description", ""), query) if page.get("meta_description") else None
        slug_text = page.get("slug", "").replace("_", " ")
        slug_match = kdlib.match_place(slug_text, query, th["title_cover"]) if slug_text else None
        t_stems = set(kdlib.content_stems(title))
        h_stems = set(kdlib.content_stems(" ".join(h1s)))
        placement.update({
            "title": tmatch, "h1": h1match, "open": omatch, "meta_description": meta_match, "slug": slug_match,
            "title_length": len(title), "h1_count": len(h1s),
            "title_h1_overlap": round(kdlib.jaccard(t_stems, h_stems), 2) if (t_stems and h_stems) else None,
        })
        has_title = bool(title)
        has_h1 = bool(h1s)
        missing = []
        if has_title and not tmatch:
            missing.append("title")
        if has_h1 and not h1match:
            missing.append("h1")
        if not has_h1:
            placement["h1_note"] = "no H1 on the page"
        elif len(h1s) > 1:
            placement["h1_note"] = f"{len(h1s)} H1 headings on the page"
        if not omatch:
            missing.append("open")
        not_checked = [x for x, ok in (("title", has_title), ("h1", has_h1)) if not ok]
        placement["not_checked"] = not_checked
        placement["missing"] = missing
        placement["natural_variants"] = [k for k, m in (("title", tmatch), ("h1", h1match), ("open", omatch))
                                         if m in ("variant", "coverage")]
        if missing:
            findings.append({"id": "place_summary", "evidence": {
                "missing": missing, "query": query, "title": title, "h1s": h1s[:3],
                "opening": page.get("first_100_words", "")[:400]}})
        if meta_match is None or slug_match is None:
            low = [k for k, m in (("meta_description", meta_match), ("slug", slug_match)) if m is None]
            findings.append({"id": "place_meta", "severity": "low", "evidence": {"missing": low}})

    # rule 15: words searchers use that the page lacks
    page_stems = set(kdlib.content_stems(" ".join([title, " ".join(h for _, h in page.get("headings", [])),
                                                  page.get("body_text", "")])))
    gaps = []
    for s in (target or {}).get("secondary", []):
        if s.get("impressions", 0) < th["gap_min_impr"]:
            continue
        if kdlib.stem_key(s["query"]) == kdlib.stem_key(query):
            continue
        cov = kdlib.coverage(page_stems, s["query"])
        if cov < th["gap_cov"]:
            missing_words = sorted(set(kdlib.content_stems(s["query"])) - page_stems)
            gaps.append({"query": s["query"], "impressions": s["impressions"], "coverage": round(cov, 2),
                         "missing_words": missing_words})
    gaps.sort(key=lambda g: (-g["impressions"], g["query"]))
    if gaps:
        findings.append({"id": "gap_terms", "evidence": {"queries": gaps[:10], "total": len(gaps)}})

    # rule 16: distribution, informational
    if q and total >= th["dist_min_words"] and len(hits) >= 2:
        thirds = [0, 0, 0]
        for start, _, _ in hits:
            thirds[min(2, start * 3 // total)] += 1
        one_third = sum(1 for x in thirds if x) == 1
        front = thirds[0] >= len(hits) - 1 and thirds[0] > 0 and (thirds[1] + thirds[2]) <= 1
        if one_third or front:
            findings.append({"id": "distribution", "severity": "info", "evidence": {"thirds": thirds}})

    # rules 5, 25: the only case the report may call it Google's spam-policy example
    spam_example = any(b["term_block"] for f in findings if f["id"] == "stuff_list" for b in f["evidence"]["blocks"]) \
        or any(f["evidence"].get("run_length", 0) >= th.get("spam_run", 5) and not f["evidence"].get("named_term")
               for f in findings if f["id"] == "stuff_run")

    return {"url": page["url"], "query": query, "source": source,
            "impressions": (target or {}).get("impressions", 0),
            "page_impressions": (target or {}).get("page_impressions", 0),
            "count": c, "placement": placement, "findings": findings,
            "spam_policy_example": spam_example}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Per-page keyword checks (no density target).")
    ap.add_argument("--pages", required=True)
    ap.add_argument("--targets", required=True)
    ap.add_argument("--stuff-density", type=float, default=2.0, help="grouped density above this triggers a read-through (default 2.0)")
    ap.add_argument("--min-words-density", type=int, default=300, help="density check only on pages with this many words (default 300)")
    ap.add_argument("--strong-density", type=float, default=3.0, help="grouped density above this counts as a second signal and raises severity one step (default 3.0)")
    ap.add_argument("--run-length", type=int, default=3, help="consecutive sentences with the phrase (default 3)")
    ap.add_argument("--spam-run", type=int, default=5, help="a run this long that is not a name counts as the spam policy's unnatural-repetition example (default 5)")
    ap.add_argument("--heading-share", type=float, default=0.5, help="share of subheadings with the phrase (default 0.5)")
    ap.add_argument("--list-items", type=int, default=8, help="segments that make a keyword list (default 8)")
    ap.add_argument("--title-cover", type=float, default=0.8, help="query-word coverage that counts as a title/H1 match (default 0.8)")
    ap.add_argument("--dist-min-words", type=int, default=600)
    ap.add_argument("--gap-min-impr", type=float, default=10)
    ap.add_argument("--gap-cov", type=float, default=0.5)
    ap.add_argument("--out", help="page_findings.json (default stdout)")
    ap.add_argument("--csv", help="optional pages.csv with one row per page")
    a = ap.parse_args(argv)
    th = {"stuff_density": a.stuff_density, "strong_density": a.strong_density, "min_words_density": a.min_words_density,
          "run_length": a.run_length, "spam_run": a.spam_run,
          "heading_share": a.heading_share, "list_items": a.list_items, "title_cover": a.title_cover,
          "dist_min_words": a.dist_min_words, "gap_min_impr": a.gap_min_impr, "gap_cov": a.gap_cov}

    pdata = kdlib.load_json(a.pages, "pages")
    tdata = kdlib.load_json(a.targets, "targets")
    pages = kdlib.records_with_url(pdata.get("pages"), "page")
    if not pages:
        raise kdlib.KdError("pages.json has no pages. Run fetch_pages.py first.")
    tmap = {kdlib.norm_url(t["url"]): t for t in kdlib.records_with_url(tdata.get("targets"), "target")}
    results, unreadable = [], []
    for p in pages:
        if not p.get("readable", True):
            unreadable.append(p["url"])
            continue
        results.append(check_page(p, tmap.get(kdlib.norm_url(p["url"])), th))
    if not results:
        raise kdlib.KdError("No page had enough readable text to check (pages built by JavaScript show up empty).")
    out = {"meta": {"framing": kdlib.FRAMING, "thresholds": th,
                    "heuristics_note": "Repetition, list and heading thresholds are this skill's heuristics, not Google's.",
                    "counting": "Whole words, main content only, hits / all words x 100. Overlapping hits count once.",
                    "pages_checked": len(results), "unreadable": unreadable,
                    "source_meta": pdata.get("meta", {})},
           "pages": results}
    kdlib.dump_json(out, a.out)
    if a.csv:
        with open(a.csv, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["url", "query", "query_source", "impressions", "total_words", "exact_count", "variant_count",
                        "exact_density", "grouped_density", "in_title", "in_h1", "in_first_100_words", "flags"])
            for r in results:
                pl = r["placement"]
                w.writerow([r["url"], r["query"], r["source"], r["impressions"], r["count"]["total_words"],
                            r["count"]["exact_count"], r["count"]["variant_count"], r["count"]["exact_density"],
                            r["count"]["grouped_density"], pl.get("title") or "", pl.get("h1") or "",
                            pl.get("open") or "", " ".join(f["id"] for f in r["findings"])])
    return 0


if __name__ == "__main__":
    kdlib.run(main)
