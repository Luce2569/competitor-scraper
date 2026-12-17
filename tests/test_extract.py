from decimal import Decimal
from pathlib import Path

from competitive_edge.retailers import FieldSelector
from competitive_edge.scraper.extract import extract_product, normalise_stock, parse_price

FIXTURES = Path(__file__).parent / "fixtures"


def test_parse_price():
    assert parse_price("$1,299.00") == Decimal("1299.00")
    assert parse_price("Was $25") == Decimal("25.00")
    assert parse_price(12) == Decimal("12.00")
    assert parse_price("Free") is None
    assert parse_price(None) is None


def test_normalise_stock():
    assert normalise_stock("https://schema.org/InStock") == "in_stock"
    assert normalise_stock("OutOfStock") == "out_of_stock"
    assert normalise_stock("Sold out online") == "out_of_stock"


def test_jsonld_product_group_with_sale_and_sizes():
    html = (FIXTURES / "product_jsonld.html").read_text()
    p = extract_product(html, "https://www.example.com.au/p/socks", {
        "promo_text": FieldSelector(css=".promo-badge"),
    })
    assert p.name == "Cotton Crew Socks 3 Pack"
    assert p.price == Decimal("20.00")
    assert p.sale_price == Decimal("12.00")
    assert p.currency == "AUD"
    assert p.stock_status == "limited"  # one size out of stock
    assert p.sizes_in_stock == ["S", "L"]
    assert p.materials == "80% Cotton, 18% Polyester, 2% Elastane"
    assert p.colours == ["Black"]
    assert p.image_url == "https://www.example.com.au/images/socks-main.jpg"
    assert p.promo_text == "40% off this week"
    assert p.method == "mixed"


def test_selectors_only():
    html = (FIXTURES / "product_html_only.html").read_text()
    selectors = {
        "name": FieldSelector(css="h1.pdp-title"),
        "price": FieldSelector(css=".price-now"),
        "was_price": FieldSelector(css=".price-was"),
        "stock_status": FieldSelector(css=".stock"),
        "sizes_in_stock": FieldSelector(css=".size.available", multiple=True),
        "materials": FieldSelector(css=".material"),
        "colours": FieldSelector(css=".swatch", multiple=True),
        "image_url": FieldSelector(css="img.hero", attr="src"),
    }
    p = extract_product(html, "https://shop.example.com.au/cushion", selectors)
    assert p.name == "Linen Cushion Cover"
    assert (p.price, p.sale_price) == (Decimal("25.00"), Decimal("19.00"))
    assert p.currency == "AUD"
    assert p.stock_status == "in_stock"
    assert p.sizes_in_stock == ["45x45cm", "50x50cm"]
    assert p.materials == "100% Linen"
    assert p.colours == ["Sage", "Oat"]
    assert p.image_url == "https://shop.example.com.au/img/cushion.jpg"
    assert p.method == "selectors"


def test_page_without_product_data():
    p = extract_product("<html><body>Nothing here</body></html>", "https://x.com.au/")
    assert p.price is None and p.method is None
