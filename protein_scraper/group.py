"""Grouping: which rows are the same product?

  product group  = brand + product line, ignoring size, flavour, freebies and pack-count noise
  pack class     = pack sizes within 3% of each other (2.26 kg and 2.27 kg are both the 5 lb tub)

Nothing is removed: every scraped row stays in the CSV. Each row is annotated so a view can fold flavours and
sizes together, and so the cheapest retailer for the same pack can be flagged rather than hiding the others.
Pure functions over plain dict rows (the CSV rows), so the same code can serve the website later.
"""

from __future__ import annotations

import html
import re
from collections import Counter, defaultdict

BRANDS = [
    "applied nutrition", "optimum nutrition", "myprotein", "per4m", "biotech usa", "biotech", "ruleone", "dymatize",
    "phd", "usn", "trec", "olimp", "scitec", "bsn", "cellucor", "ostrovit", "nxt nutrition", "nxt", "mutant",
    "reflex", "dorian yates", "6pak", "naughty boy", "sunwarrior", "weider", "kinetica", "femfuelz", "inside nutrition",
    "ghost", "esn", "the protein works", "bulk", "pescience", "powerbar", "nutrex", "muscletech", "form nutrition",
    "snickers", "twix", "mars", "muscle pharm", "musclepharm", "now foods", "myvegan", "grenade", "usn",
]
BRAND_ALIAS = {"biotech": "biotech usa", "nxt": "nxt nutrition", "musclepharm": "muscle pharm"}
# Single-brand shops: the brand is the retailer when the product name does not say it
RETAILER_BRAND = {
    "Bulk EU": "bulk", "Bulk IE": "bulk", "Myprotein IE": "myprotein", "NXT Nutrition": "nxt nutrition",
    "Femfuelz": "femfuelz", "Kinetica": "kinetica", "Ghost EU": "ghost", "ESN UK": "esn",
    "Optimum Nutrition": "optimum nutrition", "Inside Nutrition": "inside nutrition",
    "The Protein Works IE": "the protein works", "OstroVit IE": "ostrovit",
}
# Words that describe flavour or presentation, not the product line
FLAVOUR = set("""chocolate vanilla strawberry banana cream caramel salted cookies cookie biscuit cheesecake raspberry blueberry
 coconut wafer wafers white milk latte matcha mocha coffee tiramisu peanut butter cinnamon roll lemon mango peach tea orange
 apple blackcurrant juice squash dessert ice natural naturally flavoured flavour flavor unflavoured unflavored neutral hazelnut
 pistachio toffee fudge brownie cereal fruity honey maple syrup golden rich gourmet smooth supreme berry berries forest red
 velvet pina colada bubblegum candy popcorn mint dark milkshake creamy jelly kiwi lime cherry pineapple summer fruits sundae
 dream chip doughnut donut churros banoffee pie lemonade cola blue razz iced mixed fruit tropical passion hershey hersheys
 cookies oreo kinder bueno lotus biscoff rocky road custard jam choc vanila straw choco choccy nutty""".split())
NOISE = set("powder protein the and of pre order bb free by new".split())


def _clean(name: str | None) -> str:
    n = html.unescape(name or "").lower()
    n = re.sub(r"\bbb\s*\d{1,2}\s*[-/ ]\s*\d{2,4}\b", " ", n)   # "BB 01-2027" best-before date
    n = re.sub(r"\+.*$", " ", n)                  # "+ free shaker" / "+ creatine"
    n = re.sub(r"\*[^*]*\*", " ", n)              # "*free shaker*"
    n = re.sub(r"\(.*?\)", " ", n)                # "(15 servings)"
    n = re.sub(r"\b\d+(?:[.,]\d+)?\s*(?:kg|g|lbs?|oz|ml)\b", " ", n)
    n = re.sub(r"\b\d+\s*servings?\b", " ", n)
    n = re.sub(r"[®™©]", " ", n)
    return re.sub(r"[^a-z0-9% ]+", " ", n)


def brand_of(name: str | None, retailer: str | None) -> str:
    n = f" {_clean(name)} "
    for b in sorted(BRANDS, key=len, reverse=True):
        if f" {b} " in n:
            return BRAND_ALIAS.get(b, b)
    if " gold standard " in n:
        return "optimum nutrition"
    return RETAILER_BRAND.get(retailer or "", "")


def product_key(name: str | None, retailer: str | None) -> tuple[str, list[str], list[str]]:
    """(brand, key words, label words). Key words decide what is the same product; label words keep 'protein' and
    'powder' so a group reads well. A product with no recognisable brand stays within its own retailer, so two shops'
    unrelated 'Casein' never merge. Model numbers like 'Protein 100' or 'ISO 100' are kept: three digits."""
    brand = brand_of(name, retailer)
    n = f" {_clean(name)} "
    for b in sorted(BRANDS, key=len, reverse=True):
        n = n.replace(f" {b} ", " ")
    label = [w for w in n.split() if w not in FLAVOUR and (not w.isdigit() or len(w) == 3) and w != "bb"]
    words = [w for w in label if w not in NOISE]
    return (brand or f"({retailer})"), words, label


def _is_eur(r: dict) -> bool:
    return (r.get("currency") or "EUR") == "EUR"


def _num(v) -> float | None:
    try:
        return float(v) if v not in ("", None) else None
    except (TypeError, ValueError):
        return None


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def annotate(rows: list[dict], tolerance: float = 0.03) -> list[dict]:
    """Adds to every row (in place, and returned):
      product_group          'Optimum Nutrition Gold Standard 100% Whey'
      product_group_id       slug of the above, identical for the same product at any retailer
      pack_class_g           pack size with sizes within `tolerance` merged (blank when the size is unknown)
      best_size              'yes' on the best price-per-gram-of-protein size, where a retailer sells 2+ sizes
      cheapest_for_pack      'yes' on the cheapest retailer when 2+ retailers sell the same product and pack (EUR only)
      same_pack_elsewhere    the other retailers' price for that pack, e.g. 'HP Nutrition EUR28.90; Holland & Barrett EUR37.00'
    """
    keyed = []
    for r in rows:
        brand, words, label = product_key(r.get("product_name"), r.get("retailer"))
        keyed.append((brand, label))
        r["_key"] = (brand, tuple(sorted(set(words))))

    # human label per group: brand plus the line words in the order the shortest member name uses them
    members: dict[tuple, list[int]] = defaultdict(list)
    for i, r in enumerate(rows):
        members[r["_key"]].append(i)
    for key, idx in members.items():
        shortest = min(idx, key=lambda i: len(keyed[i][1]))
        brand = key[0] if not key[0].startswith("(") else ""
        label = " ".join(w.upper() if w in ("iso", "wpi", "wpc", "bcaa", "eaa") else w.capitalize()
                         for w in keyed[shortest][1])
        if brand:
            label = f"{brand.title()} {label}".strip()
        else:
            label = f"{label}".strip() or (rows[shortest].get("product_name") or "")
        for i in idx:
            rows[i]["product_group"] = label
            rows[i]["product_group_id"] = _slug(f"{key[0]} {' '.join(key[1])}")

    # pack classes within each group: sizes within tolerance of the class's smallest size
    for key, idx in members.items():
        sizes = sorted({_num(rows[i].get("pack_size_g")) for i in idx if _num(rows[i].get("pack_size_g"))})
        classes: list[float] = []
        for s in sizes:
            if not classes or s > classes[-1] * (1 + tolerance):
                classes.append(s)
        for i in idx:
            s = _num(rows[i].get("pack_size_g"))
            rows[i]["pack_class_g"] = "" if not s else int(round(max(c for c in classes if c <= s * (1 + 1e-9))))

    for r in rows:
        r["best_size"] = r["cheapest_for_pack"] = r["same_pack_elsewhere"] = ""

    # best-value size per (group, retailer)
    by_gr: dict[tuple, list[dict]] = defaultdict(list)
    for r in rows:
        if _num(r.get("price_per_g_protein")) is not None and _is_eur(r):
            by_gr[(r["_key"], r.get("retailer"))].append(r)
    for lst in by_gr.values():
        if len({r["pack_class_g"] for r in lst}) >= 2:
            best_pack = min(lst, key=lambda r: _num(r["price_per_g_protein"]))["pack_class_g"]
            for r in lst:
                if r["pack_class_g"] == best_pack:
                    r["best_size"] = "yes"

    # cheapest retailer per (group, pack class)
    by_gp: dict[tuple, dict[str, dict]] = defaultdict(dict)
    for r in rows:
        pg = _num(r.get("price_per_g_protein"))
        if pg is None or not _is_eur(r) or r["pack_class_g"] == "":
            continue
        slot = by_gp[(r["_key"], r["pack_class_g"])]
        ret = r.get("retailer")
        if ret not in slot or pg < _num(slot[ret]["price_per_g_protein"]):
            slot[ret] = r  # a retailer's cheapest flavour of that pack stands for it
    for (_, _), slot in by_gp.items():
        if len(slot) < 2:
            continue
        ranked = sorted(slot.values(), key=lambda r: _num(r["price_per_g_protein"]))
        best = _num(ranked[0]["price_per_g_protein"])
        for r in ranked:
            if _num(r["price_per_g_protein"]) <= best + 1e-12:
                r["cheapest_for_pack"] = "yes"
        for me in slot.values():
            others = [o for o in ranked if o.get("retailer") != me.get("retailer")]
            me["same_pack_elsewhere"] = "; ".join(f"{o['retailer']} EUR{_num(o['price']):.2f}" for o in others)
    # flavours of a pack share its flags
    for r in rows:
        if r["cheapest_for_pack"] == "" and r["pack_class_g"] != "" and _is_eur(r):
            slot = by_gp.get((r["_key"], r["pack_class_g"]), {})
            rep = slot.get(r.get("retailer"))
            if rep is not None and rep is not r:
                r["cheapest_for_pack"] = rep["cheapest_for_pack"]
                r["same_pack_elsewhere"] = rep["same_pack_elsewhere"]
    for r in rows:
        r.pop("_key", None)
    return rows
