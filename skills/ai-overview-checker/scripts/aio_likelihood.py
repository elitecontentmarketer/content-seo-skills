#!/usr/bin/env python3
"""Score search queries for how LIKELY they are to show an AI Overview, from wording and length.

The score (0-100) is a ranking aid, not a probability. Buckets: High >= 60, Medium 30-59, Low < 30
(rules of thumb); any question-form query is at least Medium. Topic nudges are weak and normally assigned by the agent via --topics.

    python3 aio_likelihood.py --queries keywords.txt [--topics topic_overrides.json] [--out scores.json]
    echo "how to write a content brief" | python3 aio_likelihood.py --queries -
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from aio_common import AioError, read_text, run, write_json  # noqa: E402
from seokit import text as tx  # noqa: E402

DATA = os.path.join(HERE, "data")


def _load(name: str) -> dict:
    with open(os.path.join(DATA, name), encoding="utf-8") as fh:
        return json.load(fh)


TABLE = _load("interrogatives.json")
TOPICS = _load("topic_nudges.json")
INTENT = _load("intent_words.json")
HIGH = TABLE["thresholds"]["high"]
MEDIUM = TABLE["thresholds"]["medium"]

CAVEATS = [
    "Wording and length figures come from one study of trending queries (spring 2026); trending searches "
    "skew towards news and questions, so treat the buckets as a ranking, not a forecast.",
    "The score adds a first-word rate and a word-count rate, two separate figures from the same sample; "
    "questions tend to be longer, so part of the effect is counted twice. Read the score as an order, not a size.",
    "Topic effects come from a single study and are applied as weak nudges only.",
    "Search intent (informational, commercial and so on) is shown as a label; no verified study gives it a "
    "measurable effect, so it does not change the score.",
]


def _tokens(query: str) -> list:
    return tx.words(query)


def bucket_for(score: int) -> str:
    return "High" if score >= HIGH else "Medium" if score >= MEDIUM else "Low"


def intent_label(query: str) -> str:
    q = " " + " ".join(_tokens(query)) + " "
    for label in ("transactional", "commercial", "navigational"):
        if any((" " + w + " ") in q for w in INTENT[label]):
            return label
    return "informational"


def guess_topic(query: str):
    q = " " + " ".join(_tokens(query)) + " "
    for topic, kws in TOPICS["keywords"].items():
        if any((" " + k + " ") in q for k in kws):
            return topic
    return None


def score(query: str, topic: str | None = None, topic_source: str = "agent") -> dict:
    """Return {score, bucket, evidence, signals, intent, topic, topic_source, label}."""
    toks = _tokens(query)
    if not toks:
        raise AioError(f"Empty query: {query!r}")
    first = TABLE.get("aliases", {}).get(toks[0], toks[0])
    evidence, signals = [], {}
    pts = 0
    words = TABLE["words"]
    small = TABLE.get("small_sample_words", {})
    pooled = TABLE["other_question_points"]
    if first in words:
        p = words[first]["points"]
        pts += p
        signals["first_word"] = p
        evidence.append(f"starts with '{first}' (study rate {words[first]['rate']}, n={words[first]['n']})")
        question = True
    elif first in small:
        pts += pooled
        signals["first_word"] = pooled
        evidence.append(f"starts with '{first}': question form (study rate 64.7% for question-form queries; "
                        f"'{first}' alone was {small[first]['rate']} but on only {small[first]['n']} "
                        f"quer{'y' if small[first]['n'] == 1 else 'ies'}, too few to use)")
        question = True
    elif first in TABLE["other_question_words"] or query.strip().endswith("?"):
        pts += pooled
        signals["first_word"] = pooled
        evidence.append("question form (study rate 64.7% for question-form queries)")
        question = True
    else:
        question = False
    n = len(toks)
    wc = TABLE["word_count_points"][str(min(n, 6))]
    if n >= 6 and not question:
        wc = TABLE["non_question_six_plus_points"]
        evidence.append(f"{n} words, not a question (study rate 38.7% for 6+ word non-questions)")
    else:
        evidence.append(f"{n} word{'s' if n != 1 else ''}")
    pts += wc
    signals["word_count"] = wc
    topic_weak = False
    if topic:
        topic = topic.strip().lower()
        nudge = TOPICS["nudges"].get(topic)
        if nudge is None:
            evidence.append(f"topic '{topic}' has no nudge")
        else:
            pts += nudge
            signals["topic"] = nudge
            topic_weak = True
            how = "topic guessed from keywords" if topic_source == "keywords" else "topic set by judgment"
            evidence.append(f"{how}: {topic} ({'+' if nudge >= 0 else ''}{nudge}, weak)")
    s = max(0, min(100, pts))
    if question and TABLE.get("question_floor") == "medium" and s < MEDIUM:
        s = MEDIUM
        signals["question_floor"] = MEDIUM
        evidence.append("raised to Medium: question-form queries show an overview about 7 times as often as "
                        "other queries (64.7% vs 9.5%)")
    return {
        "score": s,
        "bucket": bucket_for(s),
        "label": "likely",
        "evidence": evidence,
        "signals": signals,
        "question": question,
        "words": n,
        "intent": intent_label(query),
        "topic": topic,
        "topic_source": topic_source if topic else None,
        "topic_weak": topic_weak,
    }


def score_with_topics(query: str, overrides: dict | None) -> dict:
    """Use the agent's topic if given; fall back to keyword lists only when no overrides file exists."""
    if overrides is not None:
        t = overrides.get(query.strip().lower())
        return score(query, t, "agent") if t else score(query)
    t = guess_topic(query)
    return score(query, t, "keywords") if t else score(query)


def load_topics(path: str | None):
    if not path:
        return None
    with open(path, encoding="utf-8-sig") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise AioError("The topics file must be a JSON object like {\"query\": \"health\"}.")
    return {k.strip().lower(): v for k, v in data.items() if isinstance(v, str)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--queries", required=True, help="text file with one query per line, or - for stdin")
    ap.add_argument("--topics", help="JSON object {query: topic} written by the agent")
    ap.add_argument("--out", help="output JSON file (default stdout)")
    a = ap.parse_args()
    src = read_text(a.queries)
    qs = [ln.strip() for ln in src.splitlines() if ln.strip()]
    if not qs:
        raise AioError("No queries given.")
    topics = load_topics(a.topics)
    out = [dict(query=q, **score_with_topics(q, topics)) for q in qs]
    write_json({"queries": out, "caveats": CAVEATS}, a.out)
    return 0


if __name__ == "__main__":
    run(main)
