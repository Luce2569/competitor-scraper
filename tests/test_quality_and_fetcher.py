from decimal import Decimal

import httpx
import pytest

from competitive_edge.scraper.extract import ExtractedProduct
from competitive_edge.scraper.fetcher import FetchError, PoliteFetcher
from competitive_edge.scraper.quality import check

D = Decimal


@pytest.mark.parametrize("price,sale,last,status", [
    (D("10"), None, None, "ok"),
    (None, None, None, "rejected"),
    (D("0"), None, None, "rejected"),
    (D("20"), D("0"), None, "rejected"),
    (D("10"), D("12"), None, "flagged"),
    (D("10"), None, D("25"), "flagged"),   # -60%
    (D("10"), None, D("16"), "ok"),        # -37.5%
    (D("40"), None, D("20"), "flagged"),   # +100%
])
def test_quality_check(price, sale, last, status):
    assert check(ExtractedProduct(price=price, sale_price=sale), last).status == status


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def sleep(self, secs):
        self.sleeps.append(secs)
        self.now += secs

    def __call__(self):
        return self.now


def make_fetcher(handler, clock=None, **kw):
    clock = clock or FakeClock()
    return PoliteFetcher(transport=httpx.MockTransport(handler), sleep=clock.sleep, clock=clock, **kw), clock


def test_respects_robots_and_identifies_itself():
    seen_agents = []

    def handler(request):
        seen_agents.append(request.headers["user-agent"])
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /checkout\n")
        return httpx.Response(200, text="<html>ok</html>")

    fetcher, _ = make_fetcher(handler)
    assert fetcher.get("https://shop.example.com.au/product/a").status == 200
    with pytest.raises(FetchError) as exc:
        fetcher.get("https://shop.example.com.au/checkout/cart")
    assert exc.value.kind == "robots_disallowed"
    assert all(a.startswith("CompetitiveEdgeBot") for a in seen_agents)


def test_rate_limit_and_crawl_delay():
    def handler(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nCrawl-delay: 8\n")
        return httpx.Response(200, text="ok")

    fetcher, clock = make_fetcher(handler, min_interval=5)
    fetcher.get("https://shop.example.com.au/a")
    fetcher.get("https://shop.example.com.au/b")
    assert clock.sleeps and all(s == pytest.approx(8) for s in clock.sleeps)


def test_retries_with_backoff_then_succeeds():
    calls = {"n": 0}

    def handler(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        calls["n"] += 1
        return httpx.Response(503) if calls["n"] < 3 else httpx.Response(200, text="ok")

    fetcher, clock = make_fetcher(handler, min_interval=0, backoff_base=10)
    assert fetcher.get("https://shop.example.com.au/a").text == "ok"
    assert clock.sleeps == [10, 20]


def test_block_is_not_retried():
    calls = {"n": 0}

    def handler(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        calls["n"] += 1
        return httpx.Response(403)

    fetcher, _ = make_fetcher(handler, min_interval=0)
    with pytest.raises(FetchError) as exc:
        fetcher.get("https://shop.example.com.au/a")
    assert exc.value.kind == "blocked" and calls["n"] == 1


def test_captcha_page_counts_as_block():
    def handler(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, text="<html><title>Are you a robot?</title></html>")

    fetcher, _ = make_fetcher(handler, min_interval=0)
    with pytest.raises(FetchError) as exc:
        fetcher.get("https://shop.example.com.au/a")
    assert exc.value.kind == "blocked"
