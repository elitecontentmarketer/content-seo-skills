#!/usr/bin/env python3
"""robots.txt evaluation that follows RFC 9309, for one named bot at a time.

Why not urllib.robotparser: it applies the first matching rule, while RFC 9309 (and Google, Bing,
OpenAI, Anthropic and Perplexity) use the longest matching rule, with Allow winning a tie. The two
give different answers on common files, so this module implements the standard directly.

    python3 scripts/robots_eval.py --robots robots.txt --url https://example.com/blog/ --agent GPTBot
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.parse
from dataclasses import dataclass, field

_HEX = re.compile(r"%([0-9a-fA-F]{2})")


def _norm_path(path: str) -> str:
    """Percent-encode what needs it and upper-case existing escapes, so patterns and paths compare."""
    out = urllib.parse.quote(path, safe="/?=&;:@!$'()*+,-._~%")
    return _HEX.sub(lambda m: "%" + m.group(1).upper(), out)


@dataclass
class Rule:
    allow: bool
    pattern: str

    def matches(self, path: str) -> bool:
        pat = self.pattern
        anchored = pat.endswith("$")
        if anchored:
            pat = pat[:-1]
        rx = "".join(".*" if c == "*" else re.escape(c) for c in pat)
        rx = "^" + rx + ("$" if anchored else "")
        return re.match(rx, path) is not None


@dataclass
class Group:
    agents: list = field(default_factory=list)
    rules: list = field(default_factory=list)


@dataclass
class RobotsFile:
    groups: list = field(default_factory=list)
    sitemaps: list = field(default_factory=list)
    state: str = "ok"          # ok | missing | unreachable | not_text | empty
    status: int | None = None
    raw: str = ""

    # ------------------------------------------------------------------ parsing
    @classmethod
    def parse(cls, text: str, state: str = "ok", status: int | None = None) -> "RobotsFile":
        # A UTF-8 byte-order mark at the start would turn the first "User-agent" into an unknown
        # key and silently drop every rule. Google ignores the mark, so it is stripped here.
        text = (text or "").lstrip("\ufeff")
        rf = cls(state=state, status=status, raw=text)
        current: Group | None = None
        last_was_agent = False
        for line in text.splitlines():
            line = line.split("#", 1)[0].strip()
            if not line or ":" not in line:
                continue
            key, value = line.split(":", 1)
            key, value = key.strip().lower(), value.strip()
            if key in ("user-agent", "useragent", "user agent"):
                if current is None or not last_was_agent:
                    current = Group()
                    rf.groups.append(current)
                current.agents.append(value.lower())
                last_was_agent = True
                continue
            last_was_agent = False
            if key == "sitemap":
                rf.sitemaps.append(value)
            elif key in ("allow", "disallow") and current is not None:
                if value == "":
                    continue  # an empty Disallow means "allow everything"; it adds no rule
                current.rules.append(Rule(allow=(key == "allow"), pattern=_norm_path(value)))
        if state == "ok" and not rf.groups and not text.strip():
            rf.state = "empty"
        return rf

    # ------------------------------------------------------------------ evaluation
    def groups_for(self, token: str) -> tuple:
        """(groups, matched_group) where matched_group is the bot token, '*' or '' (no group)."""
        t = token.lower()
        named = [g for g in self.groups if t in g.agents]
        if named:
            return named, token
        star = [g for g in self.groups if "*" in g.agents]
        if star:
            return star, "*"
        return [], ""

    def rules_for(self, token: str) -> tuple:
        """(rules, matched_group) where matched_group is the bot token, '*' or '' (no group)."""
        groups, matched = self.groups_for(token)
        return [r for g in groups for r in g.rules], matched

    def group_label(self, token: str) -> str:
        """The User-agent line(s) of the group that applies to this bot, so bots that share one
        robots.txt group can be reported as one item."""
        groups, _ = self.groups_for(token)
        return " / ".join(", ".join(g.agents) for g in groups)

    def evaluate(self, token: str, url: str) -> dict:
        """Return {allowed, rule, group}. Longest match wins; Allow wins a tie (RFC 9309 2.2.2)."""
        p = urllib.parse.urlsplit(url)
        path = _norm_path((p.path or "/") + (("?" + p.query) if p.query else ""))
        if path == "/robots.txt":
            return {"allowed": True, "rule": None, "group": ""}
        rules, group = self.rules_for(token)
        best: Rule | None = None
        for r in rules:
            if not r.matches(path):
                continue
            if best is None or len(r.pattern) > len(best.pattern) or (
                    len(r.pattern) == len(best.pattern) and r.allow and not best.allow):
                best = r
        if best is None:
            return {"allowed": True, "rule": None, "group": group}
        return {"allowed": best.allow, "rule": ("Allow: " if best.allow else "Disallow: ") + best.pattern,
                "group": group}

    def allowed(self, token: str, url: str) -> bool:
        return self.evaluate(token, url)["allowed"]

    def blanket_disallow(self, token: str = "*") -> bool:
        """True when the bot's group carries Disallow: / and the home page is blocked."""
        rules, group = self.rules_for(token)
        if not group or (token == "*" and group != "*"):
            return False
        return any(not r.allow and r.pattern in ("/", "/*") for r in rules) and \
            not self.evaluate(token, "https://x.invalid/")["allowed"]


def load_robots(fetcher, site_url: str) -> RobotsFile:
    """Fetch /robots.txt through a seokit Fetcher. A missing, broken or non-text file means 'allow'
    for every check here; the state field records which case it was so the report can say so."""
    from seokit import FetchError  # local import keeps --help working without the package path
    p = urllib.parse.urlsplit(site_url)
    url = f"{p.scheme}://{p.netloc}/robots.txt"
    try:
        r = fetcher.get(url, check_robots=False)
    except FetchError:
        return RobotsFile(state="unreachable")
    if r.status in (404, 410) or 400 <= r.status < 500:
        return RobotsFile(state="missing", status=r.status)
    if r.status >= 500:
        return RobotsFile(state="unreachable", status=r.status)
    ctype = r.content_type
    body = r.text()
    if ctype and not ctype.startswith("text/") or body.lstrip().lower().startswith(("<!doctype", "<html")):
        return RobotsFile(state="not_text", status=r.status)
    return RobotsFile.parse(body, status=r.status)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Test one URL against a robots.txt file for one bot (RFC 9309 rules).")
    ap.add_argument("--robots", required=True, help="path to a saved robots.txt")
    ap.add_argument("--url", required=True, help="URL to test")
    ap.add_argument("--agent", required=True, help="bot token, for example GPTBot or OAI-SearchBot")
    a = ap.parse_args(argv)
    try:
        with open(a.robots, encoding="utf-8", errors="replace") as fh:
            rf = RobotsFile.parse(fh.read())
    except OSError as e:
        print(f"Could not open {a.robots}: {e.strerror}", file=sys.stderr)
        return 2
    print(json.dumps(rf.evaluate(a.agent, a.url)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
