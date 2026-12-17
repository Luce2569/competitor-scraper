"""Local dashboard (PRD: "Dashboard and alerts requirements").

Screens: Overview, Products, Product detail, Data health. Reads the same
database as the scraper. There is no sign-in yet, so it listens on 127.0.0.1
only; sign-in comes before it is ever hosted.

    ce --db sqlite:///pilot.db web      # then open http://127.0.0.1:8050
"""

from __future__ import annotations

import io
import statistics
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import os

from flask import Flask, abort, flash, redirect, render_template, request, send_file, url_for
from sqlalchemy import func, select
from sqlalchemy.engine import Engine

from .. import export
from ..corrections import CorrectionError, correct_labels, recent_corrections, sibling_urls
from ..models import (
    Account,
    Alert,
    Competitor,
    ListingLabel,
    Observation,
    ScrapeRun,
    TrackedProduct,
    WatchedRange,
)
from ..db import session_scope
from ..retailers import load_retailers
from ..scraper.runner import page_hint
from ..taxonomy import CATEGORIES, COLOUR_FAMILIES, DEPARTMENTS, FIBRES, name_from_url

WEEK = timedelta(days=7)
SORTS = {
    "name": lambda r: (r.name or "").lower(),
    "price": lambda r: r.sale_price if r.sale_price is not None else (r.price or Decimal(0)),
    "unit": lambda r: r.unit_price or Decimal(0),
    "pack": lambda r: r.pack_size or 0,
    "new": lambda r: r.first_seen,
}


def _aware(dt: datetime | None) -> datetime | None:
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)  # SQLite drops the zone; we always store UTC
    return dt


def create_app(engine: Engine, retailers_dir: str | None = None) -> Flask:
    app = Flask(__name__)
    app.secret_key = os.urandom(24)  # only for one-off "saved" messages; local use
    retailer_names = {k: r.name for k, r in load_retailers(retailers_dir).items()}

    # -- template helpers -----------------------------------------------------------

    @app.template_filter("money")
    def money(value):
        return "" if value is None else f"${value:,.2f}"

    @app.template_filter("when")
    def when(value):
        value = _aware(value)
        if value is None:
            return "never"
        local = value.astimezone(SYDNEY)
        return f"{local.day} {local:%b %Y}, {local.hour % 12 or 12}:{local:%M} {local:%p}".replace("AM", "am").replace("PM", "pm")

    @app.template_filter("ago")
    def ago(value):
        value = _aware(value)
        if value is None:
            return "never"
        secs = (datetime.now(timezone.utc) - value).total_seconds()
        if secs < 3600:
            return f"{max(1, int(secs // 60))} min ago"
        if secs < 86400:
            return f"{int(secs // 3600)} h ago"
        return f"{int(secs // 86400)} d ago"

    @app.template_filter("label")
    def label(value):
        return "" if not value else str(value).replace("_", " ")

    @app.template_global()
    def source(competitor: str, retailer_key: str) -> str:
        retailer = retailer_names.get(retailer_key, retailer_key)
        return competitor if competitor.lower() == retailer.lower() else f"{competitor} · {retailer}"

    @app.context_processor
    def inject():
        return {"retailer_names": retailer_names, "now": datetime.now(timezone.utc)}

    def account_or_404(session, aid: int) -> Account:
        account = session.get(Account, aid)
        if account is None:
            abort(404)
        return account

    def common(session, account: Account) -> dict:
        return {
            "account": account,
            "accounts": session.scalars(select(Account).order_by(Account.company_name)).all(),
            "sync": session.scalar(select(ScrapeRun).order_by(ScrapeRun.started_at.desc()).limit(1)),
        }

    def filtered_rows(session, account_id: int, args) -> list[export.ProductRow]:
        rows = export.product_table(session, account_id, include_removed=args.get("show") == "removed")
        if args.get("show") == "removed":
            rows = [r for r in rows if r.status == "removed"]
        for key, attr in (("competitor", "competitor"), ("range", "category"), ("department", "department"),
                          ("category", "std_category"), ("style", "style"), ("stock", "stock_status")):
            if args.get(key):
                rows = [r for r in rows if getattr(r, attr) == args[key]]
        if args.get("promo"):
            rows = [r for r in rows if r.sale_price is not None or r.promo_text]
        if args.get("q"):
            q = args["q"].lower()
            rows = [r for r in rows if q in (r.name or "").lower() or q in (r.colours or "").lower()
                    or q in (r.materials or "").lower()]
        sort = args.get("sort", "name")
        rows.sort(key=SORTS.get(sort, SORTS["name"]), reverse=args.get("dir") == "desc")
        return rows

    # -- routes ---------------------------------------------------------------------

    @app.get("/")
    def index():
        with session_scope(engine) as s:
            first = s.scalar(select(Account).order_by(Account.id))
        if first is None:
            return render_template("empty.html")
        return redirect(url_for("overview", aid=first.id))

    @app.get("/a/<int:aid>/")
    def overview(aid: int):
        with session_scope(engine) as s:
            account = account_or_404(s, aid)
            rows = export.product_table(s, aid)
            since = datetime.now(timezone.utc) - WEEK

            def recent(kind: str):
                found = s.execute(
                    select(Alert, TrackedProduct)
                    .join(TrackedProduct, TrackedProduct.id == Alert.tracked_product_id)
                    .where(Alert.account_id == aid, Alert.kind == kind, Alert.triggered_at >= since)
                    .order_by(Alert.triggered_at.desc())
                ).all()
                return [{"alert": a, "product": p} for a, p in found]

            by_id = {r.product_id: r for r in rows}
            promotions = sorted((r for r in rows if r.sale_price is not None or r.promo_text),
                                key=lambda r: (r.sale_price or r.price or 0))
            ladder = _price_ladder(rows)
            retailers_used = sorted({r.retailer for r in rows})
            last_runs = {}
            for key in retailers_used:
                last_runs[key] = s.scalar(select(ScrapeRun).where(ScrapeRun.retailer == key)
                                          .order_by(ScrapeRun.started_at.desc()).limit(1))
            first_run = s.scalar(select(func.min(ScrapeRun.started_at)))
            ctx = dict(
                common(s, account),
                rows=rows,
                tiles={
                    "tracked": len(rows),
                    "new": sum(1 for r in rows if _aware(r.first_seen) >= since),
                    "promo": len(promotions),
                    "oos": sum(1 for r in rows if r.stock_status == "out_of_stock"),
                },
                launches=recent("launch"),
                drops=recent("price_drop"),
                removed=recent("removed"),
                stock_outs=recent("out_of_stock"),
                promotions=promotions[:8],
                latest=sorted(rows, key=lambda r: (r.first_seen, r.product_id), reverse=True)[:12],
                ladder=ladder,
                last_runs=last_runs,
                just_started=first_run is not None and datetime.now(timezone.utc) - _aware(first_run) < timedelta(days=1),
                by_id=by_id,
            )
            return render_template("overview.html", **ctx)

    @app.get("/a/<int:aid>/products")
    def products(aid: int):
        with session_scope(engine) as s:
            account = account_or_404(s, aid)
            all_rows = export.product_table(s, aid)
            rows = filtered_rows(s, aid, request.args)
            options = {
                "competitor": sorted({r.competitor for r in all_rows}),
                "range": sorted({r.category for r in all_rows if r.category}),
                "department": sorted({r.department for r in all_rows if r.department}),
                "category": sorted({r.std_category for r in all_rows if r.std_category}),
                "style": sorted({r.style for r in all_rows if r.style}),
            }
            return render_template("products.html", **common(s, account), rows=rows, options=options,
                                   args=request.args, total=len(all_rows))

    @app.get("/a/<int:aid>/products.<fmt>")
    def download(aid: int, fmt: str):
        if fmt not in ("xlsx", "csv"):
            abort(404)
        with session_scope(engine) as s:
            account = account_or_404(s, aid)
            rows = filtered_rows(s, aid, request.args)
        stamp = datetime.now(SYDNEY).strftime("%Y-%m-%d")
        name = f"{account.company_name} competitor products {stamp}.{fmt}"
        buf = io.BytesIO()
        if fmt == "xlsx":
            export.workbook(rows).save(buf)
            mimetype = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        else:
            text = io.StringIO()
            import csv
            writer = csv.writer(text)
            writer.writerow(export.COLUMNS)
            for r in rows:
                writer.writerow(["" if v is None else v for v in r.values()])
            buf.write(text.getvalue().encode("utf-8-sig"))
            mimetype = "text/csv"
        buf.seek(0)
        return send_file(buf, mimetype=mimetype, as_attachment=True, download_name=name)

    @app.get("/a/<int:aid>/products/<int:pid>")
    def product(aid: int, pid: int):
        with session_scope(engine) as s:
            account = account_or_404(s, aid)
            p = s.get(TrackedProduct, pid)
            if p is None or p.account_id != aid:  # never show another account's product
                abort(404)
            competitor = s.get(Competitor, p.competitor_id)
            label = s.get(ListingLabel, p.url)
            observations = s.scalars(select(Observation).where(Observation.tracked_product_id == pid)
                                     .order_by(Observation.scraped_at)).all()
            ok = [o for o in observations if o.status == "ok"]
            series = [{
                "t": _aware(o.scraped_at).isoformat(),
                "price": float(o.effective_price) if o.effective_price is not None else None,
                "regular": float(o.price) if o.price is not None else None,
                "sale": o.sale_price is not None,
                "stock": o.stock_status,
            } for o in ok]
            alerts = s.scalars(select(Alert).where(Alert.tracked_product_id == pid)
                               .order_by(Alert.triggered_at.desc())).all()
            latest = ok[-1] if ok else None
            return render_template("product.html", **common(s, account), p=p, competitor=competitor,
                                   label=label, observations=list(reversed(observations)), latest=latest,
                                   series=series, alerts=alerts)

    # -- labels -------------------------------------------------------------------

    def range_hints(session, aid: int) -> set[str]:
        """Where this account's ranges look: each range's own page and its category pages."""
        hints = set()
        for rng in session.scalars(select(WatchedRange).where(WatchedRange.account_id == aid)):
            if rng.kind != "sitemap":
                hints.add(page_hint(rng.url))
            hints.update(page_hint(s) for s in rng.seed_urls or [])
            hints.add(rng.name)
        return hints

    @app.get("/a/<int:aid>/labels")
    def labels(aid: int):
        with session_scope(engine) as s:
            account = account_or_404(s, aid)
            tracked = {p.url: p for p in s.scalars(select(TrackedProduct).where(TrackedProduct.account_id == aid))}
            scope = request.args.get("scope", "ranges")
            query = select(ListingLabel)
            if scope != "all":
                # Near your ranges: tracked, or listed on one of your ranges' category pages.
                hints = range_hints(s, aid)
                query = query.where(ListingLabel.url.in_(list(tracked)) | ListingLabel.hint.in_(hints))
            for key in ("department", "category", "style", "source"):
                if request.args.get(key):
                    query = query.where(getattr(ListingLabel, key) == request.args[key])
            rows = s.scalars(query.order_by(ListingLabel.category, ListingLabel.style, ListingLabel.url)).all()
            items = []
            q = (request.args.get("q") or "").lower()
            for row in rows:
                p = tracked.get(row.url)
                name = (p.name if p and p.name else None) or name_from_url(row.url)
                in_range = bool(p and p.active)
                if q and q not in name.lower():
                    continue
                if request.args.get("status") == "in" and not in_range:
                    continue
                gone = bool(p and p.removed_reason == "page_not_found")
                if request.args.get("status") == "out" and (in_range or gone):
                    continue
                items.append({"label": row, "name": name, "product": p, "in_range": in_range})
            shown = items[:300]
            return render_template("labels.html", **common(s, account), items=shown, total=len(items),
                                   args=request.args, departments=DEPARTMENTS, categories=CATEGORIES,
                                   corrections=recent_corrections(s, 12))

    @app.route("/a/<int:aid>/labels/edit", methods=["GET", "POST"])
    def edit_labels(aid: int):
        url = request.values.get("url", "")
        back = request.values.get("next") or url_for("labels", aid=aid)
        if not back.startswith("/") or back.startswith("//"):  # only ever redirect within this app
            back = url_for("labels", aid=aid)
        with session_scope(engine) as s:
            account = account_or_404(s, aid)
            label = s.get(ListingLabel, url)
            product = s.scalar(select(TrackedProduct).where(TrackedProduct.url == url, TrackedProduct.account_id == aid))
            if label is None and product is None:
                abort(404)
            siblings = sibling_urls(s, url)
            error = None
            if request.method == "POST":
                try:
                    changed = correct_labels(s, url, request.form.to_dict(), account_id=aid,
                                             include_siblings=bool(request.form.get("siblings")))
                except CorrectionError as exc:
                    error = str(exc)
                else:
                    flash(f"Saved. {len(changed)} listing{'s' if len(changed) != 1 else ''} updated; "
                          "these labels won't be overwritten.")
                    return redirect(back)
            name = (product.name if product and product.name else None) or name_from_url(url)
            return render_template("label_edit.html", **common(s, account), url=url, label=label, product=product,
                                   name=name, siblings=siblings, back=back, error=error, form=request.form,
                                   departments=DEPARTMENTS, categories=CATEGORIES, colours=COLOUR_FAMILIES, fibres=FIBRES)

    @app.get("/a/<int:aid>/health")
    def health(aid: int):
        with session_scope(engine) as s:
            account = account_or_404(s, aid)
            runs = s.scalars(select(ScrapeRun).order_by(ScrapeRun.started_at.desc()).limit(30)).all()
            failing = s.scalars(select(TrackedProduct).where(
                TrackedProduct.account_id == aid, TrackedProduct.active.is_(True),
                TrackedProduct.consecutive_failures > 0).order_by(TrackedProduct.consecutive_failures.desc())).all()
            removed = s.execute(select(TrackedProduct.removed_reason, func.count()).where(
                TrackedProduct.account_id == aid, TrackedProduct.active.is_(False)).group_by(TrackedProduct.removed_reason)).all()
            ranges = s.execute(select(WatchedRange, Competitor.name).join(Competitor, Competitor.id == WatchedRange.competitor_id)
                               .where(WatchedRange.account_id == aid)).all()
            labels_by_source = dict(s.execute(select(ListingLabel.source, func.count()).group_by(ListingLabel.source)).all())
            return render_template("health.html", **common(s, account), runs=runs, failing=failing,
                                   removed=dict(removed), ranges=ranges, labels_by_source=labels_by_source)

    return app


def _price_ladder(rows: list[export.ProductRow]) -> list[dict]:
    """Price per item by competitor x standard category x style: entry, middle and top."""
    groups: dict[tuple, list[Decimal]] = defaultdict(list)
    for r in rows:
        if r.unit_price is not None and r.std_category:
            groups[(r.competitor, r.std_category, r.style or "other")].append(r.unit_price)
    out = []
    for (competitor, category, style), prices in sorted(groups.items()):
        out.append({
            "competitor": competitor, "category": category, "style": style, "count": len(prices),
            "low": min(prices), "median": Decimal(str(statistics.median(prices))).quantize(Decimal("0.01")),
            "high": max(prices),
        })
    return out


from zoneinfo import ZoneInfo  # noqa: E402  (needs the tzdata package on Windows)

SYDNEY = ZoneInfo("Australia/Sydney")
