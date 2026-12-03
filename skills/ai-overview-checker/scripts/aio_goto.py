#!/usr/bin/env python3
"""Collect the hidden Google redirect links (google.com/goto?url=...) from saved DataForSEO
responses and write request files for DataForSEO's goto URL converter, which turns them back into
the real cited pages.

    python3 aio_goto.py --raw run/raw --out run/goto_req

Writes run/goto_req/1.json, 2.json ... (up to 100 links each) and prints how many links it found.
The agent sends each file to https://api.dataforseo.com/v3/appendix/goto_url_converter (same
login, same service the user already approved; about $0.001 per file, 40 to 60 seconds each)
and saves each response untouched in run/goto/. Then aio_ingest.py --goto run/goto uses them.

This script makes no network calls.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from aio_common import AioError, run  # noqa: E402
from aio_ingest import goto_key, load_raw  # noqa: E402

BATCH = 100


def collect(obj, found: dict) -> None:
    """Every goto link under a "url" key, keyed by its encoded target so duplicates collapse."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "url" and isinstance(v, str):
                key = goto_key(v)
                if key and key not in found:
                    found[key] = v
            else:
                collect(v, found)
    elif isinstance(obj, list):
        for v in obj:
            collect(v, found)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--raw", required=True, help="folder of saved DataForSEO responses, or one JSON file")
    ap.add_argument("--out", required=True, help="folder for the converter request files")
    a = ap.parse_args()
    found: dict = {}
    for resp in load_raw(a.raw):
        collect(resp, found)
    links = list(found.values())
    os.makedirs(a.out, exist_ok=True)
    for name in os.listdir(a.out):
        if name.endswith(".json"):
            os.remove(os.path.join(a.out, name))
    files = 0
    for i in range(0, len(links), BATCH):
        files += 1
        with open(os.path.join(a.out, f"{files}.json"), "w", encoding="utf-8") as f:
            json.dump([{"goto_urls": links[i:i + BATCH]}], f)
    if not links:
        print("No hidden Google redirect links found; nothing to convert.")
    else:
        print(f"{len(links)} hidden links in {files} request file(s) in {a.out}.")
    return 0


if __name__ == "__main__":
    run(main)
