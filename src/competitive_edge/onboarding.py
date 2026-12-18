"""Self-serve "add a website": check a site automatically, then a person approves.

assess_site() does what was done by hand for Bonds, in about a minute:
  1. robots.txt: may we crawl, how fast, where is the sitemap
  2. platform: Shopify, WooCommerce, BigCommerce, Magento, Salesforce...
  3. product list: product URLs from the sitemap (following sitemap indexes)
  4. extraction: a sample of product pages, and which fields come through
  5. terms of use: the link, for the person approving to read

Turning a site on stays a human decision (PRD: legal check before a retailer
is switched on). approve_site() records that decision in a new
retailers/<key>.yaml, with the review written into it.

Customers type the URL, so every request the checker makes is first checked to
be a public internet address: never this server, a private network or a cloud
metadata endpoint (SSRF protection).
"""

from __future__ import annotations

import ipaddress
import re
import socket
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx
import yaml
from bs4 import BeautifulSoup

from .retailers import DEFAULT_DIR, load_retailers
from .scraper.discovery import canonical_url
from .scraper.extract import extract_product
from .scraper.fetcher import FetchError, PoliteFetcher

SAMPLE_PAGES = 6
MAX_SITEMAPS = 8
FIELDS = ("name", "price", "stock_status", "image_url", "colours", "materials", "sizes_in_stock")
REQUIRED = ("name", "price")


class UnsafeURL(ValueError):
    pass


# -- SSRF guard -------------------------------------------------------------------------


def check_public_host(host: str, resolver=socket.getaddrinfo) -> None:
    """Refuse hosts that resolve to anything but public internet addresses."""
    if not host or host.lower() in ("localhost",) or host.lower().endswith((".local", ".internal", ".localhost")):
        raise UnsafeURL("That address isn't a public website.")
    try:  # a bare IP address is checked as it is, not looked up
        literal = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        literal = None
    if literal is not None:
        if not literal.is_global or literal.is_multicast:
            raise UnsafeURL("That address isn't a public website.")
        return
    try:
        infos = resolver(host, 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise UnsafeURL("That website couldn't be found. Check the address.") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global or ip.is_multicast:
            raise UnsafeURL("That address isn't a public website.")


def normalise_site_url(raw: str) -> str:
    raw = (raw or "").strip()
    if not raw:
        raise UnsafeURL("Enter the website's address.")
    if "://" not in raw:
        raw = "https://" + raw
    parts = urlparse(raw)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise UnsafeURL("Enter a website address like www.example.com.au")
    if parts.port not in (None, 80, 443) or parts.username or parts.password:
        raise UnsafeURL("That address isn't a normal public website.")
    return f"https://{parts.hostname.lower()}/"


def guarded_fetcher(min_interval: float = 3.0, resolver=socket.getaddrinfo, transport=None, **kw) -> PoliteFetcher:
    """A PoliteFetcher that checks every request, redirects included, goes to a public host."""
    fetcher = PoliteFetcher(min_interval=min_interval, transport=transport, **kw)

    def guard(request: httpx.Request) -> None:
        if request.url.scheme not in ("http", "https") or request.url.port not in (None, 80, 443):
            raise UnsafeURL("Refused a non-web address.")
        check_public_host(request.url.host, resolver)

    fetcher.client.event_hooks["request"].append(guard)
    return fetcher


# -- assessment ------------------------------------------------------------------------------


@dataclass
class SampleResult:
    url: str
    ok: bool
    fields: dict[str, bool] = field(default_factory=dict)
    name: str | None = None
    price: str | None = None
    error: str | None = None


@dataclass
class SiteAssessment:
    site_url: str
    domain: str
    status: str = "checking"  # ready | needs_work | blocked | failed
    summary: str = ""
    robots_ok: bool | None = None
    robots_notes: list[str] = field(default_factory=list)
    crawl_delay: float | None = None
    platform: str | None = None
    sitemap_url: str | None = None
    product_count: int = 0
    product_url_pattern: str | None = None
    samples: list[SampleResult] = field(default_factory=list)
    field_coverage: dict[str, float] = field(default_factory=dict)
    terms_url: str | None = None
    site_name: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> SiteAssessment:
        data = dict(data)
        data["samples"] = [SampleResult(**s) for s in data.get("samples", [])]
        return cls(**data)


PLATFORM_MARKERS = [
    ("Shopify", r"cdn\.shopify\.com|Shopify\.theme|myshopify\.com"),
    ("WooCommerce", r"woocommerce|wp-content/plugins/woocommerce"),
    ("BigCommerce", r"cdn\d*\.bigcommerce\.com|bigcommerce"),
    ("Salesforce Commerce Cloud", r"demandware|/on/demandware\.store/"),
    ("Magento", r"Magento|mage/|/static/version\d+/frontend/"),
    ("Squarespace", r"squarespace\.com|static1\.squarespace"),
    ("Wix", r"wixstatic\.com|_wix"),
    ("Next.js storefront", r"__NEXT_DATA__|/_next/static/"),
]
# Product URL shapes per platform; the first that matches most sitemap URLs wins.
PRODUCT_PATTERNS = [
    r"/products/[^/?#]+$",          # Shopify
    r"/product/[^?#]+",             # WooCommerce, Kmart, Big W style
    r"/p/[^/?#]+",
    r"-p\d+\.html?$",
    r"/[a-z0-9-]+-[a-z0-9]{2,7}-[a-z0-9]{3,4}\.html$",  # Bonds style
]


def _detect_platform(html: str) -> str | None:
    for name, pattern in PLATFORM_MARKERS:
        if re.search(pattern, html[:200000], re.I):
            return name
    return None


def _terms_link(html: str, base: str) -> str | None:
    soup = BeautifulSoup(html, "html.parser")
    for a in soup.find_all("a", href=True):
        text = (a.get_text(" ", strip=True) + " " + a["href"]).lower()
        if re.search(r"terms|conditions|legal", text) and not re.search(r"privacy|shipping|delivery|returns", text):
            return urljoin(base, a["href"])
    return None


def _same_site(url: str, domain: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host == domain or host.endswith("." + domain)


def _collect_product_urls(fetcher: PoliteFetcher, sitemaps: list[str], domain: str) -> tuple[list[str], str | None]:
    """Follow sitemap indexes, preferring product sitemaps. Returns (page URLs, the sitemap they came from):
    the first product sitemap found, else the first sitemap with pages on this site."""
    queue, seen = list(sitemaps), set()
    fallback: tuple[list[str], str | None] = ([], None)
    while queue and len(seen) < MAX_SITEMAPS:
        url = queue.pop(0)
        if url in seen or not _same_site(url, domain):
            continue
        seen.add(url)
        try:
            xml = fetcher.get(url).text
        except FetchError:
            continue
        locs = [loc.replace("&amp;", "&") for loc in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", xml)]
        if "<sitemapindex" in xml[:3000]:
            queue = sorted(locs, key=lambda u: (0 if "product" in u.lower() else 1, u)) + queue
            continue
        pages = list(dict.fromkeys(l for l in locs if _same_site(l, domain)))
        if pages and "product" in url.lower():
            return pages, url
        if pages and fallback[1] is None:
            fallback = (pages, url)
    return fallback


def _infer_pattern(urls: list[str]) -> str | None:
    if not urls:
        return None
    paths = [urlparse(u).path for u in urls]
    scores = Counter({p: sum(1 for path in paths if re.search(p, path)) for p in PRODUCT_PATTERNS})
    pattern, hits = scores.most_common(1)[0]
    return pattern if hits >= max(3, len(paths) * 0.5) else None


BLOCKED_MESSAGE = ("The site shows automated visitors a bot-protection check (\"checking your browser\") "
                   "instead of its pages. We never get around these, so it can't be tracked unless the "
                   "retailer gives access, for example a product feed or partner program.")


def assess_site(raw_url: str, fetcher: PoliteFetcher | None = None, hints: dict | None = None) -> SiteAssessment:
    """hints (from an operator re-check): {"sitemap_url": str, "sample_urls": [str, ...]}"""
    site = normalise_site_url(raw_url)
    result = SiteAssessment(site_url=site, domain=urlparse(site).hostname.removeprefix("www."))
    own_fetcher = fetcher is None
    fetcher = fetcher or guarded_fetcher()
    try:
        return _assess(site, result, fetcher, hints or {})
    except UnsafeURL as exc:  # e.g. the site redirected to a private address
        result.status, result.summary = "failed", str(exc)
        return result
    finally:
        if own_fetcher:
            fetcher.close()


def _assess(site: str, result: SiteAssessment, fetcher: PoliteFetcher, hints: dict) -> SiteAssessment:
    # 1. robots.txt
    try:
        rules = fetcher.robots_for(site)
    except FetchError as exc:
        result.status = "blocked"
        result.summary = (f"The site didn't answer our crawler ({exc}). Sites that block or ignore our "
                          "crawler can't be tracked; we never work around that.")
        return result
    result.crawl_delay = rules.crawl_delay
    if rules.disallow_all or not rules.can_fetch(site):
        result.robots_ok, result.status = False, "blocked"
        result.summary = "The site's robots.txt asks crawlers like ours not to visit, so it can't be tracked."
        return result
    result.robots_ok = True
    if rules.crawl_delay:
        result.robots_notes.append(f"Asks for {rules.crawl_delay:g}s between requests; we'll respect that.")

    # 2. home page: platform, name, terms link
    try:
        home = fetcher.get(site)
    except FetchError as exc:
        result.status = "blocked" if exc.kind == "blocked" else "failed"
        result.summary = BLOCKED_MESSAGE if exc.kind == "blocked" else f"The home page couldn't be loaded ({exc})."
        return result
    result.platform = _detect_platform(home.text)
    result.terms_url = _terms_link(home.text, home.url)
    title = BeautifulSoup(home.text[:20000], "html.parser").title
    name = title.get_text(strip=True) if title else ""
    result.site_name = re.split(r"\s[|–—-]\s", name)[0].strip()[:80] or result.domain

    # 3. product list
    candidates = rules.sitemaps or [site + "sitemap.xml", site + "sitemap_index.xml"]
    if hints.get("sitemap_url"):
        candidates = [hints["sitemap_url"]] + candidates
    urls, sitemap = _collect_product_urls(fetcher, candidates, result.domain)
    pattern = _infer_pattern(urls)
    if pattern:
        urls = [u for u in urls if re.search(pattern, urlparse(u).path)]
    result.sitemap_url, result.product_url_pattern, result.product_count = sitemap, pattern, len(urls)
    hinted = [u for u in hints.get("sample_urls") or [] if _same_site(u, result.domain)]
    if not urls and hinted:
        result.summary = "No product list was found, so only the product pages given were checked."
    elif not urls:
        result.status = "needs_work"
        result.summary = "No product list (sitemap) was found. A person can set this site up by hand."
        return result

    # 4. sample product pages
    step = max(1, len(urls) // SAMPLE_PAGES)
    sample = list(dict.fromkeys(hinted + [urls[i] for i in range(0, len(urls), step)]))[:SAMPLE_PAGES + len(hinted)]
    for url in sample:
        url = canonical_url(url)
        if not rules.can_fetch(url):
            result.samples.append(SampleResult(url=url, ok=False, error="robots.txt disallows"))
            continue
        try:
            page = fetcher.get(url)
        except FetchError as exc:
            result.samples.append(SampleResult(url=url, ok=False, error=f"{exc.kind}: {exc}"))
            if exc.kind == "blocked":
                break
            continue
        p = extract_product(page.text, page.url)
        fields = {f: getattr(p, f) not in (None, [], "") for f in FIELDS}
        result.samples.append(SampleResult(url=url, ok=all(fields[f] for f in REQUIRED), fields=fields,
                                           name=p.name, price=str(p.price) if p.price is not None else None))

    # 5. verdict
    fetched = [s for s in result.samples if s.fields]
    result.field_coverage = {f: (sum(s.fields[f] for s in fetched) / len(fetched)) if fetched else 0.0 for f in FIELDS}
    if any((s.error or "").startswith("blocked") for s in result.samples):
        result.status, result.summary = "blocked", BLOCKED_MESSAGE
    elif fetched and min(result.field_coverage[f] for f in REQUIRED) >= 0.8 and not result.product_count:
        result.status = "needs_work"
        result.summary = ("Product pages read cleanly, but there's no product list (sitemap), so whole ranges "
                          "can't be followed. Products can still be tracked by pasting their links.")
    elif fetched and min(result.field_coverage[f] for f in REQUIRED) >= 0.8:
        missing = [f.replace("_", " ") for f in FIELDS if result.field_coverage[f] < 0.5]
        result.status = "ready"
        result.summary = (f"{result.product_count} products found{' on ' + result.platform if result.platform else ''}. "
                          "Names and prices read cleanly" + (f"; not available yet: {', '.join(missing)}." if missing else "."))
    else:
        result.status = "needs_work"
        result.summary = ("Products were found, but names or prices couldn't be read reliably from the sample. "
                          "This site needs extraction rules set up.")
    return result


# -- approval: writes the retailer config ----------------------------------------------------------


def retailer_key_for(domain: str, existing: set[str]) -> str:
    base = re.sub(r"[^a-z0-9]", "", domain.removeprefix("www.").split(".")[0]) or "site"
    key, n = base, 2
    while key in existing:
        key, n = f"{base}{n}", n + 1
    return key


def approve_site(assessment: SiteAssessment, reviewer: str, terms_decision: str, notes: str = "",
                 retailers_dir: Path | str | None = None) -> str:
    """Write retailers/<key>.yaml (enabled) recording the review. Returns the key."""
    if terms_decision != "ok":
        raise ValueError("Only sites whose terms were reviewed as OK can be switched on.")
    if assessment.status not in ("ready", "needs_work") or not assessment.robots_ok:
        raise ValueError("This site can't be switched on: robots.txt or blocking rules out crawling it.")
    directory = Path(retailers_dir or DEFAULT_DIR)
    known = load_retailers(directory)
    review = {
        "terms_of_use": "ok", "robots_txt": "ok", "reviewed_on": date.today().isoformat(), "reviewed_by": reviewer,
        "notes": (f"Approved through self-serve onboarding. Platform: {assessment.platform or 'unknown'}. "
                  f"Terms: {assessment.terms_url or 'no link found'}. {notes}").strip(),
    }
    for r in known.values():
        if r.owns(assessment.site_url):
            if r.enabled:
                raise ValueError(f"{assessment.domain} is already switched on as {r.name}.")
            # Already configured but switched off (e.g. awaiting review): switch that file on.
            path = directory / f"{r.key}.yaml"
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            data["enabled"], data["legal_review"] = True, review
            data["product_sitemap_url"] = data.get("product_sitemap_url") or assessment.sitemap_url
            data["product_url_pattern"] = data.get("product_url_pattern") or assessment.product_url_pattern
            header = f"# {r.name}: switched on by {reviewer} on {date.today()} after review.\n"
            path.write_text(header + yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
            return r.key
    key = retailer_key_for(assessment.domain, set(known))
    config = {
        "key": key,
        "name": assessment.site_name or assessment.domain,
        "domains": [assessment.domain],
        "enabled": True,
        "legal_review": review,
        "rate_limit_seconds": max(5.0, assessment.crawl_delay or 0),
        "schedule_cron": "0 1 * * *",
        "requires_javascript": False,
        "product_url_pattern": assessment.product_url_pattern,
        "category_next_page": None,
        "category_max_pages": 1,
        "product_sitemap_url": assessment.sitemap_url,
        "selectors": {},
    }
    path = directory / f"{key}.yaml"
    header = (f"# {config['name']}: added by self-serve onboarding, approved by {reviewer} on {date.today()}.\n"
              "# Selectors can be added below for fields the page's structured data doesn't cover.\n")
    path.write_text(header + yaml.safe_dump(config, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return key


# -- requests: customer asks, checker runs, operator decides ----------------------------------------


class RequestError(ValueError):
    pass


def request_site(session, account, user, raw_url: str, retailers: dict) -> "SiteRequest":
    """Record a customer's request to track a website. Raises RequestError with a
    friendly message if it can't or needn't be requested."""
    from sqlalchemy import select

    from .models import SiteRequest

    try:
        site = normalise_site_url(raw_url)
    except UnsafeURL as exc:
        raise RequestError(str(exc)) from exc
    domain = urlparse(site).hostname.removeprefix("www.")
    for r in retailers.values():
        if r.owns(site) and r.enabled:
            raise RequestError(f"{r.name} is already available. Add a range for it below.")
    existing = session.scalar(select(SiteRequest).where(
        SiteRequest.account_id == account.id, SiteRequest.domain == domain,
        SiteRequest.status.in_(("checking", "needs_review"))))
    if existing:
        raise RequestError(f"{domain} is already being checked or reviewed.")
    req = SiteRequest(account_id=account.id, requested_by=user.id if user else None, url=site, domain=domain)
    session.add(req)
    session.flush()
    return req


STATUS_AFTER_CHECK = {"ready": "needs_review", "needs_work": "needs_review", "blocked": "blocked", "failed": "failed"}


def run_check(engine, request_id: int, fetcher_factory=None) -> None:
    """Run the automatic check for a request and store the result. Safe to run in a thread."""
    from .db import session_scope
    from .models import SiteRequest

    with session_scope(engine) as s:
        req = s.get(SiteRequest, request_id)
        url, hints = req.url, dict(req.hints or {})
    fetcher = fetcher_factory() if fetcher_factory else None
    try:
        assessment = assess_site(url, fetcher, hints)
    except Exception as exc:  # noqa: BLE001 - record any failure for the operator
        assessment = SiteAssessment(site_url=url, domain=urlparse(url).hostname or url, status="failed",
                                    summary=f"The check stopped unexpectedly: {exc}")
    finally:
        if fetcher is not None:
            fetcher.close()
    with session_scope(engine) as s:
        req = s.get(SiteRequest, request_id)
        req.assessment = assessment.to_dict()
        req.status = STATUS_AFTER_CHECK.get(assessment.status, "failed")


def review_site(session, request_id: int, operator_email: str, decision: str, terms_decision: str,
                notes: str = "", retailers_dir=None) -> str:
    """Approve or decline a checked site. Approving writes retailers/<key>.yaml
    (switched on) and settles every pending request for the same site."""
    from sqlalchemy import select

    from .models import SiteRequest, utcnow

    req = session.get(SiteRequest, request_id)
    if req is None or req.status != "needs_review":
        raise RequestError("That request isn't waiting for review.")
    same_site = session.scalars(select(SiteRequest).where(
        SiteRequest.domain == req.domain, SiteRequest.status == "needs_review")).all()
    key = None
    if decision == "approve":
        try:
            key = approve_site(SiteAssessment.from_dict(req.assessment), operator_email, terms_decision, notes,
                               retailers_dir)
        except ValueError as exc:
            raise RequestError(str(exc)) from exc
    elif decision != "decline":
        raise RequestError("Choose approve or decline.")
    for r in same_site:
        r.status = "approved" if key else "declined"
        r.retailer_key, r.review_notes, r.reviewed_by, r.reviewed_at = key, notes or None, operator_email, utcnow()
    return key or ""


def add_note(session, request_id: int, author: str, role: str, body: str) -> None:
    """A message on a request, between the customer and the operator."""
    from .models import SiteRequest, SiteRequestNote

    body = (body or "").strip()
    if not body:
        raise RequestError("Write a note first.")
    if session.get(SiteRequest, request_id) is None:
        raise RequestError("No such request.")
    session.add(SiteRequestNote(request_id=request_id, author=author, role=role, body=body[:4000]))


def prepare_recheck(session, request_id: int, sitemap_url: str = "", sample_urls: str = "") -> None:
    """Store optional hints and put the request back to "checking". The caller then starts run_check."""
    from .models import SiteRequest

    req = session.get(SiteRequest, request_id)
    if req is None or req.status in ("checking", "approved"):
        raise RequestError("That request can't be checked again right now.")
    hints = {}
    if sitemap_url.strip():
        hints["sitemap_url"] = sitemap_url.strip()
    samples = [u for u in sample_urls.split() if u.startswith(("http://", "https://"))][:10]
    if samples:
        hints["sample_urls"] = samples
    for u in [hints.get("sitemap_url", "")] + samples:
        if u and not _same_site(u, req.domain):
            raise RequestError(f"{u} isn't on {req.domain}.")
    req.hints, req.status, req.assessment = hints or None, "checking", None
