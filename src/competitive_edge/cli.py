"""Command-line interface for the scraper pilot.

    ce init-db
    ce account create "Acme Socks" --admin founder@acme.example
    ce watch-range --account "Acme Socks" --competitor Bonds --category socks <category url>
    ce track --account "Acme Socks" --competitor Bonds <product url> [...]
    ce import-csv --account "Acme Socks" sheet.csv
    ce retailers
    ce robots-check kmart bigw bonds
    ce run bonds
    ce products --account "Acme Socks"
    ce export --account "Acme Socks" --out exports/acme.xlsx
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from urllib.parse import urlparse

from sqlalchemy import select

from . import export, tracking
from .db import init_db, make_engine, session_scope
from .models import Observation, ScrapeRun, TrackedProduct
from .retailers import load_retailers
from .scraper.discovery import canonical_url
from .taxonomy import name_from_url
from .scraper.fetcher import PoliteFetcher
from .scraper.runner import RetailerDisabled, purge_old_snippets, run_retailer


def _table(rows: list[list], headers: list[str]) -> str:
    cells = [headers] + [["" if v is None else str(v) for v in r] for r in rows]
    widths = [min(max(len(r[i]) for r in cells), 50) for i in range(len(headers))]
    lines = []
    for n, r in enumerate(cells):
        lines.append("  ".join(v[:50].ljust(w) for v, w in zip(r, widths)))
        if n == 0:
            lines.append("  ".join("-" * w for w in widths))
    return "\n".join(lines)


def cmd_init_db(args, engine, retailers):
    init_db(engine)
    print(f"Database ready: {engine.url}")


def _invite_url(args, token: str) -> str:
    return f"{args.base_url.rstrip('/')}/invite/{token}"


def cmd_account(args, engine, retailers):
    from . import auth

    with session_scope(engine) as s:
        try:
            if args.action == "create":
                if not args.admin:
                    raise tracking.TrackingError("--admin EMAIL is required")
                acc = tracking.create_account(s, args.name, args.admin)
                s.flush()
                _, token = auth.create_invite(s, acc, args.admin, role="admin")
                print(f"Created account {acc.company_name!r}.")
                email, role = args.admin, "admin"
            else:
                if not args.email:
                    raise tracking.TrackingError("give the teammate's email")
                acc = tracking.get_account(s, args.name)
                _, token = auth.create_invite(s, acc, args.email, args.role)
                email, role = args.email, args.role
        except auth.AuthError as exc:
            raise tracking.TrackingError(str(exc)) from exc
    print(f"Invite link for {email} ({role}), works once, expires in 7 days:")
    print(f"  {_invite_url(args, token)}")


def _label_filter(args) -> dict:
    out = {}
    for key in ("department", "category", "style"):
        value = getattr(args, f"label_{key}", None)
        if value:
            out[key] = value.split(",") if "," in value else value
    return out


def cmd_watch_range(args, engine, retailers):
    with session_scope(engine) as s:
        acc = tracking.get_account(s, args.account)
        rng = tracking.watch_range(s, acc, args.competitor, args.name, args.url, retailers, _label_filter(args) or None)
        print(f"Watching {args.competitor} {args.name!r} at {rng.retailer} (range {rng.id}). "
              "Products are found on the next run.")


def cmd_watch_labelled(args, engine, retailers):
    with session_scope(engine) as s:
        acc = tracking.get_account(s, args.account)
        rng = tracking.watch_labelled_range(s, acc, args.competitor, args.name, args.retailer,
                                            _label_filter(args), retailers, args.seed)
        print(f"Watching {args.competitor} {args.name!r}: every {rng.retailer} product labelled "
              f"{rng.label_filter} (range {rng.id}). Products are found on the next run.")


def cmd_labels(args, engine, retailers):
    """Show how listings were labelled, to spot-check the labeller."""
    from .models import ListingLabel
    with session_scope(engine) as s:
        query = select(ListingLabel).order_by(ListingLabel.category, ListingLabel.url)
        if args.category:
            query = query.where(ListingLabel.category == args.category)
        rows = s.scalars(query).all()
        print(_table([[name_from_url(r.url), r.department, r.category, r.style, r.pack_size, r.colour_family,
                       r.main_fibre, r.source] for r in rows][: args.limit],
                     ["listing", "dept", "category", "style", "pack", "colour", "fibre", "by"]))
        print(f"\n{len(rows)} labelled listings")


def cmd_track(args, engine, retailers):
    with session_scope(engine) as s:
        acc = tracking.get_account(s, args.account)
        for url in args.urls:
            try:
                product, created = tracking.track_url(s, acc, args.competitor, url, retailers, args.category)
            except tracking.TrackingError as exc:
                print(f"skipped: {exc}")
                continue
            print(f"{'tracking' if created else 'already tracked'}: {product.url}")


def cmd_import_csv(args, engine, retailers):
    with session_scope(engine) as s:
        acc = tracking.get_account(s, args.account)
        result = tracking.import_csv(s, acc, args.file, retailers, args.competitor)
    print(f"Added {result.added}, already tracked {result.already_tracked}, errors {len(result.errors)}")
    for err in result.errors:
        print("  " + err)


def cmd_retailers(args, engine, retailers):
    rows = []
    for r in retailers.values():
        lr = r.legal_review or {}
        rows.append([r.key, r.name, "yes" if r.enabled else "no", lr.get("terms_of_use"),
                     lr.get("robots_txt"), lr.get("reviewed_on"), r.rate_limit_seconds])
    print(_table(rows, ["key", "name", "enabled", "terms", "robots", "reviewed", "secs/req"]))


def cmd_robots_check(args, engine, retailers):
    """Discovery-week helper: show what robots.txt allows for each retailer."""
    keys = args.retailers or list(retailers)
    fetcher = PoliteFetcher(min_interval=2)
    try:
        for key in keys:
            r = retailers[key]
            origin = f"https://www.{r.domains[0]}"
            print(f"\n== {r.name} ({origin}/robots.txt)")
            try:
                parser = fetcher.robots_for(origin + "/")
            except Exception as exc:  # noqa: BLE001 - report and continue
                print(f"   could not read robots.txt: {exc}")
                continue
            print(f"   crawl-delay for us: {parser.crawl_delay or 'none'}")
            for path in ["/"] + (args.paths or []):
                url = path if path.startswith("http") else origin + path
                ok = parser.can_fetch(url)
                shown = urlparse(url).path + (f"?{urlparse(url).query}" if urlparse(url).query else "")
                print(f"   {'ALLOWED   ' if ok else 'DISALLOWED'} {shown}")
    finally:
        fetcher.close()
    print("\nRecord the outcome under legal_review in retailers/<key>.yaml. "
          "Terms of use still need a human read.")


def cmd_run(args, engine, retailers):
    keys = args.retailers or [k for k, r in retailers.items() if r.enabled]
    if not keys:
        print("No retailers enabled yet. See `ce retailers`.")
        return 1
    fetcher = PoliteFetcher()
    exit_code = 0
    try:
        for key in keys:
            with session_scope(engine) as s:
                try:
                    run = run_retailer(s, retailers[key], fetcher)
                except RetailerDisabled as exc:
                    print(exc)
                    exit_code = 1
                    continue
                rate = run.success_rate
                print(f"{key}: {run.status} | ok {run.listings_ok}, failed {run.listings_failed}, "
                      f"flagged {run.listings_flagged} | success {'n/a' if rate is None else f'{rate:.0%}'} | "
                      f"+{run.products_added} / -{run.products_removed} products | {run.pages_fetched} pages")
                if run.notes:
                    print("  " + run.notes.replace("\n", "\n  "))
                if run.status != "ok":
                    exit_code = 1
        with session_scope(engine) as s:
            purge_old_snippets(s)
    finally:
        fetcher.close()
    return exit_code


def cmd_products(args, engine, retailers):
    with session_scope(engine) as s:
        acc = tracking.get_account(s, args.account)
        rows = export.product_table(s, acc.id, args.competitor, args.category, args.include_removed)
    print(_table(
        [[r.competitor, r.name, r.department, r.std_category, r.style, r.pack_size, r.price, r.sale_price,
          r.unit_price, r.stock_status, r.status] for r in rows],
        ["competitor", "name", "dept", "category", "style", "pack", "price", "sale", "per item", "stock", "status"],
    ))
    print(f"\n{len(rows)} products")


def cmd_export(args, engine, retailers):
    with session_scope(engine) as s:
        acc = tracking.get_account(s, args.account)
        rows = export.product_table(s, acc.id, args.competitor, args.category, args.include_removed)
    out = Path(args.out)
    path = export.to_csv(rows, out) if out.suffix.lower() == ".csv" else export.to_excel(rows, out)
    print(f"Wrote {len(rows)} products to {path}")


def cmd_history(args, engine, retailers):
    with session_scope(engine) as s:
        acc = tracking.get_account(s, args.account)
        product = s.scalar(select(TrackedProduct).where(
            TrackedProduct.account_id == acc.id, TrackedProduct.url == canonical_url(args.url)))
        if product is None:
            print("Not tracked by this account.")
            return 1
        obs = s.scalars(select(Observation).where(Observation.tracked_product_id == product.id)
                        .order_by(Observation.scraped_at)).all()
        print(f"{product.name or product.url}\n")
        print(_table([[o.scraped_at.strftime("%Y-%m-%d %H:%M"), o.price, o.sale_price, o.stock_status,
                       o.promo_text, o.status, o.error] for o in obs],
                     ["scraped (UTC)", "price", "sale", "stock", "promo", "status", "note"]))


def cmd_failures(args, engine, retailers):
    with session_scope(engine) as s:
        acc = tracking.get_account(s, args.account)
        products = s.scalars(select(TrackedProduct).where(
            TrackedProduct.account_id == acc.id, TrackedProduct.active.is_(True),
            TrackedProduct.consecutive_failures > 0)).all()
        print(_table([[p.retailer, p.name, p.consecutive_failures, "yes" if p.needs_review else "", p.url]
                      for p in products], ["retailer", "name", "failed runs", "needs review", "url"]))
        runs = s.scalars(select(ScrapeRun).order_by(ScrapeRun.started_at.desc()).limit(10)).all()
        print("\nRecent runs:")
        print(_table([[r.retailer, r.started_at.strftime("%Y-%m-%d %H:%M"), r.status,
                       f"{r.success_rate:.0%}" if r.success_rate is not None else "n/a"] for r in runs],
                     ["retailer", "started (UTC)", "status", "success"]))


def cmd_digest(args, engine, retailers):
    from . import digest

    with session_scope(engine) as s:
        report = digest.send_all(s, args.base_url, out_dir=args.out_dir)
    for line in report or ["No digests due, or nothing changed."]:
        print(line)


def cmd_operator(args, engine, retailers):
    from sqlalchemy import func

    from .models import User

    with session_scope(engine) as s:
        user = s.scalar(select(User).where(func.lower(User.email) == args.email.lower()))
        if user is None:
            raise tracking.TrackingError(f"No user {args.email}")
        user.is_operator = not args.remove
    print(f"{args.email} {'is no longer' if args.remove else 'is now'} an operator (reviews new websites).")


def cmd_check_site(args, engine, retailers):
    from .onboarding import assess_site

    a = assess_site(args.url)
    print(f"{a.domain}: {a.status.upper()}  {a.summary}")
    print(f"  platform: {a.platform or '?'} | robots ok: {a.robots_ok} | products: {a.product_count} | sitemap: {a.sitemap_url}")
    print(f"  terms: {a.terms_url or 'not found'}")
    for f, v in a.field_coverage.items():
        print(f"  {f:15} {v:.0%}")


def cmd_web(args, engine, retailers):
    from .web import create_app

    app = create_app(engine, args.retailers_dir, secret_key=_secret_key())
    print(f"Competitive Edge dashboard: http://127.0.0.1:{args.port}  (Ctrl+C to stop)")
    # This is Flask's development server: fine on this computer, not for the internet.
    # Hosting puts a production server and HTTPS in front of it.
    app.run(host="127.0.0.1", port=args.port, debug=False)


def _secret_key() -> str:
    """CE_SECRET_KEY if set, otherwise a random key kept in .ce_secret_key (gitignored),
    so sign-ins survive restarts."""
    import os
    import secrets
    from pathlib import Path

    if os.environ.get("CE_SECRET_KEY"):
        return os.environ["CE_SECRET_KEY"]
    path = Path(".ce_secret_key")
    if not path.exists():
        path.write_text(secrets.token_urlsafe(48), encoding="utf-8")
    return path.read_text(encoding="utf-8").strip()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ce", description="Competitive Edge scraper pilot")
    p.add_argument("--db", help="database URL (default: $DATABASE_URL or sqlite:///competitive_edge.db)")
    p.add_argument("--retailers-dir", help="folder of retailer YAML configs")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("init-db", help="create tables").set_defaults(func=cmd_init_db)

    a = sub.add_parser("account", help="create an account or invite a teammate")
    a.add_argument("action", choices=["create", "invite"])
    a.add_argument("name", help="company name")
    a.add_argument("email", nargs="?", help="teammate email (invite)")
    a.add_argument("--admin", help="admin email (create)")
    a.add_argument("--role", default="member", choices=["member", "admin"])
    a.add_argument("--base-url", default="http://127.0.0.1:8050", help="where the dashboard is, for invite links")
    a.set_defaults(func=cmd_account)

    def scoped(name, help_, func):
        sp = sub.add_parser(name, help=help_)
        sp.add_argument("--account", required=True)
        sp.set_defaults(func=func)
        return sp

    def label_args(sp, required=False):
        sp.add_argument("--department", dest="label_department", help="standard department, e.g. womens")
        sp.add_argument("--category", dest="label_category", required=required,
                        help="standard category, e.g. socks (comma-separate several)")
        sp.add_argument("--style", dest="label_style", help="standard style, e.g. crew")

    w = scoped("watch-range", "watch every product on a category page", cmd_watch_range)
    w.add_argument("--competitor", required=True)
    w.add_argument("--name", required=True, help="what to call this range, e.g. \"Women's socks\"")
    label_args(w)
    w.add_argument("url")

    wl = scoped("watch-labelled", "watch every product at a retailer with given standard labels (via its sitemap)",
                cmd_watch_labelled)
    wl.add_argument("--competitor", required=True)
    wl.add_argument("--retailer", required=True, help="retailer key, e.g. bonds")
    wl.add_argument("--name", required=True, help="what to call this range, e.g. \"Women's socks\"")
    wl.add_argument("--seed", action="append", metavar="URL",
                    help="the retailer's own category page for this range (repeatable); fills gaps in the sitemap")
    label_args(wl, required=True)

    lb = sub.add_parser("labels", help="show standard labels given to listings")
    lb.add_argument("--category")
    lb.add_argument("--limit", type=int, default=200)
    lb.set_defaults(func=cmd_labels)

    t = scoped("track", "track single product URLs", cmd_track)
    t.add_argument("--competitor", required=True)
    t.add_argument("--category")
    t.add_argument("urls", nargs="+")

    i = scoped("import-csv", "import product URLs from a spreadsheet saved as CSV", cmd_import_csv)
    i.add_argument("--competitor", help="used when the CSV has no competitor/brand column")
    i.add_argument("file")

    sub.add_parser("retailers", help="list retailers and legal review status").set_defaults(func=cmd_retailers)

    rc = sub.add_parser("robots-check", help="check robots.txt for retailers (discovery week)")
    rc.add_argument("retailers", nargs="*")
    rc.add_argument("--path", dest="paths", action="append", help="extra path or URL to test (repeatable)")
    rc.set_defaults(func=cmd_robots_check)

    r = sub.add_parser("run", help="scrape enabled retailers now")
    r.add_argument("retailers", nargs="*")
    r.set_defaults(func=cmd_run)

    for name, func, help_ in (("products", cmd_products, "show the product table"),
                              ("export", cmd_export, "export the product table to .xlsx or .csv")):
        sp = scoped(name, help_, func)
        sp.add_argument("--competitor")
        sp.add_argument("--category")
        sp.add_argument("--include-removed", action="store_true")
        if name == "export":
            sp.add_argument("--out", required=True)

    h = scoped("history", "price and stock history of one product", cmd_history)
    h.add_argument("url")

    scoped("failures", "products that failed to update, and recent runs", cmd_failures)

    dg = sub.add_parser("digest", help="email each person their due digest of competitor changes")
    dg.add_argument("--base-url", default="http://127.0.0.1:8050", help="dashboard address for links in the email")
    dg.add_argument("--out-dir", default="digests", help="where previews go when no SMTP server is set")
    dg.set_defaults(func=cmd_digest)

    op = sub.add_parser("operator", help="let a user review and approve new websites")
    op.add_argument("email")
    op.add_argument("--remove", action="store_true")
    op.set_defaults(func=cmd_operator)

    cs = sub.add_parser("check-site", help="run the automatic new-website check")
    cs.add_argument("url")
    cs.set_defaults(func=cmd_check_site)

    wb = sub.add_parser("web", help="open the dashboard on this computer (http://127.0.0.1:8050)")
    wb.add_argument("--port", type=int, default=8050)
    wb.set_defaults(func=cmd_web)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING)
    engine = make_engine(args.db)
    if args.command != "init-db":
        init_db(engine)  # idempotent; keeps the pilot simple until migrations exist
    retailers = load_retailers(args.retailers_dir)
    try:
        return args.func(args, engine, retailers) or 0
    except tracking.TrackingError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
