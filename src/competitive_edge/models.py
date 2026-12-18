"""Phase 1 data model (see docs/PRD.md, "Data model").

Every customer-owned row carries account_id so each company sees only its own
data. Observations are append-only: one row per tracked product per run, never
edited, so price and stock history is never lost.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Account(Base):
    """One customer company."""

    __tablename__ = "account"

    id: Mapped[int] = mapped_column(primary_key=True)
    company_name: Mapped[str] = mapped_column(String(200), unique=True)
    plan: Mapped[str] = mapped_column(String(50), default="pilot")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    users: Mapped[list[User]] = relationship(back_populates="account")
    competitors: Mapped[list[Competitor]] = relationship(back_populates="account")


class User(Base):
    """A teammate in a customer company."""

    __tablename__ = "user"

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("account.id"), index=True)
    email: Mapped[str] = mapped_column(String(320), unique=True)
    role: Mapped[str] = mapped_column(String(20), default="member")  # admin | member
    name: Mapped[str | None] = mapped_column(String(200))
    password_hash: Mapped[str | None] = mapped_column(String(300))  # None until the invite is accepted
    # Only a hash of the invite token is stored; the link itself is shown once.
    invite_token_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    invite_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    digest: Mapped[str] = mapped_column(String(10), default="daily")  # daily | weekly | off
    # Competitive Edge staff (not a customer role): reviews and approves new websites.
    is_operator: Mapped[bool] = mapped_column(Boolean, default=False)
    last_digest_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    account: Mapped[Account] = relationship(back_populates="users")


class Competitor(Base):
    """A brand being watched. The customer's own brand is one too (Phase 2)."""

    __tablename__ = "competitor"
    __table_args__ = (UniqueConstraint("account_id", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("account.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    website: Mapped[str | None] = mapped_column(String(500))
    is_own_brand: Mapped[bool] = mapped_column(Boolean, default=False)

    account: Mapped[Account] = relationship(back_populates="competitors")
    ranges: Mapped[list[WatchedRange]] = relationship(back_populates="competitor")


class WatchedRange(Base):
    """A competitor's range at one retailer.

    kind "category": every product on a category page.
    kind "sitemap":  every product in the retailer's product sitemap whose
                     standard labels match label_filter, e.g.
                     {"department": "womens", "category": "socks"}. This sees the
                     whole range even where category pages can't be paged through.
    label_filter also applies to category ranges, dropping things the retailer
    merchandised into the category (a gift card on a socks page).
    """

    __tablename__ = "watched_range"
    __table_args__ = (UniqueConstraint("account_id", "url", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("account.id"), index=True)
    competitor_id: Mapped[int] = mapped_column(ForeignKey("competitor.id"), index=True)
    retailer: Mapped[str] = mapped_column(String(50))  # key into retailers/*.yaml
    name: Mapped[str] = mapped_column(String(100))  # shown to the customer, e.g. "Women's socks"
    kind: Mapped[str] = mapped_column(String(10), default="category")  # category | sitemap
    label_filter: Mapped[dict | None] = mapped_column(JSON)
    # Sitemap ranges only: the retailer's own category pages for this range. Their
    # products are added to the sitemap's (which can be incomplete), and where a
    # product is listed tells the labeller what it is ("womens socks").
    seed_urls: Mapped[list | None] = mapped_column(JSON)
    url: Mapped[str] = mapped_column(String(1000))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_discovered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    competitor: Mapped[Competitor] = relationship(back_populates="ranges")


class TrackedProduct(Base):
    """A product listing found in a watched range or added by URL/CSV."""

    __tablename__ = "tracked_product"
    __table_args__ = (UniqueConstraint("account_id", "url"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("account.id"), index=True)
    competitor_id: Mapped[int] = mapped_column(ForeignKey("competitor.id"), index=True)
    range_id: Mapped[int | None] = mapped_column(ForeignKey("watched_range.id"), index=True)
    retailer: Mapped[str] = mapped_column(String(50))
    url: Mapped[str] = mapped_column(String(1000))
    source: Mapped[str] = mapped_column(String(10), default="url")  # range | url | csv

    # Latest known descriptive fields, refreshed from each good observation.
    name: Mapped[str | None] = mapped_column(String(500))
    category: Mapped[str | None] = mapped_column(String(100))
    materials: Mapped[str | None] = mapped_column(Text)
    dimensions: Mapped[str | None] = mapped_column(Text)
    colours: Mapped[list | None] = mapped_column(JSON)
    image_url: Mapped[str | None] = mapped_column(String(1000))

    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # left_range | page_not_found | relabelled
    removed_reason: Mapped[str | None] = mapped_column(String(30))
    active: Mapped[bool] = mapped_column(Boolean, default=True)

    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False)

    linked_own_product_id: Mapped[int | None] = mapped_column(ForeignKey("tracked_product.id"))

    observations: Mapped[list[Observation]] = relationship(
        back_populates="product", order_by="Observation.scraped_at"
    )


class ScrapeRun(Base):
    """Status log for one run against one retailer."""

    __tablename__ = "scrape_run"

    id: Mapped[int] = mapped_column(primary_key=True)
    retailer: Mapped[str] = mapped_column(String(50), index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pages_fetched: Mapped[int] = mapped_column(Integer, default=0)
    listings_ok: Mapped[int] = mapped_column(Integer, default=0)
    listings_failed: Mapped[int] = mapped_column(Integer, default=0)
    listings_flagged: Mapped[int] = mapped_column(Integer, default=0)
    products_added: Mapped[int] = mapped_column(Integer, default=0)
    products_removed: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="running")  # running|ok|degraded|blocked|failed
    notes: Mapped[str | None] = mapped_column(Text)

    @property
    def success_rate(self) -> float | None:
        total = self.listings_ok + self.listings_failed + self.listings_flagged
        return None if total == 0 else self.listings_ok / total


class Observation(Base):
    """One scrape of one tracked product in one run. Never edited.

    status:
      ok          - good data, used by dashboard and alerts
      flagged     - quarantined by a quality check (e.g. >50% price move);
                    held back from dashboard and alerts until confirmed
      rejected    - failed a hard check (e.g. zero price)
      error       - page could not be fetched or parsed
    """

    __tablename__ = "observation"

    id: Mapped[int] = mapped_column(primary_key=True)
    tracked_product_id: Mapped[int] = mapped_column(ForeignKey("tracked_product.id"), index=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("scrape_run.id"), index=True)
    scraped_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    url: Mapped[str] = mapped_column(String(1000))

    name: Mapped[str | None] = mapped_column(String(500))
    price: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))  # regular price
    sale_price: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    currency: Mapped[str | None] = mapped_column(String(3))
    promo_text: Mapped[str | None] = mapped_column(Text)
    stock_status: Mapped[str | None] = mapped_column(String(20))  # in_stock|out_of_stock|limited|unknown
    sizes_in_stock: Mapped[list | None] = mapped_column(JSON)
    materials: Mapped[str | None] = mapped_column(Text)
    dimensions: Mapped[str | None] = mapped_column(Text)
    colours: Mapped[list | None] = mapped_column(JSON)
    image_url: Mapped[str | None] = mapped_column(String(1000))

    extraction_method: Mapped[str | None] = mapped_column(String(20))  # jsonld|selectors|mixed
    status: Mapped[str] = mapped_column(String(10), default="ok")
    error: Mapped[str | None] = mapped_column(Text)
    raw_snippet: Mapped[str | None] = mapped_column(Text)  # purged after 30 days

    product: Mapped[TrackedProduct] = relationship(back_populates="observations")

    @property
    def effective_price(self) -> Decimal | None:
        return self.sale_price if self.sale_price is not None else self.price


class ListingLabel(Base):
    """Standard labels for a product listing (see taxonomy.py).

    Keyed by URL rather than account: labels describe a public product, so a
    listing watched by several customers is labelled once.
    """

    __tablename__ = "listing_label"

    url: Mapped[str] = mapped_column(String(1000), primary_key=True)
    department: Mapped[str] = mapped_column(String(20))
    category: Mapped[str] = mapped_column(String(30), index=True)
    style: Mapped[str] = mapped_column(String(30))
    pack_size: Mapped[int] = mapped_column(Integer, default=1)
    colour_family: Mapped[str] = mapped_column(String(20))
    main_fibre: Mapped[str] = mapped_column(String(20))
    # Where the retailer listed it (e.g. "womens socks hosiery casual"). Kept, so a
    # product that scrolls off a category page doesn't lose what it was labelled from.
    hint: Mapped[str | None] = mapped_column(String(300))
    source: Mapped[str] = mapped_column(String(20))  # llm | rules | manual
    model: Mapped[str | None] = mapped_column(String(50))
    taxonomy_version: Mapped[int] = mapped_column(Integer)
    input_hash: Mapped[str] = mapped_column(String(64))  # relabel when the description changes
    labelled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SiteRequest(Base):
    """A customer asked to track a new website. Checked automatically, then
    approved or declined by an operator (the terms-of-use decision stays human)."""

    __tablename__ = "site_request"

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("account.id"), index=True)
    requested_by: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    url: Mapped[str] = mapped_column(String(500))
    domain: Mapped[str] = mapped_column(String(255), index=True)
    # checking | needs_review | approved | declined | blocked | failed
    status: Mapped[str] = mapped_column(String(20), default="checking")
    assessment: Mapped[dict | None] = mapped_column(JSON)
    retailer_key: Mapped[str | None] = mapped_column(String(50))
    hints: Mapped[dict | None] = mapped_column(JSON)  # operator's re-check hints: sitemap, sample pages
    review_notes: Mapped[str | None] = mapped_column(Text)
    reviewed_by: Mapped[str | None] = mapped_column(String(320))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SiteRequestNote(Base):
    """A message on a website request, between the customer and the operator."""

    __tablename__ = "site_request_note"

    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("site_request.id"), index=True)
    author: Mapped[str] = mapped_column(String(320))
    role: Mapped[str] = mapped_column(String(10))  # customer | operator
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class LabelCorrection(Base):
    """A person's fix to a label. Kept as a log (never edited) so the labeller can
    learn from corrections: they become worked examples for Claude."""

    __tablename__ = "label_correction"

    id: Mapped[int] = mapped_column(primary_key=True)
    url: Mapped[str] = mapped_column(String(1000), index=True)
    field: Mapped[str] = mapped_column(String(30))
    old_value: Mapped[str | None] = mapped_column(String(50))
    new_value: Mapped[str] = mapped_column(String(50))
    product_name: Mapped[str | None] = mapped_column(String(500))  # what the labeller saw
    account_id: Mapped[int | None] = mapped_column(ForeignKey("account.id"))
    corrected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AlertRule(Base):
    """A user-set rule: price drop above X%, new launch, new promo, stock change."""

    __tablename__ = "alert_rule"

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("account.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # price_drop|launch|removed|promo|out_of_stock|back_in_stock
    threshold_pct: Mapped[float | None] = mapped_column()  # for price_drop
    competitor_id: Mapped[int | None] = mapped_column(ForeignKey("competitor.id"))
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Alert(Base):
    """An alert fired by a rule, waiting for (or included in) a digest."""

    __tablename__ = "alert"

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("account.id"), index=True)
    rule_id: Mapped[int | None] = mapped_column(ForeignKey("alert_rule.id"))
    kind: Mapped[str] = mapped_column(String(20))
    tracked_product_id: Mapped[int] = mapped_column(ForeignKey("tracked_product.id"), index=True)
    message: Mapped[str] = mapped_column(Text)
    triggered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
