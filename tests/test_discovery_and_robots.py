import json
from decimal import Decimal

import pytest

from competitive_edge.retailers import FieldSelector, RetailerConfig
from competitive_edge.scraper.discovery import product_links
from competitive_edge.scraper.extract import extract_product
from competitive_edge.scraper.robots import RobotsRules

RETAILER = RetailerConfig(
    key="bonds", name="Bonds", domains=["bonds.com.au"],
    product_url_pattern=r"^/[a-z0-9-]+-[a-z0-9]{2,7}-[a-z0-9]{3,4}\.html$",
)
BASE = "https://www.bonds.com.au"


def ld(data):
    return f'<script type="application/ld+json">{json.dumps(data)}</script>'


def test_item_list_is_used_and_breadcrumbs_ignored():
    html = "<html><head>" + ld({
        "@type": "BreadcrumbList",
        "itemListElement": [{"@type": "ListItem", "item": f"{BASE}/"}, {"@type": "ListItem", "item": f"{BASE}/mens.html"}],
    }) + ld({
        "@type": "CollectionPage",
        "mainEntity": {"@type": "ItemList", "numberOfItems": 30, "itemListElement": [
            {"@type": "ListItem", "position": 1, "item": f"{BASE}/mens-crew-socks-3-pack-sxmw3n-wit.html"},
            {"@type": "ListItem", "position": 2, "item": f"{BASE}/mens-sport-socks-sxab1n-bac.html?ref=x"},
        ]},
    }) + f'</head><body><a href="/mens-unrelated-menu-item-abc123-wit.html">menu</a></body></html>'
    listing = product_links(html, f"{BASE}/mens/socks.html", RETAILER)
    assert listing.urls == [
        f"{BASE}/mens-crew-socks-3-pack-sxmw3n-wit.html",
        f"{BASE}/mens-sport-socks-sxab1n-bac.html",
    ]
    assert listing.reported_total == 30


def test_links_are_the_fallback_without_an_item_list():
    html = ('<a href="/mens-crew-socks-sxmw3n-wit.html">a</a><a href="/mens/socks.html">cat</a>'
            '<a href="https://elsewhere.com/x-abc12-wit.html">ext</a>')
    listing = product_links(html, f"{BASE}/mens/socks.html", RETAILER)
    assert listing.urls == [f"{BASE}/mens-crew-socks-sxmw3n-wit.html"]
    assert listing.reported_total is None


BONDS_ROBOTS = """
User-agent: SiteCheck-sitecrawl by Siteimprove.com
Disallow: /

User-agent: *
Disallow: /catalogsearch/
Disallow: /checkout/
Disallow: /*?*
Disallow: /search/
"""


@pytest.mark.parametrize("url,allowed", [
    (f"{BASE}/mens/socks.html", True),
    (f"{BASE}/mens-crew-socks-sxmw3n-wit.html", True),
    (f"{BASE}/womens/socks-hosiery.html?p=2", False),
    (f"{BASE}/checkout/cart", False),
    (f"{BASE}/search/socks", False),
])
def test_robots_wildcards(url, allowed):
    assert RobotsRules.parse(BONDS_ROBOTS, "CompetitiveEdgeBot").can_fetch(url) is allowed


def test_robots_group_for_our_bot_wins_and_longest_rule_wins():
    text = """
User-agent: *
Disallow: /

User-agent: CompetitiveEdgeBot
Disallow: /private
Allow: /private/products$
Crawl-delay: 7
"""
    rules = RobotsRules.parse(text, "CompetitiveEdgeBot")
    assert rules.can_fetch("https://x.com.au/shop")
    assert not rules.can_fetch("https://x.com.au/private/a")
    assert rules.can_fetch("https://x.com.au/private/products")
    assert not rules.can_fetch("https://x.com.au/private/products/1")
    assert rules.crawl_delay == 7
    assert not RobotsRules.parse(text, "OtherBot").can_fetch("https://x.com.au/shop")


def test_bonds_style_product_page():
    """Mirrors the structure of a real Bonds product page (checked 2026-12-17)."""
    html = "<html><head>" + ld({
        "@context": "https://schema.org", "@type": "Product",
        "name": "Mens Logo Cushioned Half Crew Socks 3 Pack",
        "image": [f"{BASE}/media/catalog/product/s/x/sx8y3n_01k_1.jpg"],
        "color": "White Base", "material": "Cotton / Polyester / Nylon / Elastane.",
        "offers": {"@type": "Offer", "priceCurrency": "AUD", "price": "19.99",
                   "availability": "https://schema.org/InStock"},
    }) + """</head><body><div id="size-options" role="group">
      <button aria-disabled="false" aria-label="Select size 6+"><span>6+</span></button>
      <button aria-disabled="false" aria-label="Select size 3-8 (Womens)"><span>3-8</span><span>WOMENS</span></button>
      <button aria-disabled="true" disabled aria-label="Select size 11+, out of stock"><span>11+</span></button>
    </div></body></html>"""
    sel = {"sizes_in_stock": FieldSelector(css='#size-options button[aria-disabled="false"] > span:first-child', multiple=True)}
    p = extract_product(html, f"{BASE}/mens-logo-cushioned-half-crew-socks-3-pack-sx8y3n-01k.html", sel)
    assert p.price == Decimal("19.99") and p.sale_price is None and p.stock_status == "in_stock"
    assert p.sizes_in_stock == ["6+", "3-8"]
    assert p.materials == "Cotton, Polyester, Nylon, Elastane"
    assert p.colours == ["White Base"]
