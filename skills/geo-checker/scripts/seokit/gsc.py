"""Read Search Console rows from a CSV the user exported, or that an approved MCP server returned.

Scripts never handle Google sign-in. Accepted columns (case-insensitive, any subset):
query, page, clicks, impressions, ctr, position, date, country, device.
The Search Console UI export headers ("Top queries", "Top pages", "Queries", "Pages", "CTR" as "4.5%")
are recognised too.
"""
from __future__ import annotations

import csv
import re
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


def _num(v, col: str) -> float:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        x = float(v)
        if x != x or x < 0:
            raise GscError(f"Column {col} has an impossible value: {v!r}")
        return x / 100 if col == "ctr" and x > 1 else x
    v = str(v or "").strip().replace("\u00a0", "").replace(" ", "")
    if re.fullmatch(r"-?\d{1,3}(,\d{3})+(\.\d+)?%?", v):
        v = v.replace(",", "")            # 1,234 or 1,234.5: thousands separators
    elif re.fullmatch(r"-?\d+,\d+%?", v):
        v = v.replace(",", ".")           # 4,5: decimal comma (European exports)
    if not v:
        return 0.0
    pct = v.endswith("%")
    try:
        x = float(v.rstrip("%"))
    except ValueError:
        raise GscError(f"Column {col} has a value that is not a number: {v!r}") from None
    if x != x or x < 0:
        raise GscError(f"Column {col} has an impossible value: {v!r}")
    if col == "ctr" and (pct or x > 1):
        x = x / 100
    return x


def _read_file(path: str) -> str:
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as e:
        raise GscError(f"Could not open {path}: {e.strerror}") from None
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


def read_rows(path_or_text: str, need: tuple = (), dimensions=None) -> list:
    """Return a list of dicts with canonical keys. `need` lists columns that must be present.
    `dimensions` gives the order of an API response's `keys` array, e.g. ("page", "query");
    without it each key is guessed (URL-like = page, otherwise query)."""
    if "\n" in path_or_text or path_or_text.lstrip().startswith(("[", "{")):
        text = path_or_text.lstrip("\ufeff")
    else:
        text = _read_file(path_or_text)
    if not text.strip():
        raise GscError("The Search Console file is empty.")
    stripped = text.lstrip()
    if stripped.startswith(("[", "{")):
        rows = _from_json(stripped, dimensions)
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


def _looks_like_page(v) -> bool:
    return isinstance(v, str) and (v.startswith(("http://", "https://", "/"))
                                   or re.match(r"^[\w.-]+\.[a-z]{2,}/", v) is not None)


def _from_json(text: str, dimensions=None) -> list:
    try:
        data = json.loads(text)
    except ValueError as e:
        raise GscError(f"The Search Console JSON could not be read: {e}") from None
    if isinstance(data, dict):
        dimensions = dimensions or data.get("dimensions")
        data = data.get("rows") or data.get("data") or []
    if not isinstance(data, list):
        raise GscError("The Search Console JSON has no list of rows.")
    out = []
    for item in data:
        if not isinstance(item, dict):
            raise GscError("The Search Console JSON rows are not objects.")
        row = {}
        keys = item.get("keys")
        if keys is None and "key" in item:
            keys = [item["key"]]
        if isinstance(keys, list):
            for i, v in enumerate(keys):
                if dimensions and i < len(dimensions):
                    d = _canon(str(dimensions[i])) or str(dimensions[i])
                else:
                    d = "page" if _looks_like_page(v) else "query"
                row[d] = v
        for k, v in item.items():
            if k in ("keys", "key"):
                continue
            c = _canon(k)
            if not c or (c in ("query", "page") and not isinstance(v, str)):
                continue
            row[c] = _num(v, c) if c in NUMERIC else v
        out.append(row)
    return out


def write_rows(rows: list, path: str | None = None) -> None:
    """Save rows (dicts) as a canonical CSV. Use after an approved MCP server returns data."""
    if any("keys" in r or "key" in r for r in rows):
        rows = _from_json(json.dumps(rows))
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
