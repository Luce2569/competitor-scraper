"""Self-serve website onboarding, against a fake Shopify store (no real network)."""

import json
import socket

import httpx
import pytest
from sqlalchemy import select

from competitive_edge import onboarding
from competitive_edge.db import init_db, make_engine, session_scope
from competitive_edge.models import Account, SiteRequest, User
from competitive_edge.retailers import load_retailers

SITE = "https://www.fakelabel.com.au"
HANDLES = [f"cotton-brief-{i}" for i in range(10)]


def public_resolver(host, *args, **kwargs):
    ip = "127.0.0.1" if host in ("localhost", "internal.fakelabel.com.au") else "93.184.216.34"
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443))]


def product_html(handle):
    data = {"@context": "https://schema.org", "@type": "Product", "name": handle.replace("-", " ").title(),
            "image": f"https://cdn.shopify.com/{handle}.jpg", "color": "Black",
            "offers": {"@type": "Offer", "price": "24.95", "priceCurrency": "AUD",
                       "availability": "https://schema.org/InStock"}}
    return f'<html><head><script type="application/ld+json">{json.dumps(data)}</script></head></html>'


def shop(robots="User-agent: *\nDisallow: /cart\nSitemap: " + SITE + "/sitemap.xml\n", home_redirect=None):
    def handler(request):
        path = request.url.path
        if path == "/robots.txt":
            return httpx.Response(200, text=robots)
        if path == "/" and home_redirect:
            return httpx.Response(302, headers={"Location": home_redirect})
        if path == "/":
            return httpx.Response(200, text='<html><head><title>Fake Label | Undies</title>'
                                            '<script src="https://cdn.shopify.com/s/x.js"></script></head>'
                                            '<body><a href="/policies/terms-of-service">Terms of service</a>'
                                            '<a href="/policies/privacy-policy">Privacy</a></body></html>')
        if path == "/sitemap.xml":
            return httpx.Response(200, text='<sitemapindex><sitemap><loc>' + SITE + '/sitemap_pages_1.xml</loc></sitemap>'
                                            '<sitemap><loc>' + SITE + '/sitemap_products_1.xml?from=1</loc></sitemap></sitemapindex>')
        if path == "/sitemap_products_1.xml":
            locs = "".join(f"<url><loc>{SITE}/products/{h}</loc></url>" for h in HANDLES)
            return httpx.Response(200, text=f"<urlset><url><loc>{SITE}/</loc></url>{locs}</urlset>")
        if path.startswith("/products/"):
            return httpx.Response(200, text=product_html(path.rsplit("/", 1)[-1]))
        return httpx.Response(404)
    return handler


def fetcher_for(handler):
    return onboarding.guarded_fetcher(min_interval=0, resolver=public_resolver,
                                      transport=httpx.MockTransport(handler), sleep=lambda s: None, backoff_base=0)


def test_shopify_store_is_ready():
    a = onboarding.assess_site("fakelabel.com.au/", fetcher_for(shop()))
    a = onboarding.assess_site("www.fakelabel.com.au", fetcher_for(shop()))
    assert a.status == "ready", a.summary
    assert a.platform == "Shopify" and a.product_count == 10
    assert a.sitemap_url.startswith(SITE + "/sitemap_products_1.xml")
    assert a.product_url_pattern == r"/products/[^/?#]+$"
    assert a.field_coverage["price"] == 1.0 and a.field_coverage["name"] == 1.0
    assert a.terms_url == SITE + "/policies/terms-of-service"
    assert a.site_name == "Fake Label"


def test_robots_refusal_is_respected():
    a = onboarding.assess_site(SITE, fetcher_for(shop(robots="User-agent: *\nDisallow: /\n")))
    assert a.status == "blocked" and a.robots_ok is False


@pytest.mark.parametrize("bad", ["", "ftp://x.com", "http://x.com:8080/", "http://user:pw@x.com/"])
def test_odd_addresses_are_refused(bad):
    with pytest.raises(onboarding.UnsafeURL):
        onboarding.normalise_site_url(bad)


def test_never_fetches_private_addresses():
    with pytest.raises(onboarding.UnsafeURL):
        onboarding.check_public_host("localhost", public_resolver)
    with pytest.raises(onboarding.UnsafeURL):
        onboarding.check_public_host("internal.fakelabel.com.au", public_resolver)
    # A public site that redirects to the cloud metadata address is stopped, not followed.
    a = onboarding.assess_site(SITE, fetcher_for(shop(home_redirect="http://169.254.169.254/latest/meta-data")))
    assert a.status == "failed" and "public website" in a.summary


@pytest.fixture
def engine(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 'o.db'}")
    init_db(engine)
    with session_scope(engine) as s:
        s.add(Account(company_name="Acme"))
    return engine


def test_request_check_and_approve(engine, tmp_path):
    retailers_dir = tmp_path / "retailers"
    retailers_dir.mkdir()
    with session_scope(engine) as s:
        req = onboarding.request_site(s, s.get(Account, 1), None, "www.fakelabel.com.au", {})
        rid = req.id
        with pytest.raises(onboarding.RequestError):  # no duplicate while one is pending
            onboarding.request_site(s, s.get(Account, 1), None, "fakelabel.com.au", {})
    onboarding.run_check(engine, rid, lambda: fetcher_for(shop()))
    with session_scope(engine) as s:
        assert s.get(SiteRequest, rid).status == "needs_review"
        with pytest.raises(onboarding.RequestError):  # terms not cleared: can't switch on
            onboarding.review_site(s, rid, "luce@example.com", "approve", "unsure", retailers_dir=retailers_dir)
        key = onboarding.review_site(s, rid, "luce@example.com", "approve", "ok", "Terms checked",
                                     retailers_dir=retailers_dir)
    r = load_retailers(retailers_dir)[key]
    assert r.enabled and r.domains == ["fakelabel.com.au"] and r.name == "Fake Label"
    assert r.product_sitemap_url.startswith(SITE) and r.legal_review["reviewed_by"] == "luce@example.com"
    with session_scope(engine) as s:
        with pytest.raises(onboarding.RequestError):  # now it's simply available
            onboarding.request_site(s, s.get(Account, 1), None, "fakelabel.com.au", load_retailers(retailers_dir))


def test_dashboard_flow(engine, tmp_path, signed_in):
    retailers_dir = tmp_path / "retailers"
    retailers_dir.mkdir()
    kw = dict(retailers_dir=retailers_dir, run_checks_inline=True, check_fetcher_factory=lambda: fetcher_for(shop()))
    customer = signed_in(engine, 1, **kw)
    r = customer.post("/a/1/sites", data={"url": "www.fakelabel.com.au", "csrf": customer.csrf}, follow_redirects=True)
    assert "Waiting for review" in r.data.decode()
    assert customer.get("/ops/sites").status_code == 404  # customers can't review

    operator = signed_in(engine, 1, email="luce@ops.example", **kw)
    with session_scope(engine) as s:
        s.scalar(select(User).where(User.email == "luce@ops.example")).is_operator = True
        rid = s.scalar(select(SiteRequest.id))
    page = operator.get(f"/ops/sites/{rid}").data.decode()
    assert "Shopify" in page and "terms-of-service" in page
    r = operator.post(f"/ops/sites/{rid}/review", data={"decision": "approve", "terms": "ok", "csrf": operator.csrf},
                      follow_redirects=True)
    assert "Approved" in r.data.decode()
    tracking = customer.get("/a/1/tracking").data.decode()
    assert "Ready: add a range" in tracking and '<option value="fakelabel">Fake Label</option>' in tracking
