"""Category / listing pages ("All protein", "/collections/whey"): find the product pages they link to, so one row
in sites.csv can cover a whole range, and decide which of those products are protein powders.

Finding products, most reliable first:
  1. Product "cards" in the listing grid (OpenCart, WooCommerce, Magento, ... all wrap each product in a
     recognisable container). Only links inside cards count, so menus, brand lists and footers are ignored.
  2. schema.org ItemList.
  3. Links whose URL looks like a product page (/products/x, /product-page/x, /p/x, ...).
"""

from __future__ import annotations

import json
import re
from urllib.parse import urldefrag, urljoin, urlparse

from bs4 import BeautifulSoup

from .parse import jsonld_products

LOCALE = r"(?:/[a-z]{2}(?:-[a-z]{2})?)?"
# URL shapes used for single products by common shop platforms
PRODUCT_PATH = re.compile(
    r"/products?/[^/]+"                  # Shopify /products/x, WooCommerce /product/x, Bulk /eu/products/x/sku
    r"|/product-page/[^/]+"              # Wix
    r"|^" + LOCALE + r"/p/[^/]+"         # Myprotein, Inside Nutrition (only at the start of the path)
    r"|/shop/product/[^/]+"              # Holland & Barrett
    r"|/product-[a-z]{2,3}-\d+-[^/]+"    # IdoSell (OstroVit): /product-eng-27148-name.html
    r"|-p-?\d+(?:\.html)?(?:[/#?]|$)"    # Zumub ...-p-10326
    r"|/\d{5,}(?:\.html)?/?$",           # numeric product ids
    re.I,
)
SKIP_PATH = re.compile(r"/(cart|account|login|checkout|search|blogs?|reviews?|collections?/[^/]+/?$)", re.I)

CARD_SELECTORS = [
    "div.product-thumb", "div.product-layout", "li.product", "article.product", "div.product-card",
    "div.product-item", "li.product-item", "div.grid-product", "[class*=product-miniature]",
    "[class*=product-tile]", "[class*=productCard]", "[class*=product-box]",
]
NAME_SELECTORS = (".name a, .product-name a, .product-title a, .title a, h2 a, h3 a, h4 a, "
                  "a[class*=title], a[class*=name]")


def url_looks_like_product(url: str) -> bool:
    return bool(PRODUCT_PATH.search(urlparse(url).path))


def _same_host(url: str, base_url: str) -> bool:
    a, b = urlparse(url).netloc.removeprefix("www."), urlparse(base_url).netloc.removeprefix("www.")
    return not a or a == b


# ---------------------------------------------------------------- which products are protein powder
# "Whey 2kg + Free Shaker" is one product; "Whey 2kg + Creatine" or "+ Clear Beef Protein" is a bundle whose price
# per gram of protein would be meaningless.
WEIGHT = re.compile(r"\b\d+(?:[.,]\d+)?\s?(?:kg|g|lbs?)\b", re.I)
FREEBIE_PART = re.compile(r"\bfree\b|shaker|multivit\w*|vitamins?\b|bottle|towel|scoop|gift|\bbag\b", re.I)

NOT_POWDER = re.compile(
    r"\bbars?\b|crisps?|shaker|bottle|\brtd\b|ready[- ]to[- ]drink|\b\d+\s?ml\b|\bliquid\b|\bdrinks?\b"
    r"|pancakes?\b|pancake mix|spread|peanut butter|gummies|bundle|sample|sachets?|\bstack\b|\bbrownies?\b|\bdough\b"
    r"|advent|calendar|gift|meal replacement|all[- ]in[- ]one|breakfast|smoothie",
    re.I,
)
# Supplements and merchandise that are not protein
EXCLUDE_PRODUCT = re.compile(
    r"creatine|glutamine|\bbcaas?\b|\beaas?\b|amino|vitamin|multivit|capsules?|tablets?|softgels?|electrolyte"
    r"|pre-?workout|\bpump\b|\bshots?\b|omega|magnesium|ashwagandha|caffeine|\biron\b|turmeric|lion'?s mane"
    r"|bacteria|probiotic|\bzma\b|fat burn|cream of rice|\boats?\b|porridge|hydration|\brecovery\b|colostrum"
    r"|\btee\b|t-shirt|hoodie|crewneck|\bhat\b|\bcap\b|mouse ?pad|traveler|hydrojug|jogger|shorts|beanie|backpack"
    r"|towel|gloves|sweatshirt|leggings",
    re.I,
)
MASS_GAINER = re.compile(r"\bmass\b|gainer|weight gain|mass gain|\bjumbo\b|one stop|muscle fuel", re.I)
# Snack words that are also common flavours ("Whey Cookies & Cream", "Isolate chocolate-wafers")
SNACK_WORDS = re.compile(r"cookie|wafer|biscuit|flapjack|\bballs?\b|superfood", re.I)
POWDER_WORDS = re.compile(r"whey|casein|isolate|protein powder|\bpea\b|\bsoya?\b|\bbeef\b|\bvegan protein\b"
                          r"|\d\s?kg\b|\d{3,}\s?g\b", re.I)
PROTEIN_WORDS = re.compile(r"whey|casein|isolate|protein|\bpea\b|\bsoya?\b|\bbeef\b|\bvegan\b|\bplant\b|egg white",
                           re.I)
MIN_PROTEIN_PCT = 40  # a protein powder is mostly protein (Syntha-6, the lowest common one, is 48%)
ANIMAL_PROTEIN = re.compile(r"whey|isolate|casein", re.I)


def core_name(name: str | None) -> tuple[str, bool]:
    """('Whey 2kg', False) for 'Whey 2kg + Free Shaker'; ('Whey 2kg', True) for 'Whey 2kg + Creatine'."""
    n = re.sub(r"\*[^*]*\*", " ", name or "")  # "*Free Shaker*"
    main, *extras = [p.strip() for p in n.split("+")]
    bundle = any(p and not FREEBIE_PART.search(p) for p in extras)
    # An offer, not a bundle: the weight is on the main product and the extras have none ("Critical Whey 2kg + Clear
    # Beef Protein + Shaker"). In a real combined product the weight comes last ("Origin Whey + Creatine 1.2kg").
    if bundle and WEIGHT.search(main) and not any(WEIGHT.search(p) for p in extras):
        bundle = False
    return main, bundle


def not_powder(text: str | None) -> bool:
    """True if the name rules this product out. Says nothing about names that merely lack protein words."""
    main, bundle = core_name(text)
    if bundle or NOT_POWDER.search(main) or EXCLUDE_PRODUCT.search(main):
        return True
    if MASS_GAINER.search(main) and not ANIMAL_PROTEIN.search(main):
        return True
    if "collagen" in main.lower() and not ANIMAL_PROTEIN.search(main):
        return True  # collagen is not a complete protein; add it as its own row in sites.csv if you want it
    return bool(SNACK_WORDS.search(main)) and not POWDER_WORDS.search(main)


def is_protein_product(name: str | None, protein_pct: float | None = None) -> bool:
    """Final check on a scraped product: not ruled out, and there is positive evidence it is protein."""
    if not name or not_powder(name):
        return False
    main, _ = core_name(name)
    if protein_pct is not None and protein_pct < MIN_PROTEIN_PCT and not ANIMAL_PROTEIN.search(main):
        return False  # recovery drinks, gainers and meal shakes. Whey/isolate/casein names are trusted over the
        #               scraped percentage, which is sometimes misread
    return bool(PROTEIN_WORDS.search(main)) or (protein_pct or 0) >= 50


# ---------------------------------------------------------------- finding product links
def extract_cards(html: str, base_url: str) -> list[tuple[str, str]]:
    """(url, title) for each product card in a listing grid."""
    soup = BeautifulSoup(html, "lxml")
    for sel in CARD_SELECTORS:
        cards = soup.select(sel)
        if len(cards) < 3:
            continue
        out: dict[str, str] = {}
        for c in cards:
            a = c.select_one(NAME_SELECTORS) or c.find("a", href=True)
            if not a or not a.get("href"):
                continue
            url = urldefrag(urljoin(base_url, a["href"]))[0]
            if not _same_host(url, base_url) or SKIP_PATH.search(urlparse(url).path):
                continue
            img = c.find("img")
            title = a.get_text(" ", strip=True) or a.get("title") or (img.get("alt") if img else "") or ""
            out.setdefault(url, title)
        if len(out) >= 3:
            return list(out.items())
    return []


def find_products(html: str, base_url: str) -> list[tuple[str, str]]:
    cards = extract_cards(html, base_url)
    if cards:
        return cards
    soup = BeautifulSoup(html, "lxml")
    found: dict[str, str] = {}

    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        for n in data if isinstance(data, list) else [data]:
            if isinstance(n, dict) and n.get("@type") == "ItemList":
                for el in n.get("itemListElement", []):
                    if not isinstance(el, dict):
                        continue
                    u = el.get("url") or (el.get("item") or {}).get("url")
                    if u:
                        found.setdefault(urldefrag(urljoin(base_url, u))[0], el.get("name") or "")

    for a in soup.find_all("a", href=True):
        url = urldefrag(urljoin(base_url, a["href"]))[0]
        u = urlparse(url)
        if not _same_host(url, base_url) or SKIP_PATH.search(u.path) or not PRODUCT_PATH.search(u.path):
            continue
        if "/products/" in u.path:
            url = url.split("?")[0]
        text = a.get_text(" ", strip=True) or a.get("title") or ""
        if text or url not in found:  # an image link has no text; keep the name from the text link
            found[url] = text or found.get(url, "")
    return list(found.items())


def find_product_links(html: str, base_url: str) -> list[str]:
    return [u for u, title in find_products(html, base_url) if not not_powder(title) and not not_powder(u)]


def looks_like_category(html: str, url: str = "https://x/") -> bool:
    """A listing page: no product of its own (structured data / og:type) but several product cards or links."""
    soup = BeautifulSoup(html, "lxml")
    og = soup.find("meta", property="og:type")
    if jsonld_products(soup) or (og and og.get("content") == "product"):
        return False
    return len(find_products(html, url)) >= 3


def next_page_url(html: str, base_url: str) -> str | None:
    soup = BeautifulSoup(html, "lxml")
    tag = soup.find("link", rel="next") or soup.find("a", rel="next")
    if not tag:
        tag = next((a for a in soup.find_all("a", href=True)
                    if re.fullmatch(r"(next( page)?\s*[›»→>]?|[›»→>]|(show|load) more( products)?)",
                                    a.get_text(strip=True).lower())
                    or (a.get("aria-label") or "").lower() in ("next", "next page")
                    or re.search(r"[?&](page|p|counter)=\d+", a["href"]) and "more" in a.get_text().lower()), None)
    if not tag or not tag.get("href"):
        return None
    url = urljoin(base_url, tag["href"])
    return None if url.rstrip("/") == base_url.rstrip("/") else url


# ---------------------------------------------------------------- Shopify collections
def shopify_collection_json_url(url: str, page: int = 1) -> str | None:
    """/collections/whey -> /collections/whey/products.json (all products with variants in one request).
    Not used when the URL carries a filter (?filter.p.m...=): the JSON feed ignores filters, the HTML page doesn't."""
    u = urlparse(url)
    if u.query:
        return None
    m = re.search(r"(/collections/[^/?#]+)/?$", u.path)
    return f"{u.scheme}://{u.netloc}{m.group(1)}/products.json?limit=250&page={page}" if m else None


def shopify_collection_products(data: dict, base_url: str) -> list[str]:
    u = urlparse(base_url)
    return [f"{u.scheme}://{u.netloc}/products/{p['handle']}" for p in data.get("products", [])
            if p.get("handle") and not not_powder(p.get("title", ""))]
