"""robots.txt parsing per RFC 9309 (the rules Google follows), standard library only.

Why not urllib.robotparser: it applies the first matching rule instead of the longest one, does
not understand * and $ wildcards on older Pythons, and trips on a byte-order mark. Those give
wrong answers for common files such as "Allow: /" followed by "Disallow: /private/".
"""
from __future__ import annotations

import re
import urllib.parse


class Robots:
    def __init__(self, text: str = "", allow_all: bool = False):
        self.allow_all = allow_all
        self.groups: list = []      # [(set(agents), [(allow: bool, pattern: str)])]
        self.sitemaps: list = []
        if text:
            self._parse(text)

    def _parse(self, text: str) -> None:
        text = text.lstrip("﻿")
        agents: set = set()
        rules: list = []
        last_was_agent = False
        for raw in text.splitlines():
            line = raw.split("#", 1)[0].strip()
            if ":" not in line:
                continue
            key, val = line.split(":", 1)
            key, val = key.strip().lower(), val.strip()
            if key == "user-agent":
                if not last_was_agent and (agents or rules):
                    self.groups.append((agents, rules))
                    agents, rules = set(), []
                agents.add(val.lower())
                last_was_agent = True
            elif key in ("allow", "disallow"):
                last_was_agent = False
                if agents and (val or key == "allow"):
                    rules.append((key == "allow", val))
            elif key == "sitemap":
                if val:
                    self.sitemaps.append(val)
            else:
                last_was_agent = False if key != "crawl-delay" else last_was_agent
        if agents:
            self.groups.append((agents, rules))

    def _rules_for(self, agent: str) -> list:
        """Rules of every group whose product token matches agent (merged, per RFC 9309); else '*'."""
        token = agent.lower().split("/")[0].strip()
        matched = [r for a, r in self.groups if token in a]
        if not matched:
            matched = [r for a, r in self.groups if "*" in a]
        return [rule for rules in matched for rule in rules]

    @staticmethod
    def _match(pattern: str, path: str) -> int:
        """Length of the pattern if it matches path, else -1."""
        if not pattern:
            return -1
        regex = re.escape(pattern).replace(r"\*", ".*")
        if regex.endswith(r"\$"):
            regex = regex[:-2] + "$"
        return len(pattern) if re.match(regex, path) else -1

    def can_fetch(self, agent: str, url: str) -> bool:
        if self.allow_all:
            return True
        p = urllib.parse.urlsplit(url)
        path = urllib.parse.unquote(p.path or "/")
        if p.query:
            path += "?" + p.query
        if path == "/robots.txt":
            return True
        best_len, best_allow = -1, True
        for allow, pattern in self._rules_for(agent):
            n = self._match(urllib.parse.unquote(pattern), path)
            if n > best_len or (n == best_len and n >= 0 and allow):
                best_len, best_allow = n, allow
        return best_allow

    def site_maps(self) -> list:
        return list(self.sitemaps)

    def agents(self) -> set:
        return set().union(*[a for a, _ in self.groups]) if self.groups else set()
