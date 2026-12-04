"""Extract product facts from a product page.

Strategy, most reliable first:
  1. schema.org JSON-LD (name, price, weight) - most shops include it for Google Shopping.
  2. Meta tags (og:title, product:price:amount, itemprop=price).
  3. Regexes over the visible page text for the nutrition table, serving size and amino acids.
Anything that can't be found is left as None; the input CSV can supply it instead.
"""

from __future__ import annotations

import html as htmllib
import json
import re
from dataclasses import dataclass, field

from bs4 import BeautifulSoup

NUM = r"(\d+(?:[.,]\d+)?)"


@dataclass
class Scraped:
    name: str | None = None
    price_eur: float | None = None
    currency: str | None = None
    pack_size_g: float | None = None
    serving_size_g: float | None = None
    protein_per_100g: float | None = None
    protein_per_serving_g: float | None = None
    kcal_per_100g: float | None = None
    kcal_per_serving: float | None = None
    leucine_per_serving_g: float | None = None  # only when the label states it
    ingredients: str | None = None
    variants: list = field(default_factory=list)  # [(size_g, price, currency)] one per pack size the page offers
    in_stock: bool | None = None  # False when every offer on the page is sold out; None when the page doesn't say
    sold_out_variants: list = field(default_factory=list)  # sizes the page lists with no stock
    text: str = ""
    sources: dict[str, str] = field(default_factory=dict)


# ---------------------------------------------------------------- helpers
def to_float(s: str | float | int | None) -> float | None:
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s)
    s = s.strip().replace(" ", "").replace("€", "")
    if not s:
        return None
    # "1.234,56" or "1,234.56" or "28,99"
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def parse_weight_g(text: str | None) -> float | None:
    """'2.5kg' -> 2500, '500 g' -> 500, '5lb' -> 2268. Returns the largest weight in the string
    (product titles sometimes include serving size too, pack size is always the larger)."""
    if not text:
        return None
    best = None
    for m in re.finditer(NUM + r"\s*(kg|kilo(?:gram)?s?|g|grams?|lbs?|oz)\b", text, re.I):
        v = to_float(m.group(1))
        unit = m.group(2).lower()
        if v is None:
            continue
        if unit.startswith("k"):
            v *= 1000
        elif unit.startswith("lb"):
            v *= 453.592
        elif unit == "oz":
            v *= 28.3495
        if best is None or v > best:
            best = v
    return round(best, 1) if best else None


def _visible_text(soup: BeautifulSoup) -> str:
    for t in soup(["script", "style", "noscript", "svg", "template"]):
        t.decompose()
    text = soup.get_text(" ", strip=True)
    return re.sub(r"\s+", " ", text)


# ---------------------------------------------------------------- JSON-LD
def _walk_jsonld(obj):
    if isinstance(obj, list):
        for o in obj:
            yield from _walk_jsonld(o)
    elif isinstance(obj, dict):
        yield obj
        for key in ("@graph", "hasVariant", "itemListElement", "item"):
            if key in obj:
                yield from _walk_jsonld(obj[key])


def jsonld_products(soup: BeautifulSoup) -> list[dict]:
    out = []
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or tag.get_text() or "")
        except (json.JSONDecodeError, TypeError):
            continue
        for node in _walk_jsonld(data):
            t = node.get("@type")
            types = t if isinstance(t, list) else [t]
            if "Product" in types or "ProductGroup" in types:
                out.append(node)
    return out


def _offers(product: dict) -> list[dict]:
    offers = product.get("offers")
    if not offers:
        return []
    offers = offers if isinstance(offers, list) else [offers]
    flat = []
    for o in offers:
        if o.get("@type") == "AggregateOffer" and o.get("offers"):
            flat.extend(o["offers"] if isinstance(o["offers"], list) else [o["offers"]])
        else:
            flat.append(o)
    return flat


OUT_OF_STOCK = re.compile(r"out\s*_?of\s*_?stock|sold\s*_?out|discontinued|unavailable", re.I)


def offer_in_stock(o: dict) -> bool | None:
    """True/False from a JSON-LD offer's availability, None when the offer does not say."""
    a = o.get("availability")
    if a is None:
        return None
    return not OUT_OF_STOCK.search(str(a))


def _offer_price(o: dict) -> float | None:
    p = o.get("price") or o.get("lowPrice")
    if p is None and isinstance(o.get("priceSpecification"), dict):
        p = o["priceSpecification"].get("price")
    return to_float(str(p)) if p is not None else None


def page_in_stock(products: list[dict], pack_hint_g: float | None = None) -> bool | None:
    """False when the page's own offers are all sold out (for the requested size when one is given), True when
    any is available, None when no offer states availability. Unrelated products on the page are ignored."""
    if not products:
        return None
    main = str(products[0].get("name") or "").lower()
    states = []
    for prod in products:
        if prod is not products[0] and (not main or not str(prod.get("name") or "").lower().startswith(main)):
            continue
        for o in _offers(prod):
            st = offer_in_stock(o)
            if st is None:
                continue
            if pack_hint_g:
                w = parse_weight_g(str(o.get("name", ""))) or parse_weight_g(str(prod.get("name", "")))
                if w and abs(w - pack_hint_g) >= 1:
                    continue
            states.append(st)
    return any(states) if states else None


def _pick_price(products: list[dict], pack_hint_g: float | None) -> tuple[float | None, str | None]:
    """Prefer an offer whose variant matches the requested pack size, then EUR offers, then the first offer."""
    candidates = []  # (matches_size, is_eur, price, currency)
    for prod in products:
        variant_weight = parse_weight_g(str(prod.get("name", ""))) or parse_weight_g(str(prod.get("sku", "")))
        for o in _offers(prod):
            cur = (o.get("priceCurrency") or "EUR").upper()
            price = _offer_price(o)
            if price is None or price <= 0:
                continue
            w = parse_weight_g(str(o.get("name", ""))) or variant_weight
            match = bool(pack_hint_g and w and abs(w - pack_hint_g) < 1)
            candidates.append((match, offer_in_stock(o) is not False, cur == "EUR", price, cur))
    if not candidates:
        return None, None
    best = sorted(candidates, key=lambda c: (not c[0], not c[1], not c[2]))[0]
    return best[3], best[4]


# ---------------------------------------------------------------- size variants
SKU_GRAMS = re.compile(r"-(\d{4})$")  # Bulk SKUs end in the pack size in grams: BPB-PWPC-CHOC-0450 = 450 g
MIN_PACK_G = 100  # smaller "sizes" are samples / single servings (Zumub lists a 30 g sachet at EUR 1.29)
MAX_SIZES = 10    # more "sizes" than this is a bundle builder (Myprotein: 28 combinations), not a pack ladder


def _size_offers(products: list[dict]):
    """(size_g, price, currency, in_stock) for every offer of the main product that names a pack size."""
    main = str(products[0].get("name") or "").lower()
    for prod in products:
        name = str(prod.get("name") or "")
        if prod.get("@type") == "ProductGroup" or (main and not name.lower().startswith(main)):
            continue  # skip group nodes and unrelated products ("frequently bought together")
        for o in _offers(prod):
            size = parse_weight_g(name) or parse_weight_g(str(o.get("name") or ""))
            sku = str(o.get("sku") or prod.get("sku") or "")
            if not size and sku.count("-") >= 2 and (m := SKU_GRAMS.search(sku)):
                size = float(int(m.group(1)))
            price, cur = _offer_price(o), (o.get("priceCurrency") or "EUR").upper()
            if not size or size < MIN_PACK_G or not price or price <= 0:
                continue
            yield size, price, cur, offer_in_stock(o) is not False


def _cheapest_per_size(offers) -> dict[float, tuple[bool, float, str]]:
    best: dict[float, tuple[bool, float, str]] = {}
    for size, price, cur, _ in offers:
        cand = (cur != "EUR", price, cur)  # EUR before other currencies, then cheapest
        if size not in best or cand < best[size]:
            best[size] = cand
    return best


def find_variants(products: list[dict]) -> list[tuple[float, float, str]]:
    """One (size_g, cheapest price, currency) per pack size that can be bought, from JSON-LD variants whose size is
    in the variant name, the offer name or a SKU ending in grams. Flavours of the same size collapse to the
    cheapest; a sold-out flavour never sets the price. Sizes with nothing in stock: see find_sold_out_variants."""
    if not products:
        return []
    offers = list(_size_offers(products))
    best = _cheapest_per_size([o for o in offers if o[3]])
    if len({o[0] for o in offers}) > MAX_SIZES:
        return []
    return [(size, price, cur) for size, (_, price, cur) in sorted(best.items())]


def find_sold_out_variants(products: list[dict]) -> list[tuple[float, float, str]]:
    """Pack sizes the page lists but has no stock of (the price is the cheapest sold-out offer)."""
    if not products:
        return []
    offers = list(_size_offers(products))
    if len({o[0] for o in offers}) > MAX_SIZES:
        return []
    live = {o[0] for o in offers if o[3]}
    best = _cheapest_per_size([o for o in offers if not o[3] and o[0] not in live])
    return [(size, price, cur) for size, (_, price, cur) in sorted(best.items())]


def find_live_pack(text: str) -> float | None:
    """The Protein Works lists "20 shakes 600g EUR0.97 each ... Live Price EUR19.49": the pack whose
    shakes x price-each is closest to the live price is the one the page is showing."""
    live = re.search(r"live price\s*[€£]\s?" + NUM, text, re.I)
    packs = re.findall(r"(\d+)\s*shakes?\s+" + NUM + r"\s*(kg|g)\s+[€£]\s?" + NUM + r"\s*each", text, re.I)
    if not live or not packs:
        return None
    target = to_float(live.group(1))
    best = min(packs, key=lambda p: abs(int(p[0]) * to_float(p[3]) - target))
    return parse_weight_g(f"{best[1]}{best[2]}")


# ---------------------------------------------------------------- text regexes
def _nutrition_region(text: str) -> str:
    """Text from the nutrition table onwards (reduces false matches from marketing copy). A "Nutritional information"
    tab label early in the page is skipped in favour of the occurrence that is followed by real figures."""
    first = None
    for m in re.finditer(r"(nutrition(?:al)? (?:information|facts|info|value)|typical values|per 100\s?g)", text, re.I):
        region = text[m.start(): m.start() + 2500]
        if first is None:
            first = region
        if re.search(r"\d\s*kcal|kj\s*/\s*kcal", region[:700], re.I):
            return region
    return first or ""


def find_serving_size(text: str) -> float | None:
    patterns = [
        r"per serving\s*\(\s*" + NUM + r"\s*g\s*\)",
        r"serving size[^.]{0,40}?\(\s*" + NUM + r"\s*g\s*\)",
        r"serving size\s*[:\-–]?\s*" + NUM + r"\s*g\b",
        r"per\s+" + NUM + r"\s*g\s+serving",
        r"scoop\s*\(\s*" + NUM + r"\s*g\s*\)",
        r"\b" + NUM + r"\s*g\s+serving",
        r"\(" + NUM + r"\s*g\)\s*serving",
    ]
    for pat in patterns:
        m = re.search(pat, text, re.I)
        if m:
            v = to_float(m.group(1))
            if v and 5 <= v <= 150:
                return v
    return None


def _column_values(region: str, label: str) -> list[float]:
    """Gram values on a nutrition-table row, dropping %-of-daily-intake columns.
    "Protein 25 g 50% 83 g" -> [25, 83];  "Protein 77 g 19 g" -> [77, 19];  "Protein 25 g 50 g 83 g" -> [25, 50, 83]."""
    m = re.search(label + r"\s*(?:\([^)]{0,8}\))?\s*[:\-]?\s*((?:" + NUM + r"\s*(?:g\b|%)\s*){1,3})", region, re.I)
    if not m:
        return []
    return [v for v, u in ((to_float(a), b) for a, b in re.findall(NUM + r"\s*(g|%)", m.group(1))) if u == "g" and v is not None]


def find_protein(text: str) -> tuple[float | None, float | None]:
    """Returns (per_100g, per_serving)."""
    for region in (_nutrition_region(text), text):
        if not region:
            continue
        vals = _column_values(region, r"\bprotein")
        if len(vals) >= 2:
            # two columns: larger is per 100 g. Three g-columns (serving, daily-intake shown in g, per 100 g): the
            # largest is per 100 g and the smallest is the serving.
            return max(vals), min(vals)
        if len(vals) == 1:
            v = vals[0]
            if v > 100:
                continue
            return (v, None) if v >= 50 else (None, v)
    # a claim in the text when the table is an image: "24g of premium, slow-digesting protein per serving"
    m = re.search(NUM + r"\s*g\s+(?:of\s+)?(?:[\w,\-]+\s+){0,4}protein\s+per\s+serving", text, re.I)
    if m:
        return None, to_float(m.group(1))
    return None, None


def _kcal_result(vals: list[float]) -> tuple[float | None, float | None]:
    """Columns of one row (per serving, per 2 servings, per 100 g ...): the largest is per 100 g, the smallest the serving."""
    vals = [v for v in vals if v]
    if len(vals) >= 2:
        return max(vals), min(vals)
    if len(vals) == 1:
        return (vals[0], None) if vals[0] > 200 else (None, vals[0])
    return None, None


def find_kcal(text: str) -> tuple[float | None, float | None]:
    region = _nutrition_region(text) or text
    # "Energy value 507 kJ / 120 kcal 1014 kJ / 239 kcal 1690 kJ / 399 kcal" (OstroVit)
    m = re.search(r"energy[^0-9]{0,20}" + NUM + r"\s*kJ\s*/\s*" + NUM + r"\s*kcal(?:\s*" + NUM + r"\s*kJ\s*/\s*" + NUM + r"\s*kcal){0,2}",
                  region, re.I)
    if m:
        got = _kcal_result([to_float(v) for v in re.findall(NUM + r"\s*kcal", m.group(0), re.I)])
        if got != (None, None):
            return got
    # "Energy kJ/kcal 1603/378 513/121" (Bulk): the kcal is the second number of each pair
    m = re.search(r"kj\s*/\s*kcal\s*((?:" + NUM + r"\s*/\s*" + NUM + r"\s*){1,3})", region, re.I)
    if m:
        got = _kcal_result([to_float(b) for _, b in re.findall(NUM + r"\s*/\s*" + NUM, m.group(1))])
        if got != (None, None):
            return got
    m = re.search(r"energy.{0,80}", region, re.I)
    if m:
        vals = [to_float(v) for v in re.findall(NUM + r"\s*kcal", m.group(0), re.I)]
        vals = [v for v in vals if v]
        if len(vals) >= 2:
            a, b = vals[:2]
            return (a, b) if a >= b else (b, a)
        if len(vals) == 1:
            return (vals[0], None) if vals[0] > 200 else (None, vals[0])
    m = re.search(r"\bcalories\s*[:\-]?\s*" + NUM, region, re.I)
    if m:
        v = to_float(m.group(1))
        return (v, None) if v and v > 200 else (None, v)
    m = re.search(NUM + r"\s*(?:kcal|calories)\s+per\s+serving", text, re.I)
    if m:
        return None, to_float(m.group(1))
    return None, None


def _amino_value(num: str, unit: str) -> float | None:
    # EU labels write 2.900 mg meaning 2900 mg
    if unit.lower() == "mg" and re.fullmatch(r"\d{1,2}[.,]\d{3}", num):
        num = num.replace(".", "").replace(",", "")
    v = to_float(num)
    if v is None:
        return None
    return v / 1000 if unit.lower() == "mg" else v


def find_leucine_per_serving(text: str, serving_g: float | None) -> float | None:
    # Marketing claim: "2.5g leucine per serving" / "2.5g of leucine"
    m = re.search(NUM + r"\s*(mg|g)\s+(?:of\s+)?(?:l-)?leucine", text, re.I)
    if m:
        v = _amino_value(m.group(1), m.group(2))
        if v and 0.5 <= v <= 6:
            return round(v, 2)
    # Amino acid table row: "L-Leucine 10.2 g 2.6 g" (per 100g, per serving)
    m = re.search(r"\b(?:l-)?leucine\s*[:\-]?\s*" + r"(\d+(?:[.,]\d+)?)\s*(mg|g)\b\s*(\d+(?:[.,]\d+)?)\s*(mg|g)\b",
                  text, re.I)
    if m:
        a = _amino_value(m.group(1), m.group(2))
        b = _amino_value(m.group(3), m.group(4))
        if a and b:
            per_serving = min(a, b)
            if 0.3 <= per_serving <= 6:
                return round(per_serving, 2)
    return None


def find_ingredients(text: str) -> str | None:
    m = re.search(r"ingredients?\s*[:\-]?\s*(.{10,400}?)(?:allergen|allergy|suitable for|directions|$)", text, re.I)
    return m.group(1) if m else None


# ---------------------------------------------------------------- main entry
def parse_page(html: str, pack_hint_g: float | None = None) -> Scraped:
    soup = BeautifulSoup(html, "lxml")
    s = Scraped()

    products = jsonld_products(soup)
    if products:
        s.name = products[0].get("name")
        s.price_eur, s.currency = _pick_price(products, pack_hint_g)
        s.in_stock = page_in_stock(products, pack_hint_g)
        if s.name:
            s.sources["name"] = "jsonld"
        if s.price_eur is not None:
            s.sources["price"] = "jsonld"
        w = products[0].get("weight")
        if isinstance(w, dict):
            unit = str(w.get("unitCode") or w.get("unitText") or "g")
            s.pack_size_g = parse_weight_g(f"{w.get('value')}{'kg' if unit.upper() in ('KGM', 'KG') else 'g'}")

    if not s.name:
        og = soup.find("meta", property="og:title")
        h1 = soup.find("h1")
        s.name = (og and og.get("content")) or (h1 and h1.get_text(strip=True)) or (
            soup.title and soup.title.get_text(strip=True))
        s.sources["name"] = "html"

    if s.price_eur is None:
        for attrs in ({"property": "product:price:amount"}, {"itemprop": "price"}, {"property": "og:price:amount"}):
            tag = soup.find(attrs=attrs)
            if tag:
                s.price_eur = to_float(tag.get("content") or tag.get_text())
                if s.price_eur:
                    s.sources["price"] = "meta"
                    cur = soup.find(attrs={"property": "product:price:currency"}) or soup.find(
                        attrs={"itemprop": "priceCurrency"})
                    s.currency = (cur.get("content") if cur else None) or None
                    break

    if s.price_eur is not None and s.price_eur <= 0:
        s.price_eur = None

    text = _visible_text(soup)
    s.text = text

    if s.price_eur is None:
        m = None
        for cand in re.finditer(r"([€£])\s?" + NUM, text):
            before = text[max(0, cand.start() - 20): cand.start()].lower()
            after = text[cand.end(): cand.end() + 4].lower()
            # skip "Free delivery over €45", "save €5", unit prices "€85.98/kg"
            if re.search(r"(over|orders?|spend|save|credit|earn)\s*$", before) or after.startswith(("/", " /", " per")):
                continue
            if not to_float(cand.group(2)) or re.search(r"item\(s\)\s*-?\s*$", before):  # empty cart: "0 item(s) - €0.00"
                continue
            m = cand
            break
        if m:
            s.price_eur = to_float(m.group(2))
            s.currency = "EUR" if m.group(1) == "€" else "GBP"
            s.sources["price"] = "text"

    if s.pack_size_g is None:
        s.pack_size_g = parse_weight_g(s.name)

    s.serving_size_g = find_serving_size(text)
    s.protein_per_100g, s.protein_per_serving_g = find_protein(text)
    s.kcal_per_100g, s.kcal_per_serving = find_kcal(text)
    s.leucine_per_serving_g = find_leucine_per_serving(text, s.serving_size_g)
    s.ingredients = find_ingredients(text)
    s.variants = find_variants(products)
    s.sold_out_variants = find_sold_out_variants(products)
    if s.pack_size_g is None and not s.variants:
        s.pack_size_g = find_live_pack(text)
    brand = soup.select_one(".prd-brand")  # Zumub names products without the brand: "100% Whey" is Reflex's
    if s.name and brand and brand.get_text(strip=True) and brand.get_text(strip=True).lower() not in s.name.lower():
        s.name = f"{brand.get_text(strip=True)} {s.name}"
    if s.name:  # some shops double-encode: "Isolate &amp;amp; Hydrolysate" arrives as "&amp;"
        s.name = htmllib.unescape(s.name).strip()
    return s
