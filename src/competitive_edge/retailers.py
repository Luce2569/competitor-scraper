"""Per-retailer configuration, loaded from retailers/*.yaml at run time.

Selectors live in config rather than code so they can be fixed without a
redeploy (and, later, by the AI scrape monitor). A retailer is only scraped
once `enabled: true`, which should be set only after its legal and robots.txt
review is recorded in the same file.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

import yaml

DEFAULT_DIR = Path(__file__).resolve().parents[2] / "retailers"


@dataclass
class FieldSelector:
    css: str
    attr: str | None = None  # read this attribute instead of text
    multiple: bool = False  # collect all matches as a list


@dataclass
class RetailerConfig:
    key: str
    name: str
    domains: list[str]
    enabled: bool = False
    currency: str = "AUD"
    rate_limit_seconds: float = 5.0
    schedule_cron: str = "0 1 * * *"  # 1 AM, Australia/Sydney
    product_url_pattern: str | None = None  # regex a product link must match
    category_next_page: str | None = None  # CSS selector for "next page" link
    category_max_pages: int = 20
    requires_javascript: bool = False
    # Category pages listing everything on sale. A product found there is marked
    # as on promotion; used where the page shows no "was" price without JavaScript.
    sale_category_urls: list[str] = field(default_factory=list)
    # The retailer's product sitemap, used by "sitemap" ranges to see whole ranges.
    product_sitemap_url: str | None = None
    selectors: dict[str, FieldSelector] = field(default_factory=dict)
    legal_review: dict = field(default_factory=dict)

    def owns(self, url: str) -> bool:
        host = (urlparse(url).hostname or "").lower()
        return any(host == d or host.endswith("." + d) for d in self.domains)


def _parse(data: dict) -> RetailerConfig:
    selectors = {
        name: FieldSelector(**spec) if isinstance(spec, dict) else FieldSelector(css=spec)
        for name, spec in (data.pop("selectors", None) or {}).items()
    }
    return RetailerConfig(selectors=selectors, **data)


def load_retailers(directory: Path | str | None = None) -> dict[str, RetailerConfig]:
    directory = Path(directory or os.environ.get("CE_RETAILERS_DIR", DEFAULT_DIR))
    retailers = {}
    for path in sorted(directory.glob("*.yaml")):
        with path.open(encoding="utf-8") as f:
            cfg = _parse(yaml.safe_load(f))
        retailers[cfg.key] = cfg
    return retailers


def retailer_for_url(url: str, retailers: dict[str, RetailerConfig]) -> RetailerConfig | None:
    return next((r for r in retailers.values() if r.owns(url)), None)
