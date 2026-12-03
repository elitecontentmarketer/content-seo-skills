#!/usr/bin/env python3
"""Core Web Vitals field data (rule 23) for the top pages, from Google's PageSpeed Insights API.

    python3 scripts/geo_psi.py --urls top.txt [--top 10] [--strategy mobile] [--env-file .env] [--out psi.json]

Needs a key in practice: calls without one share one daily quota with every other keyless caller,
which is usually used up. The user adds their own PAGESPEED_API_KEY to the local .env and passes
--env-file .env. The script reads that one line of
the file only, never prints it, and never writes it to the output. Informational only: the report
never claims Core Web Vitals change whether a page is cited.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from seokit import pagespeed  # noqa: E402
from geo_site import read_url_list  # noqa: E402
from geo_signals import write_out  # noqa: E402

KEY_NAME = "PAGESPEED_API_KEY"
QUOTA_MESSAGE = ("PageSpeed's shared quota for calls without a key is used up for today. Add your own "
                 "PAGESPEED_API_KEY to your local .env and pass --env-file .env (a key takes two minutes: "
                 "https://developers.google.com/speed/docs/insights/v5/get-started).")
KEYED_QUOTA_MESSAGE = "Your PageSpeed key has reached its quota. Try again later or lower --top."


def read_key(path: str) -> str:
    """The PAGESPEED_API_KEY value from a .env file, or "" when the file has no such line. Accepts
    `KEY=value`, `export KEY=value` and quoted values. No other line is read."""
    try:
        with open(path, encoding="utf-8-sig") as fh:
            lines = fh.read().splitlines()
    except OSError as e:
        raise ValueError(f"Could not open {path}: {e.strerror}")
    for line in lines:
        line = line.strip()
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        if not line.startswith(KEY_NAME):
            continue
        name, sep, value = line.partition("=")
        if name.strip() != KEY_NAME or not sep:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].strip()
        return value.strip()
    return ""


def run(urls: list, strategy: str = "mobile", runner=None, key: str | None = None) -> dict:
    runner = runner or pagespeed.run
    # One key decides the request, the redaction and the message: --env-file, else an already
    # exported PAGESPEED_API_KEY. Passing "" stops pagespeed.run from reading .env on its own.
    key = key or os.environ.get(KEY_NAME, "")
    results, errors = [], []
    for u in urls:
        try:
            kw = {"strategy": strategy, "categories": ("performance",), "key": key}
            raw = runner(u, **kw)
            s = pagespeed.summary(raw)
            # When Google has no data for the page itself it returns the whole site's data and sets
            # origin_fallback; the report must not present that as the page's own field data.
            s["origin_fallback"] = bool((raw.get("loadingExperience") or {}).get("origin_fallback"))
            results.append(s)
        except pagespeed.PageSpeedError as e:
            msg = str(e)
            quota = "quota" in msg.lower()
            if key:
                msg = msg.replace(key, "***")
            errors.append({"url": u, "error": (KEYED_QUOTA_MESSAGE if key else QUOTA_MESSAGE) if quota else msg})
            if quota:
                break
    return {"strategy": strategy, "results": results, "errors": errors}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Fetch Core Web Vitals field data for the top N pages (informational).")
    ap.add_argument("--urls", required=True, help="txt or CSV (url column), best pages first")
    ap.add_argument("--top", type=int, default=10, help="how many pages (default 10)")
    ap.add_argument("--strategy", choices=("mobile", "desktop"), default="mobile")
    ap.add_argument("--env-file", help="local .env to read PAGESPEED_API_KEY from (only that line is read)")
    ap.add_argument("--out", help="write JSON here (default: print)")
    a = ap.parse_args(argv)
    try:
        urls = read_url_list(a.urls)[: a.top]
        key = read_key(a.env_file) if a.env_file else None
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    if a.env_file and not key:
        print(f"{a.env_file} has no {KEY_NAME} line; running without a key.", file=sys.stderr)
    out = run(urls, a.strategy, key=key or None)
    if out["errors"] and not out["results"]:
        print(out["errors"][0]["error"], file=sys.stderr)
        return 1
    text = json.dumps(out, indent=2)
    if a.out:
        try:
            write_out(a.out, text)
        except OSError as e:
            print(f"Could not write {a.out}: {e.strerror or e}", file=sys.stderr)
            return 1
        print(f"wrote {a.out}", file=sys.stderr)
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
