"""Email digest of competitor changes (PRD US7, "Alerts").

After each nightly run, every signed-up person whose digest is due gets one
email: launches, price drops, new promotions, sell-outs and removals since their
last digest, grouped by change, each linking to the product in the dashboard.

- daily: every run; weekly: Mondays (Sydney time); off: never
- Nothing is sent when nothing changed.
- Sends through SMTP if CE_SMTP_HOST is set (any provider). Otherwise each
  email is written to digests/ as an .html preview, so nothing goes out by accident.
"""

from __future__ import annotations

import os
import smtplib
import ssl
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path
from zoneinfo import ZoneInfo

from jinja2 import Environment, PackageLoader, select_autoescape
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Account, Alert, Competitor, TrackedProduct, User, utcnow

SYDNEY = ZoneInfo("Australia/Sydney")
SECTIONS = [  # (alert kind, heading), in the order they appear
    ("launch", "New launches"),
    ("price_drop", "Price drops"),
    ("promo", "New promotions"),
    ("out_of_stock", "Sold out"),
    ("back_in_stock", "Back in stock"),
    ("removed", "Dropped from ranges"),
]
FIRST_DIGEST_LOOKBACK = timedelta(days=7)


@dataclass
class Item:
    product_id: int
    name: str
    competitor: str
    message: str
    image_url: str | None
    when: datetime


@dataclass
class Digest:
    user: User
    account: Account
    sections: list[tuple[str, list[Item]]] = field(default_factory=list)

    @property
    def total(self) -> int:
        return sum(len(items) for _, items in self.sections)

    @property
    def subject(self) -> str:
        parts = [f"{len(items)} {title.lower()}" for title, items in self.sections if items][:3]
        return f"Competitor changes: {', '.join(parts)}"


def _aware(dt: datetime | None) -> datetime | None:
    return dt.replace(tzinfo=timezone.utc) if dt is not None and dt.tzinfo is None else dt


def is_due(user: User, now: datetime) -> bool:
    if user.digest == "off" or not user.password_hash:
        return False
    if user.digest == "weekly":
        return now.astimezone(SYDNEY).weekday() == 0  # Monday
    return True


def build(session: Session, user: User, now: datetime) -> Digest:
    account = session.get(Account, user.account_id)
    since = _aware(user.last_digest_at) or now - FIRST_DIGEST_LOOKBACK
    rows = session.execute(
        select(Alert, TrackedProduct, Competitor.name)
        .join(TrackedProduct, TrackedProduct.id == Alert.tracked_product_id)
        .join(Competitor, Competitor.id == TrackedProduct.competitor_id)
        .where(Alert.account_id == user.account_id, Alert.triggered_at > since, Alert.triggered_at <= now)
        .order_by(Alert.triggered_at.desc())
    ).all()
    by_kind: dict[str, list[Item]] = {}
    for alert, product, competitor in rows:
        by_kind.setdefault(alert.kind, []).append(Item(
            product_id=product.id, name=product.name or product.url, competitor=competitor,
            message=alert.message, image_url=product.image_url, when=_aware(alert.triggered_at)))
    digest = Digest(user=user, account=account)
    digest.sections = [(title, by_kind[kind]) for kind, title in SECTIONS if by_kind.get(kind)]
    return digest


_env = Environment(loader=PackageLoader("competitive_edge.web", "templates"), autoescape=select_autoescape(["html"]))


def render(digest: Digest, base_url: str) -> tuple[str, str]:
    """(html, plain text)"""
    html = _env.get_template("email_digest.html").render(d=digest, base=base_url.rstrip("/"))
    lines = [f"{digest.account.company_name}: competitor changes", ""]
    for title, items in digest.sections:
        lines.append(f"{title} ({len(items)})")
        for it in items[:25]:
            lines.append(f"  - {it.competitor}: {it.name}. {it.message}")
            lines.append(f"    {base_url.rstrip('/')}/a/{digest.account.id}/products/{it.product_id}")
        lines.append("")
    lines.append(f"Change how often you get this: {base_url.rstrip('/')}/a/{digest.account.id}/team")
    return html, "\n".join(lines)


def _message(digest: Digest, html: str, text: str, sender: str) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = digest.subject, sender, digest.user.email
    msg.set_content(text)
    msg.add_alternative(html, subtype="html")
    return msg


def send_all(session: Session, base_url: str, now: datetime | None = None, out_dir: Path | str = "digests",
             smtp_factory=None) -> list[str]:
    """Send every due digest. Returns a line per email for the run log."""
    now = now or utcnow()
    host = os.environ.get("CE_SMTP_HOST")
    sender = os.environ.get("CE_DIGEST_FROM", "Competitive Edge <digest@localhost>")
    report = []
    smtp = None
    try:
        for user in session.scalars(select(User).order_by(User.id)).all():
            if not is_due(user, now):
                continue
            digest = build(session, user, now)
            if digest.total == 0:
                user.last_digest_at = now
                continue
            html, text = render(digest, base_url)
            if host or smtp_factory:
                if smtp is None:
                    smtp = smtp_factory() if smtp_factory else _connect(host)
                smtp.send_message(_message(digest, html, text, sender))
                report.append(f"sent to {user.email}: {digest.total} changes")
            else:
                folder = Path(out_dir)
                folder.mkdir(parents=True, exist_ok=True)
                path = folder / f"{now.astimezone(SYDNEY):%Y-%m-%d}-account{user.account_id}-user{user.id}.html"
                path.write_text(html, encoding="utf-8")
                report.append(f"preview for {user.email}: {path} ({digest.total} changes; set CE_SMTP_HOST to send)")
            user.last_digest_at = now
            _mark_sent(session, user.account_id, now)
    finally:
        if smtp is not None:
            smtp.quit()
    return report


def _mark_sent(session: Session, account_id: int, now: datetime) -> None:
    for alert in session.scalars(select(Alert).where(Alert.account_id == account_id, Alert.sent_at.is_(None),
                                                     Alert.triggered_at <= now)):
        alert.sent_at = now


def _connect(host: str) -> smtplib.SMTP:
    port = int(os.environ.get("CE_SMTP_PORT", "587"))
    smtp = smtplib.SMTP(host, port, timeout=30)
    smtp.starttls(context=ssl.create_default_context())
    if os.environ.get("CE_SMTP_USER"):
        smtp.login(os.environ["CE_SMTP_USER"], os.environ.get("CE_SMTP_PASSWORD", ""))
    return smtp
