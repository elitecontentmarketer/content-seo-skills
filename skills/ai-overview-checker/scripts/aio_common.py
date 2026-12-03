#!/usr/bin/env python3
"""Helpers shared by the ai-overview-checker scripts: URL normalising, country codes, JSON/CSV
output, plain one-line failures. Not a command; run another aio_*.py script instead."""
from __future__ import annotations

import csv
import io
import json
import os
import re
import sys
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from seokit import gsc  # noqa: E402

TRACKING = re.compile(r"^(utm_[a-z0-9_]*|gclid|fbclid|msclkid|mc_cid|mc_eid)$", re.I)

# DataForSEO location codes for common countries. Pass --location-code for anything else.
LOCATION_CODES = {
    "us": 2840, "gb": 2826, "uk": 2826, "ca": 2124, "au": 2036, "in": 2356, "de": 2276,
    "fr": 2250, "es": 2724, "it": 2380, "nl": 2528, "br": 2076, "mx": 2484, "ie": 2372,
    "nz": 2554, "sg": 2702, "ae": 2784, "za": 2710, "se": 2752, "jp": 2392,
}
CODE_TO_COUNTRY = {v: k for k, v in LOCATION_CODES.items() if k != "uk"}

COST_PER_QUERY_USD = 0.006   # worst case seen in a live run (2026-12-03): $0.0035 to $0.0055 per query


class AioError(Exception):
    """An expected failure; the message is printed as one plain line."""


NOT_TEXT = "The file is not UTF-8 text. Re-export it from Search Console, or save it as CSV UTF-8."
NUMERIC_COLS = {"clicks", "impressions", "ctr", "position"}


def decode_bytes(raw: bytes) -> str:
    """Decode a file the way spreadsheet apps save it: UTF-16 with a byte-order mark (Excel's
    "Unicode text"), UTF-8 with or without a mark, then Windows-1252 (Excel's plain "CSV")."""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return raw.decode("utf-16")
        except UnicodeDecodeError:
            raise AioError(NOT_TEXT) from None
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    if b"\x00" in raw[:2000]:
        raise AioError(NOT_TEXT)
    try:
        return raw.decode("cp1252")
    except UnicodeDecodeError:
        raise AioError(NOT_TEXT) from None


def read_text(path: str) -> str:
    """Read a user file (or - for stdin) as text, whatever encoding a spreadsheet saved it in."""
    if path == "-":
        data = sys.stdin.buffer.read() if hasattr(sys.stdin, "buffer") else sys.stdin.read().encode("utf-8")
    else:
        try:
            with open(path, "rb") as fh:
                data = fh.read()
        except FileNotFoundError:
            raise AioError(f"File not found: {path}") from None
        except OSError as e:
            raise AioError(f"Could not open {path}: {e.strerror}") from None
    return decode_bytes(data).replace("\r\n", "\n").lstrip("\ufeff")


_DEC_COMMA = re.compile(r"^-?\d+,\d{1,2}%?$")             # 2,5  1,0%  (never a thousands group)
_EU_NUMBER = re.compile(r"^-?\d{1,3}(\.\d{3})+(,\d+)?%?$|^-?\d+,\d+%?$")


def _fix_number(v: str, col: str, semicolon: bool) -> str:
    """Rewrite a European number (decimal comma) as one Python reads; leave others alone."""
    t = v.strip()
    if not t:
        return v
    if col in ("clicks", "impressions"):
        # whole numbers: a dot or comma before groups of three digits is a thousands mark
        if re.match(r"^\d{1,3}([.,]\d{3})+$", t) and len(set(re.findall(r"[.,]", t))) == 1:
            return re.sub(r"[.,]", "", t)
        if semicolon and _EU_NUMBER.match(t):
            return t.replace(".", "").replace(",", ".")
        return v
    if semicolon and _EU_NUMBER.match(t) and "," in t:
        return t.replace(".", "").replace(",", ".")      # 1.234,5 -> 1234.5 ; 2,5 -> 2.5 ; 1,0% -> 1.0%
    if "." not in t and _DEC_COMMA.match(t):
        return t.replace(",", ".")                       # "2,5" in a comma file (quoted) -> 2.5
    return v


def normalise_csv(text: str) -> tuple:
    """Return (text, warnings). Converts decimal commas in number columns (common in ';'-separated
    exports from European locales) and warns when a stray quote swallowed many lines into one field."""
    warnings = []
    stripped = text.lstrip()
    if not stripped or stripped.startswith(("[", "{")):
        return text, warnings
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = list(csv.reader(io.StringIO(text), dialect))
    if not rows:
        return text, warnings
    cols = [gsc._canon(h) for h in rows[0]]
    if not any(cols):
        return text, warnings          # not a Search Console table (a pasted list, say): leave it alone
    lines = sum(1 for ln in text.splitlines() if ln.strip())
    if any("\n" in c for r in rows for c in r) or (lines > 10 and len(rows) < lines * 0.9):
        raise AioError("The CSV has an unclosed quote mark, so several lines were read as one value. Open it, "
                       "fix or remove the stray \" and save again (or re-export from Search Console).")
    if not any(c in NUMERIC_COLS for c in cols):
        return text, warnings
    semicolon = getattr(dialect, "delimiter", ",") == ";"
    changed = False
    for r in rows[1:]:
        for i, c in enumerate(cols):
            if c in NUMERIC_COLS and i < len(r):
                new = _fix_number(r[i], c, semicolon)
                if new != r[i]:
                    r[i], changed = new, True
    if not changed:
        return text, warnings
    warnings.append("Numbers with a decimal comma (2,5) were read as decimals (2.5).")
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerows(rows)
    return buf.getvalue(), warnings


def read_gsc(path_or_text: str, need: tuple = (), is_text: bool = False) -> list:
    """Search Console rows from a file path (any common encoding) or from text already read.
    Use this instead of gsc.read_rows(path) so encodings and decimal commas are handled."""
    text = path_or_text if is_text else read_text(path_or_text)
    if not text.strip():
        raise AioError(f"{'The input' if is_text else path_or_text} is empty.")
    text, _ = normalise_csv(text)
    return gsc.read_rows(text if "\n" in text else text + "\n", need=need)


def fail(msg: str) -> None:
    print(msg, file=sys.stderr)
    sys.exit(1)


def run(main):
    """Run main(), turning expected failures into one line on stderr and exit 1."""
    try:
        sys.exit(main() or 0)
    except (AioError, gsc.GscError) as e:
        fail(str(e))
    except FileNotFoundError as e:
        fail(f"File not found: {e.filename}")
    except json.JSONDecodeError as e:
        fail(f"A JSON file could not be read: {e.msg} (line {e.lineno}).")
    except UnicodeDecodeError:
        fail(NOT_TEXT)
    except KeyboardInterrupt:
        fail("Stopped.")


def normalise_url(url: str) -> str:
    """Lowercase host, no scheme, no www., no fragment, tracking params removed, no trailing slash,
    index.html/index.php removed. Other query parameters are kept."""
    u = (url or "").strip()
    if not u:
        return ""
    if "://" not in u:
        u = "https://" + u.lstrip("/")
    p = urllib.parse.urlsplit(u)
    host = p.netloc.lower().split("@")[-1]
    if host.endswith(":443") or host.endswith(":80"):
        host = host.rsplit(":", 1)[0]
    if host.startswith("www."):
        host = host[4:]
    path = re.sub(r"/index\.(html?|php)$", "/", p.path or "/", flags=re.I)
    path = path.rstrip("/")
    query = "&".join(kv for kv in p.query.split("&") if kv and not TRACKING.match(kv.split("=")[0]))
    return host + path + (("?" + query) if query else "")


def host_of(url: str) -> str:
    return normalise_url(url).split("/")[0].split("?")[0]


def same_site(host: str, site: str) -> bool:
    host, site = host.lower(), site.lower()
    if site.startswith("www."):
        site = site[4:]
    return bool(site) and (host == site or host.endswith("." + site))


def load_json(path: str):
    with open(path, encoding="utf-8-sig") as fh:
        return json.load(fh)


def write_json(obj, path: str | None) -> None:
    text = json.dumps(obj, indent=2, ensure_ascii=False)
    if path and path != "-":
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
    else:
        print(text)


def write_csv(rows: list, cols: list, path: str | None) -> None:
    buf = io.StringIO() if not path or path == "-" else open(path, "w", newline="", encoding="utf-8")
    try:
        w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: ("; ".join(map(str, v)) if isinstance(v, list) else v) for k, v in r.items()})
        if isinstance(buf, io.StringIO):
            sys.stdout.write(buf.getvalue())
    finally:
        if not isinstance(buf, io.StringIO):
            buf.close()


def load_pages(path: str) -> list:
    """User pages from a one-column URL list or a Search Console CSV with a page column.
    Returns URLs ordered by impressions when available (most first)."""
    text = read_text(path)
    try:
        rows = read_gsc(text, need=("page",), is_text=True)
        agg = {}
        for r in rows:
            u = r.get("page", "").strip()
            if u:
                agg[u] = agg.get(u, 0.0) + float(r.get("impressions", 0) or 0)
        urls = sorted(agg, key=lambda u: -agg[u])
    except gsc.GscError as e:
        if "Could not open" in str(e):
            raise
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        first = [h.strip().strip('"') for h in lines[0].replace(";", ",").replace("\t", ",").split(",")] if lines else []
        if any(gsc._canon(h) == "query" for h in first):
            raise AioError(f"{path} lists queries but no pages. Export the Pages tab (or query+page) from Search "
                           "Console, or give a list of page URLs, one per line.") from None
        urls = [ln.split(",")[0].strip() for ln in lines]
        urls = [u for u in urls if "." in u and " " not in u and not u.lower().startswith(("page", "url"))]
    if not urls:
        raise AioError(f"No page URLs found in {path}.")
    return urls


if __name__ == "__main__":
    import argparse
    argparse.ArgumentParser(description=__doc__).parse_args()
    print(__doc__)
