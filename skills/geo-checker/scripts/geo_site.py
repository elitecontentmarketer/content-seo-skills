#!/usr/bin/env python3
"""Site-level GEO checks: robots.txt per AI bot (rules 3-5), blocked render resources (rule 10),
an optional bot probe for firewall or CDN blocks (rule 6) and /llms.txt (rule 25).

    python3 scripts/geo_site.py --site https://example.com [--sample 3 | --sample-urls urls.txt]
        [--probe-bots --confirm-owner] [--out site.json]

--probe-bots sends one request per AI search bot per sample page, using that bot's user agent.
Run it only on a site you own or may check; the script refuses without --confirm-owner.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from seokit import FetchError  # noqa: E402
from seokit import normalize_url as _seokit_normalize  # noqa: E402
from seokit.crawl import sitemap_urls  # noqa: E402
from robots_eval import load_robots  # noqa: E402
from geo_fetch import GeoFetcher  # noqa: E402
from geo_signals import write_out  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(os.path.dirname(HERE), "data")
CHALLENGE = ("just a moment", "cf-chl", "attention required", "captcha", "challenge-platform", "verify you are human")
PROBE_NOTE = "Some bots verify by IP address, so this test only catches obvious blocks."
LLMS_VERDICT = ("Optional. No major engine has committed to using it. "
                "Fine to publish for developer or agent audiences.")
USER_FETCH_NOTE = "robots.txt is an unreliable control for these: they fetch when a person asks."
CMS_AI_HINTS = re.compile(r"(cloudflare|managed (?:robots|content)|content-signal|ai[- ]?(?:crawl|bot)s? (?:block|control)|block ai)", re.I)


HOST_RE = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)*[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?::\d+)?$", re.I)


def normalize_url(url: str) -> str:
    """seokit.normalize_url plus a host check, so a typo like 'my site.com' gets a one-line error
    instead of a traceback from deep inside urllib."""
    u = _seokit_normalize(url)
    if not HOST_RE.match(urllib.parse.urlsplit(u).netloc):
        raise FetchError(f"Not a web address: {url.strip()}")
    return u


def normalize_rows(values) -> tuple:
    """(good, bad): each row normalised, or set aside when it is not a web address, so one bad row
    in a long list or export does not stop the whole run."""
    good, bad = [], []
    for v in values:
        try:
            good.append(normalize_url(v))
        except FetchError:
            bad.append(str(v).strip()[:80])
    return good, bad


def load_bots() -> list:
    with open(os.path.join(DATA, "bots.json"), encoding="utf-8") as fh:
        return json.load(fh)["bots"]


def die(msg: str, code: int = 1):
    print(msg, file=sys.stderr)
    sys.exit(code)


def read_url_list(path: str) -> list:
    try:
        with open(path, encoding="utf-8-sig") as fh:
            text = fh.read()
    except OSError as e:
        raise ValueError(f"Could not open {path}: {e.strerror}")
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    if not lines:
        raise ValueError(f"{path} is empty.")
    if "," in lines[0] or lines[0].lower() == "url":
        import csv
        import io
        rows = list(csv.DictReader(io.StringIO(text)))
        key = next((k for k in (rows[0].keys() if rows else []) if k and k.strip().lower() in ("url", "address", "page", "top pages")), None)
        if not key:
            raise ValueError(f"{path} needs a 'url' column.")
        lines = [r[key].strip() for r in rows if r.get(key, "").strip()]
    return [l for l in lines if not l.startswith("#")]


# ---------------------------------------------------------------------- pieces
def robots_summary(rf) -> dict:
    ai_groups = [g for g in rf.groups if any(a not in ("*",) for a in g.agents)
                 and any(not r.allow and r.pattern in ("/", "/*") for r in g.rules)]
    cms_hint = bool(CMS_AI_HINTS.search(rf.raw)) or len(ai_groups) >= 5
    return {
        "state": rf.state,
        "status": rf.status,
        "sitemaps": rf.sitemaps,
        "groups": len(rf.groups),
        "blanket_disallow_all": rf.blanket_disallow("*"),
        "has_star_group": any("*" in g.agents for g in rf.groups),
        "cms_ai_block_suspected": cms_hint and bool(ai_groups),
        "agents_with_full_disallow": sorted({a for g in ai_groups for a in g.agents}),
        "ai_training_signal": any("__usage_ai-training" in g.agents for g in rf.groups),
    }


def bot_table(rf, bots: list, urls: list) -> list:
    out = []
    for b in bots:
        blocked = []
        rule = group = None
        for u in urls:
            ev = rf.evaluate(b["token"], u)
            group = ev["group"]
            if not ev["allowed"]:
                blocked.append(u)
                rule = ev["rule"]
        if b["role"] == "search":
            result = "fail" if blocked else "pass"
            note = ""
        elif b["role"] == "training":
            result, note = "info", "Training crawler. Blocking it does not remove you from AI search answers."
        else:
            result, note = "info", USER_FETCH_NOTE
        out.append({"token": b["token"], "role": b["role"], "vendor": b["vendor"], "doc": b["doc"],
                    "allowed": not blocked, "blocked_urls": blocked, "rule": rule, "group": group or "",
                    "group_agents": rf.group_label(b["token"]), "result": result, "note": note})
    return out


RES_RX = [
    re.compile(r"<script[^>]+src=[\"']([^\"']+)", re.I),
    re.compile(r"<link[^>]+rel=[\"'][^\"']*stylesheet[^\"']*[\"'][^>]*href=[\"']([^\"']+)", re.I),
    re.compile(r"<link[^>]+href=[\"']([^\"']+)[\"'][^>]*rel=[\"'][^\"']*stylesheet", re.I),
]
API_RX = re.compile(r"[\"'](/(?:api|wp-json|graphql|_next/data)[^\"'\s<>]*)[\"']", re.I)


def render_resources(html: str, page_url: str) -> list:
    host = urllib.parse.urlsplit(page_url).netloc.lower()
    found = []
    for rx in RES_RX:
        found += rx.findall(html)
    found += API_RX.findall(html)
    out = []
    for f in found:
        u = urllib.parse.urljoin(page_url, f.strip())
        if urllib.parse.urlsplit(u).netloc.lower() == host and u not in out:
            out.append(u)
    return out


def check_render_blocking(rf, pages: dict) -> dict:
    blocked, tested = [], 0
    for url, html in pages.items():
        for res in render_resources(html, url):
            tested += 1
            ev = rf.evaluate("Googlebot", res)
            if not ev["allowed"]:
                blocked.append({"resource": res, "page": url, "rule": ev["rule"]})
    return {"rule": 10, "result": "warn" if blocked else ("pass" if tested else "na"),
            "tested": tested, "blocked": blocked[:50]}


def check_llms(fetcher, root: str) -> dict:
    out = {"rule": 25, "present": False, "h1": "", "links": 0, "result": "info", "verdict": LLMS_VERDICT}
    try:
        r = fetcher.get(root + "/llms.txt", check_robots=False)
    except FetchError:
        return out
    body = r.text() if r.status == 200 else ""
    if r.status != 200 or not body.strip() or body.lstrip().lower().startswith(("<!doctype", "<html")):
        return out
    out["present"] = True
    m = re.search(r"^#\s+(.+)$", body, re.M)
    out["h1"] = m.group(1).strip() if m else ""
    out["links"] = len(re.findall(r"\[[^\]]*\]\([^)]+\)", body))
    return out


def probe_bots(bots: list, urls: list, normal: dict, fetcher_for, sleep=time.sleep) -> dict:
    results = []
    for url in urls:
        base_len = len(normal.get(url, b""))
        for b in bots:
            if b["role"] != "search" or not b.get("ua"):
                continue
            entry = {"token": b["token"], "url": url, "status": None, "bytes": 0, "effectively_blocked": False, "why": ""}
            try:
                r = fetcher_for(b["ua"]).get(url, check_robots=False)
                body = r.body or b""
                entry["status"], entry["bytes"] = r.status, len(body)
                low = body[:20000].decode("utf-8", "replace").lower()
                marker = next((m for m in CHALLENGE if m in low), None)
                if r.status in (401, 403, 429, 503):
                    entry["effectively_blocked"], entry["why"] = True, f"HTTP {r.status}"
                elif marker:
                    entry["effectively_blocked"], entry["why"] = True, f"challenge page ('{marker}')"
                elif base_len and len(body) < 0.3 * base_len:
                    entry["effectively_blocked"], entry["why"] = True, f"page {len(body)} bytes vs {base_len} bytes for a normal request"
            except FetchError as e:
                entry["effectively_blocked"], entry["why"] = True, str(e)
            results.append(entry)
            sleep(1.0)
    blocked = sorted({r["token"] for r in results if r["effectively_blocked"]})
    return {"rule": 6, "ran": True, "result": "fail" if blocked else "pass", "blocked_bots": blocked,
            "requests": results, "note": PROBE_NOTE}


# ---------------------------------------------------------------------- main flow
def run_site(site: str, fetcher=None, sample: int = 3, sample_urls=None, probe: bool = False,
             fetcher_for=None, sleep=time.sleep) -> dict:
    fetcher = fetcher or GeoFetcher()
    site = normalize_url(site)
    p = urllib.parse.urlsplit(site)
    root = f"{p.scheme}://{p.netloc}"
    notes = []
    rf = load_robots(fetcher, site)
    if rf.state == "missing":
        notes.append("No robots.txt found, so every bot is allowed.")
    elif rf.state == "unreachable":
        notes.append("robots.txt could not be read (server error or timeout). These checks treat that as allow, "
                     "but under the robots.txt standard (RFC 9309) crawlers may treat it as 'blocked for everything' until it loads again.")
    elif rf.state == "not_text":
        notes.append("robots.txt returned something that is not a text file, so it is ignored (treated as allow).")

    try:
        home = fetcher.get(site, check_robots=False)
    except FetchError as e:
        raise FetchError(f"Could not load the site: {e}")
    if home.status >= 400:
        raise FetchError(f"{site} returned HTTP {home.status}")
    if sample_urls:
        good, bad = normalize_rows(sample_urls)
        if bad:
            notes.append(f"{len(bad)} sample row(s) skipped because they are not web addresses, e.g. {bad[0]!r}.")
        if not good:
            raise ValueError("None of the sample URLs is a web address." + (f" For example {bad[0]!r}." if bad else ""))
        urls = good[:max(1, sample)]
    else:
        urls = [site]
        try:
            more = [normalize_url(u) for u in sitemap_urls(fetcher, site, limit=200)]
        except Exception:
            more = []
        if not more and home.is_html:
            more = [urllib.parse.urljoin(site, h) for h in re.findall(r"<a[^>]+href=[\"'](/[^\"'#?]+)", home.text())]
        for u in more:
            if len(urls) >= sample:
                break
            if urllib.parse.urlsplit(u).netloc.lower().removeprefix("www.") == p.netloc.lower().removeprefix("www.") and u not in urls:
                urls.append(u)

    bots = load_bots()
    pages, raw = {}, {}
    for u in urls:
        try:
            r = home if u == site else fetcher.get(u, check_robots=False)
        except FetchError as e:
            notes.append(f"Sample page skipped: {e}")
            continue
        if r.status == 200 and r.is_html:
            pages[u] = r.text()
            raw[u] = r.body
    out = {
        "site": site,
        "sample_urls": urls,
        "robots": robots_summary(rf),
        "bots": bot_table(rf, bots, urls),
        "render_blocking": check_render_blocking(rf, pages),
        "llms_txt": check_llms(fetcher, root),
        "probe": {"rule": 6, "ran": False, "result": "na", "note": PROBE_NOTE},
        "notes": notes,
    }
    if probe:
        fetcher_for = fetcher_for or (lambda ua: GeoFetcher(user_agent=ua, respect_robots=False, delay=1.0))
        out["probe"] = probe_bots(bots, list(raw.keys())[:3], raw, fetcher_for, sleep=sleep)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Site-level checks for AI search readiness: robots.txt per AI bot, "
                                             "blocked render resources, optional bot probe, llms.txt.")
    ap.add_argument("--site", required=True, help="site address, for example https://example.com")
    ap.add_argument("--sample", type=int, default=3, help="sample pages to test (default 3)")
    ap.add_argument("--sample-urls", help="txt or CSV (url column) of pages to use as the sample")
    ap.add_argument("--probe-bots", action="store_true", help="request sample pages as each AI search bot (needs --confirm-owner)")
    ap.add_argument("--confirm-owner", action="store_true", help="set only after the user confirms they own or may check the site")
    ap.add_argument("--out", help="write JSON here (default: print)")
    a = ap.parse_args(argv)
    if a.probe_bots and not a.confirm_owner:
        die("--probe-bots sends requests that pretend to be AI bots. Ask the user to confirm they own or may "
            "check this site, then add --confirm-owner.", 2)
    try:
        sample_urls = read_url_list(a.sample_urls) if a.sample_urls else None
        result = run_site(a.site, sample=a.sample, sample_urls=sample_urls, probe=a.probe_bots)
    except ValueError as e:
        die(str(e), 2)
    except FetchError as e:
        die(str(e), 1)
    text = json.dumps(result, indent=2)
    if a.out:
        try:
            write_out(a.out, text)
        except OSError as e:
            die(f"Could not write {a.out}: {e.strerror or e}", 1)
        print(f"wrote {a.out}", file=sys.stderr)
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
