"""robots.txt parsing with wildcard support (RFC 9309).

Python's urllib.robotparser only understands `*` and `$` from 3.15 on, and real
retailers rely on them (Bonds: `Disallow: /*?*`). Following robots.txt must not
depend on the Python version, so we match rules ourselves:

- the group for our product token is used if present, otherwise the `*` group
- `*` matches any run of characters, `$` anchors the end
- the longest matching rule wins; on a tie, Allow wins
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import quote, unquote, urlparse


def _pattern(path: str) -> re.Pattern:
    anchored = path.endswith("$")
    if anchored:
        path = path[:-1]
    body = ".*".join(re.escape(part) for part in path.split("*"))
    return re.compile(body + ("$" if anchored else ""))


@dataclass
class Rule:
    allow: bool
    path: str
    regex: re.Pattern = field(repr=False)

    def matches(self, target: str) -> bool:
        return bool(self.regex.match(target))


@dataclass
class RobotsRules:
    rules: list[Rule] = field(default_factory=list)
    crawl_delay: float | None = None
    disallow_all: bool = False
    sitemaps: list[str] = field(default_factory=list)  # Sitemap: lines, which apply to every crawler

    @classmethod
    def parse(cls, text: str, product_token: str) -> RobotsRules:
        token = product_token.lower()
        groups: list[tuple[list[str], list[Rule], float | None]] = []
        agents: list[str] = []
        rules: list[Rule] = []
        delay: float | None = None
        in_rules = False
        sitemaps: list[str] = []
        for raw in text.splitlines():
            line = raw.split("#", 1)[0].strip()
            if ":" not in line:
                continue
            key, value = (s.strip() for s in line.split(":", 1))
            key = key.lower()
            if key == "sitemap":
                sitemaps.append(value)
            elif key == "user-agent":
                if in_rules:  # a new group starts
                    groups.append((agents, rules, delay))
                    agents, rules, delay, in_rules = [], [], None, False
                agents.append(value.lower())
            elif key in ("allow", "disallow"):
                in_rules = True
                if value:  # an empty Disallow means allow everything
                    norm = _normalise(value)
                    rules.append(Rule(key == "allow", norm, _pattern(norm)))
            elif key == "crawl-delay":
                in_rules = True
                try:
                    delay = float(value)
                except ValueError:
                    pass
        if agents:
            groups.append((agents, rules, delay))

        mine = [g for g in groups if any(a != "*" and a in token for a in g[0])]
        chosen = mine or [g for g in groups if "*" in g[0]]
        merged = cls(sitemaps=sitemaps)
        for _, group_rules, group_delay in chosen:
            merged.rules.extend(group_rules)
            if group_delay is not None:
                merged.crawl_delay = max(merged.crawl_delay or 0, group_delay)
        return merged

    def can_fetch(self, url: str) -> bool:
        if self.disallow_all:
            return False
        parts = urlparse(url)
        target = _normalise(parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        best: Rule | None = None
        for rule in self.rules:
            if rule.matches(target):
                longer = best is None or len(rule.path) > len(best.path)
                tie_allow = best is not None and len(rule.path) == len(best.path) and rule.allow
                if longer or tie_allow:
                    best = rule
        return best is None or best.allow


def _normalise(path: str) -> str:
    # Compare percent-encoded forms consistently, keeping robots.txt metacharacters.
    return quote(unquote(path), safe="/*$?=&%:@!,;+-._~")
