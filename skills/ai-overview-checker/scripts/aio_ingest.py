#!/usr/bin/env python3
"""Turn saved live SERP responses (DataForSEO or SerpApi) into observations: was an AI Overview
present, absent or unknown, which URLs it cited, and whether one of the user's pages was cited.

    python3 aio_ingest.py --raw raw/ --provider dataforseo --prepared prepared.json \\
        --pages pages.csv [--site example.com] [--out observations.json] [--now 2026-12-03]

--raw is a folder of JSON files (one response per query) or one JSON file holding a list.
For SerpApi, a query whose overview needed a second request is saved as
{"initial": <first response>, "followup": <page_token response>}.

This script makes no network calls; the agent sends the requests after the user approves.
"Unknown" is never turned into "absent": absent needs a clean response AND proof that the
asynchronously loaded overview was requested.
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import os
import re
import sys
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from aio_common import (AioError, CODE_TO_COUNTRY, host_of, load_json, load_pages, normalise_url,  # noqa: E402
                        run, same_site, write_json)

STALE_DAYS = 30
MIN_PER_BUCKET = 5


def _date(s):
    if not s:
        return None
    s = str(s).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S %z", "%Y-%m-%d %H:%M:%S UTC", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S%z",
                "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    try:
        return dt.date.fromisoformat(s[:10])
    except ValueError:
        return None


def _truthy(v) -> bool:
    return v is True or str(v).lower() in ("true", "1", "yes")


# ---------------------------------------------------------------- DataForSEO
def _is_goto(url: str) -> bool:
    """Google redirect links (google.com/goto?url=..., /url?q=...) hide the real cited site."""
    p = urllib.parse.urlsplit(url or "")
    return p.netloc.lower() in ("google.com", "www.google.com") and p.path in ("/goto", "/url")


def goto_key(url: str) -> str:
    """The encoded target of a Google redirect link ('' when url is not one), so the www and bare
    forms of the same link match."""
    if not isinstance(url, str) or not _is_goto(url):
        return ""
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    return (q.get("url") or q.get("q") or [""])[0]


def load_goto(path: str) -> dict:
    """Saved goto_url_converter responses (a folder or one file) -> {encoded target: real URL}.
    A plain {goto link: real URL} JSON object also works."""
    out: dict = {}
    for resp in load_raw(path):
        if not isinstance(resp, dict):
            continue
        rows = []
        for t in resp.get("tasks") or []:
            if isinstance(t, dict) and t.get("status_code") == 20000:
                rows += [r for r in (t.get("result") or []) if isinstance(r, dict)]
        if not resp.get("tasks"):
            rows += [{"goto": k, "url": v} for k, v in resp.items() if isinstance(v, str)]
        for r in rows:
            key, real = goto_key(r.get("goto")), r.get("url")
            if key and isinstance(real, str) and real.startswith(("http://", "https://")) and not _is_goto(real):
                out[key] = real.split("#:~:text=")[0]
    return out


def _apply_goto(obj, goto: dict):
    """Replace every resolvable goto link under a "url" key with the real page (in a copy)."""
    if isinstance(obj, dict):
        return {k: (goto.get(goto_key(v), v) if k == "url" and isinstance(v, str) else _apply_goto(v, goto))
                for k, v in obj.items()}
    if isinstance(obj, list):
        return [_apply_goto(v, goto) for v in obj]
    return obj


def _breadcrumb_host(crumb: str) -> str:
    """'https://www.example.com › blog › post' -> 'example.com'; '' when it is not a URL."""
    first = (crumb or "").split("\u203a")[0].strip()
    return host_of(first) if first.startswith(("http://", "https://")) else ""


def parse_dataforseo(resp: dict, goto: dict | None = None) -> dict:
    """Return a provider-neutral record: keyword, status, reason, conditions, cited, organic.
    goto maps hidden redirect links to real pages (from load_goto)."""
    if goto:
        resp = _apply_goto(resp, goto)
    out = {"keyword": None, "status": "unknown", "reason": "", "conditions": {}, "cited": [], "organic": [],
           "hidden": []}
    tasks = resp.get("tasks") if isinstance(resp, dict) else None
    task = tasks[0] if tasks else (resp if isinstance(resp, dict) and "data" in resp else None)
    if not task:
        top = resp.get("status_code") if isinstance(resp, dict) else None
        if top not in (None, 20000):
            out["reason"] = f"API error {top}: {resp.get('status_message') or 'no message'}".strip()
        else:
            out["reason"] = "response has no task"
        return out
    data = task.get("data") or {}
    result = (task.get("result") or [None])[0] or {}
    out["keyword"] = result.get("keyword") or data.get("keyword")
    loc = data.get("location_code") or result.get("location_code")
    out["conditions"] = {
        "country": CODE_TO_COUNTRY.get(int(loc), str(loc)) if loc not in (None, "") else None,
        "location_code": loc,
        "language": data.get("language_code") or result.get("language_code"),
        "device": data.get("device"),
        "checked_at": str(_date(result.get("datetime"))) if _date(result.get("datetime")) else None,
    }
    top = resp.get("status_code") if isinstance(resp, dict) else None
    code = task.get("status_code")
    if (top not in (None, 20000)) or code != 20000:
        out["reason"] = f"API error {code or top}: {task.get('status_message') or resp.get('status_message', '')}".strip()
        return out
    if not result:
        out["reason"] = "no result in the response"
        return out
    items = result.get("items") or []
    aio = [it for it in items if it.get("type") == "ai_overview"]
    titles = {}
    for it in items:
        if it.get("type") == "organic" and it.get("url"):
            rec = {"rank": it.get("rank_group") or it.get("rank_absolute"), "url": it["url"]}
            if _is_goto(it["url"]):
                # DataForSEO sometimes returns Google redirect links; the breadcrumb still names the site.
                rec = {"rank": rec["rank"], "url": None, "host": _breadcrumb_host(it.get("breadcrumb"))}
            out["organic"].append(rec)
            if it.get("title"):
                titles[it["title"].strip().lower()] = (it["url"], None) if not _is_goto(it["url"]) else \
                    (None, rec.get("host") or None)
    if aio:
        refs = []
        for a in aio:
            refs += a.get("references") or []
            for el in a.get("items") or []:
                refs += el.get("references") or []
        has_text = any(a.get("text") or a.get("markdown") or a.get("items") for a in aio)
        if refs or has_text:
            out["status"] = "present"
            seen_hidden = set()
            for r in refs:
                u = r.get("url")
                if not u:
                    continue
                if not _is_goto(u):
                    if u not in out["cited"]:
                        out["cited"].append(u)
                    continue
                real, host = titles.get((r.get("title") or "").strip().lower(), (None, None))
                if real:
                    if real not in out["cited"]:
                        out["cited"].append(real)
                elif u not in seen_hidden:
                    seen_hidden.add(u)
                    # host comes from the matching organic result's breadcrumb, when there is one
                    out["hidden"].append({"source": r.get("source"), "title": r.get("title"), "host": host})
            return out
        out["reason"] = "ai_overview item with no text or references (still loading?)"
        return out
    if _truthy(data.get("load_async_ai_overview")):
        out["status"] = "absent"
    else:
        out["reason"] = "the request echo does not show load_async_ai_overview=true, so a missing overview proves nothing"
    return out


# ---------------------------------------------------------------- SerpApi
def _serp_ok(r: dict) -> bool:
    return isinstance(r, dict) and (r.get("search_metadata") or {}).get("status") == "Success" and not r.get("error")


def parse_serpapi(resp: dict) -> dict:
    out = {"keyword": None, "status": "unknown", "reason": "", "conditions": {}, "cited": [], "organic": [],
           "hidden": []}
    initial, followup = (resp.get("initial"), resp.get("followup")) if "initial" in resp else (resp, None)
    if not isinstance(initial, dict):
        out["reason"] = "no initial response saved"
        return out
    params = initial.get("search_parameters") or {}
    meta = initial.get("search_metadata") or {}
    out["keyword"] = params.get("q")
    out["conditions"] = {
        "country": (params.get("gl") or "").lower() or None,
        "location_code": None,
        "language": params.get("hl"),
        "device": params.get("device") or "desktop",
        "checked_at": str(_date(meta.get("created_at"))) if _date(meta.get("created_at")) else None,
    }
    if not _serp_ok(initial):
        out["reason"] = f"API error: {initial.get('error') or meta.get('status') or 'unknown'}"
        return out
    for o in initial.get("organic_results") or []:
        if o.get("link"):
            out["organic"].append({"rank": o.get("position"), "url": o["link"]})
    aio = initial.get("ai_overview")
    if aio and (aio.get("page_token") or aio.get("serpapi_link")) and not (aio.get("text_blocks") or aio.get("references")):
        if followup is None:
            out["reason"] = "page_token was not followed (it expires within a minute)"
            return out
        err = (followup.get("error") if isinstance(followup, dict) else "empty") or ""
        if err or not _serp_ok(followup):
            out["reason"] = f"page_token follow-up failed: {err or 'not successful'}"
            return out
        aio = followup.get("ai_overview") or {}
        if not (aio.get("text_blocks") or aio.get("references")):
            out["status"] = "absent"
            return out
    if aio and (aio.get("text_blocks") or aio.get("references")):
        out["status"] = "present"
        out["cited"] = [r.get("link") for r in aio.get("references") or [] if r.get("link")]
        return out
    if aio and aio.get("error"):
        out["reason"] = f"ai_overview error: {aio['error']}"
        return out
    out["status"] = "absent"
    return out


# ---------------------------------------------------------------- shared
def load_raw(path: str) -> list:
    if os.path.isdir(path):
        files = sorted(glob.glob(os.path.join(path, "*.json")))
        if not files:
            raise AioError(f"No .json files in {path}.")
        out = []
        for f in files:
            try:
                d = load_json(f)
            except json.JSONDecodeError:
                raise AioError(f"{os.path.basename(f)} is not valid JSON.") from None
            out += d if isinstance(d, list) else [d]
        return out
    d = load_json(path)
    return d if isinstance(d, list) else [d]


def _squash(text) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def _site_names(site: str, brands: list) -> set:
    """Names a hidden reference's 'source' label might use for the user's site."""
    label = (site or "").lower().split(":")[0]
    names = {_squash(label), _squash(label.rsplit(".", 1)[0])}
    names |= {_squash(b) for b in brands or []}
    return {n for n in names if len(n) >= 4}


def observe(rec: dict, user_pages: dict, site: str, now: dt.date, prepared: dict, brands: list = (),
            defaults: dict | None = None) -> dict:
    """`defaults` holds the run's country, language and device (prepared.json settings). They fill
    the gaps only for an unknown result, such as an API error that echoes nothing back; a present or
    absent result must carry its own conditions."""
    cond = dict(rec["conditions"] or {})
    rec["conditions"] = cond
    missing = [k for k in ("country", "language", "device") if not cond.get(k)]
    if rec["status"] == "unknown" and missing:
        for k in missing:
            if (defaults or {}).get(k):
                cond[k] = defaults[k]
        cond.setdefault("checked_at", None)
        cond["from_settings"] = missing
        missing = []
    if rec["status"] != "unknown" and not cond.get("checked_at"):
        missing.append("checked_at")
    if missing:
        raise AioError(f"Response for '{rec.get('keyword') or '?'}' is missing conditions ({', '.join(missing)}); "
                       "save the full raw response including the request echo.")
    checked = _date(cond.get("checked_at"))
    cond["stale"] = bool(checked and (now - checked).days > STALE_DAYS)
    cited = []
    for u in rec["cited"]:
        cited.append({"url": u, "domain": host_of(u), "normalised": normalise_url(u)})
    status = rec["status"]
    user_citation, cited_page = "n/a", None
    if status == "present":
        user_citation = "not_cited"
        for c in cited:
            if c["normalised"] in user_pages:
                user_citation, cited_page = "cited", user_pages[c["normalised"]]
                break
        else:
            if any(same_site(c["domain"], site) for c in cited):
                user_citation = "domain_cited_other_page"
                cited_page = next(c["url"] for c in cited if same_site(c["domain"], site))
    hidden = rec.get("hidden") or []
    if status == "present" and user_citation == "not_cited" and hidden:
        names = _site_names(site, brands)
        by_name = [h for h in hidden if _squash(h.get("source")) in names
                   or (h.get("host") and same_site(h["host"], site))]
        if by_name:
            user_citation = "site_cited_page_unknown"
        else:
            user_citation = "unknown"
    user_rank, depth = None, 0
    for o in rec["organic"]:
        depth = max(depth, int(o["rank"] or 0))
        if user_rank is None and o.get("url") and normalise_url(o["url"]) in user_pages:
            user_rank = o["rank"]
    depth = depth or 20
    outside = user_citation == "cited" and not (user_rank and 1 <= int(user_rank) <= 10)
    wording = None
    if user_citation == "cited":
        wording = f"cited, ranking {user_rank}" if user_rank else f"cited, not in the top {depth} fetched"
    q = prepared.get((rec.get("keyword") or "").strip().lower(), {})
    label = "observed" if status in ("present", "absent") else "unknown"
    evidence = [f"{status} on {cond.get('checked_at') or 'unknown date'}, {cond.get('country') or '?'}, "
                f"{cond.get('language') or '?'}, {cond.get('device') or '?'}"]
    if rec["reason"]:
        evidence.append(rec["reason"])
    if hidden:
        evidence.append(f"{len(hidden)} cited source(s) came back as Google redirect links, so their web "
                        "address is unknown" + ("; one matches your site name" if user_citation ==
                                                "site_cited_page_unknown" else
                                                "; whether you are cited cannot be told" if user_citation ==
                                                "unknown" else ""))
    if cond["stale"]:
        evidence.append(f"checked more than {STALE_DAYS} days ago: re-check before acting")
    return {
        "query": rec.get("keyword"),
        "status": status,
        "label": label,
        "evidence": evidence,
        "conditions": cond,
        "cited": cited,
        "hidden_sources": hidden,
        "user_citation": user_citation,
        "user_page_cited": cited_page,
        "user_rank": user_rank,
        "cited_outside_top10": outside,
        "citation_wording": wording,
        "bucket": q.get("bucket"),
        "check": q.get("check"),
    }


def validation(obs: list) -> dict:
    out = {}
    for b in ("High", "Medium", "Low"):
        rows = [o for o in obs if o.get("check") == "validation" and o["bucket"] == b and o["status"] != "unknown"]
        present = sum(1 for o in rows if o["status"] == "present")
        out[b] = {"present": present, "checked": len(rows),
                  "verdict": "too few to judge" if len(rows) < MIN_PER_BUCKET else "enough to read"}
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--raw", required=True, help="folder of saved responses, or one JSON file")
    ap.add_argument("--provider", required=True, choices=["dataforseo", "serpapi"])
    ap.add_argument("--prepared", required=True, help="prepared.json from aio_prepare.py")
    ap.add_argument("--pages", required=True, help="CSV of the user's pages (one column, or a GSC export with page)")
    ap.add_argument("--site", help="the user's domain, e.g. example.com (default: from the pages)")
    ap.add_argument("--now", help="today's date YYYY-MM-DD (for tests)")
    ap.add_argument("--goto", help="saved goto_url_converter responses (folder or file), DataForSEO only")
    ap.add_argument("--out", help="observations JSON (default stdout)")
    a = ap.parse_args()
    now = _date(a.now) if a.now else dt.date.today()
    if now is None:
        raise AioError("--now must be a date like 2026-12-03.")
    prep = load_json(a.prepared)
    prepared = {q["query"].strip().lower(): q for q in prep.get("queries", [])}
    settings = prep.get("settings", {}) or {}
    brands = list(settings.get("brand") or [])
    defaults = {"country": settings.get("country"), "language": settings.get("language"),
                "device": settings.get("device")}
    pages = load_pages(a.pages)
    user_pages = {normalise_url(u): u for u in pages}
    site = a.site or host_of(pages[0])
    goto = load_goto(a.goto) if a.goto else {}
    if a.provider == "dataforseo":
        parse = lambda r: parse_dataforseo(r, goto)  # noqa: E731
    else:
        parse = parse_serpapi
    obs = []
    for resp in load_raw(a.raw):
        if not isinstance(resp, dict):
            raise AioError("Each saved response must be a JSON object.")
        obs.append(observe(parse(resp), user_pages, site, now, prepared, brands, defaults))
    counts = {s: sum(1 for o in obs if o["status"] == s) for s in ("present", "absent", "unknown")}
    out = {
        "provider": a.provider,
        "site": site,
        "checked_on": str(now),
        "counts": dict(counts, checked=len(obs),
                       cited=sum(1 for o in obs if o["user_citation"] == "cited"),
                       domain_cited_other_page=sum(1 for o in obs if o["user_citation"] == "domain_cited_other_page"),
                       site_cited_page_unknown=sum(1 for o in obs if o["user_citation"] == "site_cited_page_unknown"),
                       citation_unknown=sum(1 for o in obs if o["user_citation"] == "unknown"),
                       stale=sum(1 for o in obs if o["conditions"]["stale"])),
        "observations": obs,
        "validation": validation(obs),
        "notes": ["A 'no overview' result means only that none was seen in that check, at that place, "
                  "language and device; it is not proof of none.",
                  "Being cited while ranking outside the top 10 is common and is not a problem."],
    }
    write_json(out, a.out)
    return 0


if __name__ == "__main__":
    run(main)
