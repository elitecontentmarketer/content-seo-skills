"""Read Search Console rows from a CSV the user exported, or that an approved MCP server returned.

Scripts never handle Google sign-in. Accepted columns (case-insensitive, any subset):
query, page, clicks, impressions, ctr, position, date, country, device.
The Search Console UI export headers ("Top queries", "Top pages", "Queries", "Pages", "CTR" as "4.5%")
are recognised too.
"""
from __future__ import annotations

import csv
import io
import json
import sys

ALIASES = {
    "query": {"query", "top queries", "queries", "keys", "keyword", "search query"},
    "page": {"page", "top pages", "pages", "url", "landing page", "address"},
    "clicks": {"clicks", "url clicks"},
    "impressions": {"impressions", "impr", "imp"},
    "ctr": {"ctr", "url ctr"},
    "position": {"position", "average position", "avg. position", "pos"},
    "date": {"date"},
    "country": {"country"},
    "device": {"device"},
}
NUMERIC = {"clicks", "impressions", "ctr", "position"}


class GscError(Exception):
    pass


def _canon(header: str) -> str | None:
    h = header.strip().strip("﻿").lower()
    for k, names in ALIASES.items():
        if h in names:
            return k
    return None


def _num(v: str, col: str) -> float:
    v = (v or "").strip().replace(",", "")
    if not v:
        return 0.0
    pct = v.endswith("%")
    try:
        x = float(v.rstrip("%"))
    except ValueError:
        raise GscError(f"Column {col} has a value that is not a number: {v!r}") from None
    if col == "ctr" and (pct or x > 1):
        x = x / 100
    return x


def read_rows(path_or_text: str, need: tuple = ()) -> list:
    """Return a list of dicts with canonical keys. `need` lists columns that must be present."""
    if "\n" in path_or_text or path_or_text.lstrip().startswith(("[", "{")):
        text = path_or_text
    else:
        try:
            with open(path_or_text, encoding="utf-8-sig") as fh:
                text = fh.read()
        except OSError as e:
            raise GscError(f"Could not open {path_or_text}: {e.strerror}") from None
    stripped = text.lstrip()
    if stripped.startswith(("[", "{")):
        rows = _from_json(stripped)
    else:
        rows = _from_csv(text)
    if not rows:
        raise GscError("The Search Console file has no data rows.")
    missing = [c for c in need if c not in rows[0]]
    if missing:
        raise GscError("The Search Console file is missing column(s): " + ", ".join(missing)
                       + ". Export with those dimensions, or use the query+page export.")
    return rows


def _from_csv(text: str) -> list:
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    try:
        header = next(reader)
    except StopIteration:
        return []
    cols = [_canon(h) for h in header]
    if not any(cols):
        raise GscError("Could not find Search Console columns (query, page, clicks, impressions...) in the header: "
                       + ", ".join(header[:8]))
    out = []
    for raw in reader:
        if not any(c.strip() for c in raw):
            continue
        row = {}
        for c, v in zip(cols, raw):
            if c:
                row[c] = _num(v, c) if c in NUMERIC else v.strip()
        out.append(row)
    return out


def _from_json(text: str) -> list:
    try:
        data = json.loads(text)
    except ValueError as e:
        raise GscError(f"The Search Console JSON could not be read: {e}") from None
    if isinstance(data, dict):
        data = data.get("rows") or data.get("data") or []
    out = []
    dims = None
    for item in data:
        row = {}
        if "keys" in item and isinstance(item["keys"], list):
            dims = dims or ["query", "page"][: len(item["keys"])]
            for d, v in zip(dims, item["keys"]):
                row[d] = v
        for k, v in item.items():
            c = _canon(k)
            if not c or (c == "query" and not isinstance(v, str)):
                continue
            row[c] = float(v) if c in NUMERIC else v
        if "imp" in item and "impressions" not in row:
            row["impressions"] = float(item["imp"])
        if "key" in item and "page" not in row and "query" not in row:
            row["page"] = item["key"]
        out.append(row)
    return out


def write_rows(rows: list, path: str | None = None) -> None:
    """Save rows (dicts) as a canonical CSV. Use after an approved MCP server returns data."""
    cols = [c for c in ("query", "page", "clicks", "impressions", "ctr", "position", "date", "country", "device")
            if any(c in r for r in rows)]
    fh = open(path, "w", newline="", encoding="utf-8") if path else sys.stdout
    try:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)
    finally:
        if path:
            fh.close()
