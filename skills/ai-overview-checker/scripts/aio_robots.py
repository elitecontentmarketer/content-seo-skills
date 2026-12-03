#!/usr/bin/env python3
"""Read robots.txt the way Google documents it, so the Googlebot verdict does not depend on the
Python version. Python's urllib.robotparser (before 3.12 or so) uses first-match order and ignores
'*' and '$', which gives wrong answers for common files.

Google's rules (developers.google.com/search/docs/crawling-indexing/robots/robots_txt):
- the crawler obeys the most specific user-agent group that names it ('googlebot'); groups with
  the same name are merged; with no named group it obeys '*';
- among the rules that match the path, the longest pattern wins; on a tie, allow wins;
- '*' matches any run of characters and a trailing '$' anchors the end;
- a robots.txt answered with a 4xx status means "no rules"; 5xx, 429 or no answer means Google
  cannot tell and pauses crawling, so the verdict here is unknown.

    python3 aio_robots.py --robots robots.txt --url https://example.com/blog/a/

Not normally run by hand; aio_pages.py uses it.
"""
from __future__ import annotations

import argparse
import re
import sys
import urllib.parse

GOOGLEBOT = "googlebot"


def _agent_token(value: str) -> str:
    """'Googlebot/2.1 (+http://...)' -> 'googlebot'."""
    v = (value or "").strip().lower()
    return re.split(r"[/\s]", v, maxsplit=1)[0] if v else ""


def parse(text: str) -> list:
    """Return a list of groups: {"agents": [...], "rules": [(allow: bool, pattern: str), ...]}."""
    groups, current, last_was_agent = [], None, False
    for raw in (text or "").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        key, val = line.split(":", 1)
        key, val = key.strip().lower(), val.strip()
        if key in ("user-agent", "useragent", "user agent"):
            if not last_was_agent or current is None:
                current = {"agents": [], "rules": []}
                groups.append(current)
            current["agents"].append(_agent_token(val))
            last_was_agent = True
            continue
        if key not in ("allow", "disallow", "dissallow", "disalow"):
            continue                       # sitemap, crawl-delay and the like do not end a group
        last_was_agent = False
        if current is None:
            continue                       # rules before any user-agent line apply to nobody
        current["rules"].append((key == "allow", val))
    return groups


def rules_for(groups: list, agent: str = GOOGLEBOT) -> list:
    """Merge every group naming the agent; fall back to '*' groups."""
    agent = agent.lower()
    named = [r for g in groups if agent in g["agents"] for r in g["rules"]]
    if named or any(agent in g["agents"] for g in groups):
        return named
    return [r for g in groups if "*" in g["agents"] for r in g["rules"]]


def _norm(s: str) -> str:
    """Decode percent-escapes of ordinary characters so '/caf%C3%A9' and '/café' compare equal."""
    try:
        return urllib.parse.unquote(s)
    except Exception:
        return s


def _regex(pattern: str):
    anchored = pattern.endswith("$")
    body = pattern[:-1] if anchored else pattern
    rx = ".*".join(re.escape(part) for part in body.split("*"))
    return re.compile(rx + ("$" if anchored else ""), re.S)


def _path(url: str) -> str:
    p = urllib.parse.urlsplit(url)
    return (p.path or "/") + (("?" + p.query) if p.query else "")


def can_fetch(text: str, url: str, agent: str = GOOGLEBOT) -> bool:
    """True if the agent may fetch the URL under Google's documented precedence."""
    path = _norm(_path(url))
    if path == "/robots.txt":
        return True
    best_len, best_allow = -1, True
    for allow, pattern in rules_for(parse(text), agent):
        if not pattern:
            continue                       # an empty Disallow allows everything; an empty Allow does nothing
        pat = _norm(pattern)
        if not pat.startswith(("/", "*")):
            pat = "/" + pat
        if not _regex(pat).match(path):
            continue
        n = len(pat)
        if n > best_len or (n == best_len and allow and not best_allow):
            best_len, best_allow = n, allow
    return best_allow


def verdict(status, text: str, url: str, agent: str = GOOGLEBOT):
    """Return True (allowed), False (blocked) or None (cannot tell) from a robots.txt answer.
    `status` is the HTTP status of robots.txt, or None when it could not be fetched at all."""
    if status is None or status == 429 or status >= 500:
        return None
    if 400 <= status < 500:
        return True
    if status != 200:
        return True
    return can_fetch(text, url, agent)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--robots", required=True, help="a saved robots.txt file")
    ap.add_argument("--url", required=True, help="the address to test")
    ap.add_argument("--agent", default="Googlebot")
    a = ap.parse_args()
    try:
        with open(a.robots, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError as e:
        print(f"Could not open {a.robots}: {e.strerror}", file=sys.stderr)
        return 1
    print("allowed" if can_fetch(text, a.url, a.agent) else "blocked")
    return 0


if __name__ == "__main__":
    sys.exit(main())
