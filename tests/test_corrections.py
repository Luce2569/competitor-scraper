import pytest
from sqlalchemy import select

from competitive_edge.corrections import CorrectionError, correct_labels
from competitive_edge.db import init_db, make_engine, session_scope
from competitive_edge.labelling import Listing, RuleLabeller, label_listings
from competitive_edge.models import (
    Account, Competitor, LabelCorrection, ListingLabel, TrackedProduct, WatchedRange,
)

BASE = "https://www.bonds.com.au"
BLACK = f"{BASE}/logo-cushioned-quarter-crew-3-pack-black-lxa1-bac.html"
WHITE = f"{BASE}/logo-cushioned-quarter-crew-3-pack-white-lxa1-wit.html"
GOOD = {"department": "womens", "category": "socks", "style": "quarter_crew", "pack_size": "3",
        "colour_family": "black", "main_fibre": "cotton"}


@pytest.fixture
def engine(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 'c.db'}")
    init_db(engine)
    with session_scope(engine) as s:
        acc = Account(company_name="Acme")
        s.add(acc)
        s.flush()
        comp = Competitor(account_id=acc.id, name="Bonds")
        s.add(comp)
        s.flush()
        rng = WatchedRange(account_id=acc.id, competitor_id=comp.id, retailer="bonds", name="Women's socks",
                           kind="sitemap", url=f"{BASE}/sitemap.xml",
                           label_filter={"department": "womens", "category": "socks"})
        s.add(rng)
        s.flush()
        for url in (BLACK, WHITE):  # two colourways of one product
            s.add(TrackedProduct(account_id=acc.id, competitor_id=comp.id, range_id=rng.id, retailer="bonds",
                                 url=url, source="range", name="Logo Cushioned Quarter Crew 3 Pack"))
        # The keyword rules can't tell this is women's: the name doesn't say.
        label_listings(s, [Listing(u, "Logo Cushioned Quarter Crew 3 Pack") for u in (BLACK, WHITE)], RuleLabeller())
    return engine


def test_correction_applies_to_colourways_logs_and_is_never_overwritten(engine):
    with session_scope(engine) as s:
        assert s.get(ListingLabel, BLACK).department == "unisex"
        changed = correct_labels(s, BLACK, GOOD, account_id=1, include_siblings=True)
        assert set(changed) == {BLACK, WHITE}
        assert all(s.get(ListingLabel, u).source == "manual" for u in changed)
        logged = s.scalars(select(LabelCorrection)).all()
        assert {(c.url, c.field, c.old_value, c.new_value) for c in logged if c.field == "department"} == {
            (BLACK, "department", "unisex", "womens"), (WHITE, "department", "unisex", "womens")}

        # A later labelling pass, even with a changed description, keeps the correction.
        label_listings(s, [Listing(BLACK, "Logo Cushioned Quarter Crew 3 Pack (new name)")], RuleLabeller())
        assert s.get(ListingLabel, BLACK).department == "womens"


def test_correction_moves_products_out_of_and_back_into_ranges(engine):
    with session_scope(engine) as s:
        correct_labels(s, BLACK, GOOD)
        p = s.scalar(select(TrackedProduct).where(TrackedProduct.url == BLACK))
        assert p.active
        correct_labels(s, BLACK, {**GOOD, "department": "mens"})
        assert not p.active and p.removed_reason == "relabelled"
        correct_labels(s, BLACK, GOOD)
        assert p.active and p.removed_reason is None


@pytest.mark.parametrize("bad", [
    {**GOOD, "style": "underwire"},       # not a sock style
    {**GOOD, "department": "aliens"},
    {**GOOD, "pack_size": "0"},
    {**GOOD, "pack_size": "three"},
])
def test_invalid_corrections_are_refused(engine, bad):
    with session_scope(engine) as s, pytest.raises(CorrectionError):
        correct_labels(s, BLACK, bad)


def test_correcting_through_the_dashboard(engine, signed_in):
    client = signed_in(engine, 1)
    page = client.get("/a/1/labels").data.decode()
    assert "Logo Cushioned Quarter Crew 3 Pack" in page
    form = client.get(f"/a/1/labels/edit?url={BLACK}").data.decode()
    assert "other colourway" in form

    r = client.post("/a/1/labels/edit", data={**GOOD, "url": BLACK, "siblings": "1", "next": "/a/1/labels",
                                              "csrf": client.csrf})
    assert r.status_code == 302 and r.headers["Location"].endswith("/a/1/labels")
    assert "2 listings updated" in client.get("/a/1/labels").data.decode()

    r = client.post("/a/1/labels/edit", data={**GOOD, "style": "underwire", "url": BLACK, "csrf": client.csrf})
    assert r.status_code == 200 and "not a style of socks" in r.data.decode()

    # Never redirect off-site.
    for target in ("https://evil.example/", "//evil.example/"):
        r = client.post("/a/1/labels/edit", data={**GOOD, "url": BLACK, "next": target, "csrf": client.csrf})
        assert r.headers["Location"].endswith("/a/1/labels")
