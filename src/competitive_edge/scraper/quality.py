"""Rule-based data quality checks, run on every observation (PRD: "Data quality checks").

Hard failures are `rejected`. Suspicious values are `flagged`, i.e. quarantined:
stored, but held back from the dashboard and alerts until a person (or later the
AI scrape monitor) confirms them, so customers never get a false price-drop email.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from .extract import ExtractedProduct

MAX_PRICE_CHANGE = Decimal("0.5")  # 50%


@dataclass
class Verdict:
    status: str  # ok | flagged | rejected
    reason: str | None = None


def check(new: ExtractedProduct, last_good_price: Decimal | None) -> Verdict:
    if new.price is None:
        return Verdict("rejected", "no price found")
    effective = new.sale_price if new.sale_price is not None else new.price
    if new.price <= 0 or effective <= 0:
        return Verdict("rejected", "zero or negative price")
    if new.sale_price is not None and new.sale_price > new.price:
        return Verdict("flagged", "sale price above regular price")
    if last_good_price:
        change = abs(effective - last_good_price) / last_good_price
        if change > MAX_PRICE_CHANGE:
            return Verdict(
                "flagged", f"price moved {change:.0%} ({last_good_price} -> {effective}); held for review"
            )
    return Verdict("ok")
