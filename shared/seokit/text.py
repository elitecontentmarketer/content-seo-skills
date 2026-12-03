"""Small text helpers shared by skills: tokenising, stop words, n-grams, readability basics."""
from __future__ import annotations

import re
from collections import Counter

STOPWORDS = set("""a about above after again against all am an and any are aren't as at be because been before being
below between both but by can can't cannot could couldn't did didn't do does doesn't doing don't down during each
few for from further had hadn't has hasn't have haven't having he he'd he'll he's her here here's hers herself him
himself his how how's i i'd i'll i'm i've if in into is isn't it it's its itself let's me more most mustn't my myself
no nor not of off on once only or other ought our ours ourselves out over own same shan't she she'd she'll she's
should shouldn't so some such than that that's the their theirs them themselves then there there's these they
they'd they'll they're they've this those through to too under until up very was wasn't we we'd we'll we're we've
were weren't what what's when when's where where's which while who who's whom why why's will with won't would
wouldn't you you'd you'll you're you've your yours yourself yourselves""".split())

WORD_RE = re.compile(r"[a-z0-9]+(?:['’][a-z]+)?(?:-[a-z0-9]+)*", re.I)


def words(text: str) -> list:
    return [w.lower().replace("’", "'") for w in WORD_RE.findall(text or "")]


def content_words(text: str) -> list:
    return [w for w in words(text) if w not in STOPWORDS and not w.isdigit()]


def ngrams(tokens: list, n: int) -> list:
    return [" ".join(tokens[i:i + n]) for i in range(len(tokens) - n + 1)]


def top_terms(text: str, n: int = 1, limit: int = 20, drop_stop: bool = True) -> list:
    toks = words(text)
    grams = ngrams(toks, n)
    if drop_stop:
        grams = [g for g in grams if g.split()[0] not in STOPWORDS and g.split()[-1] not in STOPWORDS]
    return Counter(grams).most_common(limit)


def contains_phrase(haystack: str, phrase: str) -> bool:
    """Whole-word, case-insensitive phrase match with flexible whitespace and hyphens."""
    toks = words(phrase)
    if not toks:
        return False
    pattern = r"\b" + r"[\s\-]+".join(re.escape(t) for t in toks) + r"\b"
    return re.search(pattern, haystack or "", re.I) is not None


def token_coverage(haystack: str, phrase: str) -> float:
    """Share of the phrase's content words that appear anywhere in haystack (0..1)."""
    need = set(content_words(phrase)) or set(words(phrase))
    if not need:
        return 0.0
    have = set(words(haystack))
    return len(need & have) / len(need)


def sentences(text: str) -> list:
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"“(])", (text or "").strip())
    return [p for p in parts if p.strip()]


def syllables(word: str) -> int:
    w = word.lower().strip("'")
    if len(w) <= 3:
        return 1
    w = re.sub(r"(?:[^laeiouy]es|ed|[^laeiouy]e)$", "", w)
    w = re.sub(r"^y", "", w)
    return max(1, len(re.findall(r"[aeiouy]{1,2}", w)))


def flesch_reading_ease(text: str) -> float:
    ws = words(text)
    ss = sentences(text) or [text]
    if not ws:
        return 0.0
    syl = sum(syllables(w) for w in ws)
    return round(206.835 - 1.015 * (len(ws) / len(ss)) - 84.6 * (syl / len(ws)), 1)
