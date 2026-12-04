"""Command line entry point: read sites.csv, scrape each URL, write the results CSV."""

from __future__ import annotations

import argparse
import dataclasses
import csv
import logging
import re
import sys
from urllib.parse import urlparse
from datetime import datetime
from pathlib import Path

from .classify import classify
from .fetch import Fetcher, FetchError
from .metrics import ProductInputs, compute, load_reference
from .parse import parse_page, to_float
from . import category, group, shopify
from .report import write_html
from . import sanity
import json

log = logging.getLogger("protein_scraper")
ROOT = Path(__file__).resolve().parent.parent

OVERRIDE_FIELDS = ["protein_type", "pack_size_g", "price_eur", "serving_size_g", "protein_per_serving_g",
                   "kcal_per_serving", "protein_per_100g", "kcal_per_100g"]


def read_sites(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = [{k.strip(): (v or "").strip() for k, v in r.items() if k} for r in csv.DictReader(f)]
    if rows and "url" not in rows[0]:
        sys.exit(f"{path} needs at least a 'url' column")
    return [r for r in rows if r.get("url") and r.get("enabled", "yes").lower() not in ("no", "n", "false", "0")]


def is_category_page(site: dict, url: str, html: str | None) -> bool:
    """Explicit page_type wins. Otherwise a URL that looks like a product page is never a category, whatever
    'related products' it shows; anything else is a category only if its markup is a listing."""
    page_type = (site.get("page_type") or "").lower()
    if page_type in ("category", "product"):
        return page_type == "category"
    return bool(html) and not category.url_looks_like_product(url) and category.looks_like_category(html, url)


def named_with_size(name: str | None, grams: float) -> str:
    """'Pure Whey Protein' + 450 -> 'Pure Whey Protein 450g'. A size already in the name is replaced where it
    stands, so a page named '100% Whey 2kg' that also sells 4 kg gives '100% Whey 2kg' and '100% Whey 4kg', and
    'Critical Whey 2kg + Free Shaker' keeps its size on the product, not on the freebie."""
    name = name or ""
    size = re.compile(r"\b\d+(?:[.,]\d+)?\s?(?:kg|g)\b", re.I)
    first = size.search(name)
    if not first:
        return f"{name.strip(' -,')} {size_label(grams)}".strip()
    out = name[:first.start()] + size_label(grams) + size.sub("", name[first.end():])
    return re.sub(r"\s{2,}", " ", re.sub(r"[\s,\-]+(?=\s\+|$)", "", out)).strip(" -,")


def flag_price_outliers(data: list[dict]) -> None:
    """One flavour at under 60% of its sibling flavours' price (same shop, same pack) is probably a wrong or promo
    price. It stays in the data, with a note."""
    groups: dict = {}
    for r in data:
        if r.get("price") not in (None, "") and r.get("pack_class_g") not in (None, ""):
            groups.setdefault((r["retailer"], r["product_group_id"], r["pack_class_g"], r["currency"]), []).append(r)
    for rows in groups.values():
        if len(rows) < 3:
            continue
        prices = sorted(float(r["price"]) for r in rows)
        median = prices[len(prices) // 2]
        for r in rows:
            if float(r["price"]) < 0.6 * median:
                r["notes"] = "; ".join(n for n in (r.get("notes"), f"price is under 60% of this pack's other flavours "
                                                                  f"here ({median:g}): check it") if n)


def collapse_flavours(data: list[dict]) -> tuple[list[dict], int]:
    """Flavours of one product at the same shop, pack size and price are one offer. The first row stays (with its
    buy link), and says how many it stands for. A flavour with a different price stays as its own row."""
    kept: dict = {}
    counts: dict = {}
    out = []
    for r in data:
        key = (r["retailer"], r["product_group_id"], r["pack_size_g"], r["price"], r["currency"], r.get("in_stock"))
        if r.get("price") in (None, "") or key not in kept:
            kept[key] = r
            counts[key] = 1
            out.append(r)
        else:
            counts[key] += 1
    merged = 0
    for key, n in counts.items():
        if n > 1:
            row = kept[key]
            row["notes"] = "; ".join(x for x in (row.get("notes"), f"{n} flavour listings at this price (first shown)") if x)
            merged += n - 1
    return out, merged


def fill_from_group(data: list[dict], refs, stamp: str) -> int:
    """Merge the nutrition facts of every listing of a product and apply them to the listings that lack them
    (serving size, protein %, calories, protein type). Own figures are never overwritten. Each filled row is
    recomputed, so its price per gram of protein, leucine estimate and grade appear, and says so in its notes."""
    facts = group.consensus(data)
    filled = 0
    for i, r in enumerate(data):
        f = facts.get(r.get("product_group_id") or "", {})
        miss = {k: v for k, v in {
            "protein_type": f.get("protein_type") if not r.get("protein_type") else None,
            "serving_size_g": f.get("serving_size_g") if r.get("serving_size_g") in (None, "") else None,
            "protein_pct": f.get("protein_pct") if r.get("protein_pct") in (None, "")
            and r.get("protein_per_serving_g") in (None, "") else None,
            "kcal_per_100g": f.get("kcal_per_100g") if r.get("kcal_per_serving") in (None, "") else None,
        }.items() if v is not None}
        if not miss:
            continue
        num = lambda v: None if v in (None, "") else float(v)
        label_leucine = num(r.get("est_leucine_per_serving_g")) if r.get("leucine_source") == "label" else None
        inputs = ProductInputs(
            retailer=r["retailer"], url=r["buy_link"], name=r["product_name"],
            protein_type=r.get("protein_type") or miss.get("protein_type"),
            price_eur=num(r.get("price")), currency=r.get("currency") or "EUR", pack_size_g=num(r.get("pack_size_g")),
            serving_size_g=num(r.get("serving_size_g")) or miss.get("serving_size_g"),
            protein_per_serving_g=num(r.get("protein_per_serving_g")),
            protein_per_100g=num(r.get("protein_pct")) or miss.get("protein_pct"),
            kcal_per_serving=num(r.get("kcal_per_serving")), kcal_per_100g=miss.get("kcal_per_100g"),
            leucine_per_serving_g=label_leucine,
            notes=[n for n in (r.get("notes") or "").split("; ") if n and "protein type unknown" not in n])
        names = {"protein_type": "protein type", "serving_size_g": "serving size", "protein_pct": "protein %",
                 "kcal_per_100g": "calories"}
        inputs.notes.append("filled from other listings of this product: " + ", ".join(names[k] for k in miss))
        data[i] = compute(inputs, refs, stamp).as_dict()
        filled += 1
    return filled


def size_label(grams: float) -> str:
    return f"{grams:g}g" if grams < 1000 else f"{grams / 1000:g}kg"


def link_key(link: str) -> str:
    """Same page, same key: ignores www, trailing slash and tracking parameters. A ?variant= choice is kept,
    because two sizes/flavours of one Shopify product are different rows."""
    base, _, query = re.sub(r"^https?://(www\.)?", "", link).partition("?")
    variant = re.search(r"(?:^|&)variant=([^&]+)", query)
    return base.rstrip("/").lower() + (f"?variant={variant.group(1)}" if variant else "")


def build_inputs(site: dict, html: str | None, error: str | None, shop_json: dict | None = None,
                 refs: dict | None = None, fx: dict | None = None) -> ProductInputs:
    pack_hint = to_float(site.get("pack_size_g"))
    p = ProductInputs(retailer=site.get("retailer") or "", url=site["url"])
    if error:
        p.notes.append(f"fetch failed: {error}")
    ingredients = None
    if html:
        s = parse_page(html, pack_hint_g=pack_hint)
        p.name = s.name
        p.price_eur = s.price_eur
        p.pack_size_g = s.pack_size_g
        p.serving_size_g = s.serving_size_g
        p.protein_per_serving_g = s.protein_per_serving_g
        p.protein_per_100g = s.protein_per_100g
        p.kcal_per_serving = s.kcal_per_serving
        p.kcal_per_100g = s.kcal_per_100g
        p.leucine_per_serving_g = s.leucine_per_serving_g
        p.currency = s.currency or "EUR"
        p.variants = s.variants
        p.in_stock = s.in_stock
        p.sold_out_variants = s.sold_out_variants
        ingredients = s.ingredients
        if shop_json:
            v = shopify.pick_variant(shop_json, p.url, pack_hint)
            if v:
                facts = shopify.variant_facts(shop_json, v)
                p.name = facts["name"] or p.name
                p.price_eur = facts["price"] if facts["price"] is not None else p.price_eur
                p.pack_size_g = facts["pack_size_g"] or p.pack_size_g
                p.currency = shopify.shop_currency(html) or p.currency
                p.variants = []
                p.sold_out_variants = []
                p.in_stock = bool(v.get("available", True))
                p.url = shopify.variant_link(p.url, v)
                s.sources["price"] = "shopify"
        if s.sources.get("price") == "text":
            p.notes.append("price taken from page text - check it")

    # Values in sites.csv always win over scraped ones
    overridden = []
    for f in OVERRIDE_FIELDS:
        v = site.get(f)
        if not v:
            continue
        setattr(p, f, v if f == "protein_type" else to_float(v))
        overridden.append(f)
    # Keep scraped and manual numbers consistent: the manual figure wins and the other basis is recomputed.
    if "protein_per_serving_g" in overridden and "protein_per_100g" not in overridden:
        p.protein_per_100g = None
    if "serving_size_g" in overridden and "protein_per_serving_g" not in overridden and p.protein_per_100g:
        p.protein_per_serving_g = None
    if "kcal_per_serving" in overridden and "kcal_per_100g" not in overridden:
        p.kcal_per_100g = None
    if "serving_size_g" in overridden and "kcal_per_serving" not in overridden and p.kcal_per_100g:
        p.kcal_per_serving = None
    leu100 = to_float(site.get("leucine_per_100g_g"))
    if leu100 and p.serving_size_g:  # e.g. from a spec sheet's amino acid table
        p.leucine_per_serving_g = round(leu100 * p.serving_size_g / 100, 2)
        overridden.append("leucine_per_100g_g")
    if overridden:
        p.notes.append("from sites.csv: " + ",".join(overridden))
    if site.get("product_name"):  # a name typed into sites.csv wins, like every other override
        p.name = site["product_name"]
    if site.get("comparison_note"):
        p.notes.append(site["comparison_note"])

    slug = re.search(r"-(\d)(\d{2})kg/?$", urlparse(p.url).path, re.I)  # HP: ...Critical-Whey-227kg is the 2.27 kg tub
    if slug and p.pack_size_g and not site.get("pack_size_g"):
        from_url = float(f"{slug.group(1)}.{slug.group(2)}") * 1000
        if from_url != p.pack_size_g and abs(from_url - p.pack_size_g) / p.pack_size_g <= 0.15:
            p.notes.append(f"pack size {from_url:g}g taken from the URL (the title says {p.pack_size_g:g}g)")
            p.variants = [(from_url if abs(v[0] - p.pack_size_g) < 1 else v[0], *v[1:]) for v in (p.variants or [])]
            p.pack_size_g = from_url
    if p.name and "+" in p.name:
        extras = [x.strip() for x in re.sub(r"\*[^*]*\*", " ", p.name).split("+")[1:]]
        extras = [x for x in extras if x and not category.FREEBIE_PART.search(x)]
        if extras:
            p.notes.append("title lists extras (+ " + " + ".join(extras) + "): the price may include them")
    if p.serving_size_g is None and p.pack_size_g and p.name:
        # "1.82 kg (55 servings)": the shop states how many servings the pack holds
        m = re.search(r"\b(\d{1,3})\s*servings?\b", p.name, re.I)
        if m and int(m.group(1)) >= 5 and 10 <= p.pack_size_g / int(m.group(1)) <= 100:
            p.serving_size_g = round(p.pack_size_g / int(m.group(1)), 1)
            p.notes.append(f"serving size worked out from {m.group(1)} servings in the name")
    if not p.protein_type:
        p.protein_type = classify(p.name, ingredients)
    sanity.apply_pack_count(p)            # "2 Pack": the price is for two tubs
    sanity.convert_to_eur(p, fx or {})    # UK shops list GBP
    sanity.check(p, refs or {})           # drop or repair figures that cannot be right
    return p


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Scrape Irish protein powder prices into a CSV.")
    ap.add_argument("-i", "--input", default=str(ROOT / "sites.csv"), help="input CSV of sites (default sites.csv)")
    ap.add_argument("-o", "--output-dir", default=str(ROOT / "output"))
    ap.add_argument("--reference", default=str(ROOT / "data" / "protein_reference.csv"),
                    help="leucine/DIAAS reference table")
    ap.add_argument("--aliases", default=str(ROOT / "data" / "product_aliases.csv"),
                    help="listings to treat as the same product (default data/product_aliases.csv)")
    ap.add_argument("--fx", default=str(ROOT / "data" / "fx_rates.csv"),
                    help="euros per unit of foreign currencies, for UK shops (default data/fx_rates.csv)")
    ap.add_argument("--cache-dir", default=str(ROOT / "cache"))
    ap.add_argument("--from-cache", action="store_true", help="re-parse saved pages without downloading")
    ap.add_argument("--delay", type=float, default=2.0, help="seconds between requests to the same site")
    ap.add_argument("--as-of", help="with --from-cache: label the data with this date/time (ISO, e.g. "
                                    "2026-11-02T22:06:40). Default: when the newest cached page was saved")
    ap.add_argument("--ignore-robots", action="store_true", help="don't check robots.txt")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(message)s")
    refs = load_reference(Path(args.reference))
    fx = sanity.load_fx(Path(args.fx))
    sites = read_sites(Path(args.input))
    fetcher = Fetcher(Path(args.cache_dir), delay_s=args.delay, respect_robots=not args.ignore_robots)
    now = datetime.now()
    if args.from_cache:  # the data is only as fresh as the pages that were saved
        if args.as_of:
            now = datetime.fromisoformat(args.as_of)
        else:
            mtimes = [f.stat().st_mtime for f in Path(args.cache_dir).glob("*.html")]
            now = datetime.fromtimestamp(max(mtimes)) if mtimes else now
    stamp = now.isoformat(timespec="seconds")

    def fetch(url: str, method: str = "requests") -> tuple[str | None, str | None]:
        try:
            html = fetcher.read_cache(url) if args.from_cache else fetcher.get(url, method)
            return html, (None if html is not None else "not in cache")
        except FetchError as e:
            return None, str(e)

    def scrape_product(site: dict, url: str, html: str | None = None, err: str | None = None):
        method = (site.get("fetch_method") or "requests").lower()
        if html is None and err is None:
            html, err = fetch(url, method)
        shop_json = None
        if html and shopify.is_shopify(html) and (jurl := shopify.product_json_url(url)):
            raw, jerr = fetch(jurl)
            try:
                shop_json = json.loads(raw) if raw else None
            except ValueError:
                jerr = "bad json"
            if jerr:
                log.debug(f"shopify json failed for {url}: {jerr}")
        inputs = build_inputs({**site, "url": url}, html, err, shop_json, refs, fx)
        fixed = bool(site.get("pack_size_g") or site.get("price_eur"))
        variants = [] if fixed else inputs.variants
        sold_out = [] if fixed else inputs.sold_out_variants
        if variants:
            variants, folded = sanity.collapse_variants(variants)
            if folded:
                inputs.notes.append(f"{folded} near-identical size(s) at the same price folded into one")
        if sold_out:
            sold_out, _ = sanity.collapse_variants(sold_out)
        if not variants and not sold_out:
            return [compute(inputs, refs, stamp)]
        # the page offers several pack sizes: one row per size, each with its own price
        listed = len(variants) + len(sold_out)
        return [compute(dataclasses.replace(inputs, pack_size_g=size, price_eur=price, currency=cur,
                                            name=named_with_size(inputs.name, size), variants=[], sold_out_variants=[],
                                            in_stock=live,
                                            notes=inputs.notes + [f"size {size_label(size)} of {listed} listed"] +
                                                  ([] if live else ["out of stock"])),
                        refs, stamp)
                for live, group_ in ((True, variants), (False, sold_out)) for size, price, cur in group_]

    def expand_category(site: dict, html: str) -> list[str]:
        url = site["url"]
        method = (site.get("fetch_method") or "requests").lower()
        if shopify.is_shopify(html) and category.shopify_collection_json_url(url):
            links: list[str] = []
            for page in range(1, 5):  # 250 products per page
                raw, _ = fetch(category.shopify_collection_json_url(url, page))
                try:
                    data = json.loads(raw) if raw else {}
                except ValueError:
                    break
                links += category.shopify_collection_products(data, url)
                if len(data.get("products", [])) < 250:
                    break
            if links:
                return links
        found: dict[str, None] = dict.fromkeys(category.find_product_links(html, url))
        page_url, seen_pages = url, {url}
        for _ in range(9):  # follow up to 10 listing pages
            nxt = category.next_page_url(html, page_url)
            if not nxt or nxt in seen_pages:
                break
            seen_pages.add(nxt)
            html, err = fetch(nxt, method)
            if not html:
                break
            page_url = nxt
            found.update(dict.fromkeys(category.find_product_links(html, nxt)))
        return list(found)

    # Per-product values in a category row would be wrong for most products; keep only shared ones.
    CATEGORY_KEEP = ("enabled", "retailer", "fetch_method", "protein_type", "notes")

    rows = []
    try:
        for i, site in enumerate(sites, 1):
            url = site["url"]
            method = (site.get("fetch_method") or "requests").lower()
            html, err = fetch(url, method)
            if is_category_page(site, url, html) and html:
                links = expand_category(site, html)
                limit = int(to_float(site.get("max_products")) or 60)
                log.info(f"[{i}/{len(sites)}] category {url}: {len(links)} candidate products" +
                         (f" (first {limit})" if len(links) > limit else ""))
                cat_site = {k: v for k, v in site.items() if k in CATEGORY_KEEP}
                skipped = 0
                for link in links[:limit]:
                    for row in scrape_product(cat_site, link):
                        if (not category.is_protein_product(row.product_name, row.protein_pct) or not row.price
                                or row.protein_type == "collagen"):
                            skipped += 1
                            log.debug(f"      skipped {(row.product_name or link)[:60]}")
                            continue
                        rows.append(row)
                        log.info(f"      {row.status:7} {(row.product_name or link)[:60]}")
                log.info(f"      kept {len([r for r in rows if r.retailer == site.get('retailer')])} rows so far, "
                         f"skipped {skipped} non-protein / no price")
                continue
            elif site.get("page_type", "").lower() == "category":
                log.info(f"[{i}/{len(sites)}] category {url}: could not load page ({err})")
                continue
            for row in scrape_product(site, url, html, err):
                rows.append(row)
                name = (row.product_name or url)[:60]
                log.info(f"[{i}/{len(sites)}] {row.status:7} {name}" + (f"  missing: {row.missing}" if row.missing else ""))
    finally:
        fetcher.close()

    # The same product can appear in several categories
    unique = {}
    for r in rows:
        unique.setdefault((link_key(r.buy_link), r.pack_size_g), r)
    rows = list(unique.values())
    n_out = sum(1 for r in rows if r.in_stock == "no")
    if n_out:
        log.info(f"{n_out} listing(s) are out of stock: kept in the list, marked, and left out of 'cheapest'")

    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    data = [r.as_dict() for r in rows]
    aliases = group.load_aliases(args.aliases)
    group.annotate(data, aliases=aliases)  # product_group, pack_class_g, best_size, cheapest_for_pack, same_pack_elsewhere
    flag_price_outliers(data)
    data, n_merged = collapse_flavours(data)
    if n_merged:
        log.info(f"folded {n_merged} flavour listings that repeat another listing's retailer, pack and price")
        group.annotate(data, aliases=aliases)
    n_filled = fill_from_group(data, refs, stamp)
    if n_filled:  # rows were recomputed: price per gram of protein, grades etc. changed, so group again
        group.annotate(data, aliases=aliases)
        log.info(f"filled missing nutrition facts on {n_filled} listings from other listings of the same product")
    data.sort(key=lambda r: (r["currency"] != "EUR", r["price_per_g_protein"] is None, r["price_per_g_protein"] or 0))
    fields = list(rows[0].as_dict().keys()) if rows else []
    if fields:  # product_group sits next to the product name; the other grouping columns go on the end
        fields.insert(fields.index("product_name") + 1, "product_group")
        fields += ["product_group_id", "pack_class_g", "best_size", "cheapest_for_pack", "same_pack_elsewhere"]
    for path in (out_dir / f"protein_prices_{now:%Y-%m-%d}.csv", out_dir / "latest.csv"):
        with open(path, "w", newline="", encoding="utf-8-sig") as f:  # utf-8-sig so Excel shows € correctly
            w = csv.DictWriter(f, fieldnames=fields)
            w.writeheader()
            w.writerows(data)
    write_html(data, out_dir / "latest.html", now)
    ok = sum(r.status == "ok" for r in rows)
    n_groups = len({r["product_group_id"] for r in data})
    log.info(f"\n{len(rows)} products in {n_groups} product groups ({ok} complete) -> {out_dir / 'latest.csv'} and latest.html")
    return 0
