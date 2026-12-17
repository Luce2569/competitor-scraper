"""Range discovery: find every product on a watched category page.

Prefers the product list the retailer publishes as structured data (a schema.org
ItemList, ignoring breadcrumbs). Falls back to links matching the retailer's
product URL pattern when a page has no such list.

A page can say it holds more products than it lists (Bonds shows 24 per page
and robots.txt forbids the `?p=2` pagination URLs). Such a range is reported as
incomplete, and the runner then never marks products removed from it, since a
product dropping off the first page is not a product leaving the range.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlparse, urlunparse

from bs4 import BeautifulSoup

from ..retailers import RetailerConfig
from .extract import _as_list, _jsonld_blocks, _types
from .fetcher import FetchError, PoliteFetcher


def canonical_url(url: str) -> str:
    """Drop query strings and fragments so the same product is not tracked twice."""
    p = urlparse(url)
    return urlunparse((p.scheme, p.netloc.lower(), p.path.rstrip("/") or "/", "", "", ""))


@dataclass
class PageListing:
    urls: list[str]
    next_url: str | None = None
    reported_total: int | None = None  # what the page says the range holds


@dataclass
class RangeListing:
    urls: list[str] = field(default_factory=list)
    reported_total: int | None = None
    pages: int = 0
    stopped_early: str | None = None  # why pagination stopped short, if it did

    @property
    def complete(self) -> bool:
        if self.stopped_early:
            return False
        return self.reported_total is None or len(self.urls) >= self.reported_total


def _item_list(soup: BeautifulSoup, page_url: str) -> tuple[list[str], int | None] | None:
    """Products from a schema.org ItemList (not a BreadcrumbList), if the page has one."""
    for node in _jsonld_blocks(soup):
        if "ItemList" not in _types(node) or "BreadcrumbList" in _types(node):
            continue
        urls = []
        for element in _as_list(node.get("itemListElement")):
            if not isinstance(element, dict):
                continue
            item = element.get("item")
            href = element.get("url") or (item.get("url") if isinstance(item, dict) else item)
            if isinstance(href, str):
                urls.append(canonical_url(urljoin(page_url, href)))
        total = node.get("numberOfItems")
        return urls, int(total) if str(total).isdigit() else None
    return None


def product_links(html: str, page_url: str, retailer: RetailerConfig) -> PageListing:
    soup = BeautifulSoup(html, "html.parser")
    found = _item_list(soup, page_url)
    if found is not None:
        urls, total = found
    else:
        urls, total = [], None
        pattern = re.compile(retailer.product_url_pattern) if retailer.product_url_pattern else None
        if pattern:
            for a in soup.find_all("a", href=True):
                url = urljoin(page_url, a["href"])
                if retailer.owns(url) and pattern.search(urlparse(url).path):
                    urls.append(canonical_url(url))

    next_url = None
    if retailer.category_next_page:
        nxt = soup.select_one(retailer.category_next_page)
        if nxt and nxt.get("href"):
            next_url = urljoin(page_url, nxt["href"])
    unique = list(dict.fromkeys(u for u in urls if retailer.owns(u)))
    return PageListing(unique, next_url, total)


def sitemap_products(fetcher: PoliteFetcher, url: str, retailer: RetailerConfig) -> RangeListing:
    """Every product URL in a retailer's product sitemap (one request, complete by design).

    Sitemaps are published for crawlers, so this is the polite way to see a whole
    store where category pages can't be paged through.
    """
    xml = fetcher.get(url).text
    pattern = re.compile(retailer.product_url_pattern) if retailer.product_url_pattern else None
    urls = []
    for loc in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", xml):
        loc = loc.replace("&amp;", "&")
        if retailer.owns(loc) and (pattern is None or pattern.search(urlparse(loc).path)):
            urls.append(canonical_url(loc))
    return RangeListing(urls=list(dict.fromkeys(urls)), pages=1)


def discover_range(fetcher: PoliteFetcher, url: str, retailer: RetailerConfig) -> RangeListing:
    """Follow pagination (where robots.txt allows) and collect product URLs."""
    listing = RangeListing()
    found: dict[str, None] = {}
    page: str | None = url
    visited: set[str] = set()
    while page and page not in visited:
        if len(visited) >= retailer.category_max_pages:
            listing.stopped_early = f"page limit of {retailer.category_max_pages} reached"
            break
        if page != url and not fetcher.allowed(page):
            listing.stopped_early = "robots.txt disallows the next page"
            break
        visited.add(page)
        try:
            result = fetcher.get(page)
        except FetchError:
            if page == url:
                raise
            listing.stopped_early = "a later page failed to load"
            break
        page_listing = product_links(result.text, result.url, retailer)
        found.update(dict.fromkeys(page_listing.urls))
        if listing.reported_total is None:
            listing.reported_total = page_listing.reported_total
        page = page_listing.next_url
    listing.urls = list(found)
    listing.pages = len(visited)
    return listing
