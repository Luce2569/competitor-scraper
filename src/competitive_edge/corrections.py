"""People correcting labels.

A correction is saved as a "manual" label, which no labeller ever overwrites, and
logged in label_correction. The log is how the labeller improves: once Claude
labelling is on, recent corrections are given to it as worked examples.

Labels describe a public product, so they are shared: a correction made by one
account applies wherever that listing is tracked.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import LabelCorrection, ListingLabel, TrackedProduct, WatchedRange, utcnow
from .labelling import matches
from .taxonomy import CATEGORIES, COLOUR_FAMILIES, DEPARTMENTS, FIBRES, TAXONOMY_VERSION, Labels

FIELDS = ("department", "category", "style", "pack_size", "colour_family", "main_fibre")


class CorrectionError(ValueError):
    pass


def validate(changes: dict) -> dict:
    """Check a submitted label set against the taxonomy; return it cleaned."""
    out = {}
    try:
        out["pack_size"] = int(changes.get("pack_size") or 1)
    except ValueError as exc:
        raise CorrectionError("Pack size must be a whole number") from exc
    if not 1 <= out["pack_size"] <= 50:
        raise CorrectionError("Pack size must be between 1 and 50")
    for field, allowed in (("department", DEPARTMENTS), ("category", list(CATEGORIES)),
                           ("colour_family", COLOUR_FAMILIES), ("main_fibre", FIBRES)):
        if changes.get(field) not in allowed:
            raise CorrectionError(f"{changes.get(field)!r} is not a valid {field.replace('_', ' ')}")
        out[field] = changes[field]
    if changes.get("style") not in CATEGORIES[out["category"]]:
        raise CorrectionError(f"{changes.get('style')!r} is not a style of {out['category']}")
    out["style"] = changes["style"]
    return out


def sibling_urls(session: Session, url: str) -> list[str]:
    """Other colourways of the same product: same retailer, same product name."""
    product = session.scalar(select(TrackedProduct).where(TrackedProduct.url == url, TrackedProduct.name.is_not(None)))
    if product is None:
        return []
    return sorted({u for (u,) in session.execute(select(TrackedProduct.url).where(
        TrackedProduct.retailer == product.retailer, TrackedProduct.name == product.name, TrackedProduct.url != url))})


def correct_labels(
    session: Session, url: str, changes: dict, account_id: int | None = None, include_siblings: bool = False
) -> list[str]:
    """Save corrected labels for a listing (and optionally its other colourways).
    Returns every URL changed."""
    new = validate(changes)
    urls = [url] + (sibling_urls(session, url) if include_siblings else [])
    names = {u: n for u, n in session.execute(select(TrackedProduct.url, TrackedProduct.name).where(TrackedProduct.url.in_(urls)))}
    for u in urls:
        row = session.get(ListingLabel, u)
        if row is None:
            row = ListingLabel(url=u, taxonomy_version=TAXONOMY_VERSION, input_hash="manual", **Labels(**new).__dict__)
            session.add(row)
            old = {}
        else:
            old = {f: getattr(row, f) for f in FIELDS}
        for field in FIELDS:
            if old.get(field) != new[field]:
                session.add(LabelCorrection(url=u, field=field, old_value=None if old.get(field) is None else str(old[field]),
                                            new_value=str(new[field]), product_name=names.get(u), account_id=account_id))
            setattr(row, field, new[field])
        row.source, row.model, row.labelled_at, row.taxonomy_version = "manual", None, utcnow(), TAXONOMY_VERSION
    session.flush()
    reconcile_membership(session, urls)
    return urls


def reconcile_membership(session: Session, urls: list[str]) -> None:
    """Products in a labelled range follow their labels right away: dropped quietly
    when they stop matching, restored when a correction makes them match again.
    (Listings not tracked yet join their range on the next run.)"""
    products = session.scalars(select(TrackedProduct).where(TrackedProduct.url.in_(urls), TrackedProduct.source == "range")).all()
    if not products:
        return
    filters = {r.id: r.label_filter for r in session.scalars(
        select(WatchedRange).where(WatchedRange.id.in_({p.range_id for p in products}), WatchedRange.label_filter.is_not(None)))}
    for p in products:
        if p.range_id not in filters:
            continue
        fits = matches(session.get(ListingLabel, p.url), filters[p.range_id])
        if p.active and not fits:
            p.active, p.removed_at, p.removed_reason = False, utcnow(), "relabelled"
        elif not p.active and fits and p.removed_reason == "relabelled":
            p.active, p.removed_at, p.removed_reason = True, None, None


def recent_corrections(session: Session, limit: int = 40) -> list[LabelCorrection]:
    return session.scalars(select(LabelCorrection).order_by(LabelCorrection.corrected_at.desc()).limit(limit)).all()
