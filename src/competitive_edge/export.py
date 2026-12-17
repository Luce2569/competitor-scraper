"""Product table and Excel/CSV export (US4, US8)."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Competitor, ListingLabel, TrackedProduct
from .taxonomy import unit_price
from .scraper.runner import last_ok_observation

COLUMNS = [
    "Competitor", "Retailer", "Range", "Name",
    "Department", "Category", "Style", "Pack size", "Colour family", "Main fibre",
    "Price", "Sale price", "Price per item", "Promotion",
    "Stock", "Sizes in stock", "Materials", "Colours", "Dimensions", "Image", "URL",
    "First seen", "Last updated", "Status",
]


@dataclass
class ProductRow:
    competitor: str
    retailer: str
    category: str | None  # the watched range's name
    name: str | None
    department: str | None
    std_category: str | None
    style: str | None
    pack_size: int | None
    colour_family: str | None
    main_fibre: str | None
    price: Decimal | None
    sale_price: Decimal | None
    unit_price: Decimal | None  # effective price / pack size
    promo_text: str | None
    stock_status: str | None
    sizes_in_stock: str | None
    materials: str | None
    colours: str | None
    dimensions: str | None
    image_url: str | None
    url: str
    first_seen: datetime
    last_updated: datetime | None
    status: str
    product_id: int = 0  # for links in the web app; not exported
    competitor_id: int = 0

    def values(self) -> list:
        return [v for k, v in vars(self).items() if k not in ("product_id", "competitor_id")]


def product_table(
    session: Session, account_id: int, competitor: str | None = None, category: str | None = None,
    include_removed: bool = False,
) -> list[ProductRow]:
    """One row per tracked product with its latest good observation.

    Always scoped to one account: a customer only ever sees its own data.
    """
    query = (
        select(TrackedProduct, Competitor.name, ListingLabel)
        .join(Competitor, Competitor.id == TrackedProduct.competitor_id)
        .outerjoin(ListingLabel, ListingLabel.url == TrackedProduct.url)
        .where(TrackedProduct.account_id == account_id)
        .order_by(Competitor.name, TrackedProduct.category, TrackedProduct.name)
    )
    if competitor:
        query = query.where(Competitor.name == competitor)
    if category:
        query = query.where(TrackedProduct.category == category)
    if not include_removed:
        query = query.where(TrackedProduct.active.is_(True))

    rows = []
    for product, comp_name, label in session.execute(query):
        obs = last_ok_observation(session, product.id)
        if not product.active:
            status = "removed"
        elif product.needs_review:
            status = "failing"
        elif obs is None:
            status = "pending"
        else:
            status = "ok"
        rows.append(ProductRow(
            competitor=comp_name,
            retailer=product.retailer,
            category=product.category,
            name=product.name,
            department=label.department if label else None,
            std_category=label.category if label else None,
            style=label.style if label else None,
            pack_size=label.pack_size if label else None,
            colour_family=label.colour_family if label else None,
            main_fibre=label.main_fibre if label else None,
            price=obs.price if obs else None,
            sale_price=obs.sale_price if obs else None,
            unit_price=unit_price(obs.effective_price, label.pack_size if label else 1) if obs else None,
            promo_text=obs.promo_text if obs else None,
            stock_status=obs.stock_status if obs else None,
            sizes_in_stock=", ".join(obs.sizes_in_stock or []) if obs else None,
            materials=product.materials,
            colours=", ".join(product.colours or []),
            dimensions=product.dimensions,
            image_url=product.image_url,
            url=product.url,
            first_seen=product.first_seen,
            last_updated=obs.scraped_at if obs else None,
            status=status,
            product_id=product.id,
            competitor_id=product.competitor_id,
        ))
    return rows


def _cell(value):
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)  # Excel has no time zones; stored in UTC
    if isinstance(value, Decimal):
        return float(value)
    return value


def to_excel(rows: list[ProductRow], path: Path | str) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook(rows).save(path)
    return path


def workbook(rows: list[ProductRow]) -> Workbook:
    wb = Workbook()
    ws = wb.active
    ws.title = "Products"
    ws.append(COLUMNS)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for row in rows:
        ws.append([_cell(v) for v in row.values()])
    for idx, col in enumerate(COLUMNS, start=1):
        letter = get_column_letter(idx)
        if col in ("Price", "Sale price", "Price per item"):
            for cell in ws[letter][1:]:
                cell.number_format = '"$"#,##0.00'
        if col in ("First seen", "Last updated"):
            for cell in ws[letter][1:]:
                cell.number_format = "yyyy-mm-dd hh:mm"
        ws.column_dimensions[letter].width = 40 if col in ("Name", "URL", "Image") else 16
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    return wb


def to_csv(rows: list[ProductRow], path: Path | str) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(COLUMNS)
        for row in rows:
            writer.writerow(["" if v is None else v for v in row.values()])
    return path
