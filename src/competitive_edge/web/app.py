"""Local dashboard (PRD: "Dashboard and alerts requirements").

Screens: Overview, Products, Product detail, Labels, Data health, Team.
Every page needs a sign-in, and a user only ever sees their own company's
pages (another company's address returns 404). Every form carries a CSRF token.

    ce --db sqlite:///pilot.db web      # then open http://127.0.0.1:8050
"""

from __future__ import annotations

import hmac
import io
import secrets
import statistics
import threading
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import os

from flask import Flask, abort, flash, g, redirect, render_template, request, send_file, session, url_for
from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError

from .. import auth, export, onboarding, tracking
from ..corrections import CorrectionError, correct_labels, recent_corrections, sibling_urls
from ..models import (
    Account,
    Alert,
    User,
    Competitor,
    ListingLabel,
    Observation,
    ScrapeRun,
    SiteRequest,
    SiteRequestNote,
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


PUBLIC_ENDPOINTS = {"login", "invite", "signup", "static"}


def create_app(
    engine: Engine, retailers_dir: str | None = None, secret_key: str | None = None,
    allow_signup: bool | None = None, secure_cookies: bool | None = None,
    run_checks_inline: bool = False, check_fetcher_factory=None,
) -> Flask:
    app = Flask(__name__)
    key = secret_key or os.environ.get("CE_SECRET_KEY")
    if not key:
        raise RuntimeError("Set CE_SECRET_KEY (a long random string) so sign-ins survive restarts.")
    app.secret_key = key
    if secure_cookies is None:
        secure_cookies = os.environ.get("CE_SECURE_COOKIES") == "1"
    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=secure_cookies,  # turn on when served over HTTPS
        PERMANENT_SESSION_LIFETIME=timedelta(days=14),
    )
    if allow_signup is None:
        allow_signup = os.environ.get("CE_ALLOW_SIGNUP") == "1"
    throttle = auth.LoginThrottle()
    retailer_names = {k: r.name for k, r in load_retailers(retailers_dir).items()}

    # -- sign-in, account isolation, CSRF ------------------------------------------------

    def csrf_token() -> str:
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(32)
        return session["csrf"]

    app.jinja_env.globals["csrf_token"] = csrf_token

    @app.before_request
    def guard():
        if request.method == "POST":
            sent = request.form.get("csrf", "")
            if not sent or not hmac.compare_digest(sent, session.get("csrf", "")):
                abort(400, "This form expired. Go back, reload the page and try again.")
        g.user = None
        uid = session.get("uid")
        if uid is not None:
            with session_scope(engine) as s:
                g.user = s.get(User, uid)
                if g.user is not None and not g.user.password_hash:
                    g.user = None
        if request.endpoint in PUBLIC_ENDPOINTS:
            return None
        if g.user is None:
            session.pop("uid", None)
            return redirect(url_for("login", next=request.full_path if request.query_string else request.path))
        aid = (request.view_args or {}).get("aid")
        if aid is not None and aid != g.user.account_id:
            abort(404)  # another company's pages don't exist for you
        return None

    @app.errorhandler(OperationalError)
    def database_busy(exc):
        if "locked" not in str(exc).lower():
            raise exc
        app.logger.warning("Database busy: %s", exc)
        return render_template("busy.html"), 503

    @app.after_request
    def security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        return response

    def safe_next(target: str | None, fallback: str) -> str:
        if target and target.startswith("/") and not target.startswith("//"):
            return target
        return fallback

    def start_session(user: User) -> None:
        session.clear()
        session.permanent = True
        session["uid"] = user.id
        csrf_token()

    def require_admin() -> None:
        if g.user is None or g.user.role != "admin":
            abort(403)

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
        return {"retailer_names": retailer_names, "now": datetime.now(timezone.utc),
                "user": getattr(g, "user", None), "allow_signup": allow_signup}

    def account_or_404(session, aid: int) -> Account:
        account = session.get(Account, aid)
        if account is None:
            abort(404)
        return account

    def common(session, account: Account) -> dict:
        return {
            "account": account,
            "accounts": [account],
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
        return redirect(url_for("overview", aid=g.user.account_id))

    @app.route("/login", methods=["GET", "POST"])
    def login():
        error = None
        email = (request.form.get("email") or "").strip().lower()
        if request.method == "POST":
            keys = (f"email:{email}", f"ip:{request.remote_addr}")
            if throttle.blocked(*keys):
                error = "Too many attempts. Wait 15 minutes and try again."
            else:
                with session_scope(engine) as s:
                    user = auth.authenticate(s, email, request.form.get("password", ""))
                    if user is not None:
                        throttle.clear(*keys)
                        start_session(user)
                        return redirect(safe_next(request.args.get("next"), url_for("overview", aid=user.account_id)))
                throttle.fail(*keys)
                error = "That email and password don't match."
        return render_template("auth.html", mode="login", error=error, email=email)

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    @app.route("/invite/<token>", methods=["GET", "POST"])
    def invite(token: str):
        with session_scope(engine) as s:
            user = auth.user_for_invite(s, token)
            if user is None:
                return render_template("auth.html", mode="invite_invalid"), 404
            company = s.get(Account, user.account_id).company_name
            error = None
            if request.method == "POST":
                try:
                    user = auth.accept_invite(s, token, request.form.get("password", ""), request.form.get("name"))
                except auth.AuthError as exc:
                    error = str(exc)
                else:
                    s.flush()
                    start_session(user)
                    return redirect(url_for("overview", aid=user.account_id))
            return render_template("auth.html", mode="invite", error=error, email=user.email, company=company)

    @app.route("/signup", methods=["GET", "POST"])
    def signup():
        if not allow_signup:
            abort(404)
        error = None
        if request.method == "POST":
            try:
                with session_scope(engine) as s:
                    user = auth.sign_up(s, request.form.get("company", ""), request.form.get("email", ""),
                                        request.form.get("password", ""), request.form.get("name"))
                    s.flush()
                    start_session(user)
                    return redirect(url_for("overview", aid=user.account_id))
            except auth.AuthError as exc:
                error = str(exc)
        return render_template("auth.html", mode="signup", error=error, form=request.form)

    # -- tracking setup (PRD US2, US3) --------------------------------------------------

    def enabled_retailers() -> dict:
        # Read on every request: approving a new website adds a retailer file.
        return {k: r for k, r in load_retailers(retailers_dir).items() if r.enabled}

    @app.before_request
    def refresh_retailer_names():
        retailer_names.clear()
        retailer_names.update({k: r.name for k, r in load_retailers(retailers_dir).items()})
    app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024  # CSV uploads

    @app.get("/a/<int:aid>/tracking")
    def tracking_page(aid: int):
        with session_scope(engine) as s:
            account = account_or_404(s, aid)
            site_requests = s.scalars(select(SiteRequest).where(SiteRequest.account_id == aid)
                                      .order_by(SiteRequest.created_at.desc()).limit(20)).all()
            return render_template("tracking.html", **common(s, account), site_requests=site_requests,
                                   ranges=tracking.range_summary(s, account), retailers=enabled_retailers(),
                                   departments=DEPARTMENTS, categories=CATEGORIES)

    @app.post("/a/<int:aid>/tracking/range")
    def add_range(aid: int):
        require_admin()
        f = request.form
        label_filter = {k: f[k] for k in ("department", "category", "style") if f.get(k)}
        seeds = [u.strip() for u in (f.get("seeds") or "").splitlines() if u.strip()]
        name = (f.get("name") or "").strip()
        competitor = (f.get("competitor") or "").strip()
        with session_scope(engine) as s:
            account = account_or_404(s, aid)
            try:
                if not competitor or not name:
                    raise tracking.TrackingError("Give the competitor and a name for the range.")
                if f.get("retailer") not in enabled_retailers():
                    raise tracking.TrackingError("Choose one of the retailers listed.")
                if "category" not in label_filter:
                    raise tracking.TrackingError("Choose a category.")
                tracking.watch_labelled_range(s, account, competitor, name, f["retailer"], label_filter,
                                              enabled_retailers(), seeds or None)
            except tracking.TrackingError as exc:
                flash(str(exc), "error")
            else:
                flash(f"Watching {competitor}: {name}. Products appear after the next nightly run.")
        return redirect(url_for("tracking_page", aid=aid))

    @app.post("/a/<int:aid>/tracking/urls")
    def add_urls(aid: int):
        require_admin()
        urls = [u.strip() for u in (request.form.get("urls") or "").split() if u.strip()]
        competitor = (request.form.get("competitor") or "").strip()
        added, problems = 0, []
        with session_scope(engine) as s:
            account = account_or_404(s, aid)
            if not competitor:
                flash("Give the competitor these products belong to.", "error")
                return redirect(url_for("tracking_page", aid=aid))
            for url in urls[:500]:
                try:
                    _, created = tracking.track_url(s, account, competitor, url, enabled_retailers(),
                                                    (request.form.get("category") or None))
                    added += created
                except tracking.TrackingError as exc:
                    problems.append(str(exc))
        flash(f"Added {added} product{'s' if added != 1 else ''}."
              + (f" {len(problems)} skipped: {problems[0]}" if problems else ""), "error" if problems and not added else "ok")
        return redirect(url_for("tracking_page", aid=aid))

    @app.post("/a/<int:aid>/tracking/csv")
    def upload_csv(aid: int):
        require_admin()
        upload = request.files.get("file")
        if upload is None or not upload.filename:
            flash("Choose a CSV file to upload.", "error")
            return redirect(url_for("tracking_page", aid=aid))
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "upload.csv")
            upload.save(path)
            with session_scope(engine) as s:
                account = account_or_404(s, aid)
                try:
                    result = tracking.import_csv(s, account, path, enabled_retailers(),
                                                 (request.form.get("competitor") or "").strip() or None)
                except (UnicodeDecodeError, ValueError):
                    flash("That file couldn't be read. Save your spreadsheet as CSV (UTF-8) and try again.", "error")
                    return redirect(url_for("tracking_page", aid=aid))
        msg = f"Imported {result.added} new product{'s' if result.added != 1 else ''}"
        if result.already_tracked:
            msg += f", {result.already_tracked} already tracked"
        if result.errors:
            msg += f", {len(result.errors)} rows skipped (first: {result.errors[0]})"
        flash(msg + ".", "error" if result.errors and not result.added else "ok")
        return redirect(url_for("tracking_page", aid=aid))

    @app.post("/a/<int:aid>/tracking/range/<int:rid>/<action>")
    def toggle_range(aid: int, rid: int, action: str):
        require_admin()
        if action not in ("pause", "resume"):
            abort(404)
        with session_scope(engine) as s:
            account = account_or_404(s, aid)
            try:
                rng = tracking.set_range_active(s, account, rid, action == "resume")
            except tracking.TrackingError:
                abort(404)
            flash(f"{'Resumed' if action == 'resume' else 'Paused'} {rng.name}.")
        return redirect(url_for("tracking_page", aid=aid))

    # -- adding a new website (self-serve, operator-approved) -----------------------------

    def start_check(request_id: int) -> None:
        if run_checks_inline:
            onboarding.run_check(engine, request_id, check_fetcher_factory)
        else:
            threading.Thread(target=onboarding.run_check, args=(engine, request_id, check_fetcher_factory),
                             daemon=True, name=f"site-check-{request_id}").start()

    @app.post("/a/<int:aid>/sites")
    def request_site(aid: int):
        require_admin()
        with session_scope(engine) as s:
            account = account_or_404(s, aid)
            try:
                req = onboarding.request_site(s, account, g.user, request.form.get("url", ""), load_retailers(retailers_dir))
            except onboarding.RequestError as exc:
                flash(str(exc), "error")
                return redirect(url_for("tracking_page", aid=aid))
            rid, domain = req.id, req.domain
        start_check(rid)
        flash(f"Checking {domain}. This takes about a minute; then it goes to our team for a quick review.")
        return redirect(url_for("tracking_page", aid=aid))

    def request_notes(s, rid: int):
        return s.scalars(select(SiteRequestNote).where(SiteRequestNote.request_id == rid)
                         .order_by(SiteRequestNote.created_at)).all()

    def own_request(s, aid: int, rid: int) -> SiteRequest:
        req = s.get(SiteRequest, rid)
        if req is None or req.account_id != aid:
            abort(404)
        return req

    @app.get("/a/<int:aid>/sites/<int:rid>")
    def site_request(aid: int, rid: int):
        with session_scope(engine) as s:
            account = account_or_404(s, aid)
            req = own_request(s, aid, rid)
            return render_template("site_request.html", **common(s, account), req=req, notes=request_notes(s, rid),
                                   a=onboarding.SiteAssessment.from_dict(req.assessment) if req.assessment else None)

    @app.post("/a/<int:aid>/sites/<int:rid>/note")
    def site_request_note(aid: int, rid: int):
        with session_scope(engine) as s:
            own_request(s, aid, rid)
            try:
                onboarding.add_note(s, rid, g.user.email, "customer", request.form.get("body", ""))
            except onboarding.RequestError as exc:
                flash(str(exc), "error")
        return redirect(url_for("site_request", aid=aid, rid=rid))

    @app.post("/a/<int:aid>/sites/<int:rid>/recheck")
    def site_request_recheck(aid: int, rid: int):
        require_admin()
        with session_scope(engine) as s:
            own_request(s, aid, rid)
            try:
                onboarding.prepare_recheck(s, rid)
            except onboarding.RequestError as exc:
                flash(str(exc), "error")
                return redirect(url_for("site_request", aid=aid, rid=rid))
        start_check(rid)
        flash("Checking again. This takes about a minute.")
        return redirect(url_for("site_request", aid=aid, rid=rid))

    @app.post("/ops/sites/<int:rid>/note")
    def ops_note(rid: int):
        require_operator()
        with session_scope(engine) as s:
            try:
                onboarding.add_note(s, rid, g.user.email, "operator", request.form.get("body", ""))
            except onboarding.RequestError as exc:
                flash(str(exc), "error")
        return redirect(url_for("ops_site", rid=rid))

    @app.post("/ops/sites/<int:rid>/recheck")
    def ops_recheck(rid: int):
        require_operator()
        with session_scope(engine) as s:
            try:
                onboarding.prepare_recheck(s, rid, request.form.get("sitemap_url", ""), request.form.get("sample_urls", ""))
            except onboarding.RequestError as exc:
                flash(str(exc), "error")
                return redirect(url_for("ops_site", rid=rid))
        start_check(rid)
        flash("Checking again with your hints. Refresh in a minute.")
        return redirect(url_for("ops_site", rid=rid))

    def require_operator() -> None:
        if g.user is None or not g.user.is_operator:
            abort(404)

    @app.get("/ops/sites")
    def ops_sites():
        require_operator()
        with session_scope(engine) as s:
            account = s.get(Account, g.user.account_id)
            rows = s.execute(select(SiteRequest, Account.company_name).join(Account, Account.id == SiteRequest.account_id)
                             .order_by(SiteRequest.created_at.desc()).limit(200)).all()
            return render_template("ops_sites.html", **common(s, account), rows=rows)

    @app.get("/ops/sites/<int:rid>")
    def ops_site(rid: int):
        require_operator()
        with session_scope(engine) as s:
            account = s.get(Account, g.user.account_id)
            req = s.get(SiteRequest, rid)
            if req is None:
                abort(404)
            company = s.get(Account, req.account_id).company_name
            return render_template("ops_site.html", **common(s, account), req=req, company=company,
                                   notes=request_notes(s, rid),
                                   a=onboarding.SiteAssessment.from_dict(req.assessment) if req.assessment else None)

    @app.post("/ops/sites/<int:rid>/review")
    def ops_review(rid: int):
        require_operator()
        with session_scope(engine) as s:
            try:
                key = onboarding.review_site(s, rid, g.user.email, request.form.get("decision", ""),
                                             request.form.get("terms", ""), request.form.get("notes", ""), retailers_dir)
            except onboarding.RequestError as exc:
                flash(str(exc), "error")
                return redirect(url_for("ops_site", rid=rid))
        flash(f"Approved: switched on as '{key}'. The customer can add ranges now." if key else "Declined.")
        return redirect(url_for("ops_sites"))

    @app.get("/a/<int:aid>/team")
    def team(aid: int):
        with session_scope(engine) as s:
            account = account_or_404(s, aid)
            members = s.scalars(select(User).where(User.account_id == aid).order_by(User.created_at)).all()
            return render_template("team.html", **common(s, account), members=members,
                                   invite_link=session.pop("invite_link", None))

    @app.post("/a/<int:aid>/team/invite")
    def team_invite(aid: int):
        require_admin()
        with session_scope(engine) as s:
            account = account_or_404(s, aid)
            try:
                user, token = auth.create_invite(s, account, request.form.get("email", ""), request.form.get("role", "member"))
            except auth.AuthError as exc:
                flash(str(exc), "error")
            else:
                # Shown once: only a hash is stored. (Emailing it arrives with the digest work.)
                session["invite_link"] = {"email": user.email, "url": url_for("invite", token=token, _external=True)}
        return redirect(url_for("team", aid=aid))

    @app.post("/a/<int:aid>/me/digest")
    def my_digest(aid: int):
        choice = request.form.get("digest")
        if choice not in ("daily", "weekly", "off"):
            abort(400)
        with session_scope(engine) as s:
            s.get(User, g.user.id).digest = choice
        flash({"daily": "You'll get an email after each nightly run that finds changes.",
               "weekly": "You'll get a weekly email on Mondays.", "off": "Email digests turned off."}[choice])
        return redirect(url_for("team", aid=aid))

    @app.post("/a/<int:aid>/team/<int:uid>/remove")
    def team_remove(aid: int, uid: int):
        require_admin()
        with session_scope(engine) as s:
            try:
                auth.remove_user(s, s.get(User, g.user.id), uid)
            except auth.AuthError as exc:
                flash(str(exc), "error")
            else:
                flash("Removed.")
        return redirect(url_for("team", aid=aid))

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
