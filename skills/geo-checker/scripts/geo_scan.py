#!/usr/bin/env python3
"""Per-page GEO checks across a site, URL list, Search Console export, saved HTML or pasted text.

    python3 scripts/geo_scan.py --site URL | --urls urls.txt | --gsc pages.csv | --html-dir DIR | --text FILE
        [--max-pages 500] [--include REGEX] [--exclude REGEX]
        [--render-with PATH] [--render-sample 20] [--today 2026-12-03]
        [--out pages.json] [--csv pages.csv]

Each page gets checks {rule, id, tier, result: pass|warn|fail|info|na, evidence}, metrics, and a short
judgment pack the agent reads for the rules that need judgment (12, 13, 15, 19, 20).
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
from collections import deque

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from seokit import FetchError, parse_html, DEFAULT_MAX_PAGES  # noqa: E402
from seokit.fetch import ROBOTS_AGENT  # noqa: E402
from seokit.crawl import sitemap_urls, SKIP_EXT  # noqa: E402
from seokit import gsc as gsc_mod  # noqa: E402
from seokit.text import content_words  # noqa: E402
import geo_signals as gs  # noqa: E402
from geo_signals import check, open_out, write_out  # noqa: E402
from geo_fetch import GeoFetcher  # noqa: E402
from robots_eval import load_robots  # noqa: E402
from geo_site import load_bots, read_url_list, normalize_url, normalize_rows  # noqa: E402

MIN_PROSE_WORDS = 6  # a heading followed by fewer words is a label or widget, not a section
GENERIC_HEADINGS = {"overview", "introduction", "intro", "summary", "conclusion", "details", "more",
                    "final thoughts", "wrap up", "wrapping up", "background", "misc", "other"}
PRONOUN_START = re.compile(r"^(this|that|it|these|those|they|such|as above|as mentioned)\b", re.I)
VALUE_DIRECTIVES = {"max-snippet", "max-image-preview", "max-video-preview", "unavailable_after"}
OUR_BOTS = {"robots", "googlebot", "bingbot", "*", "all"}
KEY_CONTENT = re.compile(r"(frequently asked|\bfaq\b|\bpric(e|ing)\b|[$€£]\s?\d|\bis (a|an|the)\b.{0,80}\bthat\b|\bdefinition\b)", re.I)
make_fetcher = GeoFetcher  # tests swap this for an offline fake
RENDER_TRIGGER_WORDS = 200  # our trigger for a render check (rule 8), not a word-count target
BYLINE_TEXT = re.compile(r"\b[Bb]y:?\s+[A-Z][\w'.-]+(?:\s+[A-Z][\w'.-]+){0,3}")


# ---------------------------------------------------------------------- robots directives
def directives(value: str) -> list:
    """Directives that apply to all bots, Googlebot or Bingbot, from a meta robots or X-Robots-Tag value."""
    out = []
    for tok in (value or "").lower().split(","):
        tok = tok.strip()
        if not tok:
            continue
        if ":" in tok:
            k, v = [x.strip() for x in tok.split(":", 1)]
            if k in VALUE_DIRECTIVES:
                out.append(f"{k}:{v}")
                continue
            if k not in OUR_BOTS:
                continue  # aimed at another crawler
            tok = v
            if ":" in tok:
                k2, v2 = [x.strip() for x in tok.split(":", 1)]
                out.append(f"{k2}:{v2}")
                continue
        out.append(tok)
    return out


def robots_directives(sig: dict, headers: dict) -> tuple:
    meta = []
    for name in ("robots", "googlebot", "bingbot"):
        meta += directives(sig["meta_robots"].get(name, ""))
    header = directives(headers.get("x-robots-tag", ""))
    return meta, header


# ---------------------------------------------------------------------- per-page checks
def check_indexable(rec, meta, header, canonical_status):
    problems = []
    if rec["status"] != 200:
        problems.append(f"HTTP {rec['status']}")
    if "noindex" in meta or "none" in meta:
        problems.append("meta robots says noindex")
    if "noindex" in header or "none" in header:
        problems.append("X-Robots-Tag header says noindex")
    if canonical_status:
        problems.append(canonical_status)
    return check(1, "fail" if problems else "pass", "; ".join(problems) or "indexable")


def check_snippet(meta, header):
    all_d = meta + header
    if "nosnippet" in all_d:
        return check(2, "fail", "nosnippet stops search engines quoting the page, including in AI answers")
    sizes = []
    for d in all_d:
        if d.startswith("max-snippet:"):
            try:
                sizes.append(int(d.split(":", 1)[1]))
            except ValueError:
                pass
    if 0 in sizes:
        return check(2, "fail", "max-snippet:0 stops search engines quoting the page")
    small = [s for s in sizes if 0 < s < 160]
    if small:
        return check(2, "warn", f"max-snippet:{min(small)} limits quotes to {min(small)} characters "
                                 "(under 160 is our judgment, not a Google number)")
    return check(2, "pass", "snippets allowed")


def check_search_bots(rf, bots, url):
    blocked = [b["token"] for b in bots if b["role"] == "search" and not rf.allowed(b["token"], url)]
    if blocked:
        return check(3, "fail", "robots.txt blocks " + ", ".join(blocked)), blocked
    return check(3, "pass", "all AI search bots allowed"), blocked


def check_raw_text(sig, rendered_words=None):
    raw = sig["main_words"]
    est = " (estimated from Chinese/Japanese characters)" if sig.get("cjk") else ""
    shell = sig["shell_ids"] and raw < RENDER_TRIGGER_WORDS
    if rendered_words is not None:
        if rendered_words >= RENDER_TRIGGER_WORDS and raw < 0.5 * rendered_words:
            return check(8, "fail", f"{raw} words in the raw page vs {rendered_words} after JavaScript runs{est}")
        return check(8, "pass", f"{raw} raw words vs {rendered_words} rendered{est}")
    if shell:
        return check(8, "fail", f"looks like an empty app shell (#{sig['shell_ids'][0]}) with {raw} words before JavaScript runs")
    if raw < RENDER_TRIGGER_WORDS:
        return check(8, "info", f"{raw} words in the raw page{est}; worth a render check to see if JavaScript adds more "
                                f"({RENDER_TRIGGER_WORDS} is our trigger for a render check, not a target)")
    return check(8, "pass", f"{raw} words in the raw page{est}")


def check_key_content(sig, rendered_sig=None):
    if rendered_sig is not None:
        raw_text = sig["visible_text"].lower()
        missing = [b["text"] for b in rendered_sig["blocks"]
                   if KEY_CONTENT.search(b["text"]) and b["text"][:60].lower() not in raw_text]
        if missing:
            return check(9, "warn", f"{len(missing)} FAQ, price or definition passages appear only after JavaScript, e.g. \"{missing[0][:80]}\"")
        return check(9, "pass", "key passages present in raw HTML")
    if sig["panels_empty"]:
        return check(9, "warn", f"{sig['panels_empty']} tab or accordion panels are empty in the raw page; their text loads later")
    return check(9, "pass", "no empty tabs or accordions found")


def check_figures(sig, ptype):
    figs = gs.figure_sentences(sig["blocks"])
    n = len(figs)
    sourced = sum(1 for f in figs if f["sourced"])
    words = max(sig["main_words"], 1)
    metrics = {"figures": n, "figures_per_1000_words": round(n * 1000 / words, 2),
               "sourced_share": round(sourced / n, 2) if n else None}
    flagged = [f["sentence"] for f in figs if not f["sourced"]][:8]
    if ptype not in ("article", "review"):
        return check(11, "na", "applies to articles and reviews"), metrics, flagged
    if n == 0:
        return check(11, "na", "no figures to source"), metrics, flagged
    if n >= 3 and sourced / n < 0.5:
        return check(11, "warn", f"{n - sourced} of {n} figures have no named source nearby"), metrics, flagged
    return check(11, "pass", f"{sourced} of {n} figures sourced" if n else "no figures"), metrics, flagged


def _stems(text):
    return {w[:5] for w in content_words(text) if len(w) > 2}


def check_sections(sig, title):
    # Only headings followed by real prose are sections a reader (or an AI answer) would lift out.
    # Template headings such as "Related tags" or "Subscribe to our newsletter" are followed by a
    # short label or a form, not a sentence, so they are left out unless the heading is generic.
    secs = [s for s in sig["sections"]
            if len(s["first_sentence"].split()) >= MIN_PROSE_WORDS
            or s["heading"].strip().rstrip(":").lower() in GENERIC_HEADINGS]
    if len(secs) < 2:
        return check(13, "na", "fewer than 2 sections"), [], 0
    flagged = []
    title_stems = _stems(title)
    for s in secs:
        why = []
        h = s["heading"].strip().rstrip(":").lower()
        if h in GENERIC_HEADINGS:
            why.append("generic heading")
        fs = s["first_sentence"]
        if fs and PRONOUN_START.match(fs):
            why.append(f"starts with '{fs.split()[0]}'")
        if fs and not (_stems(fs) & (_stems(s["heading"]) | title_stems)):
            why.append("first sentence shares no word with heading or title")
        if why:
            flagged.append({"heading": s["heading"], "first_sentence": fs, "why": why})
    share = len(flagged) / len(secs)
    if share > 0.3:
        ex = "; ".join(f"\"{f['heading']}\" ({', '.join(f['why'])})" for f in flagged[:3])
        return check(13, "warn", f"{len(flagged)} of {len(secs)} sections may not make sense alone "
                                 f"(readability, not an AI trick): {ex}"), flagged, len(secs)
    return check(13, "pass", f"{len(flagged)} of {len(secs)} sections flagged"), flagged, len(secs)


def check_outline(page):
    levels = [l for l, _ in page.headings]
    h1 = levels.count(1)
    skips = []
    prev = 0
    for l in levels:
        if prev and l > prev + 1:
            skips.append(f"H{prev}->H{l}")
        prev = l
    problems = []
    if h1 != 1:
        problems.append(f"{h1} H1 headings")
    if skips:
        problems.append("skipped levels " + ", ".join(skips[:3]))
    return check(14, "warn" if problems else "pass", "; ".join(problems) or "one H1, no skipped levels")


def check_thin(sig, ptype):
    # Rule 16 fails or warns only on near-duplicates (added in finish()). Word count is recorded as
    # a metric: Google says it has no preferred word count, so a short page is sent to the agent's
    # judgment pass ("thin for its purpose?") instead of becoming a warning.
    if ptype in ("listing", "legal"):
        return check(16, "na", f"{ptype} page")
    est = " (estimated)" if sig.get("cjk") else ""
    return check(16, "pass", f"not a near-duplicate; {sig['main_words']} words{est} (metric only, no word-count target)")


def article_nodes(nodes):
    return [n for n in nodes if gs.types_of(n) & gs.ARTICLE_TYPES or "Review" in gs.types_of(n)]


def check_author(sig, nodes, ptype):
    if ptype not in ("article", "review"):
        return check(17, "na", "applies to articles and reviews"), ""
    vis = sig["visible_text"]
    m = BYLINE_TEXT.search(vis[:600])
    candidates = sig["bylines"] + [a["text"] for a in sig["author_links"] if a["text"]] + ([m.group(0)] if m else [])
    schema_authors = [gs.name_of(n.get("author")) for n in article_nodes(nodes) if n.get("author")]
    schema_authors = [a for a in schema_authors if a]
    low = vis.lower()
    hidden = [a for a in schema_authors if a.lower() not in low]
    if hidden:
        return check(17, "warn", f"structured data names {hidden[0]!r} as author but that name is not on the page"), (candidates or [""])[0]
    if not candidates:
        return check(17, "warn", "no visible author or byline"), ""
    return check(17, "pass", f"byline: {candidates[0][:80]}"), candidates[0][:120]


def _d(v):
    return gs.parse_date(str(v)) if v else None


def article_times(sig):
    """<time> elements that belong to the article: never inside comments, related posts, sidebars
    or footers, and only inside <main>/<article> when the page has one."""
    times = [t for t in sig["times"] if not t.get("boiler")]
    if any(t.get("in_main") for t in times):
        times = [t for t in times if t.get("in_main")]
    return times


def check_dates(sig, nodes, ptype, today):
    if ptype not in ("article", "review"):
        return check(18, "na", "applies to articles and reviews"), None, ""
    # Labelled dates come from the main text only, and only the first published and first updated
    # date count: later ones are usually comments ("Posted March 3, 2024") or related posts.
    vis = gs.visible_dates(sig["main_text"])
    groups = {"published": [], "modified": []}
    for key in groups:
        for v in vis[key][:1]:
            groups[key].append((f"visible '{v['label']}'", v["date"]))
    for n in article_nodes(nodes):
        if _d(n.get("datePublished")):
            groups["published"].append(("datePublished in markup", _d(n.get("datePublished"))))
        if _d(n.get("dateModified")):
            groups["modified"].append(("dateModified in markup", _d(n.get("dateModified"))))
    for key, val in sig["article_times"].items():
        if _d(val):
            groups[key].append((f"article:{key}_time", _d(val)))
    has_visible = bool(vis["published"] or vis["modified"])
    seen_time = set()
    for t in article_times(sig):
        d = _d(t["datetime"]) or _d(t["text"])
        if not d:
            continue
        # The tag's own words count too: <time>Updated November 28, 2026</time> is a modified date.
        hint = (t["itemprop"] + " " + t["class"] + " " + t["text"]).lower()
        if t["text"]:
            has_visible = True
        if "modif" in hint or "updated" in hint:
            key, label = "modified", "<time> updated"
        elif "publish" in hint or "entry-date" in hint or not vis["published"]:
            key, label = "published", "<time>"
        else:
            continue
        if key in seen_time:
            continue  # the first published and first updated <time> are the article's own
        seen_time.add(key)
        groups[key].append((label, d))
    problems = []
    for key, items in groups.items():
        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                if abs((items[i][1] - items[j][1]).days) > 1:
                    problems.append(f"{items[i][0]} {items[i][1]} vs {items[j][0]} {items[j][1]}")
    future = [f"{lbl} {d}" for items in groups.values() for lbl, d in items if d > today + dt.timedelta(days=1)]
    all_dates = [d for items in groups.values() for _, d in items]
    latest = max(all_dates) if all_dates else None
    age = (today - latest).days if latest else None
    snippet = "; ".join(f"{l}: {d}" for items in groups.values() for l, d in items)[:200]
    if future:
        return check(18, "fail", "date in the future: " + future[0]), age, snippet
    if problems:
        return check(18, "fail", "dates disagree by more than a day: " + problems[0]), age, snippet
    if not has_visible:
        return check(18, "warn", "no visible published or updated date"), age, snippet
    return check(18, "pass", snippet or "dates consistent"), age, snippet


def check_schema(page, nodes, sig):
    problems, optional = [], []
    if page.jsonld_errors:
        problems.append(f"{page.jsonld_errors} structured-data block(s) are not valid JSON")
    for n in nodes:
        if not n.get("@type"):
            problems.append("a structured-data item has no @type")
            continue
        t = gs.types_of(n)
        if t & {"Article", "BlogPosting", "NewsArticle"}:
            # Google's Article page lists no required properties, so these are optional notes.
            miss = [k for k in ("headline", "datePublished", "author") if not n.get(k)]
            if miss:
                optional.append(f"{'/'.join(sorted(t))} markup does not set {', '.join(miss)}")
    low = re.sub(r"\s+", " ", sig["visible_text"]).lower()
    for n in nodes:
        t = gs.types_of(n)
        if "FAQPage" in t:
            qs = n.get("mainEntity") or []
            qs = qs if isinstance(qs, list) else [qs]
            hidden = [q.get("name", "") for q in qs if isinstance(q, dict) and q.get("name")
                      and q["name"].strip().lower()[:50] not in low]
            if hidden:
                problems.append(f"FAQ markup has {len(hidden)} question(s) not visible on the page, e.g. {hidden[0][:60]!r}")
        if "Review" in t and isinstance(n.get("reviewBody"), str):
            body = re.sub(r"\s+", " ", n["reviewBody"]).strip().lower()[:60]
            if body and body not in low:
                problems.append("Review markup text is not visible on the page")
    if problems:
        return check(21, "warn", "; ".join(problems[:3]))
    if not nodes:
        return check(21, "info", "no structured data (not required)")
    if optional:
        return check(21, "info", "optional properties not set (Google lists no required Article properties): "
                     + "; ".join(optional[:2]))
    return check(21, "pass", "structured data valid")


def _norm_name(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def check_entity(page, nodes, sig):
    names = {}
    if page.og.get("og:site_name"):
        names["og:site_name"] = page.og["og:site_name"]
    parts = re.split(r"\s+[|\-–—·]\s+", page.title or "")
    if len(parts) > 1:
        names["title suffix"] = parts[-1]
    for n in nodes:
        t = gs.types_of(n)
        if t & {"Organization", "WebSite"} and n.get("name"):
            names.setdefault("Organization name", gs.name_of(n.get("name")))
        if n.get("publisher"):
            names.setdefault("publisher", gs.name_of(n.get("publisher")))
    vals = [_norm_name(v) for v in names.values() if _norm_name(v)]
    consistent = all(a in b or b in a for a in vals for b in vals)
    ev = ("about link found" if sig["about_link"] else "no About link found") + "; " + (
        "site name consistent" if consistent else "site name differs: " + ", ".join(f"{k}={v!r}" for k, v in names.items()))
    return check(22, "info", ev)


def check_alt(page):
    missing = [i["src"] for i in page.images if i.get("alt") is None and not i.get("in_boilerplate")
               and i.get("src") and not i["src"].startswith("data:")]
    if missing:
        return check(24, "info", f"{len(missing)} image(s) with no alt attribute, e.g. {missing[0][:100]}")
    return check(24, "pass", "images have alt attributes")


def judgment_pack(page, sig, flagged_figs, byline, date_snip, flagged_sections):
    words_left = 1200
    first150 = " ".join(sig["main_text"].split()[:150])
    words_left -= 150
    pairs = []
    for s in sig["sections"]:
        cost = len((s["heading"] + " " + s["first_sentence"]).split())
        if words_left - cost < 300:
            break
        pairs.append([s["heading"], s["first_sentence"]])
        words_left -= cost
    method = [b["text"][:300] for b in sig["blocks"]
              if re.search(r"\b(we tested|how we test|methodology|our process|i tested|tested (it|them|each)|hands-on)\b", b["text"], re.I)][:3]
    disclosure = [b["text"][:200] for b in sig["blocks"]
                  if re.search(r"\b(ai[- ]generated|written with (the help of )?ai|generated by|chatgpt|automat(ed|ion)|affiliate)\b", b["text"], re.I)][:3]
    thin = ""
    if sig["main_words"] < 300:
        thin = (f"{sig['main_words']} words of main text. Decide whether that is thin for what the page is for; "
                "there is no word-count target.")
    return {"title": page.title, "h1": (page.h1s or [""])[0], "first_150_words": first150, "thin_check": thin,
            "sections": pairs, "flagged_sections": [f["heading"] for f in flagged_sections][:8],
            "unsourced_figures": flagged_figs[:8], "byline": byline, "dates": date_snip,
            "method_text": method, "disclosure_text": disclosure}


def scan_page(url, final, status, hops, headers, html, rf, bots, today, from_sitemap=False):
    page = parse_html(html, final)
    sig = gs.extract(html, final)
    nodes = gs.jsonld_nodes(page.jsonld)
    ptype = gs.page_type(final, page.og, nodes, page.headings)
    meta, header = robots_directives(sig, headers)
    rec = {"url": url, "status": status, "hops": hops, "final_url": final, "page_type": ptype,
           "from_sitemap": from_sitemap, "canonical": page.canonical, "checks": [], "metrics": {}}
    rec["_meta"], rec["_header"] = meta, header
    c3, blocked = check_search_bots(rf, bots, final) if rf else (check(3, "na", "no robots data"), [])
    fig_check, fig_metrics, flagged_figs = check_figures(sig, ptype)
    sec_check, flagged_secs, n_secs = check_sections(sig, page.title)
    author_check, byline = check_author(sig, nodes, ptype)
    date_check, age, date_snip = check_dates(sig, nodes, ptype, today)
    rec["checks"] = [
        check_indexable(rec, meta, header, ""),  # canonical filled in later
        check_snippet(meta, header),
        c3,
        check_raw_text(sig),
        check_key_content(sig),
        fig_check,
        sec_check,
        check_outline(page),
        check_thin(sig, ptype),
        author_check,
        date_check,
        check_schema(page, nodes, sig),
        check_entity(page, nodes, sig),
        check_alt(page),
    ]
    if from_sitemap:
        rec["checks"].append(check(7, "warn" if hops >= 2 else "pass",
                                   f"listed in the sitemap but reached after {hops} redirects" if hops >= 2 else "loads directly"))
    rec["metrics"] = {"raw_words": sig["raw_words"], "main_words": sig["main_words"], "words_estimated": sig.get("cjk", False),
                      "h1_count": len(page.h1s),
                      "sections": n_secs, "sections_flagged": len(flagged_secs), "age_days": age,
                      "blocked_search_bots": blocked, **fig_metrics}
    rec["judgment_pack"] = judgment_pack(page, sig, flagged_figs, byline, date_snip, flagged_secs)
    rec["_sig"] = sig
    rec["_links"] = [l.href for l in page.internal_links()]
    return rec


def failed_record(url, status, reason, from_sitemap=False, hops=0, result="fail"):
    rec = {"url": url, "status": status, "hops": hops, "final_url": url, "page_type": "other",
           "from_sitemap": from_sitemap, "canonical": "", "metrics": {}, "judgment_pack": {},
           "checks": [check(1, result, reason)]}
    if from_sitemap:
        rec["checks"].append(check(7, "warn", f"listed in the sitemap but {reason}"))
    return rec


# ---------------------------------------------------------------------- render (rule 8 measured)
RENDER_FLAGS = ["--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
                "--disable-background-networking", "--disable-component-update", "--disable-sync",
                "--disable-extensions", "--dump-dom", "--virtual-time-budget=8000"]


def render_dom(chrome: str, url: str, timeout: int = 45, runner=subprocess.run) -> str | None:
    # A throwaway profile, so the user's own cookies and sign-ins never reach the checked site,
    # and background calls to Google services (sync, updates) are switched off.
    profile = tempfile.mkdtemp(prefix="geo-render-")
    try:
        r = runner([chrome, f"--user-data-dir={profile}", *RENDER_FLAGS, url],
                   capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    finally:
        shutil.rmtree(profile, ignore_errors=True)
    return r.stdout if r.returncode == 0 and r.stdout.strip() else None


# ---------------------------------------------------------------------- inputs
def text_pages(path: str) -> list:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError as e:
        raise ValueError(f"Could not open {path}: {e.strerror}")
    if not text.strip():
        raise ValueError(f"{path} is empty.")
    html = []
    for chunk in re.split(r"\n\s*\n", text):
        chunk = chunk.strip()
        m = re.match(r"^(#{1,6})\s+(.+)$", chunk)
        if m and "\n" not in chunk:
            lvl = len(m.group(1))
            html.append(f"<h{lvl}>{_esc(m.group(2))}</h{lvl}>")
        elif chunk:
            html.append(f"<p>{_esc(chunk)}</p>")
    return ["<html><body><main>" + "\n".join(html) + "</main></body></html>"]


def _esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def scan_text(path: str, today) -> list:
    html = text_pages(path)[0]
    page = parse_html(html, "text:" + os.path.basename(path))
    sig = gs.extract(html, "https://text.invalid/")
    title = (page.h1s or [""])[0]
    fig_check, fig_metrics, flagged = check_figures(sig, "article")
    sec_check, flagged_secs, n = check_sections(sig, title)
    checks = [fig_check, sec_check, check_outline(page), check_thin(sig, "article")]
    pack = {"title": title, "h1": title, "first_150_words": " ".join(sig["main_text"].split()[:150]),
            "sections": [[s["heading"], s["first_sentence"]] for s in sig["sections"]][:20],
            "flagged_sections": [f["heading"] for f in flagged_secs], "unsourced_figures": flagged[:8]}
    return [{"url": "text:" + os.path.basename(path), "status": "text", "hops": 0, "final_url": "",
             "page_type": "article", "from_sitemap": False, "canonical": "", "checks": checks,
             "metrics": {"main_words": sig["main_words"], "sections": n, **fig_metrics}, "judgment_pack": pack}]


def run_scan(mode: str, value: str, fetcher=None, max_pages: int = DEFAULT_MAX_PAGES, include=None, exclude=None,
             today=None, render_with=None, render_sample=20, progress=False) -> dict:
    today = today or dt.date.today()
    bots = load_bots()
    notes = []
    if mode == "text":
        pages = scan_text(value, today)
        notes.append("Text only: access, rendering, date and author checks were skipped. Only rules 11, 13, 14 and 16 ran.")
        return {"mode": mode, "pages": pages, "skipped_cap": 0, "notes": notes, "duplicates": []}
    inc = re.compile(include) if include else None
    exc = re.compile(exclude) if exclude else None

    def wanted(u):
        path = urllib.parse.urlsplit(u).path
        if SKIP_EXT.search(path):
            return False
        if inc and not inc.search(path):
            return False
        return not (exc and exc.search(path))

    records = []
    if mode == "html-dir":
        files = sorted(glob.glob(os.path.join(value, "*.htm*")))
        if not files:
            raise ValueError(f"No .html files in {value}.")
        for f in files[:max_pages]:
            with open(f, encoding="utf-8", errors="replace") as fh:
                html = fh.read()
            canon = parse_html(html, "https://saved.invalid/").canonical
            url = canon or "file:" + os.path.basename(f)
            rec = scan_page(url, url, 200, 0, {}, html, None, bots, today)
            rec["status"] = "saved"
            rec["checks"] = [c for c in rec["checks"] if c["rule"] not in (1, 3)]
            records.append(rec)
        notes.append("Saved HTML: robots.txt, status codes and headers were not checked.")
        return finish(records, notes, max(0, len(files) - max_pages), {}, None, render_with, render_sample, today, bots)

    fetcher = fetcher or GeoFetcher()
    queue: deque = deque()
    sitemap_set = set()
    crawl_mode = False
    if mode == "site":
        start = normalize_url(value)
        try:
            sm = [normalize_url(u) for u in sitemap_urls(fetcher, start)]
        except FetchError:
            sm = []
        sm = [u for u in dict.fromkeys(sm) if wanted(u)]
        if sm:
            sitemap_set = set(sm)
            queue.extend(sm)
        else:
            crawl_mode = True
            queue.append(start)
            notes.append("No sitemap found, so pages were found by following links from the home page.")
    bad_rows: list = []
    if mode == "urls":
        good, bad_rows = normalize_rows(read_url_list(value))
        queue.extend(u for u in dict.fromkeys(good) if wanted(u))
    elif mode == "gsc":
        try:
            rows = gsc_mod.read_rows(value, need=("page",))
        except gsc_mod.GscError as e:
            raise ValueError(str(e))
        agg = {}
        for r in rows:
            if r.get("page"):
                try:
                    imp = float(r.get("impressions", 0) or 0)
                except (TypeError, ValueError):
                    imp = 0.0
                agg[r["page"]] = agg.get(r["page"], 0) + imp
        good, bad_rows = normalize_rows([u for u, _ in sorted(agg.items(), key=lambda x: -x[1])])
        queue.extend(u for u in dict.fromkeys(good) if wanted(u))
    if bad_rows:
        notes.append(f"{len(bad_rows)} row(s) skipped because they are not web addresses, e.g. {bad_rows[0]!r}.")
    if not queue:
        raise ValueError("No pages to check after filtering." + (f" {notes[-1]}" if bad_rows else ""))

    robots_cache = {}

    def rf_for(u):
        host = urllib.parse.urlsplit(u).netloc
        if host not in robots_cache:
            robots_cache[host] = load_robots(fetcher, u)
        return robots_cache[host]

    seen = set(queue)
    fetched = 0
    statuses = {}
    finals: dict = {}
    merged: list = []
    while queue:
        if fetched >= max_pages:
            break
        url = queue.popleft()
        rf = rf_for(url)
        # The gate is this pack's own user agent under RFC 9309 rules (the group named for it, else
        # the * group). urllib.robotparser is not used: before Python 3.10 it applies the first
        # matching rule, not the longest, and blocks pages robots.txt allows.
        if not rf.allowed(ROBOTS_AGENT, url):
            # Only our checker is refused. Whether the AI search bots may fetch the page is a
            # separate question, answered by rule 3 against each bot's own group.
            rec = failed_record(url, "not_scanned_robots",
                                "our checker is not allowed to fetch this page; the AI search bots were tested "
                                "separately under rule 3", url in sitemap_set, result="na")
            if url in sitemap_set:
                rec["checks"] = rec["checks"][:1]  # not fetched, so nothing to say about rule 7
            c3, blocked = check_search_bots(rf, bots, url)
            rec["checks"].append(c3)
            rec["metrics"]["blocked_search_bots"] = blocked
            records.append(rec)
            continue
        fetched += 1
        if progress and fetched % 25 == 0:
            print(f"  checked {fetched} pages...", file=sys.stderr)
        try:
            r = fetcher.get(url, check_robots=False)
        except FetchError as e:
            records.append(failed_record(url, "error", str(e), url in sitemap_set))
            statuses[url] = "error"
            continue
        final = normalize_url(r.url)
        hops = len(r.redirects)
        statuses[url] = r.status
        statuses[final] = r.status
        # Two listed addresses that land on the same page (for example with and without a trailing
        # slash) are one page: check it once instead of reporting it as its own near-duplicate.
        # Sitemap entries stay, because a redirecting sitemap URL is its own finding (rule 7).
        if final in finals and url not in sitemap_set:
            merged.append(f"{url} and {finals[final]} both land on {final}")
            continue
        finals.setdefault(final, url)
        if r.status != 200:
            records.append(failed_record(url, r.status, f"returned HTTP {r.status}", url in sitemap_set, hops))
            continue
        if not r.is_html:
            rec = failed_record(url, "not_html", f"not an HTML page ({r.content_type or 'unknown type'})",
                                url in sitemap_set, hops, result="na")
            rec["checks"] = rec["checks"][:1]
            records.append(rec)
            continue
        rec = scan_page(url, final, r.status, hops, r.headers, r.text(), rf, bots, today, url in sitemap_set)
        records.append(rec)
        if crawl_mode and "nofollow" not in rec.get("_meta", []):
            for link in rec["_links"]:
                try:
                    k = normalize_url(link)
                except FetchError:
                    continue
                same = urllib.parse.urlsplit(k).netloc.lower().removeprefix("www.") == urllib.parse.urlsplit(url).netloc.lower().removeprefix("www.")
                if same and k not in seen and wanted(k):
                    seen.add(k)
                    queue.append(k)
    not_ours = [r["url"] for r in records if r["status"] == "not_scanned_robots"]
    if not_ours:
        notes.append(f"{len(not_ours)} page(s) were not scanned because robots.txt does not let our checker "
                     f"({ROBOTS_AGENT}) fetch them, e.g. {not_ours[0]}. Whether the AI search bots may fetch them "
                     "is reported under rule 3.")
    non_html = [r["url"] for r in records if r["status"] == "not_html"]
    if non_html:
        notes.append(f"{len(non_html)} non-HTML file(s) skipped (for example PDFs), e.g. {non_html[0]}.")
    if merged:
        notes.append(f"{len(merged)} listed address(es) land on a page already checked (a redirect), so "
                     f"that page was checked once: " + "; ".join(merged[:5]) + (" ..." if len(merged) > 5 else ""))
    skipped = len(queue)
    if skipped:
        notes.append(f"Stopped at the {max_pages}-page cap; {skipped} more pages were not checked.")

    # canonicals: self, or resolves to 200 in one go
    extra = 0
    for rec in records:
        canon = rec.get("canonical")
        if not canon or rec["status"] != 200:
            continue
        try:
            ck = normalize_url(canon)
        except FetchError:
            _set_canonical(rec, "canonical tag is not a valid address")
            continue
        if ck == rec["final_url"]:
            continue
        st = statuses.get(ck)
        if st is None and extra < 100:
            extra += 1
            try:
                cr = fetcher.get(ck, check_robots=False)
                st = cr.status if not cr.redirects else f"redirect ({len(cr.redirects)} hop)"
            except FetchError as e:
                st = f"error ({e})"
            statuses[ck] = st
        if st is not None and st != 200:
            _set_canonical(rec, f"canonical points to {ck}, which returns {st}")
    return finish(records, notes, skipped, statuses, fetcher, render_with, render_sample, today, bots)


def _set_canonical(rec, msg):
    for i, c in enumerate(rec["checks"]):
        if c["rule"] == 1:
            ev = msg if c["result"] == "pass" else c["evidence"] + "; " + msg
            rec["checks"][i] = check(1, "fail", ev)


def finish(records, notes, skipped, statuses, fetcher, render_with, render_sample, today, bots):
    # near-duplicates (rule 16)
    # one signature per landing page, so a redirect is never reported as a copy of its own target
    sigs, landed = {}, set()
    for r in records:
        if r.get("_sig") and r["_sig"]["main_words"] >= 50 and r["final_url"] not in landed:
            landed.add(r["final_url"])
            sigs[r["url"]] = gs.minhash(r["_sig"]["main_text"])
    clusters = gs.dup_clusters(sigs)
    for i, cl in enumerate(clusters):
        for r in records:
            if r["url"] in cl:
                others = [u for u in cl if u != r["url"]]
                for j, c in enumerate(r["checks"]):
                    if c["rule"] == 16:
                        ev = f"near-duplicate of {others[0]}" + (f" and {len(others) - 1} more" if len(others) > 1 else "")
                        r["checks"][j] = check(16, "warn", (c["evidence"] + "; " if c["result"] == "warn" else "") + ev)
                r["metrics"]["duplicate_cluster"] = i
    # inlinks for ranking when Search Console is absent
    known = {r["final_url"]: r for r in records}
    inl = {u: 0 for u in known}
    for r in records:
        for l in set(r.get("_links", [])):
            try:
                k = normalize_url(l)
            except FetchError:
                continue
            if k in inl and k != r["final_url"]:
                inl[k] += 1
    for r in records:
        if r["final_url"] in inl:
            r["metrics"]["inlinks"] = inl[r["final_url"]]
    # optional render check on suspected shells
    if render_with:
        cands = [r for r in records if r.get("_sig") and any(c["rule"] == 8 and c["result"] in ("fail", "warn", "info") for c in r["checks"])]
        rendered = 0
        for r in cands[:render_sample]:
            dom = render_dom(render_with, r["final_url"])
            if dom is None:
                notes.append(f"Could not render {r['final_url']} with the local browser; the raw-text result stands.")
                continue
            rendered += 1
            rsig = gs.extract(dom, r["final_url"])
            for j, c in enumerate(r["checks"]):
                if c["rule"] == 8:
                    r["checks"][j] = check_raw_text(r["_sig"], rsig["main_words"])
                if c["rule"] == 9:
                    r["checks"][j] = check_key_content(r["_sig"], rsig)
            r["metrics"]["rendered_words"] = rsig["main_words"]
        notes.append(f"Rendered {rendered} page(s) in local headless Chrome to compare raw and rendered text.")
    for r in records:
        for k in ("_sig", "_links", "_meta", "_header"):
            r.pop(k, None)
    return {"mode": "pages", "pages": records, "skipped_cap": skipped, "notes": notes,
            "duplicates": clusters, "today": str(today)}


# ---------------------------------------------------------------------- output
def write_csv(result: dict, path: str) -> None:
    with open_out(path) as fh:
        w = csv.writer(fh)
        w.writerow(["url", "status", "page_type", "fails", "warns", "failing_rules", "warning_rules", "main_words"])
        for r in result["pages"]:
            fails = [c for c in r["checks"] if c["result"] == "fail"]
            warns = [c for c in r["checks"] if c["result"] == "warn"]
            w.writerow([r["url"], r["status"], r["page_type"], len(fails), len(warns),
                        " ".join(str(c["rule"]) for c in fails), " ".join(str(c["rule"]) for c in warns),
                        r["metrics"].get("main_words", "")])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Check every page for AI search blockers and content-shape issues.")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--site", help="site address; uses the sitemap, else follows links")
    src.add_argument("--urls", help="txt file of URLs, or CSV with a url column")
    src.add_argument("--gsc", help="Search Console CSV with a page column (UI export or MCP rows)")
    src.add_argument("--html-dir", help="folder of saved .html files")
    src.add_argument("--text", help="plain text or Markdown file (content-shape checks only)")
    ap.add_argument("--max-pages", type=int, default=DEFAULT_MAX_PAGES, help="page cap (default 500)")
    ap.add_argument("--include", help="only paths matching this regex")
    ap.add_argument("--exclude", help="skip paths matching this regex")
    ap.add_argument("--render-with", help="path to a local Chrome or Chromium, run headless (ask the user first)")
    ap.add_argument("--render-sample", type=int, default=20, help="max pages to render (default 20)")
    ap.add_argument("--today", help="date to compare page dates against, YYYY-MM-DD (default: today)")
    ap.add_argument("--out", help="write JSON here (default: print)")
    ap.add_argument("--csv", help="also write a CSV summary here")
    a = ap.parse_args(argv)
    try:
        today = dt.date.fromisoformat(a.today) if a.today else None
    except ValueError:
        print(f"--today must look like 2026-12-03, got {a.today!r}", file=sys.stderr)
        return 2
    if a.render_with and not os.path.exists(a.render_with):
        print(f"No browser found at {a.render_with}; run without --render-with to keep the raw-text check.", file=sys.stderr)
        return 2
    mode, value = next((m, v) for m, v in (("site", a.site), ("urls", a.urls), ("gsc", a.gsc),
                                           ("html-dir", a.html_dir), ("text", a.text)) if v)
    try:
        for rx in (a.include, a.exclude):
            if rx:
                re.compile(rx)
        result = run_scan(mode, value, fetcher=make_fetcher(), max_pages=a.max_pages, include=a.include, exclude=a.exclude, today=today,
                          render_with=a.render_with, render_sample=a.render_sample, progress=True)
    except re.error as e:
        print(f"Bad --include/--exclude pattern: {e}", file=sys.stderr)
        return 2
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    except FetchError as e:
        print(str(e), file=sys.stderr)
        return 1
    ok = [p for p in result["pages"] if p["status"] in (200, "saved", "text")]
    text = json.dumps(result, indent=2, default=str)
    try:
        if a.out:
            write_out(a.out, text)
        if not ok:
            if result["pages"] and all(p["status"] == "not_scanned_robots" for p in result["pages"]):
                print(f"No page could be checked: robots.txt does not let our checker ({ROBOTS_AGENT}) fetch these pages. "
                      "Run geo_site.py for the AI search bot results, or save the pages and use --html-dir.", file=sys.stderr)
                return 1
            first = result["pages"][0]["checks"][0]["evidence"] if result["pages"] else "nothing to check"
            print(f"No page could be checked: {first}", file=sys.stderr)
            return 1
        if a.out:
            print(f"wrote {a.out} ({len(result['pages'])} pages)", file=sys.stderr)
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
