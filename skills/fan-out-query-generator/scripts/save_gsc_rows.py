#!/usr/bin/env python3
"""Save Search Console rows returned by an approved MCP server as a plain CSV.

Example:
  python3 save_gsc_rows.py --json rows_page1.json rows_page2.json --out gsc_rows.csv

Ask the server for dimensions "query,page" in that order and JSON output. Accepted input, one file
per page of results (their rows are joined):
  - the server's JSON: {"meta": {...}, "rows": [{"keys": [query, page], "clicks": .., "impressions": ..}]}
    (a plain list of those rows works too), or a list of {"query", "page", "clicks", "impressions"};
  - the server's default TSV: a "# meta {...}" line, then a header row such as
    query<TAB>page<TAB>clicks<TAB>impressions<TAB>ctr<TAB>position.
In keys[] arrays the page is the value that starts with http(s):// or sc-domain:, so a swapped
order is caught; --dims states the order outright. A file whose query column holds web addresses
is refused with a plain message. No sign-in happens here.
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import fanout_common as fc  # noqa: E402
from seokit import gsc  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Save MCP Search Console rows as gsc_rows.csv.",
                                 epilog=__doc__.split("Example:")[1], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json", nargs="+", required=True, help="file(s) the MCP server returned (JSON or its TSV)")
    ap.add_argument("--dims", help='order of keys[] in JSON rows, e.g. "query,page" (default: detected per row)')
    ap.add_argument("--out", required=True, help="CSV path to write")
    a = ap.parse_args(argv)
    dims = None
    if a.dims:
        dims = [d.strip().lower() for d in a.dims.split(",") if d.strip()]
        if not dims or any(d not in ("query", "page", "date", "country", "device") for d in dims):
            raise fc.SkillError('--dims takes names like "query,page" (query, page, date, country, device)')
    rows = []
    for path in a.json:
        got, _ = fc.read_gsc(path, need=("query", "impressions"), dims=dims)
        rows += got
    gsc.write_rows(rows, a.out)
    print(f"saved {len(rows)} rows to {a.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    fc.main_wrapper(main)
