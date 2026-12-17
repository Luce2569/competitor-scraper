"""Standard product labels, so ranges compare across brands and retailers.

Retailers name and group products differently ("Business" socks at Bonds, a
gift card inside a socks category). Every listing gets the same fixed labels:
department, category, style, pack size, colour family and main fibre. That lets
us compare like with like, e.g. price per pair of women's crew socks.

Labels come from Claude (labelling.py) when an API key is set, otherwise from
the keyword rules below. Bump TAXONOMY_VERSION whenever the lists change, so
listings get relabelled.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

TAXONOMY_VERSION = 2  # 2: underwear and bra styles split the way the market does

DEPARTMENTS = ["womens", "mens", "kids", "baby", "unisex", "home"]

# category -> styles within it ("other" is always allowed)
CATEGORIES: dict[str, list[str]] = {
    "socks": ["crew", "quarter_crew", "low_cut_ankle", "no_show_footlet", "knee_high", "slipper_sock", "other"],
    "tights_hosiery": ["opaque_tights", "sheer_tights", "leggings", "stockings", "other"],
    "bras": ["wirefree", "contour", "underwire", "full_busted", "sports_bra", "bralette", "crop", "maternity", "other"],
    "underwear": ["full_brief", "midi", "hi_leg", "bikini", "boyleg_short", "thong", "period", "maternity",
                  "trunk", "boxer", "other"],
    "sleepwear": ["pyjama_set", "nightie", "sleep_top", "sleep_bottom", "robe", "other"],
    "tops": ["tee", "singlet_tank", "long_sleeve", "shirt", "sweat_hoodie", "knit", "other"],
    "bottoms": ["pants", "shorts", "skirt", "jeans", "track_pants", "other"],
    "dresses": ["dress", "jumpsuit_romper", "other"],
    "bodysuits_rompers": ["bodysuit", "romper_wondersuit", "other"],
    "outerwear": ["jacket", "coat", "vest", "other"],
    "activewear": ["tops", "bottoms", "sets", "other"],
    "swimwear": ["one_piece", "bikini", "rashie", "boardshorts", "other"],
    "accessories": ["hat_beanie", "bag", "scarf", "other"],
    "bedding": ["sheets", "quilt_cover", "pillowcase", "blanket_throw", "quilt_doona", "other"],
    "bath": ["towel", "bath_mat", "other"],
    "home_decor": ["cushion", "rug", "candle", "storage", "other"],
    "gift_card": ["other"],
    "other": ["other"],
}
APPAREL = {c for c in CATEGORIES if c not in ("bedding", "bath", "home_decor", "gift_card", "other")}

COLOUR_FAMILIES = [
    "black", "white", "grey", "navy", "blue", "green", "red", "pink", "purple",
    "yellow", "orange", "brown", "neutral", "multi", "print", "unknown",
]
FIBRES = [
    "cotton", "organic_cotton", "bamboo", "modal", "viscose", "wool", "polyester",
    "nylon", "elastane", "linen", "silk", "acrylic", "blend", "unknown",
]
ALL_STYLES = sorted({s for styles in CATEGORIES.values() for s in styles})


@dataclass
class Labels:
    department: str
    category: str
    style: str
    pack_size: int
    colour_family: str
    main_fibre: str

    def __post_init__(self) -> None:
        # Never store a label outside the taxonomy, whoever produced it.
        if self.department not in DEPARTMENTS:
            self.department = "unisex"
        if self.category not in CATEGORIES:
            self.category = "other"
        if self.style not in CATEGORIES[self.category]:
            self.style = "other"
        if self.colour_family not in COLOUR_FAMILIES:
            self.colour_family = "unknown"
        if self.main_fibre not in FIBRES:
            self.main_fibre = "unknown"
        if not isinstance(self.pack_size, int) or not 1 <= self.pack_size <= 50:
            self.pack_size = 1


def unit_price(price: Decimal | None, pack_size: int | None) -> Decimal | None:
    """Price per item (per pair for socks), the fair way to compare multipacks."""
    if price is None or not pack_size:
        return None
    return (price / pack_size).quantize(Decimal("0.01"))


# -- describing a listing -------------------------------------------------------

_CODE_SUFFIX = re.compile(r"-[a-z0-9]{2,7}-[a-z0-9]{2,4}(?:-[a-z0-9]{2})?$")


def name_from_url(url: str) -> str:
    """'.../womens-low-cut-socks-4-pack-lxpv4w-g55.html' -> 'womens low cut socks 4 pack'."""
    slug = url.rstrip("/").rsplit("/", 1)[-1]
    slug = re.sub(r"\.html?$", "", slug)
    slug = _CODE_SUFFIX.sub("", slug)
    return slug.replace("-", " ").strip()


# -- keyword rules (fallback when no LLM is available) ------------------------------

_DEPT_WORDS = [
    ("baby", r"\b(baby|newborn|newbies|infant|toddler|wondersuit)\b"),
    ("kids", r"\b(kids?|girls?|boys?|youth|school)\b"),
    ("mens", r"\b(mens|men's|man|men|guyfront)\b"),
    ("womens", r"\b(womens|women's|woman|women|ladies|maternity|bra)\b"),
]
_CATEGORY_WORDS = [
    ("gift_card", r"gift card|e-?gift"),
    ("tops", r"\b(tee|t-shirt)\b"),  # before socks: "crew tee" is a top
    ("socks", r"socks?\b|\b(footlets?|anklets?|no show)\b"),  # before tights: a "sheer footlet" is a sock
    ("tights_hosiery", r"\b(tights|sheers?|hosiery|denier|stockings?|pantyhose)\b"),
    ("socks", r"\bcrew\b"),
    ("bras", r"\b(bras?|bralettes?|crop top)\b"),
    ("underwear", r"\b(underwear|briefs?|bikinis?|hipsters?|boyleg|thongs?|gee|trunks?|boxers?|knickers|undies|guyfront|midi|hi leg|skimpy)\b"),
    ("sleepwear", r"\b(pyjamas?|pjs?|sleep|nightie|robe)\b"),
    ("bodysuits_rompers", r"\b(bodysuit|romper|wondersuit|onesie|zippy)\b"),
    ("swimwear", r"\b(swim|rashie|boardshorts?)\b"),
    ("outerwear", r"\b(jacket|coat|puffer|vest)\b"),
    ("dresses", r"\b(dress|jumpsuit)\b"),
    ("tops", r"\b(tee|t-shirt|singlet|tank|top|shirt|hoodie|sweat|pullover|jumper|cardigan)\b"),
    ("bottoms", r"\b(pants?|shorts?|skirt|jeans|leggings|trackies|joggers?)\b"),
    ("bedding", r"\b(sheet|quilt|doona|pillowcase|duvet|blanket|throw)\b"),
    ("bath", r"\b(towel|bath mat)\b"),
    ("home_decor", r"\b(cushion|rug|candle|basket)\b"),
    ("accessories", r"\b(beanie|hat|cap|bag|scarf|washbag)\b"),
]
_STYLE_WORDS = {
    "socks": [("no_show_footlet", r"no show|footlet|invisible"), ("low_cut_ankle", r"low cut|ankle|anklet|trainer"),
              ("quarter_crew", r"quarter|1 4 crew|1/4"), ("knee_high", r"knee"), ("slipper_sock", r"slipper|bed sock|grip"),
              ("crew", r"crew")],
    "tights_hosiery": [("opaque_tights", r"opaque|fleece"), ("sheer_tights", r"sheer|denier"), ("leggings", r"legging")],
    "bras": [("maternity", r"maternity|nursing"), ("sports_bra", r"sport"), ("full_busted", r"full bust|full-bust"),
             ("contour", r"contour|moulded|t-shirt bra|tshirt bra"), ("underwire", r"underwire|wired"),
             ("bralette", r"bralette"), ("crop", r"crop"), ("wirefree", r"wirefree|wire free|wire-free|bra")],
    "underwear": [("period", r"period|leak"), ("maternity", r"maternity"), ("thong", r"thong|g-string|\bgee\b"),
                  ("boyleg_short", r"hipster|boyleg|boy leg|\bshorts?\b|boyshort"), ("hi_leg", r"hi ?-?leg|hi ?cut|high cut"),
                  ("midi", r"\bmidi\b"), ("bikini", r"bikini|skimpy|tanga"), ("trunk", r"trunk|guyfront"),
                  ("boxer", r"boxer"), ("full_brief", r"full brief|brief|knicker")],
}
_COLOUR_WORDS = [
    ("multi", r"assorted|asst|multi|mixed|rainbow|stripe"), ("print", r"print|pattern|floral|leopard|check|spot"),
    ("navy", r"navy|ink|midnight"), ("black", r"black|jet|charcoal"), ("white", r"white|ivory|optic"),
    ("grey", r"grey|gray|marle|silver"), ("blue", r"blue|denim|sky|teal|aqua"), ("green", r"green|sage|olive|khaki|mint"),
    ("red", r"red|burgundy|wine|cherry"), ("pink", r"pink|blush|rose|coral"), ("purple", r"purple|lilac|lavender|plum"),
    ("yellow", r"yellow|mustard|butter"), ("orange", r"orange|rust|terracotta"), ("brown", r"brown|chocolate|tan|mocha"),
    ("neutral", r"nude|beige|oat|sand|stone|cream|natural|base|skin"),
]
_FIBRE_WORDS = [
    ("organic_cotton", r"organic cotton|organics"), ("bamboo", r"bamboo"), ("modal", r"modal"), ("wool", r"wool|merino"),
    ("viscose", r"viscose|rayon"), ("linen", r"linen"), ("silk", r"silk"), ("acrylic", r"acrylic"),
    ("cotton", r"cotton"), ("polyester", r"polyester"), ("nylon", r"nylon|polyamide"), ("elastane", r"elastane|spandex"),
]


def _first(patterns: list[tuple[str, str]], text: str, default: str) -> str:
    return next((label for label, pat in patterns if re.search(pat, text)), default)


def rule_labels(
    name: str, colours: list[str] | None = None, materials: str | None = None, hint: str | None = None
) -> Labels:
    """hint: where the retailer listed the product (e.g. "womens socks hosiery casual");
    used only for what the name itself doesn't say."""
    text = name.lower()
    hint = (hint or "").lower().replace("-", " ")
    category = _first(_CATEGORY_WORDS, text, "") or _first(_CATEGORY_WORDS, hint, "other")
    default_dept = "home" if category in ("bedding", "bath", "home_decor") else "unisex"
    department = _first(_DEPT_WORDS, text, "") or _first(_DEPT_WORDS, hint, default_dept)
    styles = _STYLE_WORDS.get(category, [])
    style = _first(styles, text, "") or _first(styles, hint, "other")
    pack = re.search(r"(\d+)\s*(?:pk|pack|pairs?|pce|piece)", text)
    colour_text = " ".join(colours or []).lower() or text
    return Labels(
        department=department,
        category=category,
        style=style,
        pack_size=int(pack.group(1)) if pack else 1,
        colour_family=_first(_COLOUR_WORDS, colour_text, "unknown"),
        main_fibre=_first(_FIBRE_WORDS, (materials or text).lower(), "unknown"),
    )
