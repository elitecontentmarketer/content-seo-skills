"""Helpers for the keyword-density skill that seokit.text does not have yet.

- a light English stemmer (plural, -es, -ies -> y, -ing, -ed) so "crm tools" matches "CRM tool";
- hyphen splitting, so "on-page" matches "on page";
- find_phrase(): whole-word, non-overlapping phrase hits, labelled "exact" or "variant";
- URL normalising for matching Search Console rows to crawled pages;
- shingles and Jaccard similarity for the cross-page checks;
- a light pass that collects footer and hidden-element text for the keyword-list check.

If a second skill needs any of this, promote it to shared/seokit.
"""
from __future__ import annotations

import csv
import io
import json
import math
import re
import sys
import unicodedata
import urllib.parse
from html.parser import HTMLParser

from seokit import text as sktext

STOPWORDS = sktext.STOPWORDS
# Scripts written without spaces between words (Chinese, Japanese kana and kanji) count one
# character as one word, the usual approximation for those languages. Everything else is a run of
# Unicode letters and digits, so "Café" and "Zürich" stay whole words.
_CJK = "\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
TOKEN_RE = re.compile(rf"[{_CJK}]|[^\W_{_CJK}]+(?:['’][^\W_{_CJK}]+)?")
# Never stemmed: English words whose trailing -s or -ing is not a plural or verb ending, and words
# the stemmer would merge with an unrelated word ("canvas" and the tool "Canva").
NO_STEM = {"news", "marketing", "series", "species", "canvas", "means", "physics", "politics",
           "economics", "ethics", "always", "perhaps", "lens", "atlas", "alias", "bias", "thus"}
SEPARATORS = re.compile(r"\s+[|\-–—:·]\s+")
TRACKING = re.compile(r"^(utm_|gclid$|fbclid$|msclkid$|mc_|ref$|_ga$|yclid$)", re.I)
FRAMING = ("Google has no keyword density target. Density is shown only as a smoke alarm for "
           "repetition, never as a goal, and a low density is never a problem on its own.")


class KdError(Exception):
    """An expected failure with a one-line plain explanation."""


def fail(msg: str, code: int = 2) -> None:
    print(msg, file=sys.stderr)
    sys.exit(code)


def warn(msg: str) -> None:
    print("Note: " + msg, file=sys.stderr)


def run(main) -> None:
    """Run a script's main(), turning expected failures into one plain stderr line."""
    from seokit import FetchError, GscError
    try:
        sys.exit(main() or 0)
    except (KdError, FetchError, GscError) as e:
        fail(str(e))
    except KeyboardInterrupt:
        fail("Stopped.", 130)
    except BrokenPipeError:
        sys.exit(0)


def load_json(path: str, what: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except OSError as e:
        raise KdError(f"Could not open {what} file {path}: {e.strerror}") from None
    except ValueError:
        raise KdError(f"{path} is not valid JSON. Re-run the step that makes the {what} file.") from None
    if not isinstance(data, dict):
        raise KdError(f"{path} does not look like a {what} file. Re-run the step that makes it.")
    return data


def records_with_url(items, what: str) -> list:
    """Records that are objects with a "url"; the rest are dropped with one note, so a hand-edited
    file does not stop the run."""
    items = items if isinstance(items, list) else []
    good = [x for x in items if isinstance(x, dict) and isinstance(x.get("url"), str) and x["url"].strip()]
    if len(good) < len(items):
        warn(f"skipped {len(items) - len(good)} {what} record(s) with no URL.")
    return good


def dump_json(data, path: str | None) -> None:
    text = json.dumps(data, indent=2, ensure_ascii=False, sort_keys=False)
    if path:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
    else:
        sys.stdout.write(text + "\n")


# --- Search Console files ------------------------------------------------------
# These fixes belong in shared/seokit/gsc.py; until they land there, every script in this skill
# reads Search Console files through read_gsc() so a re-saved or European-locale export works.

GSC_INT = {"clicks", "impressions"}
GSC_NUM = GSC_INT | {"ctr", "position"}
THOUSANDS_DOT = re.compile(r"^-?\d{1,3}(\.\d{3})+$")
DECIMAL_COMMA = re.compile(r"^-?\d+,\d{1,2}$")
NOT_UTF8 = ("The Search Console file is not UTF-8 text. Re-export it from Search Console, or save it "
            "as CSV UTF-8.")


def decode_export(raw: bytes) -> str:
    """Text of an export: UTF-16 (Excel "Unicode Text"), UTF-8, or Windows-1252 with a note."""
    from seokit import GscError
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return raw.decode("utf-16")
        except UnicodeDecodeError:
            raise GscError(NOT_UTF8) from None
    if raw[:4096].count(b"\x00") > len(raw[:4096]) // 4:     # UTF-16 without a byte-order mark
        for enc in ("utf-16-le", "utf-16-be"):
            try:
                text = raw.decode(enc)
            except UnicodeDecodeError:
                continue
            if "\x00" not in text:
                return text
        raise GscError(NOT_UTF8)
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    try:
        text = raw.decode("cp1252")
    except UnicodeDecodeError:
        raise GscError(NOT_UTF8) from None
    warn("the Search Console file is not UTF-8 (probably re-saved in Excel); read it as Windows-1252. "
         "If query text looks wrong, re-export it as CSV UTF-8.")
    return text


def gsc_number(v: str, col: str, delimiter: str) -> str:
    """One numeric cell as a plain number string. A ';'-separated file uses the European style
    ("1.200" = 1200, "4,5" = 4.5); otherwise ',' is a thousands separator except in a decimal-comma
    CTR or position ("4,5%"). Values that are not finite numbers, or are negative, stop the run."""
    from seokit import GscError
    x = (v or "").strip().replace("\u00a0", "").replace(" ", "")
    if not x:
        return ""
    pct = x.endswith("%")
    body = x.rstrip("%")
    if delimiter == ";" or (col not in GSC_INT and DECIMAL_COMMA.match(body)):
        if "," in body:
            body = body.replace(".", "").replace(",", ".")
        elif col in GSC_INT and THOUSANDS_DOT.match(body):
            body = body.replace(".", "")
    else:
        body = body.replace(",", "")
    try:
        num = float(body)
    except ValueError:
        raise GscError(f"Column {col} has a value that is not a number: {v!r}") from None
    if not math.isfinite(num):
        raise GscError(f"Column {col} has a value that is not a usable number: {v!r}. Re-export the file.")
    if num < 0:
        raise GscError(f"Column {col} has a negative value: {v!r}. Search Console numbers are never negative.")
    return repr(num) + ("%" if pct else "")


def read_gsc(path: str, need: tuple = ()) -> list:
    """seokit.read_rows() with encoding detection, locale-aware numbers and number checks."""
    from seokit import GscError, read_rows
    from seokit.gsc import _canon
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as e:
        raise GscError(f"Could not open {path}: {e.strerror}") from None
    text = decode_export(raw)
    if text.lstrip().startswith(("[", "{")):
        rows = read_rows(text if "\n" in text else text + "\n", need=need)
        for r in rows:
            for c in GSC_NUM & set(r):
                if not isinstance(r[c], (int, float)) or not math.isfinite(r[c]) or r[c] < 0:
                    raise GscError(f"Column {c} has a value that is not a usable number: {r[c]!r}.")
        return rows
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
        delim = dialect.delimiter
    except csv.Error:
        dialect, delim = csv.excel, ","
    reader = csv.reader(io.StringIO(text), dialect)
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    cols = None
    for raw_row in reader:
        if cols is None:
            cols = [_canon(h) for h in raw_row]
            w.writerow(raw_row)
            continue
        if not any(c.strip() for c in raw_row):
            continue
        w.writerow([gsc_number(v, c, delim) if c in GSC_NUM else v for c, v in zip(cols, raw_row)])
    clean = out.getvalue()
    return read_rows(clean if "\n" in clean else clean + "\n", need=need)


# --- tokens and stems --------------------------------------------------------

def nfkc(text: str) -> str:
    """Unicode NFKC form: combines accents written as two characters, unfolds ligatures and
    full-width letters, so the same word is always spelled the same way."""
    return unicodedata.normalize("NFKC", text or "")


def fold(word: str) -> str:
    """Accents removed, for matching only ("café" -> "cafe"). Counts keep the original spelling."""
    d = unicodedata.normalize("NFKD", word)
    return "".join(ch for ch in d if not unicodedata.combining(ch))


def tokenize(text: str) -> list:
    """Lowercase whole words in any alphabet; hyphenated words split ("on-page" -> on, page);
    curly apostrophes made straight; one word per character in Chinese and Japanese."""
    return [t.lower().replace("’", "'") for t in TOKEN_RE.findall(nfkc(text))]


def token_spans(text: str) -> list:
    """(start, end) character offsets of each token in nfkc(text), same order as tokenize()."""
    return [(m.start(), m.end()) for m in TOKEN_RE.finditer(nfkc(text))]


_CJK_CHAR = re.compile(rf"^[{_CJK}]$")


def join_tokens(tokens) -> str:
    """Tokens back into a phrase: spaces between words, none between Chinese or Japanese characters."""
    out = ""
    prev_cjk = False
    for t in tokens:
        cjk = bool(_CJK_CHAR.match(t))
        if out and not (cjk and prev_cjk):
            out += " "
        out += t
        prev_cjk = cjk
    return out


def non_ascii_share(tokens: list) -> float:
    """Share of words that use letters outside plain English a-z (a rough sign of another language)."""
    if not tokens:
        return 0.0
    return sum(1 for t in tokens if not t.isascii()) / len(tokens)


def _undouble(w: str) -> str:
    if len(w) >= 3 and w[-1] == w[-2] and w[-1] not in "lsz" and w[-1] not in "aeiou":
        return w[:-1]
    return w


def stem(w: str) -> str:
    """Very light suffix stripping. Deliberately conservative: it only has to make plurals and simple
    verb forms meet, and must never merge unrelated words ("seo" and "seoul" stay apart)."""
    w = fold(w.lower())
    if w.endswith("'s"):
        w = w[:-2]
    if len(w) <= 3 or w.isdigit() or w in NO_STEM or not w.isascii():
        return w
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    if w.endswith("sses"):
        return w[:-2]
    if w.endswith("che"):
        # "cache"/"caches" and "beach"/"beaches" must meet: drop the e of -che, so both forms of
        # every -ch/-che word end in -ch
        return w[:-1]
    if w.endswith("es") and re.search(r"(ss|x|z|ch|sh)es$", w):
        return w[:-2]
    if w.endswith("s") and not w.endswith(("ss", "us", "is", "ous")):
        return w[:-1]
    if w.endswith("ing") and len(w) > 5:
        return _undouble(w[:-3])
    if w.endswith("ed") and len(w) > 4 and not w.endswith("eed"):
        return _undouble(w[:-2])
    return w


def stems(tokens: list) -> list:
    return [stem(t) for t in tokens]


def content_tokens(tokens: list) -> list:
    return [t for t in tokens if t not in STOPWORDS]


def content_stems(text_or_tokens) -> list:
    toks = tokenize(text_or_tokens) if isinstance(text_or_tokens, str) else text_or_tokens
    return [stem(t) for t in toks if t not in STOPWORDS]


def stem_key(query: str) -> tuple:
    """Order-insensitive key for a query: sorted set of its content-word stems."""
    s = set(content_stems(query)) or set(stems(tokenize(query)))
    return tuple(sorted(s))


# --- phrase finding -----------------------------------------------------------

def named_share(texts: list, query) -> float:
    """Share of exact hits of `query` in `texts` written with every word capitalised ("Core Web
    Vitals", "Google Search Console"). A product or proper name repeated is not keyword stuffing."""
    q = tokenize(query) if isinstance(query, str) else list(query)
    total = named = 0
    for t in texts:
        raw = TOKEN_RE.findall(nfkc(t))
        low = [w.lower().replace("’", "'") for w in raw]
        for a, b, kind in find_phrase(low, q):
            if kind != "exact":
                continue
            total += 1
            words = [w for w, lw in zip(raw[a:b], low[a:b]) if lw not in STOPWORDS] or raw[a:b]
            if all(w[:1].isupper() or w.isupper() for w in words):
                named += 1
    return named / total if total else 0.0


def find_phrase(tokens: list, query) -> list:
    """Non-overlapping hits of `query` in `tokens`, left to right.

    Returns [(start, end, kind)] where kind is "exact" (same words, same order) or "variant"
    (the same content-word stems, any order, within a window of query length + 1 words; accents
    ignored; or the query written as one word or split in two: "warm up" = "warmup").
    """
    q = tokenize(query) if isinstance(query, str) else list(query)
    n = len(q)
    if not n or not tokens:
        return []
    joined = stem("".join(q))
    need = {}
    for s in (content_stems(q) or stems(q)):
        need[s] = need.get(s, 0) + 1
    tstems = [stem(t) for t in tokens]
    window = n + 1
    hits = []
    i = 0
    L = len(tokens)
    while i < L:
        if tokens[i:i + n] == q:
            hits.append((i, i + n, "exact"))
            i += n
            continue
        if n >= 2 and tstems[i] == joined:
            hits.append((i, i + 1, "variant"))
            i += 1
            continue
        if n == 1 and i + 1 < L and stem(tokens[i] + tokens[i + 1]) == joined:
            hits.append((i, i + 2, "variant"))
            i += 2
            continue
        if tstems[i] in need:
            left = dict(need)
            end = None
            for j in range(i, min(L, i + window)):
                s = tstems[j]
                if left.get(s, 0) > 0:
                    left[s] -= 1
                    if not any(left.values()):
                        end = j + 1
                        break
            if end is not None:
                hits.append((i, end, "variant"))
                i = end
                continue
        i += 1
    return hits


def coverage(haystack_stems, query: str) -> float:
    """Share of the query's content-word stems found anywhere in haystack_stems (a set or list)."""
    need = set(content_stems(query)) or set(stems(tokenize(query)))
    if not need:
        return 0.0
    have = set(haystack_stems)
    return len(need & have) / len(need)


def match_place(text: str, query: str, min_cover: float | None = None):
    """'exact' | 'variant' | 'coverage' | None for one short field such as a title or H1."""
    toks = tokenize(text)
    hits = find_phrase(toks, query)
    if any(k == "exact" for _, _, k in hits):
        return "exact"
    if hits:
        return "variant"
    if min_cover is not None and coverage(stems(toks), query) >= min_cover:
        return "coverage"
    return None


# --- similarity ---------------------------------------------------------------

def jaccard(a, b) -> float:
    a, b = set(a), set(b)
    if not a and not b:
        return 0.0
    return len(a & b) / len(a | b)


def shingles(tokens: list, k: int = 5) -> set:
    if len(tokens) < k:
        return {" ".join(tokens)} if tokens else set()
    return {" ".join(tokens[i:i + k]) for i in range(len(tokens) - k + 1)}


# --- URLs and site names --------------------------------------------------------

def norm_url(url: str) -> str:
    """Key for matching: no scheme, lowercase host without www., no tracking params, no fragment,
    no trailing slash."""
    u = (url or "").strip()
    if "://" not in u:
        u = "https://" + u
    p = urllib.parse.urlsplit(u)
    host = p.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    if host.endswith(":443") or host.endswith(":80"):
        host = host.rsplit(":", 1)[0]
    q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=True) if not TRACKING.match(k)]
    # "/caf%C3%A9" and "/café" are the same page: decode, then encode one way
    path = urllib.parse.quote(urllib.parse.unquote(p.path or "/"), safe="/:@!$&'()*+,;=-._~") or "/"
    if len(path) > 1:
        path = path.rstrip("/")
    query = urllib.parse.urlencode(sorted(q))
    return host + path + ("?" + query if query else "")


def detect_site_names(titles: list) -> list:
    """Title parts that repeat across many pages ("Best CRM | Acme" -> "Acme")."""
    titles = [t for t in titles if t]
    if len(titles) < 2:
        return []
    counts = {}
    for t in titles:
        parts = SEPARATORS.split(t)
        if len(parts) < 2:
            continue
        for part in {parts[0].strip(), parts[-1].strip()}:
            counts[part.lower()] = counts.get(part.lower(), 0) + 1
    floor = max(2, int(0.5 * len(titles) + 0.999))
    return sorted(p for p, c in counts.items() if c >= floor and p)


def strip_site_name(title: str, site_names: list) -> str:
    parts = [p.strip() for p in SEPARATORS.split(title or "") if p.strip()]
    kept = [p for p in parts if p.lower() not in site_names]
    return " - ".join(kept) if kept else (title or "").strip()


def guess_query(h1s: list, title: str, site_names: list, body_text: str = "") -> str:
    """The 'guessed target' when Search Console has nothing: H1 without the site name, else the
    title before its first separator. A headline longer than four content words is not a search
    query, so when body text is given the guess narrows to the 2-4 word phrase from that headline
    the page repeats most (3 or more times); if none repeats, the headline is kept."""
    head = ""
    for h in h1s or []:
        g = strip_site_name(h, site_names)
        if tokenize(g):
            head = g
            break
    if not head:
        t = strip_site_name(title or "", site_names)
        head = (SEPARATORS.split(t)[0] if t else "").strip()
    return key_phrase(head, body_text) if body_text else head


def key_phrase(headline: str, body_text: str, min_hits: int = 3) -> str:
    """The 2-4 word run from a headline that the body repeats most, or the headline itself."""
    words = tokenize(headline)
    if len(content_tokens(words)) <= 4:
        return headline
    body = tokenize(body_text)
    if not body:
        return headline
    grams = {}
    for i in range(len(body) - 1):
        for n in (2, 3, 4):
            if i + n <= len(body):
                g = tuple(body[i:i + n])
                grams[g] = grams.get(g, 0) + 1
    for n in (4, 3, 2):
        best, best_count = None, 0
        for i in range(len(words) - n + 1):
            g = tuple(words[i:i + n])
            if g[0] in STOPWORDS or g[-1] in STOPWORDS or all(w.isdigit() for w in g):
                continue
            c = grams.get(g, 0)
            if c > best_count:
                best, best_count = g, c
        if best and best_count >= min_hits:
            return join_tokens(best)
    return headline


# --- footer and hidden text, for the keyword-list check -------------------------

HIDDEN_STYLE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.I)
VOID = {"br", "img", "meta", "link", "input", "hr", "source", "area", "base", "col", "embed", "wbr", "track"}


class _HiddenParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []        # (tag, opens_capture)
        self.capture = 0
        self.skip = 0
        self.buf = []
        self.link_buf = []     # text inside <a> within the captured block
        self.in_link = 0
        self.blocks = []
        self.link_share = []   # share of each block's text that is link text (navigation, tag lists)

    def handle_starttag(self, tag, attrs):
        if tag in VOID:
            return
        a = {k.lower(): (v or "") for k, v in attrs}
        opens = tag == "footer" or "hidden" in a or a.get("aria-hidden", "").lower() == "true" \
            or bool(HIDDEN_STYLE.search(a.get("style", "")))
        if tag in ("script", "style", "noscript", "template", "svg"):
            self.skip += 1
        if opens:
            if self.capture == 0:
                self.buf, self.link_buf = [], []
            self.capture += 1
        if tag == "a":
            self.in_link += 1
        self.stack.append((tag, opens))

    def handle_endtag(self, tag):
        if not any(t == tag for t, _ in self.stack):
            return
        while self.stack:
            t, opens = self.stack.pop()
            if t in ("script", "style", "noscript", "template", "svg"):
                self.skip = max(0, self.skip - 1)
            if t == "a":
                self.in_link = max(0, self.in_link - 1)
            if opens:
                self.capture -= 1
                if self.capture == 0:
                    text = re.sub(r"\s+", " ", "".join(self.buf)).strip()
                    if text:
                        self.blocks.append(text)
                        linked = len(re.sub(r"\s+", "", "".join(self.link_buf)))
                        self.link_share.append(linked / max(1, len(re.sub(r"\s+", "", text))))
            if t == tag:
                break

    def handle_data(self, data):
        if self.capture and not self.skip:
            self.buf.append(data)
            if self.in_link:
                self.link_buf.append(data)

    def handle_startendtag(self, tag, attrs):
        pass


def hidden_blocks(html: str) -> list:
    """Text of <footer> and hidden elements (hidden attribute, aria-hidden, inline display:none or
    visibility:hidden). Stylesheet and script rules are not evaluated, so text hidden that way is
    not seen."""
    return [b for b, _ in hidden_blocks_with_links(html)]


def hidden_blocks_with_links(html: str) -> list:
    """Like hidden_blocks(), as (text, link_share) pairs. A block whose text is mostly link text is
    navigation or a tag/category list, not copy written to rank."""
    p = _HiddenParser()
    try:
        p.feed(html or "")
        p.close()
    except Exception:
        pass
    return list(zip(p.blocks, p.link_share))


# --- comment sections ------------------------------------------------------------

COMMENT_IDS = {"comments", "respond", "disqus_thread", "comment-section", "comments-section"}
COMMENT_CLASSES = {"comment-list", "commentlist", "comments-area", "comments", "entry-comments",
                   "post-comments", "comment-respond", "comments-section", "comment-section", "wp-block-comments"}


class _RegionParser(HTMLParser):
    """Finds the character ranges of reader-comment sections (WordPress, Genesis, Disqus markup)."""

    def __init__(self, html: str):
        super().__init__(convert_charrefs=True)
        self.line_starts = [0]
        for m in re.finditer("\n", html):
            self.line_starts.append(m.end())
        self.html = html
        self.stack = []
        self.open_at = None   # (depth, offset, kind)
        self.ranges = []      # (start, end, kind) with kind "comments" or "hidden"

    def _offset(self):
        line, col = self.getpos()
        return self.line_starts[line - 1] + col

    def handle_starttag(self, tag, attrs):
        if tag in VOID:
            return
        self.stack.append(tag)
        if self.open_at is not None or tag in ("html", "body", "main"):
            return
        a = {k.lower(): (v or "") for k, v in attrs}
        classes = set(a.get("class", "").lower().split())
        if a.get("id", "").lower() in COMMENT_IDS or classes & COMMENT_CLASSES:
            self.open_at = (len(self.stack), self._offset(), "comments")
        elif "hidden" in a or HIDDEN_STYLE.search(a.get("style", "")):
            self.open_at = (len(self.stack), self._offset(), "hidden")
        elif tag == "pre":
            self.open_at = (len(self.stack), self._offset(), "code")

    def handle_endtag(self, tag):
        if tag not in self.stack:
            return
        while self.stack:
            depth = len(self.stack)
            t = self.stack.pop()
            if self.open_at is not None and depth == self.open_at[0]:
                start = self.open_at[1]
                here = self._offset()
                close = self.html.find(">", here)
                self.ranges.append((start, close + 1 if close >= 0 else here, self.open_at[2]))
                self.open_at = None
            if t == tag:
                break

    def handle_startendtag(self, tag, attrs):
        pass


def strip_unread_sections(html: str):
    """(html, comment sections removed, hidden elements removed). Code blocks (<pre>) are removed
    too: code is not prose, and its commas and slashes look like keyword lists.

    Reader comments are other people's words, so they should not count toward a page's own keyword
    use. Elements with the `hidden` attribute or inline display:none are not shown to readers (for
    example tooltip text tucked inside an H1). The footer/hidden keyword-list check reads the
    original HTML separately, so hidden text is still checked there."""
    if not html:
        return html, 0, 0
    p = _RegionParser(html)
    try:
        p.feed(html)
        p.close()
    except Exception:
        return html, 0, 0
    if p.open_at is not None and p.open_at[2] == "comments":   # unclosed section: cut to the end
        p.ranges.append((p.open_at[1], len(html), "comments"))
    if not p.ranges:
        return html, 0, 0
    out, last = [], 0
    for a, b, _ in sorted(p.ranges):
        if a < last:
            continue
        out.append(html[last:a])
        last = b
    out.append(html[last:])
    kinds = [k for _, _, k in p.ranges]
    return "".join(out), kinds.count("comments"), kinds.count("hidden") + kinds.count("code")


def strip_comment_sections(html: str):
    """(html without reader-comment and hidden sections, number of comment sections removed)."""
    out, comments, _ = strip_unread_sections(html)
    return out, comments


# --- keyword-list detection ------------------------------------------------------

LIST_SPLIT = re.compile(r"\s*[,;|·]\s*|\s+/\s+")
URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.I)
SHORT_SHARE = 0.8


def list_segments(text: str) -> list:
    """Items of a comma/semicolon/pipe separated run. Web addresses are removed first, and a slash
    splits only when spaced (" / "), so "and/or" and URL paths are not read as list items."""
    text = URL_RE.sub(" ", text or "")
    return [s.strip() for s in LIST_SPLIT.split(text) if s.strip() and tokenize(s)]


def is_keyword_list(text: str, min_segments: int = 8, max_avg_words: float = 4.0):
    """Segments if the text is a long run of short separated items, else [].

    At least `min_segments` items must be short (max_avg_words words or fewer) and short items
    must make up 80% of the run, so an ordinary sentence with a few commas in it does not count."""
    segs = list_segments(text)
    if len(segs) < min_segments:
        return []
    short = [s for s in segs if len(tokenize(s)) <= max_avg_words]
    if len(short) < min_segments or len(short) / len(segs) < SHORT_SHARE:
        return []
    return segs


def looks_like_term_block(segs: list, query: str = "") -> bool:
    """A list of place names or of one repeated term: the shape Google's spam policy uses as its
    keyword-stuffing example. Ordinary feature lists do not match."""
    if not segs:
        return False
    title_case = sum(1 for s in segs if 1 <= len(s.split()) <= 3 and all(w[:1].isupper() for w in s.split()))
    if title_case / len(segs) >= 0.8:
        return True
    counts = {}
    for s in segs:
        for st in set(content_stems(s)):
            counts[st] = counts.get(st, 0) + 1
    if counts and max(counts.values()) / len(segs) >= 0.5:
        return True
    if query:
        q = set(content_stems(query))
        if q and sum(1 for s in segs if q & set(content_stems(s))) / len(segs) >= 0.5:
            return True
    return False
