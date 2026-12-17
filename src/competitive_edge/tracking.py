"""Account setup and tracking management (US1-US3)."""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Account, Competitor, TrackedProduct, User, WatchedRange
from .retailers import RetailerConfig, retailer_for_url
from .scraper.discovery import canonical_url
from .taxonomy import ALL_STYLES, CATEGORIES, DEPARTMENTS


class TrackingError(ValueError):
    pass


def get_account(session: Session, company_name: str) -> Account:
    account = session.scalar(select(Account).where(Account.company_name == company_name))
    if account is None:
        raise TrackingError(f"No account called {company_name!r}")
    return account


def create_account(session: Session, company_name: str, admin_email: str) -> Account:
    if session.scalar(select(Account).where(Account.company_name == company_name)):
        raise TrackingError(f"Account {company_name!r} already exists")
    account = Account(company_name=company_name)
    session.add(account)
    session.flush()
    session.add(User(account_id=account.id, email=admin_email.lower(), role="admin"))
    return account


def invite_user(session: Session, account: Account, email: str, role: str = "member") -> User:
    if session.scalar(select(User).where(User.email == email.lower())):
        raise TrackingError(f"{email} already has a login")
    user = User(account_id=account.id, email=email.lower(), role=role)
    session.add(user)
    return user


def get_or_create_competitor(session: Session, account: Account, name: str, website: str | None = None) -> Competitor:
    comp = session.scalar(
        select(Competitor).where(Competitor.account_id == account.id, Competitor.name == name)
    )
    if comp is None:
        comp = Competitor(account_id=account.id, name=name, website=website)
        session.add(comp)
        session.flush()
    elif website and not comp.website:
        comp.website = website
    return comp


def _retailer(url: str, retailers: dict[str, RetailerConfig]) -> RetailerConfig:
    retailer = retailer_for_url(url, retailers)
    if retailer is None:
        known = ", ".join(sorted(d for r in retailers.values() for d in r.domains))
        raise TrackingError(f"{url} is not at a supported retailer ({known})")
    return retailer


def _check_filter(label_filter: dict | None) -> dict | None:
    if not label_filter:
        return None
    allowed = {"department": DEPARTMENTS, "category": list(CATEGORIES), "style": ALL_STYLES}
    for key, value in label_filter.items():
        if key not in allowed:
            raise TrackingError(f"Can't filter on {key!r}; use one of {', '.join(allowed)}")
        for v in value if isinstance(value, list) else [value]:
            if v not in allowed[key]:
                raise TrackingError(f"{v!r} is not a standard {key}; choose from {', '.join(allowed[key])}")
    return label_filter


def _add_range(
    session: Session, account: Account, competitor: str, name: str, url: str, retailer: RetailerConfig,
    kind: str, label_filter: dict | None, seed_urls: list[str] | None = None,
) -> WatchedRange:
    comp = get_or_create_competitor(session, account, competitor)
    existing = session.scalar(select(WatchedRange).where(
        WatchedRange.account_id == account.id, WatchedRange.url == url, WatchedRange.name == name))
    if existing:
        existing.active, existing.label_filter = True, label_filter
        if seed_urls is not None:
            existing.seed_urls = seed_urls
        return existing
    rng = WatchedRange(
        account_id=account.id, competitor_id=comp.id, retailer=retailer.key, name=name, url=url,
        kind=kind, label_filter=label_filter, seed_urls=seed_urls,
    )
    session.add(rng)
    session.flush()
    return rng


def watch_range(
    session: Session, account: Account, competitor: str, name: str, url: str,
    retailers: dict[str, RetailerConfig], label_filter: dict | None = None,
) -> WatchedRange:
    """Watch every product on a category page (optionally only those matching standard labels)."""
    retailer = _retailer(url, retailers)
    return _add_range(session, account, competitor, name, url, retailer, "category", _check_filter(label_filter))


def watch_labelled_range(
    session: Session, account: Account, competitor: str, name: str, retailer_key: str,
    label_filter: dict, retailers: dict[str, RetailerConfig], seed_urls: list[str] | None = None,
) -> WatchedRange:
    """Watch every product at a retailer whose standard labels match, found through
    its product sitemap, e.g. {"department": "womens", "category": "socks"}.

    seed_urls: the retailer's own category pages for the range. Their products are
    added (sitemaps can be incomplete) and tell the labeller what they are."""
    retailer = retailers.get(retailer_key)
    if retailer is None:
        raise TrackingError(f"Unknown retailer {retailer_key!r}")
    for seed in seed_urls or []:
        if not retailer.owns(seed):
            raise TrackingError(f"{seed} is not a {retailer.name} page")
    if not retailer.product_sitemap_url:
        raise TrackingError(f"{retailer.name} has no product_sitemap_url configured")
    if not label_filter:
        raise TrackingError("A labelled range needs at least one label, e.g. category=socks")
    return _add_range(session, account, competitor, name, retailer.product_sitemap_url, retailer,
                      "sitemap", _check_filter(label_filter), seed_urls)


def track_url(
    session: Session, account: Account, competitor: str, url: str,
    retailers: dict[str, RetailerConfig], category: str | None = None, source: str = "url",
) -> tuple[TrackedProduct, bool]:
    """Track one product URL. Returns (product, created)."""
    retailer = _retailer(url, retailers)
    url = canonical_url(url)
    comp = get_or_create_competitor(session, account, competitor)
    existing = session.scalar(
        select(TrackedProduct).where(TrackedProduct.account_id == account.id, TrackedProduct.url == url)
    )
    if existing:
        existing.active, existing.removed_at, existing.removed_reason = True, None, None
        return existing, False
    product = TrackedProduct(
        account_id=account.id, competitor_id=comp.id, retailer=retailer.key,
        url=url, source=source, category=category,
    )
    session.add(product)
    session.flush()
    return product, True


@dataclass
class ImportResult:
    added: int = 0
    already_tracked: int = 0
    errors: list[str] = field(default_factory=list)


def _pick(row: dict[str, str], *names: str) -> str | None:
    lowered = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
    for name in names:
        if lowered.get(name):
            return lowered[name]
    return None


def import_csv(
    session: Session, account: Account, path: Path | str, retailers: dict[str, RetailerConfig],
    default_competitor: str | None = None,
) -> ImportResult:
    """Import product URLs from a customer's existing spreadsheet (saved as CSV).

    Needs a URL column (url / link / product url). Competitor (competitor / brand)
    and category (category / sub-category) columns are used when present.
    """
    result = ImportResult()
    with open(path, newline="", encoding="utf-8-sig") as f:
        for line_no, row in enumerate(csv.DictReader(f), start=2):
            url = _pick(row, "url", "link", "product url", "product link")
            if not url:
                result.errors.append(f"row {line_no}: no URL")
                continue
            competitor = _pick(row, "competitor", "brand") or default_competitor
            if not competitor:
                result.errors.append(f"row {line_no}: no competitor (add a column or pass --competitor)")
                continue
            category = _pick(row, "category", "sub-category", "subcategory")
            try:
                _, created = track_url(session, account, competitor, url, retailers, category, source="csv")
            except TrackingError as exc:
                result.errors.append(f"row {line_no}: {exc}")
                continue
            if created:
                result.added += 1
            else:
                result.already_tracked += 1
    return result


def set_range_active(session: Session, account: Account, range_id: int, active: bool) -> WatchedRange:
    """Pause or resume a range. Pausing stops scraping its products (history is kept)."""
    rng = session.get(WatchedRange, range_id)
    if rng is None or rng.account_id != account.id:
        raise TrackingError("No such range")
    rng.active = active
    products = session.scalars(select(TrackedProduct).where(
        TrackedProduct.range_id == range_id, TrackedProduct.source == "range")).all()
    for p in products:
        if not active and p.active:
            p.active, p.removed_reason = False, "paused"
        elif active and not p.active and p.removed_reason == "paused":
            p.active, p.removed_reason = True, None
    return rng


def range_summary(session: Session, account: Account) -> list[dict]:
    from sqlalchemy import func

    counts = dict(session.execute(
        select(TrackedProduct.range_id, func.count()).where(
            TrackedProduct.account_id == account.id, TrackedProduct.active.is_(True)).group_by(TrackedProduct.range_id)
    ).all())
    rows = session.execute(
        select(WatchedRange, Competitor.name).join(Competitor, Competitor.id == WatchedRange.competitor_id)
        .where(WatchedRange.account_id == account.id).order_by(WatchedRange.id)
    ).all()
    return [{"range": r, "competitor": c, "products": counts.get(r.id, 0)} for r, c in rows]
