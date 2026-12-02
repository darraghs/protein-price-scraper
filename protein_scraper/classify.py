"""Work out the protein type from the product name, falling back to the ingredients list."""

from __future__ import annotations

import re

# Checked in order against the product name. First match wins.
NAME_RULES: list[tuple[str, str]] = [
    (r"collagen", "collagen"),
    (r"\bbeef\b|hydrobeef|carnipro", "beef"),
    (r"casein|caseinate", "casein"),
    (r"clear whey|whey isolate|whey protein isolate|isolate whey|\bwpi\b|iso[- ]?whey|isowhey", "whey_isolate"),
    (r"\bwhey\b|\bwpc\b", "whey"),
    (r"\bsoya?\b", "soy"),
    (r"\bpea\b", "pea"),
    (r"\brice\b", "rice"),
    (r"\begg\b|albumen", "egg"),
    (r"milk protein", "milk"),
    (r"vegan|plant", "plant_blend"),
    (r"\bisolate\b|\bclear\b", "whey_isolate"),  # after soy/pea/plant: "Soy Isolate", "Clear Plant Protein"
]

# Used on the ingredients text: the earliest-listed protein ingredient is the main one.
INGREDIENT_RULES: list[tuple[str, str]] = [
    (r"whey protein isolate|whey isolate", "whey_isolate"),
    (r"whey protein concentrate|whey protein|whey", "whey"),
    (r"micellar casein|calcium caseinate|casein", "casein"),
    (r"beef protein|hydrolysed beef", "beef"),
    (r"soya? protein", "soy"),
    (r"pea protein", "pea"),
    (r"rice protein", "rice"),
    (r"egg white|egg albumen", "egg"),
    (r"collagen", "collagen"),
]
# Only used when nothing more specific is listed ("Milk Proteins (Whey Protein Concentrate...)" is whey)
FALLBACK_INGREDIENT = (r"milk protein", "milk")


def classify(name: str | None, ingredients: str | None = None) -> str | None:
    n = (name or "").lower().split(" + ")[0]  # what follows a "+" is a freebie or add-on, not the product
    for pat, t in NAME_RULES:
        if re.search(pat, n):
            return t
    ing = (ingredients or "").lower()
    ing = re.sub(r"soya? lecithin", "", ing)  # emulsifier, not a protein source
    best = None
    for pat, t in INGREDIENT_RULES:
        m = re.search(pat, ing)
        if m and (best is None or m.start() < best[0]):
            best = (m.start(), t)
    if best:
        return best[1]
    return FALLBACK_INGREDIENT[1] if re.search(FALLBACK_INGREDIENT[0], ing) else None
