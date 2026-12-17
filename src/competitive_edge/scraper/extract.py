"""Product page extraction.

Order of preference (PRD, "Sources"):
  1. Official APIs/feeds          - not yet: none confirmed for launch retailers
  2. Structured data in the page  - schema.org Product JSON-LD
  3. Per-retailer CSS selectors   - from retailers/*.yaml, fill fields still missing
  4. Headless browser             - not yet: only for retailers that need it
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..retailers import FieldSelector

STOCK_MAP = {
    "instock": "in_stock",
    "instoreonly": "in_stock",
    "onlineonly": "in_stock",
    "limitedavailability": "limited",
    "preorder": "in_stock",
    "backorder": "limited",
    "outofstock": "out_of_stock",
    "soldout": "out_of_stock",
    "discontinued": "out_of_stock",
}


@dataclass
class ExtractedProduct:
    name: str | None = None
    price: Decimal | None = None  # regular price
    sale_price: Decimal | None = None
    currency: str | None = None
    promo_text: str | None = None
    stock_status: str | None = None
    sizes_in_stock: list[str] | None = None
    materials: str | None = None
    dimensions: str | None = None
    colours: list[str] | None = None
    image_url: str | None = None
    method: str | None = None
    sources: dict[str, str] = field(default_factory=dict)  # field -> jsonld|selectors


# -- helpers ----------------------------------------------------------------


def parse_price(value: Any) -> Decimal | None:
    """'$1,299.00' -> Decimal('1299.00'); None for anything unparseable."""
    if value is None:
        return None
    if isinstance(value, (int, float, Decimal)):
        return Decimal(str(value)).quantize(Decimal("0.01"))
    match = re.search(r"\d[\d,]*(?:\.\d+)?", str(value))
    if not match:
        return None
    try:
        return Decimal(match.group().replace(",", "")).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


def normalise_stock(value: Any) -> str | None:
    if not value:
        return None
    key = re.sub(r"[^a-z]", "", str(value).rsplit("/", 1)[-1].lower())
    if key in STOCK_MAP:
        return STOCK_MAP[key]
    if "out of stock" in str(value).lower() or "sold out" in str(value).lower():
        return "out_of_stock"
    if "in stock" in str(value).lower() or "add to" in str(value).lower():
        return "in_stock"
    return "unknown"


def _as_list(value: Any) -> list:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _text_list(value: Any) -> list[str]:
    out = []
    for v in _as_list(value):
        if isinstance(v, dict):
            v = v.get("name") or v.get("value")
        if v:
            out.extend(s.strip(" .;,") for s in str(v).split("/") if s.strip(" .;,"))
    return out


# -- JSON-LD ----------------------------------------------------------------


def _walk_jsonld(node: Any) -> Iterable[dict]:
    if isinstance(node, list):
        for item in node:
            yield from _walk_jsonld(item)
    elif isinstance(node, dict):
        yield node
        for key in ("@graph", "mainEntity", "itemListElement"):
            if key in node:
                yield from _walk_jsonld(node[key])


def _jsonld_blocks(soup: BeautifulSoup) -> list[dict]:
    blocks = []
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or tag.get_text() or "")
        except (json.JSONDecodeError, TypeError):
            continue
        blocks.extend(_walk_jsonld(data))
    return blocks


def _types(node: dict) -> set[str]:
    return {str(t).rsplit("/", 1)[-1] for t in _as_list(node.get("@type"))}


def find_jsonld_product(soup: BeautifulSoup) -> dict | None:
    for node in _jsonld_blocks(soup):
        if _types(node) & {"Product", "ProductGroup"}:
            return node
    return None


def _offers(product: dict) -> list[dict]:
    offers = []
    for offer in _as_list(product.get("offers")):
        if not isinstance(offer, dict):
            continue
        if "AggregateOffer" in _types(offer) and offer.get("offers"):
            offers.extend(o for o in _as_list(offer["offers"]) if isinstance(o, dict))
        else:
            offers.append(offer)
    return offers


def _offer_prices(offer: dict) -> tuple[Decimal | None, Decimal | None]:
    """Return (current price, struck-through 'was' price) for one offer."""
    current = parse_price(offer.get("price") or offer.get("lowPrice"))
    was = None
    for spec in _as_list(offer.get("priceSpecification")):
        if not isinstance(spec, dict):
            continue
        kind = str(spec.get("priceType", "")).rsplit("/", 1)[-1]
        value = parse_price(spec.get("price"))
        if kind in ("StrikethroughPrice", "ListPrice", "SRP"):
            was = value
        elif current is None:
            current = value
    return current, was


def extract_jsonld(soup: BeautifulSoup, base_url: str) -> ExtractedProduct | None:
    product = find_jsonld_product(soup)
    if product is None:
        return None
    variants = [v for v in _as_list(product.get("hasVariant")) if isinstance(v, dict)]
    offers = _offers(product) or [o for v in variants for o in _offers(v)]

    result = ExtractedProduct(method="jsonld", name=product.get("name"))

    prices = [p for p in (_offer_prices(o) for o in offers) if p[0] is not None]
    if prices:
        current = min(p[0] for p in prices)
        was = max((p[1] for p in prices if p[1] is not None), default=None)
        if was is not None and was > current:
            result.price, result.sale_price = was, current
        else:
            result.price = current
    currencies = {o.get("priceCurrency") for o in offers if o.get("priceCurrency")}
    if len(currencies) == 1:
        result.currency = currencies.pop()

    stocks = [normalise_stock(o.get("availability")) for o in offers if o.get("availability")]
    if stocks:
        if "in_stock" in stocks:
            result.stock_status = "limited" if "out_of_stock" in stocks else "in_stock"
        elif "limited" in stocks:
            result.stock_status = "limited"
        else:
            result.stock_status = stocks[0]

    # Sizes in stock, from variants that carry a size and an in-stock offer.
    sizes = []
    for v in variants:
        size = v.get("size")
        if isinstance(size, dict):
            size = size.get("name")
        v_stock = [normalise_stock(o.get("availability")) for o in _offers(v)]
        if size and any(s in ("in_stock", "limited") for s in v_stock):
            sizes.append(str(size))
    if sizes:
        result.sizes_in_stock = sorted(set(sizes), key=sizes.index)

    result.materials = ", ".join(_text_list(product.get("material"))) or None
    colours = _text_list(product.get("color")) or sorted(
        {c for v in variants for c in _text_list(v.get("color"))}
    )
    result.colours = colours or None

    dims = []
    for key in ("width", "height", "depth"):
        val = product.get(key)
        if isinstance(val, dict):
            val = f"{val.get('value', '')} {val.get('unitText') or val.get('unitCode') or ''}".strip()
        if val:
            dims.append(f"{key[0].upper()} {val}")
    result.dimensions = " x ".join(dims) or None

    image = _as_list(product.get("image"))
    if image:
        first = image[0]
        if isinstance(first, dict):
            first = first.get("url") or first.get("contentUrl")
        if first:
            result.image_url = urljoin(base_url, str(first))

    result.sources = {k: "jsonld" for k, v in vars(result).items() if v not in (None, [], {}) and k not in ("method", "sources")}
    return result


# -- CSS selectors -----------------------------------------------------------

SELECTOR_FIELDS = (
    "name", "price", "was_price", "promo_text", "stock_status", "sizes_in_stock",
    "materials", "dimensions", "colours", "image_url",
)


def _select(soup: BeautifulSoup, sel: FieldSelector) -> str | list[str] | None:
    nodes = soup.select(sel.css) if sel.multiple else [soup.select_one(sel.css)]
    values = []
    for node in nodes:
        if node is None:
            continue
        val = node.get(sel.attr) if sel.attr else node.get_text(" ", strip=True)
        if val:
            values.append(str(val).strip())
    if sel.multiple:
        return values or None
    return values[0] if values else None


def apply_selectors(
    soup: BeautifulSoup, selectors: dict[str, FieldSelector], result: ExtractedProduct, base_url: str
) -> None:
    """Fill fields the structured data left empty, using configured selectors."""
    found = {name: _select(soup, sel) for name, sel in selectors.items() if name in SELECTOR_FIELDS}

    def fill(attr: str, value: Any) -> None:
        if value not in (None, [], "") and getattr(result, attr) in (None, []):
            setattr(result, attr, value)
            result.sources[attr] = "selectors"

    fill("name", found.get("name"))
    if result.price is None:
        current, was = parse_price(found.get("price")), parse_price(found.get("was_price"))
        if was is not None and current is not None and was > current:
            fill("price", was)
            fill("sale_price", current)
        else:
            fill("price", current)
    fill("promo_text", found.get("promo_text"))
    if found.get("stock_status"):
        fill("stock_status", normalise_stock(found["stock_status"]))
    sizes = found.get("sizes_in_stock")
    fill("sizes_in_stock", sizes if isinstance(sizes, list) else ([sizes] if sizes else None))
    fill("materials", found.get("materials"))
    fill("dimensions", found.get("dimensions"))
    colours = found.get("colours")
    fill("colours", colours if isinstance(colours, list) else _text_list(colours) or None)
    if found.get("image_url"):
        fill("image_url", urljoin(base_url, found["image_url"]))


# -- entry point ---------------------------------------------------------------


def extract_product(
    html: str, url: str, selectors: dict[str, FieldSelector] | None = None, default_currency: str = "AUD"
) -> ExtractedProduct:
    soup = BeautifulSoup(html, "html.parser")
    result = extract_jsonld(soup, url) or ExtractedProduct()
    if selectors:
        apply_selectors(soup, selectors, result, url)
    if result.price is not None and result.currency is None:
        result.currency = default_currency
    methods = set(result.sources.values())
    result.method = "mixed" if len(methods) > 1 else (methods.pop() if methods else None)
    return result


def raw_snippet(html: str, limit: int = 20000) -> str:
    """Keep the parts of a page that matter for debugging a bad parse."""
    soup = BeautifulSoup(html, "html.parser")
    parts = [t.get_text() for t in soup.find_all("script", type="application/ld+json")]
    main = soup.find("main") or soup.body
    if main:
        for tag in main.find_all(["script", "style", "svg", "noscript"]):
            tag.decompose()
        parts.append(str(main))
    return "\n".join(parts)[:limit]
