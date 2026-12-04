"""Shopify stores (NXT, Kinetica, Femfuelz, ESN, Ghost, Optimum Nutrition...) publish each product as JSON at
<product-url>.js, with every variant's exact price and title. That is far more reliable than the HTML."""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse, urlunparse

from .parse import parse_weight_g


def is_shopify(html: str) -> bool:
    return "cdn.shopify.com" in html or "Shopify.shop" in html or 'shopify-digital-wallet' in html


def product_json_url(url: str) -> str | None:
    u = urlparse(url)
    m = re.search(r"(/products/[^/?#]+)", u.path)
    if not m:
        return None
    # Keep any locale prefix (/en-ie/...), drop /collections/x
    prefix = u.path[: u.path.find("/collections/")] if "/collections/" in u.path else u.path[: m.start()]
    return urlunparse((u.scheme, u.netloc, prefix + m.group(1) + ".js", "", "", ""))


def shop_currency(html: str) -> str | None:
    m = re.search(r'Shopify\.currency\s*=\s*\{[^}]*"active"\s*:\s*"([A-Z]{3})"', html) or re.search(
        r'"currencyCode"\s*:\s*"([A-Z]{3})"', html)
    return m.group(1) if m else None


def pick_variant(data: dict, url: str, pack_hint_g: float | None) -> dict | None:
    """The variant the URL names, else the one matching the pack-size hint, else the first. Sold-out variants are
    passed over for an available one; when nothing matching is available the first match is returned and the
    caller sees available=False."""
    variants = data.get("variants") or []
    if not variants:
        return None
    wanted = parse_qs(urlparse(url).query).get("variant", [None])[0]
    if wanted:
        for v in variants:
            if str(v.get("id")) == wanted:
                return v
    pool = variants
    if pack_hint_g:
        sized = [v for v in variants
                 if (w := parse_weight_g(v.get("title") or v.get("name") or "")) and abs(w - pack_hint_g) < 1]
        pool = sized or variants
    available = [v for v in pool if v.get("available", True)]
    return (available or pool)[0]


def variant_facts(data: dict, variant: dict) -> dict:
    title = data.get("title") or ""
    vtitle = variant.get("title") or ""
    name = f"{title} - {vtitle}" if vtitle and vtitle.lower() != "default title" else title
    price = variant.get("price")
    if isinstance(price, int):  # .js endpoint uses cents
        price = price / 100
    else:
        price = float(price) if price is not None else None
    return {
        "name": name,
        "price": price,
        "pack_size_g": parse_weight_g(vtitle) or parse_weight_g(title),
    }


def variant_link(url: str, variant: dict) -> str:
    """Product URL that opens on the chosen size/flavour (adds ?variant=<id> unless already there)."""
    u = urlparse(url)
    q = parse_qs(u.query)
    if "variant" not in q and variant.get("id"):
        q["variant"] = [str(variant["id"])]
    from urllib.parse import urlencode
    return urlunparse((u.scheme, u.netloc, u.path, "", urlencode(q, doseq=True), ""))
