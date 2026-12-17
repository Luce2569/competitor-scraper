from datetime import datetime, timedelta, timezone

import pytest

from competitive_edge import digest
from competitive_edge.auth import set_password
from competitive_edge.db import init_db, make_engine, session_scope
from competitive_edge.models import Account, Alert, Competitor, TrackedProduct, User

MONDAY = datetime(2026, 12, 20, 15, 0, tzinfo=timezone.utc)  # Mon 21 Dec, 2 am in Sydney
TUESDAY = MONDAY + timedelta(days=1)


@pytest.fixture
def engine(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 'd.db'}")
    init_db(engine)
    with session_scope(engine) as s:
        acme, rival = Account(company_name="Acme"), Account(company_name="Rival Co")
        s.add_all([acme, rival])
        s.flush()
        comp = Competitor(account_id=acme.id, name="Bonds")
        s.add(comp)
        s.flush()
        p = TrackedProduct(account_id=acme.id, competitor_id=comp.id, retailer="bonds",
                           url="https://www.bonds.com.au/x", name="Womens Crew Socks 3 Pack")
        s.add(p)
        s.flush()
        for kind, msg in [("launch", "New product launched"), ("price_drop", "Price dropped 20%: $10.00 -> $8.00")]:
            s.add(Alert(account_id=acme.id, kind=kind, tracked_product_id=p.id, message=msg,
                        triggered_at=MONDAY - timedelta(hours=2)))
        for email, account_id, pref in [("daily@acme.example", acme.id, "daily"), ("weekly@acme.example", acme.id, "weekly"),
                                        ("off@acme.example", acme.id, "off"), ("rival@rival.example", rival.id, "daily")]:
            u = User(account_id=account_id, email=email, digest=pref)
            set_password(u, "Correct-Horse-42")
            s.add(u)
        s.add(User(account_id=acme.id, email="invited@acme.example"))  # hasn't joined: never emailed
    return engine


class FakeSMTP:
    def __init__(self):
        self.sent = []

    def send_message(self, msg):
        self.sent.append(msg)

    def quit(self):
        pass


def test_digest_goes_to_the_right_people_once(engine):
    smtp = FakeSMTP()
    with session_scope(engine) as s:
        digest.send_all(s, "https://app.example", now=MONDAY, smtp_factory=lambda: smtp)
    to = sorted(m["To"] for m in smtp.sent)
    assert to == ["daily@acme.example", "weekly@acme.example"]  # rival has no changes; off/invited get nothing
    msg = smtp.sent[0]
    assert "1 new launches, 1 price drops" in msg["Subject"]
    html = msg.get_body(("html",)).get_content()
    assert "Womens Crew Socks 3 Pack" in html and "https://app.example/a/1/products/1" in html
    assert "Price dropped 20%" in msg.get_body(("plain",)).get_content()

    again = FakeSMTP()
    with session_scope(engine) as s:
        digest.send_all(s, "https://app.example", now=TUESDAY, smtp_factory=lambda: again)
    assert again.sent == []  # nothing new since the last digest, and weekly isn't due on Tuesday


def test_previews_are_written_when_no_mail_server(engine, tmp_path, monkeypatch):
    monkeypatch.delenv("CE_SMTP_HOST", raising=False)
    with session_scope(engine) as s:
        report = digest.send_all(s, "http://127.0.0.1:8050", now=MONDAY, out_dir=tmp_path / "out")
    files = list((tmp_path / "out").glob("*.html"))
    assert len(files) == 2 and all("preview for" in line for line in report)
    assert "Womens Crew Socks 3 Pack" in files[0].read_text(encoding="utf-8")


def test_digest_preference_from_team_page(engine, signed_in):
    c = signed_in(engine, 1)
    r = c.post("/a/1/me/digest", data={"digest": "weekly", "csrf": c.csrf}, follow_redirects=True)
    assert "weekly email on Mondays" in r.data.decode()
    assert c.post("/a/1/me/digest", data={"digest": "hourly", "csrf": c.csrf}).status_code == 400
