import json
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from competitive_edge.db import init_db, make_engine, session_scope
from competitive_edge.labelling import ClaudeLabeller, Listing, RuleLabeller, label_listings, matches
from competitive_edge.models import ListingLabel
from competitive_edge.taxonomy import Labels, name_from_url, rule_labels, unit_price


@pytest.mark.parametrize("url,name", [
    ("https://www.bonds.com.au/womens-logo-light-low-cut-socks-4-pack-lxpv4w-g55.html",
     "womens logo light low cut socks 4 pack"),
    ("https://www.bonds.com.au/mens-ultimate-comfort-1-4-crew-3-pack-sxbf3n-bac.html",
     "mens ultimate comfort 1 4 crew 3 pack"),
    ("https://www.bonds.com.au/organics-chesty-singlet-wthy-bac-gf.html", "organics chesty singlet"),
])
def test_name_from_url(url, name):
    assert name_from_url(url) == name


@pytest.mark.parametrize("name,expected", [
    ("Womens Logo Light Low Cut Socks 4 Pack", ("womens", "socks", "low_cut_ankle", 4)),
    ("Mens Ultimate Comfort 1/4 Crew 3 Pack", ("mens", "socks", "quarter_crew", 3)),
    ("Bonds Gift Card", ("unisex", "gift_card", "other", 1)),
    ("Comfy Tops Slimming Sheer Tights", ("unisex", "tights_hosiery", "sheer_tights", 1)),
    ("Baby Newbies Wondersock 3 Pack", ("baby", "socks", "other", 3)),
])
def test_rule_labels(name, expected):
    l = rule_labels(name)
    assert (l.department, l.category, l.style, l.pack_size) == expected


def test_labels_are_forced_into_the_taxonomy():
    l = Labels(department="aliens", category="socks", style="tee", pack_size=0, colour_family="teal", main_fibre="x")
    assert (l.department, l.style, l.pack_size, l.colour_family, l.main_fibre) == ("unisex", "other", 1, "unknown", "unknown")


def test_unit_price():
    assert unit_price(Decimal("19.99"), 3) == Decimal("6.66")
    assert unit_price(None, 3) is None


class FakeClient:
    """Stands in for anthropic.Anthropic(); records requests, returns canned labels."""

    def __init__(self, responder):
        self.requests = []
        self.responder = responder
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.requests.append(kwargs)
        items = json.loads(kwargs["messages"][0]["content"])
        stop, payload = self.responder(items)
        return SimpleNamespace(stop_reason=stop, content=[SimpleNamespace(type="text", text=json.dumps(payload))])


def socks_for_all(items):
    return "end_turn", {"labels": [
        {"id": it["id"], "department": "womens", "category": "socks", "style": "crew", "pack_size": 3,
         "colour_family": "black", "main_fibre": "cotton"} for it in items]}


def listings(n):
    return [Listing(url=f"https://x.com.au/p{i}", name=f"product {i}") for i in range(n)]


def test_claude_labeller_batches_and_uses_structured_output():
    client = FakeClient(socks_for_all)
    labeller = ClaudeLabeller(client=client, batch_size=2)
    out = labeller.label(listings(5))
    assert len(client.requests) == 3
    assert all(l.category == "socks" and l.pack_size == 3 for l in out.values())
    req = client.requests[0]
    assert req["model"] == "claude-opus-5-5"
    assert req["output_config"]["format"]["type"] == "json_schema"
    assert req["fallbacks"] == "default"


def test_claude_labeller_falls_back_to_rules_for_missing_or_refused():
    def partial(items):
        return "end_turn", {"labels": socks_for_all(items)[1]["labels"][:1]}  # only the first item

    out = ClaudeLabeller(client=FakeClient(partial)).label(
        [Listing("https://x.com.au/a", "a"), Listing("https://x.com.au/b", "Mens Trunk 2 Pack")])
    assert out["https://x.com.au/a"].category == "socks"
    assert out["https://x.com.au/b"].category == "underwear"  # from rules

    refused = ClaudeLabeller(client=FakeClient(lambda items: ("refusal", {}))).label(
        [Listing("https://x.com.au/c", "Womens Crew Socks")])
    assert refused["https://x.com.au/c"].category == "socks"


def test_label_listings_only_relabels_new_or_changed(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 't.db'}")
    init_db(engine)
    client = FakeClient(socks_for_all)
    labeller = ClaudeLabeller(client=client)
    items = listings(3)
    with session_scope(engine) as s:
        label_listings(s, items, labeller)
        label_listings(s, items, labeller)  # nothing changed: no new request
        assert len(client.requests) == 1
        items[0].name = "product 0 (renamed)"
        label_listings(s, items, labeller)
        assert len(client.requests) == 2
        assert len(json.loads(client.requests[1]["messages"][0]["content"])) == 1

        # Rule labels get upgraded once Claude is available; manual labels never change.
        s.get(ListingLabel, items[1].url).source = "manual"
        rules_only = [Listing("https://x.com.au/new", "Womens Crew Socks")]
        label_listings(s, rules_only, RuleLabeller())
        assert s.get(ListingLabel, rules_only[0].url).source == "rules"
        label_listings(s, rules_only + items, labeller)
        assert s.get(ListingLabel, rules_only[0].url).source == "llm"
        assert s.get(ListingLabel, items[1].url).source == "manual"


def test_matches():
    label = SimpleNamespace(department="womens", category="socks", style="crew")
    assert matches(label, {"department": "womens", "category": "socks"})
    assert matches(label, {"category": ["socks", "tights_hosiery"]})
    assert not matches(label, {"department": "mens"})
    assert matches(None, None) and not matches(None, {"category": "socks"})
