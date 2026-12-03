#!/usr/bin/env python3
"""Check a finished report's wording before it goes to the user. Flags advice that has no
evidence behind it and claims the data cannot support.

    python3 aio_lint.py --report report.md [--observations observations.json]

Fails (exit 1, one line per problem) on: llms.txt, "AI schema", "optimize for AI", a sentence of
the form "X% of your clicks/traffic", "has an AI Overview" unless the line names a query a live
check saw one for, and the word
"free" outside quoted queries and page addresses. Exit 0 prints OK.
"""
from __future__ import annotations

import argparse
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from aio_common import load_json, read_text, run  # noqa: E402

RULES = [
    (re.compile(r"llms\.txt", re.I), "mentions llms.txt: Google says no special AI file is needed (rule 5)"),
    (re.compile(r"\bAI[- ]schema\b", re.I), "mentions 'AI schema': no special markup is needed (rule 5)"),
    (re.compile(r"\boptimi[sz]e\s+for\s+AI\b", re.I), "says 'optimize for AI': no special optimisation exists (rule 5)"),
    (re.compile(r"\d+(\.\d+)?\s*(%|percent|per\s+cent)\s+of\s+(your|the\s+site['\u2019]s|your\s+site['\u2019]s)"
                r"\s+(clicks|traffic|visits|visitors|sessions)", re.I),
     "claims a share of the user's clicks lost to AI Overviews: the data cannot show that (rule 24)"),
]
# The user's own queries and page addresses may contain "free"; only the report's own words count.
FREE = re.compile(r"\bfree\b", re.I)
QUOTED_OR_URL = re.compile(r"\"[^\"]*\"|\u201c[^\u201d]*\u201d|`[^`]*`|https?://\S+|(?<!\w)/[\w\-./%?=&]+")
# "likely to show an AI Overview" is fine; "has/shows an AI Overview" is a claim of fact.
HAS_AIO = re.compile(r"(?<!to )\b(has|have|had|show|shows|showed|showing|shown|trigger|triggers|triggered|triggering|"
                     r"there\s+is|there\s+was|there['\u2019]s|gets?|got|getting|returns?|returned|displays?|"
                     r"displayed|displaying)\s+an\s+AI\s+Overview", re.I)


def lint(text: str, present_count: int, present_queries=None) -> list:
    """present_queries: the queries a live check saw an overview for (None when no live check ran
    or the caller only knows the count). With it, a "has an AI Overview" line must name one of them."""
    problems = []
    present = [q.strip().lower() for q in (present_queries or []) if q and q.strip()]
    for i, line in enumerate(text.splitlines(), 1):
        for rx, msg in RULES:
            if rx.search(line):
                problems.append(f"line {i}: {msg}")
        if FREE.search(QUOTED_OR_URL.sub(" ", line)):
            problems.append(f"line {i}: uses the word 'free' (quoted queries and page addresses are fine)")
        if HAS_AIO.search(line):
            if present_count == 0:
                problems.append(f"line {i}: says a search has an AI Overview, but no live check found one (rule 1)")
            elif present_queries is not None and not any(q in line.lower() for q in present):
                problems.append(f"line {i}: says a search has an AI Overview but names no query a live check saw "
                                "one for; quote that query, or say 'likely' (rule 1)")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--report", required=True, help="the report text (Markdown or plain text)")
    ap.add_argument("--observations", help="observations.json, if a live check ran")
    a = ap.parse_args()
    text = read_text(a.report)
    present, queries = 0, None
    if a.observations:
        data = load_json(a.observations)
        queries = [o.get("query") for o in data.get("observations", []) if o.get("status") == "present"]
        present = len(queries) or data.get("counts", {}).get("present", 0)
    problems = lint(text, present, queries)
    for p in problems:
        print(p, file=sys.stderr)
    if problems:
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    run(main)
