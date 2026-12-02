"""Plausibility checks on one scraped product, applied before the metrics are worked out.

Shop pages are messy: a kJ figure labelled kcal, a per-serving protein copied from another size, a leucine figure that
is really the BCAA total. Rather than let one bad number distort a ranking or a grade, each check either repairs the
value (when the fix is certain) or drops it so the row falls back to an estimate or to the same product's other
listings. Every change is written to the row's notes. Pure functions over ProductInputs, no I/O except load_fx.
"""

from __future__ import annotations

import csv
import re
from pathlib import Path

from .metrics import ProductInputs

# Protein % of the powder (per 100 g) that is believable for each type. Outside the range the figure is a misread.
PCT_RANGE = {
    "whey_isolate": (70, 98), "whey": (50, 95), "casein": (60, 95), "beef": (75, 99), "egg": (70, 98),
    "soy": (70, 98), "pea": (65, 98), "milk": (60, 95), "rice": (60, 95), "plant_blend": (45, 98),
}
DEFAULT_PCT_RANGE = (40, 98)
KCAL_PER_G = (2.5, 5.0)         # powders hold 3-4.2 kcal per g; outside this the figure is not kcal per serving
KCAL_100G = (250, 520)
KJ_PER_KCAL = 4.184
LEUCINE_BAND = (0.65, 1.5)     # a label leucine figure must be within this factor of the type's usual share of protein
MIN_PACK_COUNT, MAX_PACK_COUNT = 2, 6


def load_fx(path: Path) -> dict[str, float]:
    """{'GBP': 1.16}: euros per one unit of the currency."""
    rates: dict[str, float] = {}
    if path and Path(path).exists():
        with open(path, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                try:
                    rates[row["currency"].strip().upper()] = float(row["eur_per_unit"])
                except (KeyError, ValueError):
                    continue
    return rates


def convert_to_eur(p: ProductInputs, rates: dict[str, float]) -> None:
    cur = (p.currency or "EUR").upper()
    rate = rates.get(cur)
    if cur == "EUR" or not rate:
        return
    if p.price_eur is not None:
        p.price_eur = round(p.price_eur * rate, 2)
    p.variants = [(size, round(price * rate, 2), "EUR") if (c or "").upper() == cur else (size, price, c)
                  for size, price, c in (p.variants or [])]
    p.currency = "EUR"
    p.notes.append(f"price converted from {cur} at 1 {cur} = {rate:g} EUR (data/fx_rates.csv); "
                   f"shipping and import charges not included")


def pack_count(name: str | None) -> int:
    """'... 450g 2 Pack' -> 2. The price is for that many tubs."""
    m = re.search(r"\b(\d+|twin|double)[\s-]*packs?\b", name or "", re.I)
    if not m:
        return 1
    n = 2 if m.group(1).lower() in ("twin", "double") else int(m.group(1))
    return n if MIN_PACK_COUNT <= n <= MAX_PACK_COUNT else 1


def apply_pack_count(p: ProductInputs) -> None:
    n = pack_count(p.name)
    if n == 1 or not p.pack_size_g:
        return
    one = p.pack_size_g
    p.pack_size_g = one * n
    p.variants = [(size * n, price, cur) for size, price, cur in (p.variants or [])]
    p.notes.append(f"{n}-pack: price is for {n} x {one:g}g, so the pack size is {one * n:g}g")


def check(p: ProductInputs, refs: dict) -> None:
    """Repair or drop implausible figures. Mutates p and records why in p.notes."""
    serving = p.serving_size_g
    # --- protein %
    pct = p.protein_per_100g or (p.protein_per_serving_g / serving * 100 if p.protein_per_serving_g and serving else None)
    lo, hi = PCT_RANGE.get(p.protein_type or "", DEFAULT_PCT_RANGE)
    if pct and not lo <= pct <= hi:
        p.notes.append(f"protein figures dropped: {pct:.0f}% protein is not believable for "
                       f"{(p.protein_type or 'this').replace('_', ' ')}")
        p.protein_per_100g = p.protein_per_serving_g = None
    elif p.protein_per_100g and p.protein_per_serving_g and serving:
        implied = p.protein_per_serving_g / serving * 100
        if abs(implied - p.protein_per_100g) > 3:
            p.protein_per_serving_g = round(p.protein_per_100g * serving / 100, 1)
            p.notes.append("protein per serving recalculated from protein % (the page's own figures disagreed)")
    # --- calories
    if p.kcal_per_100g and not KCAL_100G[0] <= p.kcal_per_100g <= KCAL_100G[1]:
        fixed = p.kcal_per_100g / KJ_PER_KCAL
        if p.kcal_per_100g > KCAL_100G[1] and KCAL_100G[0] <= fixed <= KCAL_100G[1]:
            p.kcal_per_100g = round(fixed)
            p.notes.append("calories per 100 g were kJ: converted")
        else:
            p.kcal_per_100g = None
            p.notes.append("calories per 100 g dropped: not plausible")
    if p.kcal_per_serving and serving:
        per_g = p.kcal_per_serving / serving
        if not KCAL_PER_G[0] <= per_g <= KCAL_PER_G[1]:
            fixed = p.kcal_per_serving / KJ_PER_KCAL
            if per_g > KCAL_PER_G[1] and KCAL_PER_G[0] <= fixed / serving <= KCAL_PER_G[1]:
                p.kcal_per_serving = round(fixed)
                p.notes.append("calories per serving were kJ: converted")
            else:
                p.kcal_per_serving = None
                p.notes.append("calories per serving dropped: not plausible")
    # --- leucine from the label
    protein_serv = p.protein_per_serving_g or (
        (p.protein_per_100g or 0) * serving / 100 if p.protein_per_100g and serving else None)
    if p.leucine_per_serving_g and protein_serv:
        ref = refs.get(p.protein_type or "") or refs.get("blend")
        if ref:
            expected = ref.leucine_g_per_100g_protein
            share = p.leucine_per_serving_g / protein_serv * 100
            if not LEUCINE_BAND[0] * expected <= share <= LEUCINE_BAND[1] * expected:
                p.notes.append(f"label leucine {p.leucine_per_serving_g:g}g ignored: {share:.0f}% of the protein, "
                               f"usually about {expected:g}%. Estimated instead")
                p.leucine_per_serving_g = None


def collapse_variants(variants: list) -> tuple[list, int]:
    """Sizes within 12% of each other at the same price are one product weighed differently per flavour
    (Myprotein: 2.7 / 2.52 / 2.34 kg all EUR169.49). Keep the one closest to a round nominal weight (ties: the
    smaller, i.e. the cautious price per kg). Returns (variants, how many were folded away)."""
    def off_nominal(g: float) -> float:
        step = 50 if g < 1000 else 250
        return abs(g - round(g / step) * step)

    by_price: dict = {}
    for v in variants:
        by_price.setdefault((v[1], v[2]), []).append(v)
    out = []
    for vs in by_price.values():
        vs = sorted(vs, key=lambda v: v[0])
        cluster = [vs[0]]
        for v in vs[1:] + [None]:
            if v is not None and v[0] <= cluster[-1][0] * 1.12:
                cluster.append(v)
                continue
            out.append(min(cluster, key=lambda c: (off_nominal(c[0]), c[0])))
            cluster = [v] if v is not None else []
    return sorted(out), len(variants) - len(out)
