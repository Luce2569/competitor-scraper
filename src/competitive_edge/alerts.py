"""Change detection and alert rules (PRD: "Alerts").

Only `ok` observations are compared, so quarantined data never fires an alert.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Alert, AlertRule, Observation, TrackedProduct

# Used when an account has not set any rules of its own.
DEFAULT_RULES = (
    ("price_drop", 10.0),
    ("launch", None),
    ("removed", None),
    ("promo", None),
    ("out_of_stock", None),
    ("back_in_stock", None),
)


@dataclass
class Change:
    kind: str
    message: str
    drop_pct: float | None = None


def _money(value: Decimal | None) -> str:
    return "n/a" if value is None else f"${value:,.2f}"


def diff(prev: Observation | None, new: Observation) -> list[Change]:
    if prev is None:
        return []
    changes = []
    old_p, new_p = prev.effective_price, new.effective_price
    if old_p and new_p and new_p < old_p:
        pct = float((old_p - new_p) / old_p * 100)
        changes.append(Change("price_drop", f"Price dropped {pct:.0f}%: {_money(old_p)} -> {_money(new_p)}", pct))
    started_sale = new.sale_price is not None and prev.sale_price is None
    new_promo = new.promo_text and new.promo_text != prev.promo_text
    if started_sale or new_promo:
        changes.append(Change("promo", f"New promotion: {new.promo_text or 'on sale at ' + _money(new.sale_price)}"))
    if new.stock_status == "out_of_stock" and prev.stock_status != "out_of_stock":
        changes.append(Change("out_of_stock", "Out of stock"))
    if prev.stock_status == "out_of_stock" and new.stock_status in ("in_stock", "limited"):
        changes.append(Change("back_in_stock", "Back in stock"))
    return changes


def _rules(session: Session, account_id: int) -> list[tuple[str, float | None, int | None]]:
    rows = session.scalars(
        select(AlertRule).where(AlertRule.account_id == account_id, AlertRule.active.is_(True))
    ).all()
    if rows:
        return [(r.kind, r.threshold_pct, r.competitor_id) for r in rows]
    return [(kind, threshold, None) for kind, threshold in DEFAULT_RULES]


def fire(session: Session, product: TrackedProduct, changes: list[Change]) -> list[Alert]:
    fired = []
    rules = _rules(session, product.account_id)
    for change in changes:
        for kind, threshold, competitor_id in rules:
            if kind != change.kind:
                continue
            if competitor_id is not None and competitor_id != product.competitor_id:
                continue
            if kind == "price_drop" and threshold and (change.drop_pct or 0) < threshold:
                continue
            alert = Alert(
                account_id=product.account_id,
                kind=change.kind,
                tracked_product_id=product.id,
                message=change.message,
            )
            session.add(alert)
            fired.append(alert)
            break  # one alert per change, even if several rules match
    return fired
