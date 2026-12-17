"""Accounts, passwords and invites (PRD US1: set up my company, invite teammates).

- Passwords are stored only as scrypt hashes (werkzeug).
- Teammates join by invite link. Only a SHA-256 hash of the invite token is
  stored, the link expires after 7 days, and it works once.
- Every user belongs to exactly one account and only ever sees that account.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from werkzeug.security import check_password_hash, generate_password_hash

from .models import Account, User, utcnow

INVITE_LIFETIME = timedelta(days=7)
MIN_PASSWORD = 10


class AuthError(ValueError):
    pass


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _aware(dt: datetime | None) -> datetime | None:
    return dt.replace(tzinfo=timezone.utc) if dt is not None and dt.tzinfo is None else dt


def check_password_strength(password: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise AuthError(f"Use at least {MIN_PASSWORD} characters.")
    if password.lower() == password and password.isalpha():
        raise AuthError("Add a number, symbol or capital letter.")


def set_password(user: User, password: str) -> None:
    check_password_strength(password)
    user.password_hash = generate_password_hash(password)
    user.invite_token_hash = None
    user.invite_expires_at = None


def authenticate(session: Session, email: str, password: str) -> User | None:
    user = session.scalar(select(User).where(func.lower(User.email) == email.strip().lower()))
    if user is None or not user.password_hash:
        # Spend similar time as a real check, so response time doesn't reveal which emails exist.
        check_password_hash(generate_password_hash("x"), password)
        return None
    if not check_password_hash(user.password_hash, password):
        return None
    user.last_login_at = utcnow()
    return user


def create_invite(session: Session, account: Account, email: str, role: str = "member") -> tuple[User, str]:
    """Create (or re-invite) a user and return (user, raw token). Show the link once."""
    if role not in ("admin", "member"):
        raise AuthError("Role must be admin or member.")
    email = email.strip().lower()
    if "@" not in email or len(email) > 320:
        raise AuthError("That doesn't look like an email address.")
    user = session.scalar(select(User).where(func.lower(User.email) == email))
    if user is not None and user.account_id != account.id:
        raise AuthError("That email already belongs to another company.")
    if user is not None and user.password_hash:
        raise AuthError("That person has already joined.")
    if user is None:
        user = User(account_id=account.id, email=email, role=role)
        session.add(user)
    user.role = role
    token = secrets.token_urlsafe(32)
    user.invite_token_hash = _hash_token(token)
    user.invite_expires_at = utcnow() + INVITE_LIFETIME
    session.flush()
    return user, token


def user_for_invite(session: Session, token: str) -> User | None:
    user = session.scalar(select(User).where(User.invite_token_hash == _hash_token(token)))
    if user is None or _aware(user.invite_expires_at) is None or _aware(user.invite_expires_at) < utcnow():
        return None
    return user


def accept_invite(session: Session, token: str, password: str, name: str | None = None) -> User:
    user = user_for_invite(session, token)
    if user is None:
        raise AuthError("This invite link has expired or was already used. Ask for a new one.")
    set_password(user, password)
    if name:
        user.name = name.strip()[:200]
    user.last_login_at = utcnow()
    return user


def sign_up(session: Session, company: str, email: str, password: str, name: str | None = None) -> User:
    """Self-serve: create a company and its first admin."""
    company = company.strip()
    if not company:
        raise AuthError("Enter your company name.")
    if session.scalar(select(Account).where(func.lower(Account.company_name) == company.lower())):
        raise AuthError("A company with that name already exists. Ask its admin to invite you.")
    account = Account(company_name=company)
    session.add(account)
    session.flush()
    user, token = create_invite(session, account, email, role="admin")
    return accept_invite(session, token, password, name)


def remove_user(session: Session, admin: User, user_id: int) -> None:
    user = session.get(User, user_id)
    if user is None or user.account_id != admin.account_id:
        raise AuthError("No such teammate.")
    if user.id == admin.id:
        raise AuthError("You can't remove yourself.")
    admins = session.scalar(select(func.count()).select_from(User).where(
        User.account_id == admin.account_id, User.role == "admin", User.password_hash.is_not(None)))
    if user.role == "admin" and user.password_hash and admins <= 1:
        raise AuthError("A company needs at least one admin.")
    session.delete(user)


class LoginThrottle:
    """At most 5 failed sign-ins per email or IP address in 15 minutes."""

    def __init__(self, limit: int = 5, window: timedelta = timedelta(minutes=15)):
        self.limit, self.window = limit, window
        self._fails: dict[str, list[datetime]] = {}

    def _recent(self, key: str) -> list[datetime]:
        cutoff = datetime.now(timezone.utc) - self.window
        recent = [t for t in self._fails.get(key, []) if t > cutoff]
        self._fails[key] = recent
        return recent

    def blocked(self, *keys: str) -> bool:
        return any(len(self._recent(k)) >= self.limit for k in keys)

    def fail(self, *keys: str) -> None:
        for k in keys:
            self._recent(k).append(datetime.now(timezone.utc))

    def clear(self, *keys: str) -> None:
        for k in keys:
            self._fails.pop(k, None)
