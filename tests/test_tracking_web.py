"""Setting up tracking from the dashboard (PRD US2, US3). Uses the real retailer
configs, where Bonds is the enabled retailer."""

import io

import pytest
from sqlalchemy import select

from competitive_edge.db import init_db, make_engine, session_scope
from competitive_edge.models import Account, TrackedProduct, WatchedRange

B = "https://www.bonds.com.au"


@pytest.fixture
def engine(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 't.db'}")
    init_db(engine)
    with session_scope(engine) as s:
        s.add_all([Account(company_name="Acme"), Account(company_name="Rival Co")])
    return engine


def test_add_range_urls_and_csv(engine, signed_in):
    c = signed_in(engine, 1)
    assert "Start tracking" in c.get("/a/1/tracking").data.decode()

    r = c.post("/a/1/tracking/range", data={
        "csrf": c.csrf, "competitor": "Bonds", "retailer": "bonds", "department": "womens", "category": "bras",
        "name": "Women's bras", "seeds": f"{B}/womens/bras.html\n{B}/womens/bras/wirefree.html\n"})
    assert r.status_code == 302

    c.post("/a/1/tracking/urls", data={"csrf": c.csrf, "competitor": "Bonds",
                                       "urls": f"{B}/a-sock-abc123-wit.html https://elsewhere.example/x"})
    csv = f"Brand,Product URL,Category\nBonds,{B}/b-brief-abc124-bac.html,briefs\n".encode()
    c.post("/a/1/tracking/csv", data={"csrf": c.csrf, "file": (io.BytesIO(csv), "sheet.csv")},
           content_type="multipart/form-data")

    with session_scope(engine) as s:
        rng = s.scalar(select(WatchedRange).where(WatchedRange.account_id == 1))
        assert rng.kind == "sitemap" and rng.label_filter == {"department": "womens", "category": "bras"}
        assert len(rng.seed_urls) == 2
        urls = {p.url for p in s.scalars(select(TrackedProduct).where(TrackedProduct.account_id == 1))}
        assert urls == {f"{B}/a-sock-abc123-wit.html", f"{B}/b-brief-abc124-bac.html"}  # elsewhere.example refused

    page = c.get("/a/1/tracking").data.decode()
    assert "Women&#39;s bras" in page and "next run" in page


def test_bad_input_is_explained(engine, signed_in):
    c = signed_in(engine, 1)
    r = c.post("/a/1/tracking/range", data={"csrf": c.csrf, "competitor": "Bonds", "retailer": "bigw",
                                            "category": "socks", "name": "x"}, follow_redirects=True)
    assert "Choose one of the retailers" in r.data.decode()  # Big W is not switched on
    r = c.post("/a/1/tracking/range", data={"csrf": c.csrf, "competitor": "Bonds", "retailer": "bonds",
                                            "category": "socks", "name": "x", "seeds": "https://evil.example/page"},
               follow_redirects=True)
    assert "is not a Bonds page" in r.data.decode()


def test_pause_and_resume(engine, signed_in):
    c = signed_in(engine, 1)
    c.post("/a/1/tracking/range", data={"csrf": c.csrf, "competitor": "Bonds", "retailer": "bonds",
                                        "category": "socks", "name": "Socks"})
    with session_scope(engine) as s:
        rid = s.scalar(select(WatchedRange.id))
    c.post(f"/a/1/tracking/range/{rid}/pause", data={"csrf": c.csrf})
    with session_scope(engine) as s:
        assert not s.get(WatchedRange, rid).active
    c.post(f"/a/1/tracking/range/{rid}/resume", data={"csrf": c.csrf})
    with session_scope(engine) as s:
        assert s.get(WatchedRange, rid).active


def test_members_and_other_companies_cannot_change_tracking(engine, signed_in):
    member = signed_in(engine, 1, role="member")
    r = member.post("/a/1/tracking/range", data={"csrf": member.csrf, "competitor": "Bonds", "retailer": "bonds",
                                                 "category": "socks", "name": "x"})
    assert r.status_code == 403
    rival = signed_in(engine, 2)
    assert rival.post("/a/1/tracking/urls", data={"csrf": rival.csrf, "competitor": "B", "urls": B}).status_code == 404
