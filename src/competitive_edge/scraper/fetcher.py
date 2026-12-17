"""Polite HTTP fetching.

- Identifies the crawler honestly in the User-Agent.
- Obeys robots.txt (including Crawl-delay when it is longer than ours).
- Rate-limits per host (default one request every 5 seconds).
- Retries transient failures with exponential back-off.
- Never works around a block: a 401/403 or a CAPTCHA page is reported as
  `blocked` and handed to a person, not retried with a disguise.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Callable
from urllib.parse import urlparse

import httpx

from .robots import RobotsRules

USER_AGENT = "CompetitiveEdgeBot/0.1 (+https://competitiveedge.example/bot)"
RETRY_STATUSES = {429, 500, 502, 503, 504}
BLOCK_STATUSES = {401, 403}
CAPTCHA_MARKERS = ("captcha", "are you a robot", "access denied", "request unsuccessful")


class FetchError(Exception):
    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind  # robots_disallowed | blocked | not_found | http_error | network


@dataclass
class FetchResult:
    url: str  # final URL after redirects
    status: int
    text: str


class PoliteFetcher:
    def __init__(
        self,
        user_agent: str = USER_AGENT,
        min_interval: float = 5.0,
        max_attempts: int = 3,
        backoff_base: float = 10.0,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.user_agent = user_agent
        self.min_interval = min_interval
        self.max_attempts = max_attempts
        self.backoff_base = backoff_base
        self._sleep = sleep
        self._clock = clock
        self._last_request: dict[str, float] = {}
        self._robots: dict[str, RobotsRules] = {}
        self._intervals: dict[str, float] = {}
        self.pages_fetched = 0
        self.client = httpx.Client(
            headers={"User-Agent": user_agent, "Accept-Language": "en-AU"},
            follow_redirects=True,
            timeout=30,
            transport=transport,
        )

    def close(self) -> None:
        self.client.close()

    def set_interval(self, host: str, seconds: float) -> None:
        self._intervals[host] = seconds

    # -- robots.txt ---------------------------------------------------------

    @property
    def product_token(self) -> str:
        return self.user_agent.split("/", 1)[0]

    def robots_for(self, url: str) -> RobotsRules:
        parts = urlparse(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._robots:
            self._wait(parts.netloc)
            try:
                resp = self.client.get(origin + "/robots.txt")
            except httpx.HTTPError as exc:
                raise FetchError("network", f"robots.txt unreachable: {exc}") from exc
            if resp.status_code in BLOCK_STATUSES:
                rules = RobotsRules(disallow_all=True)
            elif resp.status_code >= 400:
                rules = RobotsRules()  # no robots.txt: everything allowed
            else:
                rules = RobotsRules.parse(resp.text, self.product_token)
            if rules.crawl_delay:
                host = parts.netloc
                self._intervals[host] = max(self._intervals.get(host, self.min_interval), rules.crawl_delay)
            self._robots[origin] = rules
        return self._robots[origin]

    def allowed(self, url: str) -> bool:
        return self.robots_for(url).can_fetch(url)

    # -- fetching -----------------------------------------------------------

    def _wait(self, host: str) -> None:
        interval = self._intervals.get(host, self.min_interval)
        last = self._last_request.get(host)
        if last is not None:
            remaining = interval - (self._clock() - last)
            if remaining > 0:
                self._sleep(remaining)
        self._last_request[host] = self._clock()

    def get(self, url: str) -> FetchResult:
        if not self.allowed(url):
            raise FetchError("robots_disallowed", f"robots.txt disallows {url}")
        host = urlparse(url).netloc
        last_error: FetchError | None = None
        for attempt in range(self.max_attempts):
            if attempt:
                self._sleep(self.backoff_base * 2 ** (attempt - 1))
            self._wait(host)
            try:
                resp = self.client.get(url)
            except httpx.HTTPError as exc:
                last_error = FetchError("network", str(exc))
                continue
            self.pages_fetched += 1
            if resp.status_code in BLOCK_STATUSES:
                raise FetchError("blocked", f"HTTP {resp.status_code} from {host}")
            if resp.status_code in (404, 410):
                raise FetchError("not_found", f"HTTP {resp.status_code}")
            if resp.status_code in RETRY_STATUSES:
                last_error = FetchError("http_error", f"HTTP {resp.status_code}")
                continue
            if resp.status_code >= 400:
                raise FetchError("http_error", f"HTTP {resp.status_code}")
            title = re.search(r"<title[^>]*>(.*?)</title>", resp.text[:5000], re.S | re.I)
            if title and any(m in title.group(1).lower() for m in CAPTCHA_MARKERS):
                raise FetchError("blocked", "challenge page returned")
            return FetchResult(url=str(resp.url), status=resp.status_code, text=resp.text)
        assert last_error is not None
        raise last_error
