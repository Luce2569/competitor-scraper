"""One scrape run against one retailer.

1. Discovery: refresh every watched range, add new products, mark removed ones.
2. Listings: fetch each active product page once (shared across accounts that
   track the same URL), extract, quality-check, and store one observation per
   tracked product, even when nothing changed.
3. Health: record the success rate; below 90% the run is `degraded`, which is
   where the AI scrape monitor will pick it up.
"""

from __future__ import annotations

import logging
import re
from collections import defaultdict
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .. import alerts
from ..corrections import reconcile_membership
from ..labelling import Labeller, Listing, default_labeller, label_listings, matches
from ..models import ListingLabel, Observation, ScrapeRun, TrackedProduct, WatchedRange, utcnow
from ..retailers import RetailerConfig
from ..taxonomy import name_from_url
from . import quality
from .discovery import RangeListing, discover_range, sitemap_products
from .extract import ExtractedProduct, extract_product, raw_snippet
from .fetcher import FetchError, PoliteFetcher

log = logging.getLogger(__name__)

SALE_SECTION_PROMO = "Listed in the retailer's sale section"

FAILURES_BEFORE_REVIEW = 3
HEALTHY_SUCCESS_RATE = 0.9
SNIPPET_RETENTION = timedelta(days=30)


class RetailerDisabled(Exception):
    pass


class RetailerBlocked(Exception):
    pass


def last_ok_observation(session: Session, product_id: int) -> Observation | None:
    return session.scalars(
        select(Observation)
        .where(Observation.tracked_product_id == product_id, Observation.status == "ok")
        .order_by(Observation.scraped_at.desc(), Observation.id.desc())
        .limit(1)
    ).first()


def page_hint(url: str) -> str:
    """'https://www.bonds.com.au/womens/socks-hosiery/casual.html' -> 'womens socks hosiery casual'."""
    path = urlparse(url).path.rsplit(".", 1)[0]
    return re.sub(r"[/_-]+", " ", path).strip()


def describe(
    session: Session, urls: list[str], hints: dict[str, str] | None = None, default_hint: str | None = None
) -> list[Listing]:
    """Best available description of each listing for labelling: what we have
    scraped (from any account) if anything, otherwise the name in its URL. The hint
    (where the retailer listed it) sticks once known, so labels don't flip when a
    product scrolls off a category page."""
    known: dict[str, TrackedProduct] = {}
    saved_hints: dict[str, str] = {}
    if urls:
        for p in session.scalars(select(TrackedProduct).where(TrackedProduct.url.in_(urls), TrackedProduct.name.is_not(None))):
            known.setdefault(p.url, p)
        saved_hints = {u: h for u, h in session.execute(
            select(ListingLabel.url, ListingLabel.hint).where(ListingLabel.url.in_(urls), ListingLabel.hint.is_not(None)))}
    out = []
    for url in urls:
        p = known.get(url)
        out.append(Listing(
            url=url,
            name=p.name if p else name_from_url(url),
            url_name=name_from_url(url),
            retailer_category=(hints or {}).get(url) or saved_hints.get(url) or default_hint,
            colours=list(p.colours or []) if p else [],
            materials=p.materials if p else None,
        ))
    return out


def _discover(
    session: Session, run: ScrapeRun, retailer: RetailerConfig, fetcher: PoliteFetcher, labeller: Labeller
) -> None:
    ranges = session.scalars(
        select(WatchedRange).where(WatchedRange.retailer == retailer.key, WatchedRange.active.is_(True))
    ).all()
    now = utcnow()
    notes = []
    fetched: dict[tuple[str, str], RangeListing] = {}  # one fetch per page per run

    def fetch(kind: str, url: str) -> RangeListing:
        if (kind, url) not in fetched:
            fetched[(kind, url)] = (sitemap_products if kind == "sitemap" else discover_range)(fetcher, url, retailer)
        return fetched[(kind, url)]

    for rng in ranges:
        session.commit()  # one range at a time; never hold the database during network waits
        try:
            listing = fetch(rng.kind, rng.url)
        except FetchError as exc:
            if exc.kind == "blocked":
                raise RetailerBlocked(str(exc)) from exc
            notes.append(f"range {rng.id} ({rng.name}) discovery failed: {exc}")
            continue

        urls = list(listing.urls)
        in_sitemap = set(urls) if rng.kind == "sitemap" else set()
        hints: dict[str, str] = {} if rng.kind == "sitemap" else {u: page_hint(rng.url) for u in urls}
        # Sitemap ranges also read the retailer's own category pages: sitemaps can
        # miss live products, and the page a product is listed on says what it is.
        for seed in (rng.seed_urls or []) if rng.kind == "sitemap" else []:
            try:
                seed_listing = fetch("category", seed)
            except FetchError as exc:
                if exc.kind == "blocked":
                    raise RetailerBlocked(str(exc)) from exc
                notes.append(f"range {rng.id} ({rng.name}) category page {seed} failed: {exc}")
                continue
            for u in seed_listing.urls:
                hints.setdefault(u, page_hint(seed))
                if u not in in_sitemap and u not in urls:
                    urls.append(u)

        if urls and rng.label_filter:
            labels = label_listings(session, describe(session, urls, hints), labeller)
            urls = [u for u in urls if matches(labels.get(u), rng.label_filter)]
        if not urls:
            # A whole range vanishing overnight is suspicious: don't remove anything.
            notes.append(f"range {rng.id} ({rng.name}) returned no products; removals skipped")
            continue
        if rng.kind != "sitemap" and not listing.complete:
            # Only part of the range is visible, so a product missing from the page
            # may still be on sale, and one newly on the page may not be new.
            why = listing.stopped_early or "the page lists only part of the range"
            notes.append(
                f"range {rng.id} ({rng.name}) only partly visible: {len(listing.urls)} of "
                f"{listing.reported_total or '?'} products ({why}); launch and removal alerts skipped"
            )

        first_discovery = rng.last_discovered_at is None

        def is_launch(url: str) -> bool:
            if first_discovery:
                return False
            if rng.kind == "sitemap":
                # New in the sitemap = new product. Found only on a category page's
                # first screen, it may just have moved up the list.
                return url in in_sitemap
            return listing.complete

        existing = {
            p.url: p
            for p in session.scalars(
                select(TrackedProduct).where(TrackedProduct.account_id == rng.account_id, TrackedProduct.url.in_(urls))
            )
        }
        for url in urls:
            product = existing.get(url)
            if product is None:
                product = TrackedProduct(
                    account_id=rng.account_id,
                    competitor_id=rng.competitor_id,
                    range_id=rng.id,
                    retailer=retailer.key,
                    url=url,
                    source="range",
                    category=rng.name,
                    first_seen=now,
                )
                session.add(product)
                session.flush()
                run.products_added += 1
                if is_launch(url):
                    alerts.fire(session, product, [alerts.Change("launch", "New product launched")])
            elif not product.active and product.removed_reason == "left_range":
                # Back in the range. Products whose page 404s stay removed even if a
                # stale sitemap still lists them; relabelled ones stay out of the range.
                product.active, product.removed_at, product.removed_reason = True, None, None
            if product.range_id is None:
                product.range_id = rng.id

        rng.last_discovered_at = now
        if rng.kind == "sitemap" or not listing.complete:
            # Sitemap ranges: sitemaps miss live products and category pages show only
            # the first screen, so absence proves nothing. Products are removed only
            # when their own page is gone (handled while scraping listings).
            continue
        gone = session.scalars(
            select(TrackedProduct).where(
                TrackedProduct.range_id == rng.id,
                TrackedProduct.active.is_(True),
                TrackedProduct.source == "range",
                TrackedProduct.url.not_in(urls),
            )
        ).all()
        for product in gone:
            _mark_removed(session, run, product, "left_range")
    if notes:
        run.notes = "\n".join(notes)


REMOVAL_MESSAGES = {
    "left_range": "Product no longer in range",
    "page_not_found": "Product page no longer exists",
}


def _mark_removed(session: Session, run: ScrapeRun, product: TrackedProduct, reason: str) -> None:
    product.active, product.removed_at, product.removed_reason = False, utcnow(), reason
    run.products_removed += 1
    if product.last_seen is not None:  # never alert about a product we never saw live
        alerts.fire(session, product, [alerts.Change("removed", REMOVAL_MESSAGES[reason])])


def _sale_section_urls(session: Session, run: ScrapeRun, retailer: RetailerConfig, fetcher: PoliteFetcher) -> set[str]:
    """Products listed in the retailer's sale sections, as a promotion signal for
    retailers whose pages do not show the 'was' price without JavaScript."""
    on_sale: set[str] = set()
    for url in retailer.sale_category_urls:
        try:
            listing = discover_range(fetcher, url, retailer)
        except FetchError as exc:
            if exc.kind == "blocked":
                raise RetailerBlocked(str(exc)) from exc
            run.notes = ((run.notes or "") + f"\nsale section {url} failed: {exc}").strip()
            continue
        on_sale.update(listing.urls)
    return on_sale


def _apply_sale_section(extracted: ExtractedProduct, prev: Observation | None) -> ExtractedProduct:
    """Mark a product found in a sale section as on promotion. If its last good
    full price is higher than today's, use that as the regular price."""
    if extracted.sale_price is not None or extracted.price is None:
        return extracted
    marked = replace(extracted, promo_text=extracted.promo_text or SALE_SECTION_PROMO)
    if prev is not None and prev.price and prev.price > extracted.price:
        marked.price, marked.sale_price = prev.price, extracted.price
    return marked


def _record_failure(session: Session, run: ScrapeRun, product: TrackedProduct) -> None:
    product.consecutive_failures += 1
    if product.consecutive_failures >= FAILURES_BEFORE_REVIEW:
        product.needs_review = True
    run.listings_failed += 1


def _scrape_listings(session: Session, run: ScrapeRun, retailer: RetailerConfig, fetcher: PoliteFetcher) -> None:
    products = session.scalars(
        select(TrackedProduct).where(TrackedProduct.retailer == retailer.key, TrackedProduct.active.is_(True))
    ).all()
    by_url: dict[str, list[TrackedProduct]] = defaultdict(list)
    for p in products:
        by_url[p.url].append(p)

    on_sale = _sale_section_urls(session, run, retailer, fetcher)

    for url, group in by_url.items():
        # Save what we have before each network wait, so the database is never held
        # for long: the dashboard can save corrections, notes and sign-ins mid-run,
        # and a crash keeps everything collected so far.
        session.commit()
        try:
            page = fetcher.get(url)
        except FetchError as exc:
            if exc.kind == "blocked":
                raise RetailerBlocked(str(exc)) from exc
            for product in group:
                session.add(Observation(tracked_product_id=product.id, run_id=run.id, url=url,
                                        status="error", error=f"{exc.kind}: {exc}"))
                if exc.kind == "not_found":
                    _mark_removed(session, run, product, "page_not_found")
                else:
                    _record_failure(session, run, product)
            continue

        page_data = extract_product(page.text, page.url, retailer.selectors, retailer.currency)
        snippet = raw_snippet(page.text)
        for product in group:
            prev = last_ok_observation(session, product.id)
            extracted = _apply_sale_section(page_data, prev) if url in on_sale else page_data
            verdict = quality.check(extracted, prev.effective_price if prev else None)
            obs = Observation(
                tracked_product_id=product.id,
                run_id=run.id,
                url=url,
                name=extracted.name,
                price=extracted.price,
                sale_price=extracted.sale_price,
                currency=extracted.currency,
                promo_text=extracted.promo_text,
                stock_status=extracted.stock_status,
                sizes_in_stock=extracted.sizes_in_stock,
                materials=extracted.materials,
                dimensions=extracted.dimensions,
                colours=extracted.colours,
                image_url=extracted.image_url,
                extraction_method=extracted.method,
                status=verdict.status,
                error=verdict.reason,
                raw_snippet=snippet,
            )
            session.add(obs)
            if verdict.status == "rejected":
                _record_failure(session, run, product)
                continue
            if verdict.status == "flagged":
                run.listings_flagged += 1
                continue

            run.listings_ok += 1
            product.consecutive_failures = 0
            product.last_seen = utcnow()
            for attr in ("name", "materials", "dimensions", "colours", "image_url"):
                value = getattr(extracted, attr)
                if value:
                    setattr(product, attr, value)
            session.flush()
            alerts.fire(session, product, alerts.diff(prev, obs))


def _label_tracked(session: Session, retailer: RetailerConfig, labeller: Labeller) -> None:
    """Label every tracked product from its scraped details (name, colours,
    materials). Only new or changed descriptions are sent to the labeller."""
    products = session.scalars(
        select(TrackedProduct).where(TrackedProduct.retailer == retailer.key, TrackedProduct.active.is_(True))
    ).all()
    range_names = {p.url: p.category for p in products}
    listings = describe(session, list(range_names))  # keeps any saved "where it was listed" hint
    for item in listings:
        item.retailer_category = item.retailer_category or range_names[item.url]
    labels = label_listings(session, listings, labeller)

    # Better information can show a product doesn't belong in a labelled range
    # (e.g. the page reveals it's men's). Drop it quietly: it was never in the
    # range, so this is not a "removed" alert.
    reconcile_membership(session, list(labels))


def run_retailer(
    session: Session, retailer: RetailerConfig, fetcher: PoliteFetcher, labeller: Labeller | None = None
) -> ScrapeRun:
    if not retailer.enabled:
        raise RetailerDisabled(
            f"{retailer.name} is not enabled. Record its legal and robots.txt review in "
            f"retailers/{retailer.key}.yaml and set enabled: true first."
        )
    fetcher.min_interval = max(fetcher.min_interval, retailer.rate_limit_seconds)
    run = ScrapeRun(retailer=retailer.key)
    session.add(run)
    session.commit()  # visible as "running" straight away
    start_pages = fetcher.pages_fetched
    labeller = labeller or default_labeller()
    try:
        _discover(session, run, retailer, fetcher, labeller)
        _scrape_listings(session, run, retailer, fetcher)
        _label_tracked(session, retailer, labeller)
        rate = run.success_rate
        run.status = "ok" if rate is None or rate >= HEALTHY_SUCCESS_RATE else "degraded"
    except RetailerBlocked as exc:
        # Never work around a block: stop and hand it to a person.
        run.status = "blocked"
        run.notes = ((run.notes or "") + f"\nBLOCKED: {exc}. Needs a person; do not retry.").strip()
        log.error("%s blocked the crawler: %s", retailer.name, exc)
    finally:
        run.pages_fetched = fetcher.pages_fetched - start_pages
        run.finished_at = utcnow()
    return run


def purge_old_snippets(session: Session, now: datetime | None = None) -> int:
    cutoff = (now or datetime.now(timezone.utc)) - SNIPPET_RETENTION
    result = session.execute(
        update(Observation)
        .where(Observation.scraped_at < cutoff, Observation.raw_snippet.is_not(None))
        .values(raw_snippet=None)
    )
    return result.rowcount or 0
