#!/usr/bin/env python3
"""Merge site and page results, group the same fix across pages, and rank what to fix first.

    python3 scripts/geo_rank.py --pages pages.json --site site.json [--gsc pages.csv]
        [--inspect inspections.csv] [--psi psi.json] [--out ranked.json] [--csv ranked.csv]

priority = severity x reach x impact. Site-wide blockers come first. Page status is a checklist
(Blocked / Needs work / Ready), not a prediction of whether any engine will cite a page.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import sys
import urllib.parse
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from seokit import FetchError, normalize_url  # noqa: E402
from seokit import gsc as gsc_mod  # noqa: E402
from geo_signals import RULES, check, open_out, write_out  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(os.path.dirname(HERE), "data")
SCANNED = (200, "saved", "text")
NOT_SCANNED_ROBOTS = "not_scanned_robots"  # robots.txt refuses our checker; the AI bots are tested under rule 3
NOT_HTML = "not_html"                       # PDFs and other files: left out of every count
PAGES_FILE_ERROR = "This is not a geo_scan.py pages file; pass the --out file from geo_scan.py."
LIMITS = [
    "This is a checklist of known blockers and good practice, not a prediction that any page will appear in AI answers.",
    "Some bots verify by IP address, so the bot probe only catches obvious blocks.",
    "The JavaScript-rendering evidence comes from a December 2024 crawler study; recheck before treating it as current.",
    "The Search Console API does not break out AI Overviews or AI Mode traffic; use Search Console's own generative AI report in the web interface for that.",
]


def _key(u: str) -> str:
    try:
        return normalize_url(u)
    except FetchError:
        return u


def load_json(path: str, what: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except OSError as e:
        raise ValueError(f"Could not open {what} file {path}: {e.strerror}")
    except ValueError:
        raise ValueError(f"The {what} file {path} is not valid JSON. Re-run the script that made it.")


def validate_pages_doc(doc) -> None:
    if not isinstance(doc, dict) or not isinstance(doc.get("pages"), list):
        raise ValueError(PAGES_FILE_ERROR)
    for p in doc["pages"]:
        if not isinstance(p, dict) or not all(k in p for k in ("url", "status", "checks")) or not isinstance(p["checks"], list):
            raise ValueError(PAGES_FILE_ERROR)
        for c in p["checks"]:
            if not isinstance(c, dict) or c.get("rule") not in RULES or "result" not in c:
                raise ValueError(PAGES_FILE_ERROR)


def load_folklore() -> list:
    with open(os.path.join(DATA, "folklore.json"), encoding="utf-8") as fh:
        return json.load(fh)["items"]


def read_inspect(path: str) -> dict:
    try:
        with open(path, encoding="utf-8-sig") as fh:
            rows = list(csv.DictReader(fh))
    except OSError as e:
        raise ValueError(f"Could not open {path}: {e.strerror}")
    if not rows:
        raise ValueError(f"{path} has no rows.")
    cols = {c.strip().lower(): c for c in rows[0].keys() if c}
    if "url" not in cols:
        raise ValueError(f"{path} needs a 'url' column (and verdict, google_canonical, coverage_state, robots_state, last_crawl).")
    out = {}
    for r in rows:
        d = {k: (r.get(orig) or "").strip() for k, orig in cols.items()}
        if d.get("url"):
            out[_key(d["url"])] = d
    return out


def severity(rule: int, result: str) -> float:
    tier = RULES[rule][0]
    if result == "fail":
        return 10.0 if tier in ("A", "B") else 4.0
    if result == "warn":
        return 1.0 if rule in (14, 24) else 2.0
    return 0.0


def first_segment(url: str) -> str:
    parts = [p for p in urllib.parse.urlsplit(url).path.split("/") if p]
    return "/" + parts[0] + "/" if len(parts) > 1 else "/"


def page_status(checks: list) -> str:
    if any(c["result"] == "fail" and c["tier"] in ("A", "B") for c in checks):
        return "Blocked"
    if any(c["result"] == "fail" and c["tier"] in ("C", "D") for c in checks) or \
            sum(1 for c in checks if c["result"] == "warn") >= 3:
        return "Needs work"
    return "Ready"


def apply_inspection(page: dict, ins: dict) -> None:
    problems = []
    verdict = ins.get("verdict", "").upper()
    cov = ins.get("coverage_state", "")
    if verdict and verdict not in ("PASS", "VERDICT_PASS"):
        problems.append(f"Search Console verdict {verdict}")
    if cov and ("not indexed" in cov.lower() or "excluded" in cov.lower()):
        problems.append(f"Search Console: {cov}")
    gc = ins.get("google_canonical", "")
    final = page.get("final_url") or page["url"]
    stale = ""
    if gc and _key(gc) != _key(final):
        if _key(gc) == _key(page["url"]) and _key(page["url"]) != _key(final):
            # Google still holds the address the user listed, which now redirects. Not a block:
            # Google normally switches to the new address after it next crawls the old one.
            stale = (f"Google still treats {gc} as the main address, but it now redirects to {final}"
                     + (f" (Google last crawled it {ins['last_crawl'][:10]})" if ins.get("last_crawl") else "")
                     + "; this usually corrects itself after the next crawl")
        else:
            problems.append(f"Google chose a different canonical (the URL it treats as the main copy): {gc}")
    if ins.get("robots_state", "").upper() in ("DISALLOWED",):
        problems.append("Search Console says robots.txt blocks Googlebot")
    page["google_view"] = {k: ins.get(k, "") for k in ("verdict", "google_canonical", "coverage_state", "robots_state", "last_crawl")}
    if problems:
        page["checks"].append(check(1, "fail", "; ".join(problems)))
    elif stale:
        page["checks"].append(check(1, "warn", stale))


def apply_psi(page: dict, s: dict) -> None:
    fields = {k: s.get(k) for k in ("field_lcp_ms", "field_inp_ms", "field_cls")}
    if not any(fields.values()):
        page["checks"].append(check(23, "info", "no field data from real users for this page"))
        return
    if s.get("origin_fallback"):
        # Google returned whole-site data because it has too little for this page.
        page["checks"].append(check(23, "info", "no page-level field data (site-wide data only)"))
        return

    def name(k):
        return k.replace("field_", "").replace("_ms", "").upper()
    present = {name(k): (v.get("rating") or "").upper() for k, v in fields.items() if v}
    # Google's assessment passes only when every metric is good (FAST); AVERAGE is "needs improvement".
    slow = [k for k, r in present.items() if r == "SLOW"]
    average = [k for k, r in present.items() if r == "AVERAGE"]
    unknown = [k for k, r in present.items() if r not in ("FAST", "SLOW", "AVERAGE")]
    if slow:
        ev = "Core Web Vitals fail on " + ", ".join(slow)
        if average:
            ev += "; needs improvement on " + ", ".join(average)
    elif average:
        ev = "Core Web Vitals need improvement on " + ", ".join(average)
    elif unknown:
        ev = "Core Web Vitals rating not given for " + ", ".join(unknown)
    else:
        ev = "Core Web Vitals pass"
    page["checks"].append(check(23, "info", ev + " (field data)"))


def _join(names: list) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def site_findings(site: dict) -> tuple:
    """Site-wide items, one per robots.txt rule rather than one per bot: five bots shut out by the
    same line are one fix. The blanket item is raised only when an AI search bot really falls under
    `User-agent: *` and is blocked; a robots.txt that blocks unnamed crawlers but allows each search
    bot by name is an allow-list, reported as information."""
    items, info = [], {}
    sitewide_bots = set()
    robots = site.get("robots", {})
    blocked_home = [b for b in site.get("bots", []) if b["role"] == "search" and b["result"] == "fail"
                    and site.get("site") and _key(site["site"]) in [_key(u) for u in b["blocked_urls"]]]
    by_rule: dict = {}
    for b in blocked_home:
        sitewide_bots.add(b["token"])
        grp = "*" if b.get("group") == "*" else (b.get("group_agents") or b.get("group") or b["token"])
        by_rule.setdefault((grp, b.get("rule") or ""), []).append(b)
    star_blocked = [b for (grp, _), bs in by_rule.items() if grp == "*" for b in bs]
    if robots.get("blanket_disallow_all") and star_blocked:
        names = [b["token"] for b in star_blocked]
        items.append({"scope": "site", "rule": 4, "result": "fail", "severity": 10.0, "reach": 1.0,
                      "what": f"robots.txt blocks {_join(names)} and every other crawler not named in it from the whole site "
                              "(Disallow: / under User-agent: *)",
                      "bots": names, "evidence": "User-agent: * / Disallow: /",
                      "fix": "Remove the blanket Disallow: / unless the site should stay hidden, or add a group that "
                             "allows the AI search bots you want by name."})
        by_rule = {k: v for k, v in by_rule.items() if k[0] != "*"}
    for (grp, rule), bs in by_rule.items():
        names = [b["token"] for b in bs]
        vendors = list(dict.fromkeys(b["vendor"] for b in bs))
        items.append({"scope": "site", "rule": 4, "result": "fail", "severity": 10.0, "reach": 1.0,
                      "what": f"{_join(names)} {'is' if len(names) == 1 else 'are'} blocked site-wide by robots.txt",
                      "bots": names, "evidence": f"{rule} under User-agent: {grp}",
                      "doc": bs[0]["doc"] if len(bs) == 1 else "",
                      "fix": f"Remove or narrow the {rule or 'rule'} line under User-agent: {grp} if you want to appear in "
                             f"{_join(vendors)}'s AI answers."})
    if robots.get("blanket_disallow_all") and not star_blocked:
        if not blocked_home:
            info["robots_allow_list"] = "robots.txt blocks unnamed crawlers but allows every AI search bot by name."
        else:
            info["robots_allow_list"] = ("robots.txt also blocks every crawler it does not name (Disallow: / under "
                                         "User-agent: *); the AI search bots it names are listed above.")
    if robots.get("ai_training_signal"):
        info["ai_training_signal"] = "robots.txt carries the shared 'no AI training' signal (User-agent: __usage_ai-training)."
    if robots.get("cms_ai_block_suspected"):
        info["cms_ai_block"] = ("robots.txt looks generated by a CMS or CDN setting that blocks AI bots: "
                                + ", ".join(robots.get("agents_with_full_disallow", [])[:10]))
    probe = site.get("probe", {})
    for tok in probe.get("blocked_bots", []):
        why = next((r["why"] for r in probe.get("requests", []) if r["token"] == tok and r["effectively_blocked"]), "")
        items.append({"scope": "site", "rule": 6, "result": "fail", "severity": 10.0, "reach": 1.0,
                      "what": f"{tok} gets a block or challenge page from your firewall or CDN",
                      "evidence": why, "fix": "Allow this bot in your firewall or CDN bot settings (robots.txt alone will not fix it).",
                      "note": probe.get("note", "")})
    rb = site.get("render_blocking", {})
    if rb.get("result") == "warn":
        ex = rb["blocked"][0]
        items.append({"scope": "site", "rule": 10, "result": "warn", "severity": 2.0, "reach": 1.0,
                      "what": f"{len({b['resource'] for b in rb['blocked']})} script or style file(s) are blocked for Googlebot by robots.txt",
                      "evidence": f"{ex['resource']} ({ex['rule']})", "fix": "Let Googlebot fetch the files it needs to render the page."})
    info["training_bots"] = [{"token": b["token"], "vendor": b["vendor"], "allowed": b["allowed"], "note": b["note"]}
                             for b in site.get("bots", []) if b["role"] == "training"]
    info["user_fetch_bots"] = [{"token": b["token"], "allowed": b["allowed"], "note": b["note"]}
                               for b in site.get("bots", []) if b["role"] == "user_fetch"]
    if site.get("llms_txt"):
        info["llms_txt"] = site["llms_txt"]
    for i in items:
        i["priority"] = i["severity"]  # ordered ahead of page items regardless
    return items, info, sitewide_bots


def rank(pages_doc: dict, site: dict, gsc_rows=None, inspect=None, psi=None) -> dict:
    validate_pages_doc(pages_doc)
    if site and not isinstance(site, dict):
        raise ValueError("This is not a geo_site.py file; pass the --out file from geo_site.py.")
    all_pages = list(pages_doc["pages"])
    if not all_pages:
        raise ValueError("The pages file has no pages. Re-run geo_scan.py.")
    non_html = [p for p in all_pages if p["status"] == NOT_HTML]
    pages = [p for p in all_pages if p["status"] != NOT_HTML]
    if not pages:
        raise ValueError("The pages file holds only non-HTML files (for example PDFs); there is nothing to rank.")
    impressions = {}
    if gsc_rows:
        for r in gsc_rows:
            if r.get("page"):
                k = _key(r["page"])
                impressions[k] = impressions.get(k, 0) + float(r.get("impressions", 0) or 0)
    if inspect:
        for p in pages:
            ins = inspect.get(_key(p["url"])) or inspect.get(_key(p.get("final_url") or p["url"]))
            if ins:
                apply_inspection(p, ins)
    if psi:
        by = {_key(s.get("url") or ""): s for s in psi}
        for p in pages:
            s = by.get(_key(p["url"])) or by.get(_key(p.get("final_url") or ""))
            if s:
                apply_psi(p, s)
    site_items, info, sitewide_bots = site_findings(site or {})

    scanned = [p for p in pages if p["status"] in SCANNED] or pages
    n_scanned = len(scanned)
    notes_extra = []
    if non_html:
        notes_extra.append(f"{len(non_html)} non-HTML file(s) skipped (for example PDFs), e.g. {non_html[0]['url']}.")
    has_links = any("inlinks" in p.get("metrics", {}) for p in pages)

    def impact(p):
        if impressions:
            return 1 + math.log10(1 + impressions.get(_key(p["url"]), impressions.get(_key(p.get("final_url") or ""), 0)))
        if has_links:
            return 1 + math.log10(1 + p.get("metrics", {}).get("inlinks", 0))
        return 1.0

    # page-level findings by (rule, result)
    buckets = {}
    for p in pages:
        for c in p["checks"]:
            if c["result"] not in ("fail", "warn"):
                continue
            if c["rule"] == 3 and set(p.get("metrics", {}).get("blocked_search_bots", [])) <= sitewide_bots:
                continue  # already covered by the site-wide item
            buckets.setdefault((c["rule"], c["result"]), []).append((p, c))
    page_items = []
    # priority = severity x (sum of each hit page's impact) / pages scanned. Linear in the number of
    # pages, so a fix on 5 pages ranks about 5/4 of the same fix on 4; grouping only changes how the
    # item is shown, never its weight.
    for (rule, result), hits in buckets.items():
        sev = severity(rule, result)
        if len(hits) >= 5:
            reach = len(hits) / n_scanned
            imp = sum(impact(p) for p, _ in hits)
            seg = Counter(first_segment(p["url"]) for p, _ in hits).most_common(1)[0][0]
            page_items.append({"scope": "group", "rule": rule, "result": result, "severity": sev,
                               "reach": round(reach, 3), "impact": round(imp, 2),
                               "priority": round(sev * imp / n_scanned, 4), "pages": len(hits), "pattern": seg,
                               "what": f"{len(hits)} pages: {RULES[rule][2].lower()} ({result})",
                               "examples": [p["url"] for p, _ in sorted(hits, key=lambda h: -impact(h[0]))[:3]],
                               "evidence": hits[0][1]["evidence"], "see": "full list in the CSV"})
        else:
            for p, c in hits:
                reach = 1 / n_scanned
                imp = impact(p)
                page_items.append({"scope": "page", "rule": rule, "result": result, "severity": sev,
                                   "reach": round(reach, 3), "impact": round(imp, 2),
                                   "priority": round(sev * reach * imp, 4), "pages": 1, "url": p["url"],
                                   "what": f"{RULES[rule][2]} ({result})", "evidence": c["evidence"]})
    page_items = [i for i in page_items if i["severity"] > 0]
    page_items.sort(key=lambda i: (-i["priority"], i["rule"]))
    fixes = site_items + page_items

    # per-page summary
    rows = []
    for p in pages:
        applicable = [c for c in p["checks"] if c["result"] in ("pass", "warn", "fail")]
        passed = sum(1 for c in applicable if c["result"] == "pass")
        if p["status"] == NOT_SCANNED_ROBOTS and page_status(p["checks"]) != "Blocked":
            status = "Not scanned"  # our checker was refused; every AI search bot may fetch it
        else:
            status = page_status(p["checks"]) if p["status"] in SCANNED or p["checks"] else "Blocked"
        score = sum(severity(c["rule"], c["result"]) for c in p["checks"]) * impact(p)
        rows.append({"url": p["url"], "status": status, "page_type": p.get("page_type", ""),
                     "http_status": p["status"], "impressions": impressions.get(_key(p["url"])),
                     "failing_rules": sorted({c["rule"] for c in p["checks"] if c["result"] == "fail"}),
                     "warning_rules": sorted({c["rule"] for c in p["checks"] if c["result"] == "warn"}),
                     "evidence": "; ".join(c["evidence"] for c in p["checks"] if c["result"] in ("fail", "warn"))[:400],
                     "checklist_tally": f"{passed} of {len(applicable)} applicable checks pass",
                     "_score": score, "_pack": p.get("judgment_pack") or {}, "google_view": p.get("google_view")})
    counts = Counter(r["status"] for r in rows)
    total_app = sum(int(r["checklist_tally"].split(" of ")[1].split()[0]) for r in rows)
    total_pass = sum(int(r["checklist_tally"].split(" of ")[0]) for r in rows)

    # judgment sample: top 10 by score, then up to 10 more covering other page types
    ordered = sorted([r for r in rows if r["_pack"]], key=lambda r: -r["_score"])
    sample = ordered[:10]
    seen_types = Counter(r["page_type"] for r in sample)
    for r in ordered[10:]:
        if len(sample) >= 20:
            break
        if seen_types[r["page_type"]] < 2:
            sample.append(r)
            seen_types[r["page_type"]] += 1
    judgment = [{"url": r["url"], "page_type": r["page_type"], "status": r["status"], "pack": r["_pack"]} for r in sample]
    for r in rows:
        r.pop("_score")
        r.pop("_pack")

    schema_missing = sum(1 for p in pages for c in p["checks"] if c["rule"] == 21 and c["result"] == "info")
    alt_pages = sum(1 for p in pages for c in p["checks"] if c["rule"] == 24 and c["result"] == "info")
    info["schema_missing_pages"] = schema_missing
    info["pages_with_images_missing_alt"] = alt_pages
    info["core_web_vitals"] = [{"url": p["url"], "evidence": c["evidence"]} for p in pages for c in p["checks"] if c["rule"] == 23]
    info["entity"] = next((c["evidence"] for p in pages for c in p["checks"] if c["rule"] == 22), "")
    # A rule is "checked and passed" when it passed somewhere and failed or warned nowhere, on any
    # page (robots-refused and error pages included), and never produced an informational finding.
    passed_rules = sorted({c["rule"] for p in pages for c in p["checks"] if c["result"] == "pass"} -
                          {c["rule"] for p in pages for c in p["checks"] if c["result"] in ("fail", "warn")} -
                          {c["rule"] for p in pages for c in p["checks"] if c["result"] == "info"} -
                          {i["rule"] for i in site_items})
    return {
        "bottom_line": {"pages": len(rows), "blocked": counts.get("Blocked", 0), "needs_work": counts.get("Needs work", 0),
                        "ready": counts.get("Ready", 0), "not_scanned": counts.get("Not scanned", 0),
                        "site_wide_blockers": sum(1 for i in site_items if i["result"] == "fail")},
        "tally": {"label": "checklist tally", "checks_passed": total_pass, "checks_applicable": total_app,
                  "text": f"{total_pass} of {total_app} applicable checks pass (checklist tally)"},
        "top_fixes": fixes[:5],
        "fixes": fixes,
        "groups": [i for i in page_items if i["scope"] == "group"],
        "pages": rows,
        "checked_and_passed": [RULES[r][2] for r in passed_rules],
        "informational": info,
        "not_checked_on_purpose": [{"label": f["label"], "why": f["why"]} for f in load_folklore()],
        "judgment_sample": judgment,
        "weighting": "Search Console impressions" if impressions else ("internal links" if has_links else "none (equal weight)"),
        "skipped_cap": pages_doc.get("skipped_cap", 0),
        "notes": list(dict.fromkeys(list(pages_doc.get("notes", [])) + notes_extra + list((site or {}).get("notes", [])))),
        "limits": LIMITS,
    }


def write_csv(result: dict, path: str) -> None:
    with open_out(path) as fh:
        w = csv.writer(fh)
        w.writerow(["url", "status", "page_type", "failing_rules", "warning_rules", "impressions", "checklist_tally", "evidence"])
        for r in result["pages"]:
            w.writerow([r["url"], r["status"], r["page_type"], " ".join(map(str, r["failing_rules"])),
                        " ".join(map(str, r["warning_rules"])), "" if r["impressions"] is None else int(r["impressions"]),
                        r["checklist_tally"], r["evidence"]])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Rank GEO fixes: site-wide blockers first, then by severity x reach x impact.")
    ap.add_argument("--pages", required=True, help="JSON from geo_scan.py")
    ap.add_argument("--site", help="JSON from geo_site.py")
    ap.add_argument("--gsc", help="Search Console CSV with page and impressions columns, for weighting")
    ap.add_argument("--inspect", help="CSV of URL Inspection rows: url, verdict, google_canonical, coverage_state, robots_state, last_crawl")
    ap.add_argument("--psi", help="JSON from geo_psi.py")
    ap.add_argument("--out", help="write JSON here (default: print)")
    ap.add_argument("--csv", help="also write the full page table as CSV")
    a = ap.parse_args(argv)
    try:
        pages = load_json(a.pages, "pages")
        site = load_json(a.site, "site") if a.site else {}
        rows = gsc_mod.read_rows(a.gsc, need=("page", "impressions")) if a.gsc else None
        ins = read_inspect(a.inspect) if a.inspect else None
        psi = load_json(a.psi, "PageSpeed") if a.psi else None
        if isinstance(psi, dict):
            psi = psi.get("results", [])
        if psi is not None and (not isinstance(psi, list) or not all(isinstance(x, dict) for x in psi)):
            raise ValueError("This is not a geo_psi.py file; pass the --out file from geo_psi.py.")
        result = rank(pages, site, rows, ins, psi)
    except gsc_mod.GscError as e:
        print(str(e), file=sys.stderr)
        return 2
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    text = json.dumps(result, indent=2, default=str)
    try:
        if a.out:
            write_out(a.out, text)
            print(f"wrote {a.out}", file=sys.stderr)
        else:
            print(text)
        if a.csv:
            write_csv(result, a.csv)
    except OSError as e:
        print(f"Could not write the results file: {e.strerror or e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
