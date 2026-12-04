"""Turn raw product facts into the comparison metrics. Pure functions, no I/O except loading the reference table,
so the same code can sit behind the future website."""

from __future__ import annotations

import csv
from dataclasses import asdict, dataclass, field
from pathlib import Path

LEUCINE_THRESHOLD_G = 2.5

# Quality grade: two measures, up to 2 points each, so both count equally (max 4).
#   DIAAS (FAO bands): >= 1.00 "excellent" = 2, 0.75-0.99 "good" = 1, below 0.75 = 0
#   Leucine per serving: >= 2.5 g (the usual muscle-protein-synthesis trigger) = 2, 2.0-2.49 g = 1, below 2.0 = 0
# 4 = A, 3 = B, 2 = C, 0-1 = D.
DIAAS_EXCELLENT, DIAAS_GOOD = 1.00, 0.75
LEUCINE_NEAR_G = 2.0
GRADES = {4: "A", 3: "B", 2: "C", 1: "D", 0: "D"}


def quality_score(diaas: float | None, leucine_g: float | None) -> int | None:
    """0-4, or None when either input is unknown (e.g. no protein-per-serving figure, so no leucine)."""
    if diaas is None or leucine_g is None:
        return None
    d = 2 if diaas >= DIAAS_EXCELLENT else 1 if diaas >= DIAAS_GOOD else 0
    l = 2 if leucine_g >= LEUCINE_THRESHOLD_G else 1 if leucine_g >= LEUCINE_NEAR_G else 0
    return d + l


def quality_grade(diaas: float | None, leucine_g: float | None) -> str | None:
    score = quality_score(diaas, leucine_g)
    return None if score is None else GRADES[score]


@dataclass
class ProteinRef:
    protein_type: str
    label: str
    leucine_g_per_100g_protein: float
    diaas: float
    confidence: str
    source_note: str


def load_reference(path: Path) -> dict[str, ProteinRef]:
    refs = {}
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            refs[row["protein_type"]] = ProteinRef(
                protein_type=row["protein_type"],
                label=row["label"],
                leucine_g_per_100g_protein=float(row["leucine_g_per_100g_protein"]),
                diaas=float(row["diaas"]),
                confidence=row["confidence"],
                source_note=row["source_note"],
            )
    return refs


@dataclass
class ProductInputs:
    retailer: str
    url: str
    name: str | None = None
    protein_type: str | None = None
    price_eur: float | None = None
    currency: str = "EUR"
    pack_size_g: float | None = None
    serving_size_g: float | None = None
    protein_per_serving_g: float | None = None
    protein_per_100g: float | None = None
    kcal_per_serving: float | None = None
    kcal_per_100g: float | None = None
    leucine_per_serving_g: float | None = None  # from label, if stated
    notes: list[str] = field(default_factory=list)
    variants: list = field(default_factory=list)  # [(size_g, price, currency)] when the page lists several sizes
    in_stock: bool | None = None  # False: sold out (None: the page doesn't say, assumed buyable)
    sold_out_variants: list = field(default_factory=list)  # [(size_g, price, currency)] listed but not in stock


@dataclass
class ProductRow:
    scraped_at: str
    retailer: str
    product_name: str | None
    buy_link: str
    protein_type: str | None
    pack_size_g: float | None
    currency: str
    price: float | None
    in_stock: str
    price_per_kg: float | None
    serving_size_g: float | None
    servings_per_pack: float | None
    protein_per_serving_g: float | None
    protein_pct: float | None
    kcal_per_serving: float | None
    cost_per_serving: float | None
    price_per_g_protein: float | None
    cost_per_25g_protein: float | None
    est_leucine_per_serving_g: float | None
    leucine_source: str | None
    leucine_ge_2_5g: str | None
    est_diaas: float | None
    diaas_confidence: str | None
    quality_score: int | None
    quality_grade: str | None
    status: str
    missing: str
    notes: str

    def as_dict(self) -> dict:
        return asdict(self)


def _r(v: float | None, nd: int) -> float | None:
    if v is None:
        return None
    return int(round(v)) if nd == 0 else round(v, nd)


def compute(p: ProductInputs, refs: dict[str, ProteinRef], scraped_at: str) -> ProductRow:
    # Fill gaps between per-serving and per-100g figures
    protein_pct = None
    if p.protein_per_100g:
        protein_pct = p.protein_per_100g
    elif p.protein_per_serving_g and p.serving_size_g:
        protein_pct = p.protein_per_serving_g / p.serving_size_g * 100

    protein_serv = p.protein_per_serving_g
    if protein_serv is None and protein_pct and p.serving_size_g:
        protein_serv = protein_pct * p.serving_size_g / 100

    kcal_serv = p.kcal_per_serving
    if kcal_serv is None and p.kcal_per_100g and p.serving_size_g:
        kcal_serv = p.kcal_per_100g * p.serving_size_g / 100

    servings = p.pack_size_g / p.serving_size_g if p.pack_size_g and p.serving_size_g else None
    cost_serving = p.price_eur / servings if p.price_eur and servings else None
    price_per_kg = p.price_eur / p.pack_size_g * 1000 if p.price_eur and p.pack_size_g else None

    total_protein = p.pack_size_g * protein_pct / 100 if p.pack_size_g and protein_pct else None
    price_per_g_protein = p.price_eur / total_protein if p.price_eur and total_protein else None

    ref = refs.get(p.protein_type) if p.protein_type else None
    if ref is None and protein_serv:
        ref = refs.get("blend")
    leucine, leu_src = None, None
    if p.leucine_per_serving_g:
        leucine, leu_src = p.leucine_per_serving_g, "label"
    elif protein_serv and ref:
        leucine = protein_serv * ref.leucine_g_per_100g_protein / 100
        leu_src = f"estimated ({ref.label})"

    if leucine is not None:
        leucine = round(leucine, 2)  # grade and yes/no flag use the same figure the CSV shows

    required = {
        "price": p.price_eur, "pack_size": p.pack_size_g, "serving_size": p.serving_size_g,
        "protein": protein_serv, "kcal": kcal_serv, "protein_type": p.protein_type,
    }
    missing = [k for k, v in required.items() if v is None]
    status = "ok" if not missing else ("partial" if p.price_eur else "error")

    notes = list(p.notes)
    if p.currency and p.currency != "EUR":
        notes.append(f"prices in {p.currency}, not EUR")
    if p.protein_type is None and ref:
        notes.append("protein type unknown: leucine/DIAAS use generic blend values")

    return ProductRow(
        scraped_at=scraped_at,
        retailer=p.retailer,
        product_name=p.name,
        buy_link=p.url,
        protein_type=p.protein_type,
        pack_size_g=_r(p.pack_size_g, 0),
        currency=p.currency or "EUR",
        price=_r(p.price_eur, 2),
        in_stock="no" if p.in_stock is False else "yes",
        price_per_kg=_r(price_per_kg, 2),
        serving_size_g=_r(p.serving_size_g, 1),
        servings_per_pack=_r(servings, 1),
        protein_per_serving_g=_r(protein_serv, 1),
        protein_pct=_r(protein_pct, 1),
        kcal_per_serving=_r(kcal_serv, 0),
        cost_per_serving=_r(cost_serving, 2),
        price_per_g_protein=_r(price_per_g_protein, 4),
        cost_per_25g_protein=_r(price_per_g_protein * 25 if price_per_g_protein else None, 2),
        est_leucine_per_serving_g=_r(leucine, 2),
        leucine_source=leu_src,
        leucine_ge_2_5g=None if leucine is None else ("yes" if leucine >= LEUCINE_THRESHOLD_G else "no"),
        est_diaas=ref.diaas if ref else None,
        diaas_confidence=(ref.confidence if p.protein_type else "low") if ref else None,
        quality_score=quality_score(ref.diaas if ref else None, leucine),
        quality_grade=quality_grade(ref.diaas if ref else None, leucine),
        status=status,
        missing=";".join(missing),
        notes="; ".join(notes),
    )
