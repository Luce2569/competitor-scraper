import pytest
from sqlalchemy import select

from competitive_edge import auth
from competitive_edge.db import init_db, make_engine, session_scope
from competitive_edge.models import Account, User
from competitive_edge.web import create_app

from conftest import PASSWORD, csrf_of


@pytest.fixture
def engine(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 'a.db'}")
    init_db(engine)
    with session_scope(engine) as s:
        s.add_all([Account(company_name="Acme"), Account(company_name="Rival Co")])
    return engine


def anon(engine, **kw):
    app = create_app(engine, secret_key="test-secret", **kw)
    app.testing = True
    return app.test_client()


def test_every_page_needs_sign_in(engine):
    c = anon(engine)
    for path in ["/", "/a/1/", "/a/1/products", "/a/1/labels", "/a/1/health", "/a/1/team", "/a/1/products.xlsx"]:
        r = c.get(path)
        assert r.status_code == 302 and "/login" in r.headers["Location"], path


def test_a_user_never_sees_another_company(engine, signed_in):
    c = signed_in(engine, 1)
    assert c.get("/a/1/").status_code == 200
    for path in ["/a/2/", "/a/2/products", "/a/2/team", "/a/2/products.xlsx"]:
        assert c.get(path).status_code == 404, path


def test_wrong_password_and_throttling(engine, signed_in):
    signed_in(engine, 1, email="owner@acme.example")
    c = anon(engine)
    token = csrf_of(c.get("/login").data.decode())
    for _ in range(5):
        r = c.post("/login", data={"email": "owner@acme.example", "password": "nope", "csrf": token})
        assert "password don" in r.data.decode()
    r = c.post("/login", data={"email": "owner@acme.example", "password": PASSWORD, "csrf": token})
    assert "Too many attempts" in r.data.decode()  # even the right password waits


def test_forms_without_csrf_token_are_rejected(engine, signed_in):
    c = signed_in(engine, 1)
    assert c.post("/a/1/team/invite", data={"email": "x@acme.example"}).status_code == 400
    assert c.post("/logout").status_code == 400


def test_invite_flow(engine, signed_in):
    admin = signed_in(engine, 1)
    admin.post("/a/1/team/invite", data={"email": "Designer@Acme.example", "role": "member", "csrf": admin.csrf})
    page = admin.get("/a/1/team").data.decode()
    link = page.split('id="invite-url" value="')[1].split('"')[0]
    path = link.replace("http://localhost", "")
    assert "/a/1/team" in admin.get("/a/1/team").request.path  # link shown once only
    assert path not in admin.get("/a/1/team").data.decode()

    new = anon(engine)
    form = new.get(path)
    assert form.status_code == 200 and "Join Acme" in form.data.decode()
    token = csrf_of(form.data.decode())
    weak = new.post(path, data={"password": "short", "csrf": token})
    assert "at least 10" in weak.data.decode()
    ok = new.post(path, data={"password": PASSWORD, "name": "Dee", "csrf": token})
    assert ok.status_code == 302 and new.get("/a/1/").status_code == 200
    assert anon(engine).get(path).status_code == 404  # used once

    with session_scope(engine) as s:
        dee = s.scalar(select(User).where(User.email == "designer@acme.example"))
        assert dee.role == "member" and dee.invite_token_hash is None and dee.password_hash.startswith("scrypt")


def test_members_cannot_manage_the_team(engine, signed_in):
    member = signed_in(engine, 1, role="member")
    r = member.post("/a/1/team/invite", data={"email": "x@acme.example", "csrf": member.csrf})
    assert r.status_code == 403


def test_cannot_invite_someone_from_another_company(engine):
    with session_scope(engine) as s:
        acme, rival = s.get(Account, 1), s.get(Account, 2)
        auth.create_invite(s, rival, "spy@rival.example")
        with pytest.raises(auth.AuthError):
            auth.create_invite(s, acme, "spy@rival.example")


def test_signup_is_off_unless_enabled(engine):
    assert anon(engine).get("/signup").status_code == 404
    c = anon(engine, allow_signup=True)
    token = csrf_of(c.get("/signup").data.decode())
    r = c.post("/signup", data={"company": "New Label", "email": "a@new.example", "password": PASSWORD, "csrf": token})
    assert r.status_code == 302
    with session_scope(engine) as s:
        account = s.scalar(select(Account).where(Account.company_name == "New Label"))
        assert account and s.scalar(select(User).where(User.account_id == account.id)).role == "admin"


def test_last_admin_cannot_be_removed(engine):
    with session_scope(engine) as s:
        acme = s.get(Account, 1)
        a, ta = auth.create_invite(s, acme, "a@acme.example", "admin")
        auth.accept_invite(s, ta, PASSWORD)
        b, tb = auth.create_invite(s, acme, "b@acme.example", "admin")
        auth.accept_invite(s, tb, PASSWORD)
        with pytest.raises(auth.AuthError):
            auth.remove_user(s, a, a.id)  # not yourself
        auth.remove_user(s, a, b.id)
        s.flush()
        m, tm = auth.create_invite(s, acme, "m@acme.example", "member")
        auth.accept_invite(s, tm, PASSWORD)
        s.flush()
        with pytest.raises(auth.AuthError):
            auth.remove_user(s, m, a.id)  # would leave no admin
