"""Helpers shared by this skill's scripts: errors, JSON in/out, run date, terms, patterns.

Not a command. Lives next to the scripts so each one can `import fanout_common`.
"""
from __future__ import annotations

import csv
import datetime as _dt
import http.client
import io
import json
import os
import re
import sys
import urllib.error
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from seokit import gsc as _gsc, text as sktext  # noqa: E402
from seokit.fetch import Fetcher as _Fetcher, FetchError, normalize_url  # noqa: E402

# Rule 2: the only sub-query types allowed, in the order reports list them.
TYPES = ["reformulation", "implicit need", "comparison", "recency",
         "contextual variation", "next step", "disambiguation"]
TYPE_ALIASES = {t.replace(" ", "_"): t for t in TYPES}
TYPE_ALIASES.update({t.replace(" ", "-"): t for t in TYPES})

FROM_GSC = "from Search Console"
GENERATED = "generated"

YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")
PRICE_RE = re.compile(r"\b(?:price|prices|pricing|priced|cost|costs|costing|cheap|cheaper|cheapest|"
                      r"expensive|afford|affordable|fee|fees|subscription|plans?\s+start)\b", re.I)
COMPARE_RE = re.compile(r"\b(?:vs|versus|alternatives?|compared?\s+(?:to|with)|comparison|or\s+\w+\s+better)\b", re.I)

# "sale" is a deal word only next to another deal word ("black friday sale", "on sale", "sale
# price"); on its own it is a topic ("sales enablement", "b2b sales funnel"). This drops the word
# only in the deal sense, so the rest of the query is compared as usual.
_SALE_AFTER = re.compile(r"\b(on|flash|clearance|holiday|seasonal|summer|winter|spring|anniversary|friday|monday|"
                         r"deals?|discounts?|prices?)\s+sales?\b", re.I)
_SALE_BEFORE = re.compile(r"\bsales?\s+(?=(?:prices?|deals?|codes?|coupons?|discounts?|offers?|events?)\b)", re.I)


def drop_deal_sale(text: str) -> str:
    return _SALE_BEFORE.sub("", _SALE_AFTER.sub(r"\1", text or ""))


# Words that carry no topic on their own; dropped before matching passages.
EXTRA_STOP = {"much", "many", "way", "ways", "good", "really", "actually", "need", "vs", "versus",
              "get", "getting", "thing", "things", "one", "ones", "use", "using", "used"}

SAMPLE_NOTE = ("These sub-queries are a modelled sample of questions an AI search system might ask next. "
               "They are not Google's own list and have no search volume. Use them to find gaps in what "
               "a page answers, not as exact phrases to target.")
VARIANCE_NOTE = ("AI search systems choose follow-up questions per person and per session, and nobody "
                 "outside Google can see them. Two runs of the same search can fan out differently.")


class SkillError(Exception):
    """An expected failure: printed as one plain line, exit code 2."""


def die(msg: str, code: int = 2) -> None:
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(code)


def load_json(path: str, what: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except OSError as e:
        raise SkillError(f"could not open {what} file {path}: {e.strerror}") from None
    except ValueError as e:
        raise SkillError(f"{what} file {path} is not valid JSON ({e.msg}, line {e.lineno})") from None
    if not isinstance(data, dict):
        raise SkillError(f"{what} file {path} should hold a JSON object, not a {type(data).__name__}")
    return data


def write_json(obj, path: str | None) -> None:
    out = json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=False) + "\n"
    if not path or path == "-":
        sys.stdout.write(out)
        return
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(out)


def read_lines(path: str, what: str) -> list:
    try:
        with open(path, encoding="utf-8-sig") as fh:
            lines = [ln.strip() for ln in fh]
    except OSError as e:
        raise SkillError(f"could not open {what} file {path}: {e.strerror}") from None
    lines = [ln for ln in lines if ln and not ln.startswith("#")]
    if not lines:
        raise SkillError(f"{what} file {path} is empty")
    return lines


def run_date(arg: str | None, fallback: str | None = None) -> _dt.date:
    """--today wins, then a run date carried in an earlier JSON file, then the system clock."""
    for v in (arg, fallback):
        if v:
            try:
                return _dt.date.fromisoformat(v)
            except ValueError:
                raise SkillError(f"date {v!r} is not in YYYY-MM-DD form") from None
    return _dt.date.today()


def stem(w: str) -> str:
    """Very light stemmer: plurals, -ing, -ed, final -e. Matches 'tools'/'tool', 'pricing'/'price'."""
    w = w.lower().replace("'s", "").replace("’s", "")
    if len(w) > 4 and w.endswith("ies"):
        w = w[:-3] + "y"
    elif len(w) > 4 and w.endswith(("sses", "xes", "ches", "shes", "zes")):
        w = w[:-2]
    elif len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
        w = w[:-1]
    elif len(w) > 5 and w.endswith("ing"):
        w = w[:-3]
    elif len(w) > 4 and w.endswith("ed"):
        w = w[:-2]
    if len(w) > 3 and w.endswith("e"):
        w = w[:-1]
    return w


def terms(text: str) -> set:
    """Content words, stop words and years removed, lightly stemmed."""
    return {stem(w) for w in sktext.content_words(text) if w not in EXTRA_STOP}


def all_tokens(text: str) -> set:
    """Every word (stop words kept, years dropped), stemmed. Used for near-duplicate checks."""
    return {stem(w) for w in sktext.words(text) if not YEAR_RE.fullmatch(w)}


def jaccard(a: set, b: set) -> float:
    if not a and not b:
        return 1.0
    return len(a & b) / len(a | b)


def norm_query(q: str) -> str:
    return " ".join(sktext.words(q))


def norm_type(t: str) -> str | None:
    t = (t or "").strip().lower()
    t = TYPE_ALIASES.get(t, t)
    return t if t in TYPES else None


def norm_source(s: str) -> str:
    s = (s or "").strip().lower()
    if s in ("gsc", "from_gsc", "from gsc", "search console", "from search console", "from_search_console"):
        return FROM_GSC
    return GENERATED


# --- web addresses and fetching ---------------------------------------------------------
# seokit.fetch is shared by every skill and copied in unchanged, so the extra care this skill
# needs (one bad line in a URL list must not stop the run) lives here as a thin layer on top.

_BAD_HOST_RE = re.compile(r"[\s\x00-\x1f\x7f]")


def safe_url(url: str) -> str:
    """Normalise a URL and make it safe to send: reject spaces or control characters in the host,
    IDNA-encode the host, percent-encode the path and query. Raises FetchError in plain words."""
    raw = (url or "").strip()
    if not raw:
        raise FetchError("Empty URL.")
    if "://" not in raw:
        raw = "https://" + raw
    try:
        p = urllib.parse.urlsplit(raw)
    except ValueError:
        raise FetchError(f"Not a web address: {url}") from None
    if p.scheme.lower() not in ("http", "https") or not p.netloc or _BAD_HOST_RE.search(p.netloc):
        raise FetchError(f"Not a web address: {url}")
    if re.search(r"[\x00-\x1f\x7f]", p.path + p.query):
        raise FetchError(f"Not a web address (it has control characters): {url}")
    try:
        host = p.hostname or ""
        if not host:
            raise ValueError
        host = host.encode("idna").decode("ascii")
        port = p.port
    except (ValueError, UnicodeError):
        raise FetchError(f"Not a web address: {url}") from None
    netloc = host + (f":{port}" if port else "")
    if p.username or p.password:
        raise FetchError(f"Web addresses with a user name or password are not fetched: {url}")
    path = urllib.parse.quote(p.path or "/", safe="/%:@!$&'()*+,;=-._~")
    query = urllib.parse.quote(p.query, safe="=&%+/:,;-._~")
    try:
        return normalize_url(urllib.parse.urlunsplit((p.scheme.lower(), netloc, path, query, "")))
    except ValueError:
        raise FetchError(f"Not a web address: {url}") from None


def _join_duplicate_headers(msg) -> None:
    """Repeated headers (two X-Robots-Tag lines) would collapse to the last one; join them."""
    if msg is None or not hasattr(msg, "get_all"):
        return
    for name in {k.lower() for k in msg.keys()}:
        vals = msg.get_all(name) or []
        if len(vals) > 1:
            del msg[name]
            msg[name] = ", ".join(v.strip() for v in vals)


class _JoinHeadersOpener:
    def __init__(self, inner):
        self.inner = inner

    def open(self, req, *args, **kwargs):
        try:
            resp = self.inner.open(req, *args, **kwargs)
        except urllib.error.HTTPError as e:
            _join_duplicate_headers(e.headers)
            raise
        _join_duplicate_headers(getattr(resp, "headers", None))
        return resp


class SafeFetcher(_Fetcher):
    """seokit's Fetcher plus: URLs are encoded before sending (redirect targets too), an address
    Python cannot send becomes a FetchError, and repeated response headers are joined."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._opener = _JoinHeadersOpener(self._opener)

    def _raw(self, url: str, method: str = "GET"):
        try:
            url = safe_url(url)
            return super()._raw(url, method)
        except (ValueError, UnicodeError, http.client.InvalidURL):
            raise FetchError(f"Not a valid web address: {url}") from None

    def get(self, url: str, check_robots: bool = True):
        try:
            return super().get(safe_url(url), check_robots)
        except (ValueError, UnicodeError, http.client.InvalidURL):
            raise FetchError(f"Not a valid web address: {url}") from None

    def allowed(self, url: str) -> bool:
        try:
            return super().allowed(safe_url(url))
        except (ValueError, UnicodeError, http.client.InvalidURL):
            raise FetchError(f"Not a valid web address: {url}") from None


# --- Search Console rows ------------------------------------------------------------------
# seokit.gsc reads clean files well. These helpers clean what it would misread: MCP output with
# a "# meta" line, TSV, keys[] arrays in either dimension order, rows with the wrong number of
# fields, and European number formats in semicolon-separated exports.

_URLISH = re.compile(r"^(?:https?://|sc-domain:)", re.I)


def looks_like_url(v) -> bool:
    return isinstance(v, str) and bool(_URLISH.match(v.strip()))


def _strip_comment_lines(text: str) -> str:
    lines = text.lstrip("\ufeff").splitlines()
    while lines and (not lines[0].strip() or lines[0].lstrip().startswith("#")):
        lines.pop(0)
    return "\n".join(lines) + "\n"


def _euro_number(v: str) -> str:
    v = v.strip()
    if re.fullmatch(r"-?[\d.]*\d(?:,\d+)?\s*%?", v):
        return v.replace(".", "").replace(",", ".")
    return v


def _clean_csv(text: str) -> tuple:
    """Return (comma CSV text, rows skipped for a wrong field count)."""
    first = text.split("\n", 1)[0]
    if "\t" in first:
        delim = "\t"
    else:
        try:
            delim = csv.Sniffer().sniff(text[:4096], delimiters=",;\t").delimiter
        except csv.Error:
            delim = ","
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    try:
        header = next(reader)
    except StopIteration:
        return text, 0
    except csv.Error as e:
        raise SkillError(f"the Search Console file could not be read as CSV ({e})") from None
    names = [h.strip().strip("\ufeff").lower() for h in header]
    numeric = {i for i, n in enumerate(names)
               if n in ("clicks", "url clicks", "impressions", "impr", "imp", "ctr", "url ctr", "position",
                        "average position", "avg. position", "pos")}
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(header)
    skipped = 0
    try:
        for row in reader:
            if not any(c.strip() for c in row):
                continue
            if len(row) != len(header):
                skipped += 1
                continue
            if delim == ";":
                row = [_euro_number(c) if i in numeric else c for i, c in enumerate(row)]
            w.writerow(row)
    except csv.Error as e:
        raise SkillError(f"the Search Console file could not be read as CSV ({e})") from None
    return out.getvalue(), skipped


def _json_rows(text: str, dims: list | None) -> list:
    """Turn MCP / API JSON into rows with named query and page fields."""
    try:
        data = json.loads(text)
    except ValueError as e:
        raise SkillError(f"the Search Console JSON could not be read ({e.msg}, line {e.lineno})") from None
    if isinstance(data, dict):
        data = data.get("rows") if "rows" in data else data.get("data", [])
    if not isinstance(data, list):
        raise SkillError("the Search Console JSON has no list of rows")
    out = []
    for item in data:
        if not isinstance(item, dict):
            raise SkillError("each Search Console row should be an object with keys, clicks and impressions")
        row = {k: v for k, v in item.items() if k != "keys"}
        keys = item.get("keys")
        if isinstance(keys, list):
            if dims:
                order = dims[: len(keys)]
            elif len(keys) == 2 and looks_like_url(keys[0]) and not looks_like_url(keys[1]):
                order = ["page", "query"]
            elif len(keys) == 1 and looks_like_url(keys[0]):
                order = ["page"]
            else:
                order = ["query", "page"][: len(keys)]
            for d, v in zip(order, keys):
                row[d] = v
        out.append(row)
    return out


def read_gsc(path: str, need: tuple = ("query",), dims: list | None = None) -> tuple:
    """Read a Search Console export or saved MCP response. Returns (rows, skipped_rows).
    Skipped rows are reported on stderr so the user knows the file had broken lines."""
    try:
        with open(path, encoding="utf-8-sig") as fh:
            text = fh.read()
    except OSError as e:
        raise SkillError(f"could not open Search Console file {path}: {e.strerror}") from None
    text = _strip_comment_lines(text)
    skipped = 0
    if text.lstrip().startswith(("[", "{")):
        payload = json.dumps(_json_rows(text, dims))
    else:
        payload, skipped = _clean_csv(text)
        if "\n" not in payload:
            payload += "\n"
    try:
        rows = _gsc.read_rows(payload, need=need)
    except _gsc.GscError as e:
        raise SkillError(f"{path}: {e}") from None
    queries = [r.get("query") for r in rows if r.get("query")]
    if queries and sum(1 for q in queries if looks_like_url(q)) > len(queries) / 2:
        raise SkillError(f"{path}: the query column holds web addresses, so query and page look swapped. "
                         "Ask the Search Console server for dimensions \"query,page\" in that order, "
                         "or pass --dims page,query")
    if skipped:
        print(f"note: skipped {skipped} broken row(s) in {path} (wrong number of fields, often an unclosed quote)",
              file=sys.stderr)
    return rows, skipped


def main_wrapper(fn) -> None:
    try:
        sys.exit(fn())
    except SkillError as e:
        die(str(e))
    except KeyboardInterrupt:
        die("stopped by user", 130)
