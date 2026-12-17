"""Give every listing standard labels (taxonomy.py), using Claude where available.

Cost control:
- each listing is labelled once, and again only when its description (name,
  colours, materials) or the taxonomy changes
- listings are sent in batches, at low effort, with structured output so the
  answer always fits the taxonomy
- labels are shared across accounts (keyed by URL)

Without an API key the keyword rules in taxonomy.py are used instead, and
those listings are relabelled by Claude once a key is configured.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from dataclasses import asdict, dataclass, field
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import ListingLabel, utcnow
from .taxonomy import (
    ALL_STYLES,
    CATEGORIES,
    COLOUR_FAMILIES,
    DEPARTMENTS,
    FIBRES,
    TAXONOMY_VERSION,
    Labels,
    rule_labels,
)

log = logging.getLogger(__name__)

DEFAULT_MODEL = "claude-opus-5-5"
BATCH_SIZE = 50


@dataclass
class Listing:
    url: str
    name: str
    retailer_category: str | None = None  # where the retailer put it, as a hint
    colours: list[str] = field(default_factory=list)
    materials: str | None = None
    url_name: str | None = None  # name in the web address; can carry words the title drops ("womens")

    def input_hash(self) -> str:
        payload = json.dumps([self.name, self.url_name, self.retailer_category, sorted(self.colours),
                              self.materials, TAXONOMY_VERSION])
        return hashlib.sha256(payload.encode()).hexdigest()


class Labeller(Protocol):
    source: str
    model: str | None

    def label(self, listings: list[Listing]) -> dict[str, Labels]: ...


class RuleLabeller:
    source = "rules"
    model = None

    def label(self, listings: list[Listing]) -> dict[str, Labels]:
        return {
            item.url: rule_labels(f"{item.name} {item.url_name or ''}", item.colours, item.materials,
                                  hint=item.retailer_category)
            for item in listings
        }


SYSTEM_PROMPT = f"""You label product listings from Australian fashion and homewares retailers \
with a fixed set of standard labels, so that small design companies can compare their \
competitors' ranges like for like.

For each listing you get an id, the product name, the name from its web address (url_name, \
lower case; it sometimes carries words the title drops, such as "womens"), and where available \
the retailer's own category, the colour names and the material text. Return one label set per id.

Labels:
- department: who it is for. One of {DEPARTMENTS}. Use "unisex" only when the product is \
clearly for adults of any gender; "home" for homewares.
- category and style: style must be one of the styles listed for the chosen category:
{json.dumps(CATEGORIES, indent=1)}
  Judge from the product itself, not the retailer's category: a gift card listed under \
socks is "gift_card"; tights listed under socks are "tights_hosiery".
- pack_size: number of items in the pack ("3 pack", "2pk", "5 pairs"); 1 if not a multipack.
- colour_family: the main colour, one of {COLOUR_FAMILIES}. "multi" for assorted packs of \
different colours, "print" for patterned items, "unknown" if there is no colour information.
- main_fibre: the fibre with the largest share, one of {FIBRES}. If percentages are missing, \
take the first fibre listed. "blend" only if no fibre dominates; "unknown" if no material \
information.

If something is genuinely unclear, pick "other" or "unknown" rather than guessing."""


def _schema() -> dict:
    item = {
        "type": "object",
        "properties": {
            "id": {"type": "integer"},
            "department": {"type": "string", "enum": DEPARTMENTS},
            "category": {"type": "string", "enum": list(CATEGORIES)},
            "style": {"type": "string", "enum": ALL_STYLES},
            "pack_size": {"type": "integer"},
            "colour_family": {"type": "string", "enum": COLOUR_FAMILIES},
            "main_fibre": {"type": "string", "enum": FIBRES},
        },
        "required": ["id", "department", "category", "style", "pack_size", "colour_family", "main_fibre"],
        "additionalProperties": False,
    }
    return {
        "type": "object",
        "properties": {"labels": {"type": "array", "items": item}},
        "required": ["labels"],
        "additionalProperties": False,
    }


class ClaudeLabeller:
    source = "llm"

    def __init__(self, client=None, model: str | None = None, batch_size: int = BATCH_SIZE):
        import anthropic  # optional dependency: pip install -e ".[llm]"

        self._anthropic = anthropic
        self.client = client or anthropic.Anthropic()
        self.model = model or os.environ.get("CE_LABEL_MODEL", DEFAULT_MODEL)
        self.batch_size = batch_size
        self.fallback = RuleLabeller()

    def label(self, listings: list[Listing]) -> dict[str, Labels]:
        results: dict[str, Labels] = {}
        for start in range(0, len(listings), self.batch_size):
            results.update(self._label_batch(listings[start:start + self.batch_size]))
        return results

    def _label_batch(self, batch: list[Listing]) -> dict[str, Labels]:
        items = [
            {"id": i, "name": item.name, "url_name": item.url_name, "retailer_category": item.retailer_category,
             "colours": item.colours, "materials": item.materials}
            for i, item in enumerate(batch)
        ]
        a = self._anthropic
        try:
            response = self.client.beta.messages.create(
                model=self.model,
                max_tokens=16000,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",  # if a request is declined, the API retries on a fallback model
                system=[{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}],
                output_config={"effort": "low", "format": {"type": "json_schema", "schema": _schema()}},
                messages=[{"role": "user", "content": json.dumps(items, ensure_ascii=False)}],
            )
        except (a.AuthenticationError, a.PermissionDeniedError, a.NotFoundError, a.BadRequestError):
            raise  # configuration problems: fail loudly rather than silently using rules
        except (a.APIStatusError, a.APIConnectionError) as exc:
            log.warning("Labelling batch failed after retries (%s); using keyword rules for %d listings", exc, len(batch))
            return self.fallback.label(batch)

        if response.stop_reason == "max_tokens" and len(batch) > 1:
            mid = len(batch) // 2
            return {**self._label_batch(batch[:mid]), **self._label_batch(batch[mid:])}
        if response.stop_reason in ("refusal", "max_tokens"):
            log.warning("Labelling batch stopped (%s); using keyword rules", response.stop_reason)
            return self.fallback.label(batch)

        text = next((b.text for b in response.content if b.type == "text"), "")
        try:
            rows = json.loads(text)["labels"]
        except (json.JSONDecodeError, KeyError, TypeError):
            log.warning("Labelling batch returned unreadable output; using keyword rules")
            return self.fallback.label(batch)

        results: dict[str, Labels] = {}
        for row in rows:
            idx = row.get("id")
            if isinstance(idx, int) and 0 <= idx < len(batch):
                fields = {k: row[k] for k in ("department", "category", "style", "pack_size", "colour_family", "main_fibre")}
                results[batch[idx].url] = Labels(**fields)  # Labels re-checks every value
        missing = [item for item in batch if item.url not in results]
        if missing:
            results.update(self.fallback.label(missing))
        return results


def default_labeller() -> Labeller:
    """Claude when credentials are configured (or CE_LABELLER=claude), otherwise rules."""
    choice = os.environ.get("CE_LABELLER", "").lower()
    if choice == "rules":
        return RuleLabeller()
    has_key = os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")
    if choice == "claude" or has_key:
        return ClaudeLabeller()
    return RuleLabeller()


def label_listings(session: Session, listings: list[Listing], labeller: Labeller) -> dict[str, ListingLabel]:
    """Label listings that are new, changed, or only rule-labelled while Claude is available.
    Manual labels are never overwritten. Returns the current label for every listing."""
    unique = {item.url: item for item in listings}
    existing = {
        row.url: row
        for row in session.scalars(select(ListingLabel).where(ListingLabel.url.in_(list(unique))))
    } if unique else {}

    def stale(item: Listing) -> bool:
        row = existing.get(item.url)
        if row is None:
            return True
        if row.source == "manual":
            return False
        if row.input_hash != item.input_hash() or row.taxonomy_version != TAXONOMY_VERSION:
            return True
        return row.source == "rules" and labeller.source == "llm"

    todo = [item for item in unique.values() if stale(item)]
    if todo:
        labels = labeller.label(todo)
        for item in todo:
            new = labels[item.url]
            row = existing.get(item.url) or ListingLabel(url=item.url)
            for key, value in asdict(new).items():
                setattr(row, key, value)
            row.source, row.model, row.hint = labeller.source, labeller.model, item.retailer_category
            row.taxonomy_version, row.input_hash, row.labelled_at = TAXONOMY_VERSION, item.input_hash(), utcnow()
            session.add(row)
            existing[item.url] = row
        session.flush()
    return {url: existing[url] for url in unique}


def matches(label: ListingLabel | None, label_filter: dict | None) -> bool:
    if not label_filter:
        return True
    if label is None:
        return False
    for key, wanted in label_filter.items():
        allowed = wanted if isinstance(wanted, list) else [wanted]
        if getattr(label, key, None) not in allowed:
            return False
    return True
