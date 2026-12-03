"""Read Search Console rows from a CSV the user exported, or that an approved MCP server returned.

Scripts never handle Google sign-in. Accepted columns (case-insensitive, any subset):
query, page, clicks, impressions, ctr, position, date, country, device.
The Search Console UI export headers ("Top queries", "Top pages", "Queries", "Pages", "CTR" as "4.5%")
are recognised too.
"""
from __future__ import annotations

import csv
import math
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


INTEGER_COLS = {"clicks", "impressions"}


def _to_float(v: str, col: str) -> float:
    s = v.rstrip("%")
    if "," in s and "." in s:                       # both: the last one is the decimal mark
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif "," in s:
        if re.fullmatch(r"-?[1-9]\d{0,2}(,\d{3})+", s) and (col in INTEGER_COLS or not v.endswith("%")):
            s = s.replace(",", "")                  # 1,234: thousands
        else:
            s = s.replace(",", ".")                 # 4,5 or 0,125: decimal comma
    elif "." in s and col in INTEGER_COLS and re.fullmatch(r"-?[1-9]\d{0,2}(\.\d{3})+", s):
        s = s.replace(".", "")                      # 1.234 impressions: European thousands
    return float(s)


def _num(v, col: str) -> float:
    if isinstance(v, bool):
        raise GscError(f"Column {col} has a value that is not a number: {v!r}")
    if isinstance(v, (int, float)):
        x = float(v)
        pct = False
    else:
        raw = str(v or "").strip().replace("\u00a0", "").replace(" ", "")
        if not raw:
            return 0.0
        pct = raw.endswith("%")
        try:
            x = _to_float(raw, col)
        except ValueError:
            raise GscError(f"Column {col} has a value that is not a number: {v!r}") from None
    if not math.isfinite(x) or x < 0:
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
    present = set().union(*(r.keys() for r in rows))
    missing = [c for c in need if c not in present]
    if missing:
        raise GscError("The Search Console file is missing column(s): " + ", ".join(missing)
                       + ". Export with those dimensions, or use the query+page export.")
    kept = [r for r in rows if all(r.get(c) not in ("", None) for c in need)]
    if len(kept) < len(rows):
        print(f"Note: skipped {len(rows) - len(kept)} Search Console row(s) with no {', '.join(need)}.", file=sys.stderr)
    if not kept:
        raise GscError(f"No Search Console row has a {', '.join(need)} value.")
    return kept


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
    if dimensions is not None and (isinstance(dimensions, str) or not isinstance(dimensions, (list, tuple))
                                   or not all(isinstance(d, str) for d in dimensions)):
        raise GscError("The Search Console JSON 'dimensions' should be a list of names like [\"query\", \"page\"].")
    if isinstance(data, dict):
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
        if keys is not None and (not isinstance(keys, list) or not all(isinstance(k, str) for k in keys)):
            raise GscError("A Search Console row has 'keys' that are not a list of text values.")
        if isinstance(keys, list):
            if dimensions and len(keys) != len(dimensions):
                raise GscError(f"A Search Console row has {len(keys)} keys but {len(dimensions)} dimensions were named.")
            if not dimensions and len(keys) > 2:
                raise GscError("Search Console rows have more than two keys; say which dimensions they are "
                               "(for example query, date, page).")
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


def write_rows(rows: list, path: str | None = None, dimensions=None) -> None:
    """Save rows (dicts) as a canonical CSV. Use after an approved MCP server returns data; pass the
    `dimensions` you requested (e.g. ["query", "page"]) when rows carry a `keys` list."""
    if any("keys" in r or "key" in r for r in rows):
        rows = _from_json(json.dumps(rows), dimensions)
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
