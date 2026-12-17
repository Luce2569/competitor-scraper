from datetime import datetime, timedelta, timezone
from decimal import Decimal
from io import BytesIO

import pytest
from openpyxl import load_workbook

from competitive_edge.db import init_db, make_engine, session_scope
from competitive_edge.models import Account, Competitor, ListingLabel, Observation, ScrapeRun, TrackedProduct
from competitive_edge.web import create_app

URL = "https://www.shop.example.com.au/product/womens-crew-socks-3-pack"


@pytest.fixture
def client(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 'web.db'}")
    init_db(engine)
    day = datetime(2026, 12, 10, tzinfo=timezone.utc)
    with session_scope(engine) as s:
        acme, other = Account(company_name="Acme"), Account(company_name="Other Co")
        s.add_all([acme, other])
        s.flush()
        comp = Competitor(account_id=acme.id, name="Bonds")
        other_comp = Competitor(account_id=other.id, name="Secret Brand")
        s.add_all([comp, other_comp])
        s.flush()
        p = TrackedProduct(account_id=acme.id, competitor_id=comp.id, retailer="bonds", url=URL,
                           name="Womens Crew Socks 3 Pack", category="Women's socks", colours=["Black"])
        hidden = TrackedProduct(account_id=other.id, competitor_id=other_comp.id, retailer="bonds",
                                url=URL + "-x", name="Other account's product")
        s.add_all([p, hidden])
        s.flush()
        for i, (price, sale) in enumerate([("18.00", None), ("18.00", "12.00"), ("18.00", None)]):
            s.add(Observation(tracked_product_id=p.id, url=URL, price=Decimal(price),
                              sale_price=Decimal(sale) if sale else None, stock_status="in_stock",
                              status="ok", scraped_at=day + timedelta(days=i)))
        s.add(ListingLabel(url=URL, department="womens", category="socks", style="crew", pack_size=3,
                           colour_family="black", main_fibre="cotton", source="rules", taxonomy_version=1,
                           input_hash="x"))
        s.add(ScrapeRun(retailer="bonds", status="ok", listings_ok=1, started_at=day, finished_at=day))
    app = create_app(engine)
    app.testing = True
    return app.test_client(), p.id, hidden.id


def test_pages_render(client):
    c, pid, _ = client
    for path in ["/a/1/", "/a/1/products", "/a/1/products?style=crew&sort=unit&dir=desc", f"/a/1/products/{pid}",
                 "/a/1/health"]:
        r = c.get(path)
        assert r.status_code == 200, path
    page = c.get("/a/1/products").data.decode()
    assert "Womens Crew Socks 3 Pack" in page and "$6.00" in page  # price per item = 18 / 3
    detail = c.get(f"/a/1/products/{pid}").data.decode()
    assert 'id="price-chart"' in detail and "Held for review" not in detail


def test_accounts_never_see_each_others_products(client):
    c, _, hidden_id = client
    assert "Other account" not in c.get("/a/1/products").data.decode()
    assert c.get(f"/a/1/products/{hidden_id}").status_code == 404
    assert c.get("/a/99/").status_code == 404


def test_excel_download_respects_filters(client):
    c, _, _ = client
    r = c.get("/a/1/products.xlsx?style=crew")
    ws = load_workbook(BytesIO(r.data)).active
    assert ws.max_row == 2 and ws["D2"].value == "Womens Crew Socks 3 Pack"
    r = c.get("/a/1/products.xlsx?style=no_show_footlet")
    assert load_workbook(BytesIO(r.data)).active.max_row == 1
