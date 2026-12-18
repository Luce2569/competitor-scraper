"""A full pilot loop against a fake retailer: discovery, daily runs, alerts, export."""

import json
from decimal import Decimal

import httpx
import pytest
from openpyxl import load_workbook
from sqlalchemy import select

from competitive_edge import export, tracking
from competitive_edge.db import init_db, make_engine, session_scope
from competitive_edge.models import Alert, Observation, TrackedProduct
from competitive_edge.retailers import RetailerConfig
from competitive_edge.scraper.fetcher import PoliteFetcher
from competitive_edge.scraper.runner import RetailerDisabled, run_retailer

BASE = "https://www.shop.example.com.au"


def product_page(name, price, was=None, stock="InStock"):
    offer = {"@type": "Offer", "price": price, "priceCurrency": "AUD", "availability": f"https://schema.org/{stock}"}
    if was:
        offer["priceSpecification"] = [{"priceType": "https://schema.org/StrikethroughPrice", "price": was}]
    data = {"@context": "https://schema.org", "@type": "Product", "name": name, "offers": offer,
            "image": f"/img/{name}.jpg", "color": "White", "material": "Cotton"}
    return f'<html><head><script type="application/ld+json">{json.dumps(data)}</script></head><body></body></html>'


def category_page(slugs):
    links = "".join(f'<a href="/product/{s}?colour=white">{s}</a>' for s in slugs)
    return f"<html><body>{links}<a href='/help'>help</a></body></html>"


class FakeShop:
    def __init__(self):
        self.range = ["sock-a", "sock-b"]
        self.products = {"sock-a": product_page("Sock A", "10.00"), "sock-b": product_page("Sock B", "15.00")}
        self.status = {}

    def __call__(self, request):
        path = request.url.path
        if path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /checkout\n")
        if path == "/c/socks":
            return httpx.Response(200, text=category_page(self.range))
        slug = path.rsplit("/", 1)[-1]
        if slug in self.status:
            return httpx.Response(self.status[slug])
        if slug in self.products:
            return httpx.Response(200, text=self.products[slug])
        return httpx.Response(404)


@pytest.fixture
def setup(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 'test.db'}")
    init_db(engine)
    retailer = RetailerConfig(
        key="shop", name="Test Shop", domains=["shop.example.com.au"], enabled=True,
        rate_limit_seconds=0, product_url_pattern=r"^/product/[^/]+$",
    )
    retailers = {"shop": retailer}
    shop = FakeShop()
    fetcher = PoliteFetcher(min_interval=0, backoff_base=0, transport=httpx.MockTransport(shop),
                            sleep=lambda s: None)
    with session_scope(engine) as s:
        acme = tracking.create_account(s, "Acme", "founder@acme.example")
        tracking.watch_range(s, acme, "Brand X", "socks", f"{BASE}/c/socks", retailers)
        other = tracking.create_account(s, "Other Co", "boss@other.example")
        tracking.track_url(s, other, "Brand X", f"{BASE}/product/sock-a", retailers)
    return engine, retailer, shop, fetcher, tmp_path


def test_full_pilot_loop(setup):
    engine, retailer, shop, fetcher, tmp_path = setup

    # Day 1: first discovery finds 2 products, no launch alerts.
    with session_scope(engine) as s:
        run = run_retailer(s, retailer, fetcher)
        assert (run.status, run.products_added, run.listings_ok) == ("ok", 2, 3)
        assert s.scalars(select(Alert)).all() == []
    # sock-a is tracked by two accounts but fetched once: category page + 2 product pages.
    assert run.pages_fetched == 3

    # Day 2: sock-a goes on sale, sock-b sells out, sock-c launches.
    shop.range = ["sock-a", "sock-b", "sock-c"]
    shop.products["sock-a"] = product_page("Sock A", "8.00", was="10.00")
    shop.products["sock-b"] = product_page("Sock B", "15.00", stock="OutOfStock")
    shop.products["sock-c"] = product_page("Sock C", "12.00")
    with session_scope(engine) as s:
        run = run_retailer(s, retailer, fetcher)
        assert (run.status, run.products_added) == ("ok", 1)
        acme = tracking.get_account(s, "Acme")
        kinds = sorted(a.kind for a in s.scalars(select(Alert).where(Alert.account_id == acme.id)))
        assert kinds == ["launch", "out_of_stock", "price_drop", "promo"]

    # Day 3: sock-b dropped from the range; sock-a price spikes 5x (bad parse) -> quarantined.
    shop.range = ["sock-a", "sock-c"]
    shop.products["sock-a"] = product_page("Sock A", "50.00")
    with session_scope(engine) as s:
        run = run_retailer(s, retailer, fetcher)
        assert run.products_removed == 1
        assert run.listings_flagged == 2  # both accounts' sock-a
        acme = tracking.get_account(s, "Acme")
        rows = export.product_table(s, acme.id)
        by_name = {r.name: r for r in rows}
        assert set(by_name) == {"Sock A", "Sock C"}
        # Dashboard still shows the last good price, not the suspicious one.
        assert by_name["Sock A"].sale_price == Decimal("8.00")
        assert all(a.kind != "price_drop" or "50" not in a.message for a in s.scalars(select(Alert)))

        # Each account only sees its own products.
        other = tracking.get_account(s, "Other Co")
        assert [r.name for r in export.product_table(s, other.id)] == ["Sock A"]

        path = export.to_excel(rows, tmp_path / "out.xlsx")
    ws = load_workbook(path).active
    assert ws["A1"].value == "Competitor" and ws.max_row == 3


def test_failures_flag_for_review_after_three_runs(setup):
    engine, retailer, shop, fetcher, _ = setup
    shop.status["sock-b"] = 500
    for _ in range(3):
        with session_scope(engine) as s:
            run_retailer(s, retailer, fetcher)
    with session_scope(engine) as s:
        p = s.scalar(select(TrackedProduct).where(TrackedProduct.url == f"{BASE}/product/sock-b"))
        assert p.consecutive_failures == 3 and p.needs_review
        errors = s.scalars(select(Observation).where(Observation.tracked_product_id == p.id)).all()
        assert len(errors) == 3 and all(o.status == "error" for o in errors)


def test_block_stops_the_run(setup):
    engine, retailer, shop, fetcher, _ = setup
    shop.status["sock-a"] = 403
    with session_scope(engine) as s:
        run = run_retailer(s, retailer, fetcher)
        assert run.status == "blocked" and "Needs a person" in run.notes


def test_disabled_retailer_refuses_to_run(setup):
    engine, retailer, _, fetcher, _ = setup
    retailer.enabled = False
    with session_scope(engine) as s, pytest.raises(RetailerDisabled):
        run_retailer(s, retailer, fetcher)


def item_list_page(slugs, total):
    items = [{"@type": "ListItem", "position": i + 1, "item": f"{BASE}/product/{s}"} for i, s in enumerate(slugs)]
    data = {"@type": "CollectionPage", "mainEntity": {"@type": "ItemList", "numberOfItems": total,
                                                      "itemListElement": items}}
    return f'<html><head><script type="application/ld+json">{json.dumps(data)}</script></head></html>'


def test_partly_visible_range_never_fires_false_launches_or_removals(setup):
    engine, retailer, shop, fetcher, _ = setup
    original = shop.__call__

    def handler(request):
        if request.url.path == "/c/socks":  # shows 2 of 40 products, like Bonds' 24-per-page cap
            return httpx.Response(200, text=item_list_page(shop.range, 40))
        return original(request)

    fetcher.client._transport = httpx.MockTransport(handler)
    with session_scope(engine) as s:
        run_retailer(s, retailer, fetcher)
    shop.range = ["sock-b", "sock-c"]  # sock-a scrolled off the first page, sock-c scrolled on
    shop.products["sock-c"] = product_page("Sock C", "12.00")
    with session_scope(engine) as s:
        run = run_retailer(s, retailer, fetcher)
        assert run.products_removed == 0 and run.products_added == 1
        assert "only partly visible: 2 of 40" in run.notes
        assert s.scalars(select(Alert)).all() == []
        a = s.scalar(select(TrackedProduct).where(TrackedProduct.url == f"{BASE}/product/sock-a",
                                                 TrackedProduct.account_id == 1))
        assert a.active  # still tracked and still scraped


def test_page_not_found_marks_product_removed(setup):
    engine, retailer, shop, fetcher, _ = setup
    with session_scope(engine) as s:
        run_retailer(s, retailer, fetcher)
    shop.status["sock-b"] = 404
    shop.range = ["sock-a", "sock-b"]  # still listed on the (cached) category page
    with session_scope(engine) as s:
        run = run_retailer(s, retailer, fetcher)
        p = s.scalar(select(TrackedProduct).where(TrackedProduct.url == f"{BASE}/product/sock-b"))
        assert not p.active and p.removed_at is not None and not p.needs_review
        assert run.status == "ok"
        assert [a.kind for a in s.scalars(select(Alert))] == ["removed"]


def test_sale_section_marks_promotion(setup):
    engine, retailer, shop, fetcher, _ = setup
    retailer.sale_category_urls = [f"{BASE}/c/sale"]
    sale = []
    original = shop.__call__

    def handler(request):
        if request.url.path == "/c/sale":
            return httpx.Response(200, text=category_page(sale))
        return original(request)

    fetcher.client._transport = httpx.MockTransport(handler)
    with session_scope(engine) as s:
        run_retailer(s, retailer, fetcher)
    # Day 2: sock-a appears in the sale section at a lower price, with no "was" price on its page.
    sale.append("sock-a")
    shop.products["sock-a"] = product_page("Sock A", "7.00")
    with session_scope(engine) as s:
        run_retailer(s, retailer, fetcher)
        acme = tracking.get_account(s, "Acme")
        row = next(r for r in export.product_table(s, acme.id) if r.name == "Sock A")
        assert (row.price, row.sale_price) == (Decimal("10.00"), Decimal("7.00"))
        assert row.promo_text == "Listed in the retailer's sale section"
        kinds = sorted(a.kind for a in s.scalars(select(Alert).where(Alert.account_id == acme.id)))
        assert kinds == ["price_drop", "promo"]


def test_labelled_range_from_sitemap(setup):
    """A whole range found through the sitemap, filtered by standard labels, with
    launches and removals detected from the complete list."""
    engine, retailer, shop, fetcher, _ = setup
    retailer.product_sitemap_url = f"{BASE}/sitemap.xml"
    sitemap = ["womens-crew-socks-3-pack", "womens-sheer-tights", "mens-crew-socks-2-pack", "bonds-gift-card"]
    shop.products.update({
        "womens-crew-socks-3-pack": product_page("Womens Crew Socks 3 Pack", "18.00"),
        "womens-sheer-tights": product_page("Womens Sheer Tights", "9.00"),
        "womens-low-cut-socks-5-pack": product_page("Womens Low Cut Socks 5 Pack", "20.00"),
    })
    original = shop.__call__

    def handler(request):
        if request.url.path == "/sitemap.xml":
            locs = "".join(f"<url><loc>{BASE}/product/{s}</loc></url>" for s in sitemap)
            return httpx.Response(200, text=f'<?xml version="1.0"?><urlset>{locs}</urlset>')
        return original(request)

    fetcher.client._transport = httpx.MockTransport(handler)
    with session_scope(engine) as s:
        acme = tracking.get_account(s, "Acme")
        tracking.watch_labelled_range(s, acme, "Bonds", "Women's socks", "shop",
                                      {"department": "womens", "category": "socks"}, {"shop": retailer})
        run_retailer(s, retailer, fetcher)
        names = {r.name: r for r in export.product_table(s, acme.id, competitor="Bonds")}
        assert set(names) == {"Womens Crew Socks 3 Pack"}  # tights, men's and gift card left out
        row = names["Womens Crew Socks 3 Pack"]
        assert (row.std_category, row.style, row.pack_size, row.unit_price) == ("socks", "crew", 3, Decimal("6.00"))

    sitemap[:] = ["womens-low-cut-socks-5-pack", "womens-sheer-tights", "bonds-gift-card"]
    del shop.products["womens-crew-socks-3-pack"]  # discontinued: its page now 404s
    with session_scope(engine) as s:
        run = run_retailer(s, retailer, fetcher)
        assert (run.products_added, run.products_removed) == (1, 1)
        acme = tracking.get_account(s, "Acme")
        kinds = sorted(a.kind for a in s.scalars(select(Alert).where(Alert.account_id == acme.id)))
        assert kinds == ["launch", "removed"]


def test_category_pages_fill_gaps_in_the_sitemap(setup):
    """Bonds' sitemap misses some live products (seen 2026-12-17), and some names don't
    say who they're for. A product listed on the women's socks page counts as women's."""
    engine, retailer, shop, fetcher, _ = setup
    retailer.product_sitemap_url = f"{BASE}/sitemap.xml"
    shop.products.update({
        "womens-crew-socks-3-pack": product_page("Womens Crew Socks 3 Pack", "18.00"),
        "logo-cushioned-quarter-crew-3-pack-black": product_page("Logo Cushioned Quarter Crew 3 Pack", "19.99"),
        "mens-crew-socks-2-pack": product_page("Mens Crew Socks 2 Pack", "15.00"),
    })
    seed_page = ["logo-cushioned-quarter-crew-3-pack-black"]  # on the women's page, not in the sitemap
    original = shop.__call__

    def handler(request):
        if request.url.path == "/sitemap.xml":
            locs = "".join(f"<url><loc>{BASE}/product/{s}</loc></url>"
                           for s in ["womens-crew-socks-3-pack", "mens-crew-socks-2-pack"])
            return httpx.Response(200, text=f"<urlset>{locs}</urlset>")
        if request.url.path == "/womens/socks.html":
            return httpx.Response(200, text=category_page(seed_page))
        return original(request)

    fetcher.client._transport = httpx.MockTransport(handler)
    with session_scope(engine) as s:
        acme = tracking.get_account(s, "Acme")
        tracking.watch_labelled_range(s, acme, "Bonds", "Women's socks", "shop",
                                      {"department": "womens", "category": "socks"}, {"shop": retailer},
                                      seed_urls=[f"{BASE}/womens/socks.html"])
        run_retailer(s, retailer, fetcher)
        names = {r.name for r in export.product_table(s, acme.id, competitor="Bonds")}
        assert names == {"Womens Crew Socks 3 Pack", "Logo Cushioned Quarter Crew 3 Pack"}

    seed_page.clear()  # it scrolled off the first screen of the category page
    with session_scope(engine) as s:
        run = run_retailer(s, retailer, fetcher)
        acme = tracking.get_account(s, "Acme")
        names = {r.name for r in export.product_table(s, acme.id, competitor="Bonds")}
        assert "Logo Cushioned Quarter Crew 3 Pack" in names  # still tracked, still labelled women's
        assert run.products_removed == 0 and s.scalars(select(Alert)).all() == []


def test_stale_sitemap_entry_is_removed_once_without_alerts(setup):
    """Bonds' sitemap lists some discontinued products whose pages 404 (seen 2026-12-17)."""
    engine, retailer, shop, fetcher, _ = setup
    retailer.product_sitemap_url = f"{BASE}/sitemap.xml"
    shop.products["womens-crew-socks-3-pack"] = product_page("Womens Crew Socks 3 Pack", "18.00")
    original = shop.__call__

    def handler(request):
        if request.url.path == "/sitemap.xml":
            locs = "".join(f"<url><loc>{BASE}/product/{s}</loc></url>"
                           for s in ["womens-crew-socks-3-pack", "womens-old-crew-socks-2-pack"])
            return httpx.Response(200, text=f"<urlset>{locs}</urlset>")
        return original(request)  # the old product isn't in the shop: 404

    fetcher.client._transport = httpx.MockTransport(handler)
    with session_scope(engine) as s:
        acme = tracking.get_account(s, "Acme")
        tracking.watch_labelled_range(s, acme, "Bonds", "Women's socks", "shop",
                                      {"department": "womens", "category": "socks"}, {"shop": retailer})
        first = run_retailer(s, retailer, fetcher)
    with session_scope(engine) as s:
        second = run_retailer(s, retailer, fetcher)
        assert first.products_removed == 1 and second.products_removed == 0
        assert s.scalars(select(Alert)).all() == []


def test_csv_import(setup, tmp_path):
    engine, retailer, *_ = setup
    csv_path = tmp_path / "sheet.csv"
    csv_path.write_text(
        "Brand,Product URL,Category\n"
        f"Brand Y,{BASE}/product/tee-1,tees\n"
        f"Brand Y,{BASE}/product/tee-1?ref=x,tees\n"
        "Brand Y,https://www.other-shop.com/product/1,tees\n"
        ",,\n",
        encoding="utf-8",
    )
    with session_scope(engine) as s:
        acme = tracking.get_account(s, "Acme")
        result = tracking.import_csv(s, acme, csv_path, {"shop": retailer})
    assert (result.added, result.already_tracked, len(result.errors)) == (1, 1, 2)


def test_others_can_save_while_a_run_is_in_progress(setup):
    """A nightly run once held the database for its whole 40 minutes, so a dashboard
    save during it failed with "database is locked" (18 Dec). Runs now save as they go."""
    import threading

    from competitive_edge.models import LabelCorrection

    engine, retailer, shop, fetcher, _ = setup
    paused, release = threading.Event(), threading.Event()
    original = shop.__call__

    def slow_product_page(request):
        if request.url.path == "/product/sock-b":
            paused.set()
            release.wait(10)  # the run sits here, mid-scrape, like waiting on a slow site
        return original(request)

    fetcher.client._transport = httpx.MockTransport(slow_product_page)
    errors = []

    def run():
        try:
            with session_scope(engine) as s:
                run_retailer(s, retailer, fetcher)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    worker = threading.Thread(target=run)
    worker.start()
    try:
        assert paused.wait(10), "run never reached the product pages"
        fast = make_engine(str(engine.url))
        with fast.connect() as conn:
            conn.exec_driver_sql("PRAGMA busy_timeout=2000")
        with session_scope(fast) as s:  # someone saves a correction mid-run
            s.add(LabelCorrection(url="https://x", field="style", new_value="crew"))
    finally:
        release.set()
        worker.join(20)
    assert not errors
    with session_scope(engine) as s:
        assert s.scalar(select(LabelCorrection)) is not None
