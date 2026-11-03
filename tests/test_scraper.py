import json
from pathlib import Path

import pytest

from protein_scraper import shopify
from protein_scraper.classify import classify
from protein_scraper.cli import build_inputs
from protein_scraper.metrics import compute, load_reference
from protein_scraper.parse import find_leucine_per_serving, parse_page, parse_weight_g, to_float

ROOT = Path(__file__).resolve().parent.parent
FIX = Path(__file__).parent / "fixtures"
REFS = load_reference(ROOT / "data" / "protein_reference.csv")


def html(name):
    return (FIX / name).read_text(encoding="utf-8")


@pytest.mark.parametrize("s,expected", [
    ("Impact Whey Protein - 1kg - Latte", 1000), ("Whey (2.27kg)", 2270), ("Casein 500 g", 500),
    ("Gold Standard 5lb", 2268), ("Kinetica 2,27 kg", 2270), ("no weight", None),
])
def test_parse_weight(s, expected):
    assert parse_weight_g(s) == (pytest.approx(expected, abs=1) if expected else None)


def test_to_float():
    assert to_float("28,99") == 28.99
    assert to_float("1.234,56") == 1234.56
    assert to_float("€42.99") == 42.99


@pytest.mark.parametrize("name,ingredients,expected", [
    ("Impact Whey Protein", None, "whey"),
    ("Impact Whey Isolate", None, "whey_isolate"),
    ("Clear Whey Protein", None, "whey_isolate"),
    ("Slow-Release Casein", None, "casein"),
    ("Beef Protein Isolate 97 (HydroBEEF)", None, "beef"),
    ("Soya Protein Isolate 90", None, "soy"),
    ("Pea Protein Isolate", None, "pea"),
    ("Peach Tea Clear", "Whey Protein Isolate (Milk) (88%)", "whey_isolate"),
    ("Gold Standard", "Protein blend (whey protein isolate, whey protein concentrate), emulsifier (soy lecithin)",
     "whey_isolate"),
    ("Mystery Shake", "Milk proteins (whey protein concentrate), emulsifier (soya lecithin)", "whey"),
])
def test_classify(name, ingredients, expected):
    assert classify(name, ingredients) == expected


def test_myprotein_page():
    s = parse_page(html("myprotein_whey.html"))
    assert s.name == "Impact Whey Protein - 1kg - Latte"
    assert s.price_eur == 28.99 and s.currency == "EUR"
    assert s.pack_size_g == 1000
    assert s.serving_size_g == 25
    assert (s.protein_per_100g, s.protein_per_serving_g) == (77, 19)
    assert (s.kcal_per_100g, s.kcal_per_serving) == (407, 102)
    assert classify(s.name, s.ingredients) == "whey"


def test_supervalu_page_meta_price_and_leucine_label():
    s = parse_page(html("supervalu_clear.html"))
    assert s.price_eur == 42.99
    assert s.pack_size_g == 500
    assert s.serving_size_g == 25
    assert s.protein_per_serving_g == 20
    assert s.kcal_per_serving == 88
    assert s.leucine_per_serving_g == 2.6  # "10.400 mg 2.600 mg" EU thousands separator
    assert classify(s.name, s.ingredients) == "whey_isolate"


def test_text_price_skips_delivery_threshold():
    page = "<html><body><h1>Whey 1kg</h1><p>Free delivery over €45</p><p>€31.50</p></body></html>"
    assert parse_page(page).price_eur == 31.50


def test_leucine_claim():
    assert find_leucine_per_serving("Packed with 2.7g of leucine per serving", 30) == 2.7


def test_metrics_end_to_end():
    site = {"retailer": "Myprotein IE", "url": "https://x"}
    row = compute(build_inputs(site, html("myprotein_whey.html"), None), REFS, "t")
    assert row.status == "ok", row.missing
    assert row.servings_per_pack == 40
    assert row.protein_pct == 77
    assert row.cost_per_serving == pytest.approx(28.99 / 40, abs=0.01)
    assert row.price_per_g_protein == pytest.approx(28.99 / 770, abs=1e-4)
    assert row.est_leucine_per_serving_g == pytest.approx(19 * 0.105, abs=0.01)
    assert row.leucine_ge_2_5g == "no"
    assert row.est_diaas == 0.97


def test_csv_overrides_win():
    site = {"retailer": "R", "url": "https://x", "price_eur": "20", "protein_type": "casein",
            "serving_size_g": "30", "protein_per_serving_g": "24"}
    row = compute(build_inputs(site, html("myprotein_whey.html"), None), REFS, "t")
    assert row.price == 20 and row.protein_type == "casein"
    assert row.protein_pct == 80  # 24/30, not the scraped 77
    assert "from sites.csv" in row.notes


def test_fetch_failure_with_manual_data_still_computes():
    site = {"retailer": "R", "url": "https://x", "price_eur": "45", "pack_size_g": "2000", "protein_type": "whey",
            "serving_size_g": "30", "protein_per_serving_g": "24", "kcal_per_serving": "120"}
    row = compute(build_inputs(site, None, "HTTP 403"), REFS, "t")
    assert row.status == "ok" and row.price_per_g_protein == pytest.approx(45 / 1600, abs=1e-4)
    assert "HTTP 403" in row.notes


def test_shopify_variant_selection():
    data = json.loads((FIX / "shopify_product.js").read_text())
    url = "https://uk.esn.com/products/esn-designer-whey-protein?variant=47947601379643"
    assert shopify.product_json_url(url) == "https://uk.esn.com/products/esn-designer-whey-protein.js"
    assert shopify.product_json_url("https://femfuelz.com/collections/protein/products/whey-protein") == \
        "https://femfuelz.com/products/whey-protein.js"
    facts = shopify.variant_facts(data, shopify.pick_variant(data, url, None))
    assert facts == {"name": "ESN Designer Whey Protein - Vanilla / 2.27kg", "price": 62.99, "pack_size_g": 2270}
    # no variant in URL -> pack size hint
    v = shopify.pick_variant(data, "https://x/products/y", 908)
    assert v["price"] == 2999


# ---------------------------------------------------------------- category pages
from protein_scraper import category


def test_category_links():
    base = "https://www.hpnutrition.ie/all-protein"
    links = category.find_product_links(html("category_listing.html"), base)
    assert links == [
        "https://www.hpnutrition.ie/product-page/per4m-whey-2kg",
        "https://www.hpnutrition.ie/product-page/dymatize-iso-100-2-2kg",
        "https://www.hpnutrition.ie/product/applied-clear-whey-875g/",
        "https://www.hpnutrition.ie/products/naughty-boy-whey",
    ]  # deduped, no bars, no other sites, no cart/login/blog
    assert category.looks_like_category(html("category_listing.html"))
    assert not category.looks_like_category(html("myprotein_whey.html"))


def test_shopify_collection():
    assert category.shopify_collection_json_url("https://x.ie/collections/protein") == \
        "https://x.ie/collections/protein/products.json?limit=250&page=1"
    assert category.shopify_collection_json_url("https://x.ie/collections/protein", 2).endswith("page=2")
    # a filtered collection must be read from the HTML page: the JSON feed ignores filters
    assert category.shopify_collection_json_url("https://x.ie/collections/protein?filter.p.m.custom.type=gid") is None
    assert category.shopify_collection_json_url("https://x.ie/products/whey") is None
    data = {"products": [{"handle": "whey", "title": "Whey 2kg"}, {"handle": "bar", "title": "Protein Bar Box"}]}
    assert category.shopify_collection_products(data, "https://x.ie/collections/protein") == ["https://x.ie/products/whey"]


def test_category_row_end_to_end(tmp_path):
    from protein_scraper.cli import main
    from protein_scraper.fetch import Fetcher
    cache = tmp_path / "cache"
    f = Fetcher(cache)
    cat = "https://www.hpnutrition.ie/all-protein"
    f.cache_path(cat).write_text(html("category_listing.html"), encoding="utf-8")
    f.cache_path("https://www.hpnutrition.ie/product-page/per4m-whey-2kg").write_text(
        html("myprotein_whey.html"), encoding="utf-8")
    sites = tmp_path / "sites.csv"
    sites.write_text("retailer,url,page_type,price_eur\nHP Nutrition,%s,category,1\n" % cat, encoding="utf-8")
    main(["-i", str(sites), "-o", str(tmp_path / "out"), "--cache-dir", str(cache), "--from-cache"])
    import csv
    rows = list(csv.DictReader(open(tmp_path / "out" / "latest.csv", encoding="utf-8-sig")))
    assert len(rows) == 1  # the other three products aren't in the cache: no price, so no row
    ok = [r for r in rows if r["status"] == "ok"]
    assert len(ok) == 1 and ok[0]["retailer"] == "HP Nutrition"
    assert ok[0]["price"] == "28.99"  # the category row's price_eur is NOT applied to every product


def test_next_page():
    assert category.next_page_url(html("category_listing.html"), "https://www.hpnutrition.ie/all-protein") == \
        "https://www.hpnutrition.ie/all-protein?page=2"
    assert category.next_page_url(html("myprotein_whey.html"), "https://x/") is None


def test_idosell_listing():
    base = "https://ostrovit.ie/protein-powder"
    page = html("ostrovit_listing.html")
    assert category.find_product_links(page, base) == [
        "https://ostrovit.ie/product-eng-27148-OstroVit-Hydro-Beef-Protein-700-g.html",
        "https://ostrovit.ie/product-eng-26340-OstroVit-100-Whey-Protein-Isolate-700-g.html",
        "https://ostrovit.ie/product-eng-7471-OstroVit-Micellar-Casein-700-g.html",
    ]
    assert category.next_page_url(page, base) == "https://ostrovit.ie/protein-powder?counter=1"


@pytest.mark.parametrize("name,expected", [
    ("Impact Whey Protein Cookies & Cream 1kg", False),
    ("Whey Protein Isolate 700 g chocolate-wafers", False),
    ("Protein Cookie", True), ("Grenade Protein Bar x12", True), ("Clear Whey Shaker", True),
    ("Whey Protein 330ml RTD", True), ("Whey Sample Sachet 30g", True),
])
def test_not_powder(name, expected):
    assert category.not_powder(name) is expected


def test_snack_with_small_weight_is_not_powder():
    assert category.not_powder("Protein Cookie 75g") is True
    assert category.not_powder("Gold Standard Cookies & Cream 2.27kg") is False


def test_spec_sheet_row_with_per_100g_overrides():
    site = {"retailer": "FDCM", "url": "https://x", "protein_type": "whey", "pack_size_g": "20000",
            "price_eur": "488.40", "serving_size_g": "30", "protein_per_100g": "78", "kcal_per_100g": "401.9",
            "leucine_per_100g_g": "8.1", "comparison_note": "B2B benchmark"}
    row = compute(build_inputs(site, None, "HTTP 403"), REFS, "t")
    assert row.status == "ok", row.missing
    assert row.servings_per_pack == pytest.approx(666.7, abs=0.1)
    assert row.protein_pct == 78 and row.protein_per_serving_g == 23.4
    assert row.kcal_per_serving == 121
    assert row.price_per_g_protein == pytest.approx(488.40 / 15600, abs=1e-4)
    assert row.est_leucine_per_serving_g == 2.43 and row.leucine_source == "label"
    assert row.leucine_ge_2_5g == "no"
    assert "B2B benchmark" in row.notes


def test_serving_override_recomputes_scraped_per_serving_values():
    site = {"retailer": "R", "url": "https://x", "serving_size_g": "50"}
    row = compute(build_inputs(site, html("myprotein_whey.html"), None), REFS, "t")
    assert row.protein_per_serving_g == 38.5 and row.kcal_per_serving == 204  # 77% / 407 kcal per 100g, not 25g values


def test_buy_link_column_and_shopify_variant_link():
    from protein_scraper.metrics import ProductRow
    assert list(ProductRow.__dataclass_fields__)[:4] == ["scraped_at", "retailer", "product_name", "buy_link"]
    data = json.loads((FIX / "shopify_product.js").read_text())
    v = shopify.pick_variant(data, "https://uk.esn.com/products/esn-designer-whey-protein", 908)
    assert shopify.variant_link("https://uk.esn.com/products/esn-designer-whey-protein", v) == \
        "https://uk.esn.com/products/esn-designer-whey-protein?variant=47947601379600"
    already = "https://x/products/y?variant=5"
    assert shopify.variant_link(already, v) == already


def test_html_report(tmp_path):
    from datetime import datetime
    from protein_scraper.report import write_html
    row = compute(build_inputs({"retailer": "R", "url": "https://shop.ie/p/whey?a=1&b=2"},
                               html("myprotein_whey.html"), None), REFS, "t").as_dict()
    row["product_name"] = 'Whey <b>"X"</b>'
    out = tmp_path / "r.html"
    write_html([row], out, datetime(2026, 11, 2, 22, 0))
    page = out.read_text(encoding="utf-8")
    assert 'href="https://shop.ie/p/whey?a=1&amp;b=2"' in page and ">Buy</a>" in page
    assert "<b>" not in page.split("<tbody>")[1]  # product name escaped


# ---------------------------------------------------------------- non-protein filtering / category detection
@pytest.mark.parametrize("name", [
    "Applied Nutrition Essential Protein 1.6kg + Free Multivitamin Tabs + Free Shaker",   # freebies are fine
    "BSN Syntha 6 Protein 2.27kg  + FREE Shaker", "Per4m Whey Protein 900g + Free Shaker",
    "Naughty Boy Advanced Whey Protein 2Kg *Free Shaker*", "Trec Whey 100 - 2kg + Shaker",
    "NXT Nutrition Pure Whey Deluxe 2.1kg + Free 10 Billion 30 Capsules",
    "MyProtein Impact Whey Protein Milkshake 2.2Kg", "Cellucor C4 Hershey Cookies 'N' Cream Whey Protein - 770g",
    "Platinum Hydrowhey Hydrolysed Whey Protein Powder - 1.6kg", "Casein", "Pea Protein Isolate",
    "Naughty Boy Beef Protein Isolate Zero 1.8kg", "Dymatize ISO 100 Hydrolyzed Whey Protein Isolate 2.26kg",
])
def test_protein_products_kept(name):
    assert category.is_protein_product(name), name


@pytest.mark.parametrize("name", [
    "Applied Nutrition Critical Whey 2kg + Clear Beef Protein + Shaker",    # two products
    "Applied Nutrition Whey Isolate 1.8kg + Amino Fuel + Shaker", "MyProtein Origin Whey Protein + Creatine 1.2Kg",
    "MyProtein Clear Whey + Collagen 500g", "Optimum Nutrition Protein Shake 12 x 500ml",
    "Optimum Nutrition Protein Water - 12 x 350ml", "Grenade Protein Bar x12", "Myprotein Advent Calendar 2026",
    "Applied Nutrition Protein Cookie Dough - 400g", "USN Diet Fuel High Protein Meal Replacement 2kg",
    "TNT Nuclear Mass 5.45kg - Chocolate", "Beef Mass Gain 3.15kg", "Serious Mass Weight Gainer Protein Powder",
    "EAA 360g - Apple Drops", "Micronised Creatine 300g", "Glutamine Tablets - 200 tabs", "BCAAs - 200 tablets",
    "Cream of Rice 2kg - Chocolate Cream", "Vitamin D3 & K2 - 30 tablets", "Ashwagandha - 30 capsules",
    "Omega 3 - 60 capsules", "Iron & B12 - 30 tablets", "Collagen Peptides", "Electrolyte Powder",
    "GHOST® CORE LOGO TEE | BLACK - S", "GHOST® TWO-TONE BASEBALL HAT", "Gold Standard 100% Whey Protein Powder Sachets",
    "Magnesium Bisglycinate Tablets", "Gourmet Vegan Bar", "Vegan Protein Brownie", "Liquid Egg Whites 1 Kg",
])
def test_non_protein_products_dropped(name):
    assert not category.is_protein_product(name), name


def test_unknown_name_needs_protein_percentage():
    assert not category.is_protein_product("GHOST LEGEND V5 | BLUE RASPBERRY")
    assert not category.is_protein_product("Reflex One Stop Xtreme 2.03kg", 30)
    assert category.is_protein_product("Elite 100 2kg", 78)  # no keyword, but 78% protein


OPENCART = """<html><body>
<ul class="menu"><li><a href="/P-R/P/Paco-Rabanne">Paco Rabanne</a></li><li><a href="/P-R/P/Powerade">Powerade</a></li>
 <li><a href="/P-R/P/PhD-Nutrition">PhD Nutrition</a></li><li><a href="/Energy-Drinks">Energy Drinks</a></li></ul>
<div class="product-grid">
 <div class="product-layout"><div class="product-thumb"><div class="image"><a class="product-img" href="https://www.hpnutrition.ie/Biotech-USA-100-Whey-Protein-2kg"><img alt="BioTech Whey"></a></div>
  <div class="caption"><div class="name"><a href="https://www.hpnutrition.ie/Biotech-USA-100-Whey-Protein-2kg">BioTech USA 100% PURE Whey 2kg </a></div><div class="price"><span>€57.90</span></div></div></div></div>
 <div class="product-layout"><div class="product-thumb"><div class="caption"><div class="name"><a href="https://www.hpnutrition.ie/Trec-Protein-100">Trec Protein 100 - 2kg + Free Trec Shaker</a></div></div></div></div>
 <div class="product-layout"><div class="product-thumb"><div class="caption"><div class="name"><a href="https://www.hpnutrition.ie/ON-Shake-12">Optimum Nutrition Protein Shake 12 x 500ml</a></div></div></div></div>
 <div class="product-layout"><div class="product-thumb"><div class="caption"><div class="name"><a href="https://www.hpnutrition.ie/Myprotein-Advent">Myprotein Advent Calendar 2026</a></div></div></div></div>
</div>
<ul class="pagination"><li><a href="https://www.hpnutrition.ie/all-protein?page=2">&gt;</a></li></ul>
</body></html>"""


def test_opencart_cards_ignore_menu_links():
    base = "https://www.hpnutrition.ie/all-protein"
    assert category.find_product_links(OPENCART, base) == [
        "https://www.hpnutrition.ie/Biotech-USA-100-Whey-Protein-2kg",
        "https://www.hpnutrition.ie/Trec-Protein-100",
    ]
    assert category.next_page_url(OPENCART, base) == "https://www.hpnutrition.ie/all-protein?page=2"


def test_brand_menu_paths_are_not_product_urls():
    assert not category.url_looks_like_product("https://www.hpnutrition.ie/P-R/P/Paco-Rabanne")
    assert category.url_looks_like_product("https://www.myprotein.ie/p/sports-nutrition/impact-whey/10530943/")
    assert category.url_looks_like_product("https://insidenutrition.com/p/whey-protein-powder-2kg/in4007")
    assert category.url_looks_like_product("https://www.bulk.com/eu/products/pure-whey-protein/bpb-wpc8-0000")
    assert category.url_looks_like_product("https://www.zumub.com/EN/protein-whey-protein-c-213_65_97/x-p-10326")


PRODUCT_WITH_RELATED = """<html><head><meta property="og:type" content="product"><title>Whey</title></head><body>
<h1>Whey 2kg</h1><div class="grid">
<a href="/products/a-whey">Whey A</a><a href="/products/b-creatine">Creatine</a><a href="/products/c-tee">Tee</a>
<a href="/products/d-bar">Bar</a></div></body></html>"""


def test_product_page_with_related_products_is_not_a_category():
    from protein_scraper.cli import is_category_page
    url = "https://shop.ie/products/whey-2kg"
    assert not is_category_page({}, url, PRODUCT_WITH_RELATED)                 # URL is a product page
    assert not is_category_page({}, "https://shop.ie/whey", PRODUCT_WITH_RELATED)  # og:type=product
    assert is_category_page({"page_type": "category"}, url, PRODUCT_WITH_RELATED)  # explicit wins
    assert not is_category_page({"page_type": "product"}, "https://shop.ie/collections/x", OPENCART)
    assert is_category_page({}, "https://www.hpnutrition.ie/all-protein", OPENCART)


def test_empty_cart_zero_is_not_a_price():
    page = "<html><body><h1>Whey</h1><a>0 item(s) - €0.00</a><p>€31.50</p></body></html>"
    assert parse_page(page).price_eur == 31.50
    assert parse_page("<html><body><h1>X</h1><a>0 item(s) - €0.00</a></body></html>").price_eur is None


# ---------------------------------------------------------------- quality grade + report filters
from protein_scraper.metrics import quality_grade, quality_score


@pytest.mark.parametrize("diaas,leucine,score,grade", [
    (1.09, 2.6, 4, "A"), (1.00, 2.5, 4, "A"),            # boundaries are inclusive
    (0.97, 2.6, 3, "B"), (1.09, 2.2, 3, "B"),
    (0.97, 2.2, 2, "C"), (0.75, 2.0, 2, "C"), (1.18, 1.9, 2, "C"),
    (0.6, 2.2, 1, "D"), (0.97, 1.5, 1, "D"), (0.6, 1.0, 0, "D"), (0.74, 1.99, 0, "D"),
])
def test_quality_grade(diaas, leucine, score, grade):
    assert quality_score(diaas, leucine) == score and quality_grade(diaas, leucine) == grade


def test_no_grade_without_inputs():
    assert quality_grade(None, 2.6) is None and quality_grade(0.97, None) is None


def test_grade_in_computed_rows():
    iso = compute(build_inputs({"retailer": "R", "url": "https://x"}, html("supervalu_clear.html"), None), REFS, "t")
    assert (iso.quality_score, iso.quality_grade) == (4, "A")          # DIAAS 1.09, leucine 2.6 g from the label
    whey = compute(build_inputs({"retailer": "R", "url": "https://x"}, html("myprotein_whey.html"), None), REFS, "t")
    assert (whey.quality_score, whey.quality_grade) == (2, "C")        # DIAAS 0.97 (1) + leucine 2.0 g (1)
    nothing = compute(build_inputs({"retailer": "R", "url": "https://x", "price_eur": "20"}, None, "x"), REFS, "t")
    assert nothing.quality_grade is None


def test_html_has_type_and_grade_filters(tmp_path):
    from datetime import datetime
    from protein_scraper.report import write_html
    mk = lambda t, g, s: {"retailer": "R", "product_name": f"P {t}", "protein_type": t, "quality_grade": g,
                          "quality_score": s, "buy_link": "https://x", "diaas_confidence": "medium"}
    rows = [mk("whey", "B", 3), mk("whey", "C", 2), mk("whey_isolate", "A", 4), mk("pea", "D", 1), mk("", None, None)]
    out = tmp_path / "r.html"
    write_html(rows, out, datetime(2026, 11, 2))
    page = out.read_text(encoding="utf-8")
    assert '<option value="whey">Whey (2)</option>' in page
    assert '<option value="whey_isolate">Whey isolate (1)</option>' in page
    assert '<option value="unknown">Unknown (1)</option>' in page
    assert "casein" not in page.split("<tbody>")[0]                  # only types that occur are offered
    assert '<option value="none">Not graded (1)</option>' in page
    flat = page.split('id="at"')[1]
    assert flat.count('data-type="whey"') == 2 and 'data-grade="A"' in flat       # the all-products table keeps every row
    assert 'class="g gA"' in page and "How to read this page" in page


def test_from_cache_labels_data_with_as_of_time(tmp_path):
    import csv
    from protein_scraper.cli import main
    from protein_scraper.fetch import Fetcher
    f = Fetcher(tmp_path / "cache")
    f.cache_path("https://www.myprotein.ie/p/a").write_text(html("myprotein_whey.html"), encoding="utf-8")
    sites = tmp_path / "sites.csv"
    sites.write_text("retailer,url,page_type\nMyprotein,https://www.myprotein.ie/p/a,product\n", encoding="utf-8")
    main(["-i", str(sites), "-o", str(tmp_path / "out"), "--cache-dir", str(tmp_path / "cache"), "--from-cache",
          "--as-of", "2026-11-02T22:06:40"])
    row = list(csv.DictReader(open(tmp_path / "out" / "latest.csv", encoding="utf-8-sig")))[0]
    assert row["scraped_at"] == "2026-11-02T22:06:40"
    assert (tmp_path / "out" / "protein_prices_2026-11-02.csv").exists()
    assert "Scraped 02 Nov 2026 22:06" in (tmp_path / "out" / "latest.html").read_text(encoding="utf-8")


def test_product_name_override():
    site = {"retailer": "R", "url": "https://x", "product_name": "My own name"}
    assert build_inputs(site, html("myprotein_whey.html"), None).name == "My own name"
    assert build_inputs(site, None, "HTTP 403").name == "My own name"


def test_low_protein_percentage_and_gainers_dropped():
    assert not category.is_protein_product("PowerBar Recovery Max Protein 1.1kg", 23)
    assert not category.is_protein_product("Scitec Jumbo 3.52kg", 53)
    assert not category.is_protein_product("Some Protein Blend 2kg", 35)
    assert category.is_protein_product("BSN Syntha 6 Protein 2.27kg", 48)
    assert category.is_protein_product("OstroVit Protein Shake 700 g", 41)
    assert category.is_protein_product("Per4m Whey Protein 900g", None)  # unknown percentage: judged on the name


def test_whey_name_beats_a_misread_percentage_and_pancakes_go():
    assert category.is_protein_product("OstroVit Clear Whey Isolate 400 g", 34)   # percentage was misread
    assert category.is_protein_product("Impact Whey Protein", 22)
    assert not category.is_protein_product("Scitec Protein Pancake 1.03kg", 35)
    assert not category.is_protein_product("Per4m Protein Pancake 1.2kg")


def test_double_encoded_entities_in_names():
    page = '<html><head><meta property="og:title" content="RuleOne R1 Whey Isolate &amp;amp; Hydrolysate 2.3kg"></head><body><h1>x</h1></body></html>'
    assert parse_page(page).name == "RuleOne R1 Whey Isolate & Hydrolysate 2.3kg"


# ---------------------------------------------------------------- real-page problems: columns, sizes, live pack
from protein_scraper.parse import find_live_pack, find_protein, find_variants


def test_three_column_nutrition_table_ostrovit():
    # "per serving | % daily intake | per 100 g": the old code read 25 and 50 and called 50 the per-100 g figure
    assert find_protein("Nutritional values Per serving % RI* Per 100 g Energy 552 kJ Protein 25 g 50 g 83 g Salt 0.24 g") == (83, 25)
    assert find_protein("Nutritional values Per serving % RI* Per 100 g Protein 26 g 52% 85 g Salt 0.44 g") == (85, 26)
    assert find_protein("Nutrition Per 100g Per serving Protein 77 g 19 g") == (77, 19)  # the ordinary layout still works


BULK = """<html><head><script type="application/ld+json">{"@context":"https://schema.org","@type":"Product","name":"Pure Whey Protein",
"offers":[{"@type":"Offer","sku":"BPB-PWPC-CHOC-0450","price":17.99,"priceCurrency":"EUR"},
{"@type":"Offer","sku":"BPB-PWPC-CHOC-0900","price":29.99,"priceCurrency":"EUR"},
{"@type":"Offer","sku":"BPB-PWPC-STRA-0900","price":30.49,"priceCurrency":"EUR"},
{"@type":"Offer","sku":"BPB-PWPC-CHOC-2000","price":64.99,"priceCurrency":"EUR"}]}</script></head><body><h1>Pure Whey Protein</h1></body></html>"""

ZUMUB = """<html><head><script type="application/ld+json">[{"@type":"ProductGroup","name":"100% Whey Concentrate","hasVariant":[
{"@type":"Product","name":"100% Whey Concentrate 30g","offers":{"@type":"Offer","price":"1.29","priceCurrency":"EUR"}},
{"@type":"Product","name":"100% Whey Concentrate 500 g","offers":{"@type":"Offer","price":"26.99","priceCurrency":"EUR"}},
{"@type":"Product","name":"100% Whey Concentrate 1kg","offers":{"@type":"Offer","price":"52.99","priceCurrency":"EUR"}},
{"@type":"Product","name":"100% Whey Concentrate 4 kg (2x 2kg)","offers":{"@type":"Offer","price":"197.99","priceCurrency":"EUR"}}]},
{"@type":"Product","name":"Casein Bar Box","offers":{"@type":"Offer","price":"9.99","priceCurrency":"EUR"}}]</script></head><body></body></html>"""


def test_variants_from_sku_grams_and_names():
    from protein_scraper.parse import jsonld_products
    from bs4 import BeautifulSoup
    assert find_variants(jsonld_products(BeautifulSoup(BULK, "lxml"))) == [
        (450, 17.99, "EUR"), (900, 29.99, "EUR"), (2000, 64.99, "EUR")]  # flavours collapse to the cheapest
    # Zumub: the 30 g sachet is not a pack size, and an unrelated product on the page is ignored
    assert find_variants(jsonld_products(BeautifulSoup(ZUMUB, "lxml"))) == [
        (500, 26.99, "EUR"), (1000, 52.99, "EUR"), (4000, 197.99, "EUR")]


def test_page_with_several_sizes_gives_one_row_per_size(tmp_path):
    import csv
    from protein_scraper.cli import main
    from protein_scraper.fetch import Fetcher
    f = Fetcher(tmp_path / "cache")
    f.cache_path("https://www.bulk.com/eu/products/pure-whey-protein/x").write_text(BULK, encoding="utf-8")
    sites = tmp_path / "sites.csv"
    sites.write_text("retailer,url,page_type\nBulk EU,https://www.bulk.com/eu/products/pure-whey-protein/x,product\n", encoding="utf-8")
    main(["-i", str(sites), "-o", str(tmp_path / "out"), "--cache-dir", str(tmp_path / "cache"), "--from-cache", "--as-of", "2026-11-03T06:00:00"])
    rows = list(csv.DictReader(open(tmp_path / "out" / "latest.csv", encoding="utf-8-sig")))
    assert sorted((r["pack_size_g"], r["price"]) for r in rows) == [("2000", "64.99"), ("450", "17.99"), ("900", "29.99")]
    assert {r["product_name"] for r in rows} == {"Pure Whey Protein 450g", "Pure Whey Protein 900g", "Pure Whey Protein 2kg"}


def test_pinned_pack_size_is_not_expanded(tmp_path):
    import csv
    from protein_scraper.cli import main
    from protein_scraper.fetch import Fetcher
    f = Fetcher(tmp_path / "cache")
    f.cache_path("https://www.bulk.com/eu/products/pure-whey-protein/x").write_text(BULK, encoding="utf-8")
    sites = tmp_path / "sites.csv"
    sites.write_text("retailer,url,page_type,pack_size_g,price_eur\nBulk EU,https://www.bulk.com/eu/products/pure-whey-protein/x,product,900,29.99\n", encoding="utf-8")
    main(["-i", str(sites), "-o", str(tmp_path / "out"), "--cache-dir", str(tmp_path / "cache"), "--from-cache", "--as-of", "2026-11-03T06:00:00"])
    assert len(list(csv.DictReader(open(tmp_path / "out" / "latest.csv", encoding="utf-8-sig")))) == 1


def test_protein_works_live_pack():
    t = ("Whey Protein 360 20 shakes 600g €0.97 each 40 shakes 1.2kg €0.81 each 80 shakes 2.4kg €0.76 each "
         "160 shakes 4.8kg €0.72 each Live Price €19.49 done Free delivery")
    assert find_live_pack(t) == 600
    assert find_live_pack(t.replace("Live Price €19.49", "Live Price €60.40")) == 2400
    assert find_live_pack("no packs here") is None


def test_colostrum_and_collagen_rows_dropped():
    assert not category.is_protein_product("Colostrum Powder 30% IgG", 60)
    assert not category.is_protein_product("Colostrum")


def test_size_in_name_and_link_dedupe():
    from protein_scraper.cli import link_key, named_with_size
    assert named_with_size("Pure Whey Protein", 450) == "Pure Whey Protein 450g"
    assert named_with_size("Pure Whey Protein", 2500) == "Pure Whey Protein 2.5kg"
    assert named_with_size("Vegan Protein 500g", 500) == "Vegan Protein 500g"
    assert named_with_size("100% Whey 2kg", 2000) == "100% Whey 2kg"
    assert named_with_size("100% Whey 2kg", 4000) == "100% Whey 4kg"  # a different size replaces the one in the name
    assert link_key("https://www.bulk.com/ie/products/x/bpb-cwhe?o=MTc5") == link_key("https://www.bulk.com/ie/products/x/bpb-cwhe")
    assert link_key("https://x.ie/products/y?variant=1") != link_key("https://x.ie/products/y?variant=2")


def test_bundle_builder_page_is_not_a_size_ladder():
    from protein_scraper.parse import jsonld_products
    from bs4 import BeautifulSoup
    import json
    nodes = [{"@type": "Product", "name": "Impact Whey Protein", "offers": {"price": 20, "priceCurrency": "EUR"}}] + [
        {"@type": "Product", "name": f"Impact Whey Protein {1000 + 90 * i}g", "offers": {"price": 20 + i, "priceCurrency": "EUR"}}
        for i in range(12)]
    page = '<script type="application/ld+json">' + json.dumps(nodes) + "</script>"
    assert find_variants(jsonld_products(BeautifulSoup(page, "lxml"))) == []


# ---------------------------------------------------------------- grouping
from protein_scraper import group


def R(retailer, name, pack, price, pgp, cur="EUR", **kw):
    return {"retailer": retailer, "product_name": name, "pack_size_g": str(pack), "price": str(price),
            "price_per_g_protein": "" if pgp is None else str(pgp), "currency": cur, **kw}


def test_same_product_across_names_sizes_and_flavours():
    rows = [
        R("HP Nutrition", "Optimum Nutrition Gold Standard 100% Whey 2.02kg", 2020, 56.9, 0.0287),
        R("HP Nutrition", "Optimum Nutrition Gold Standard 100% Whey 450g", 450, 28.9, 0.0800),
        R("Optimum Nutrition", "Gold Standard 100% Whey Protein Powder - Banana Cream / 450 g (15 servings)", 450, 28.99, 0.0805),
        R("Optimum Nutrition", "Gold Standard 100% Whey Protein Powder - Chocolate / 450 g (15 servings)", 450, 29.99, 0.0830),
        R("HP Nutrition", "Optimum Nutrition Gold Standard Whey Isolate 930g", 930, 56.9, 0.07),  # isolate: a different product
    ]
    group.annotate(rows)
    ids = [r["product_group_id"] for r in rows]
    assert len(set(ids[:4])) == 1 and ids[4] != ids[0]
    assert rows[0]["product_group"] == "Optimum Nutrition Gold Standard 100% Whey"


def test_unknown_brand_never_merges_across_retailers():
    rows = [R("Zumub", "Casein", 1000, 39.99, 0.05), R("Some Shop", "Casein", 1000, 30, 0.04)]
    group.annotate(rows)
    assert rows[0]["product_group_id"] != rows[1]["product_group_id"]


def test_single_brand_retailer_names_use_the_retailer_as_brand():
    rows = [R("Bulk EU", "Pure Whey Protein 450g", 450, 17.99, 0.056), R("Bulk EU", "Pure Whey Protein 2kg", 2000, 64.99, 0.046)]
    group.annotate(rows)
    assert rows[0]["product_group_id"] == rows[1]["product_group_id"] and rows[0]["product_group"] == "Bulk Pure Whey Protein"


def test_pack_class_merges_near_equal_sizes_and_flags_best_size():
    rows = [R("HP Nutrition", "Dymatize ISO 100 Whey Isolate 2.26kg", 2260, 128.9, 0.0687),
            R("MyCore Supplements", "Dymatize ISO 100 Whey Isolate 2.27Kg", 2270, 129.99, 0.0710),
            R("HP Nutrition", "Dymatize ISO 100 Whey Isolate 932g", 932, 56.9, 0.0800)]
    group.annotate(rows)
    assert rows[0]["pack_class_g"] == rows[1]["pack_class_g"] == 2260 and rows[2]["pack_class_g"] == 932
    assert [r["best_size"] for r in rows] == ["yes", "", ""]          # HP: the 2.26 kg is the best-value size
    assert [r["cheapest_for_pack"] for r in rows] == ["yes", "", ""]  # same pack at 2 retailers: HP is cheaper
    assert rows[1]["same_pack_elsewhere"] == "HP Nutrition EUR128.90"
    assert rows[0]["same_pack_elsewhere"] == "MyCore Supplements EUR129.99"


def test_only_euro_prices_are_compared_and_nothing_is_dropped():
    rows = [R("HP Nutrition", "Applied Nutrition Critical Whey 825g", 825, 36.9, 0.0500),
            R("Some UK Shop", "Applied Nutrition Critical Whey 825g", 825, 20, 0.0300, cur="GBP")]
    out = group.annotate(rows)
    assert len(out) == 2 and all(r["cheapest_for_pack"] == "" for r in rows)


def test_flavours_share_their_packs_flags_and_rows_without_size_are_still_grouped():
    rows = [R("HP Nutrition", "Applied Nutrition Diet Protein Chocolate 450g", 450, 16.9, 0.0430),
            R("Holland & Barrett IE", "Applied Nutrition Diet Protein Vanilla 450g", 450, 18, 0.0460),
            R("Holland & Barrett IE", "Applied Nutrition Diet Protein Salted Caramel 450g", 450, 18, 0.0460),
            R("Holland & Barrett IE", "Applied Nutrition Diet Protein", "", 18, None)]
    group.annotate(rows)
    assert len({r["product_group_id"] for r in rows}) == 1
    assert [r["cheapest_for_pack"] for r in rows[:3]] == ["yes", "", ""]
    assert rows[3]["pack_class_g"] == ""


def _grouped_page(tmp_path):
    from datetime import datetime
    from protein_scraper.report import write_html
    rows = [
        R("HP Nutrition", "Optimum Nutrition Gold Standard 100% Whey 450g", 450, 28.9, 0.0800, protein_type="whey", quality_grade="B", quality_score="3", buy_link="https://hp/450", cost_per_25g_protein="2.0"),
        R("HP Nutrition", "Optimum Nutrition Gold Standard 100% Whey 2.02kg", 2020, 56.9, 0.0287, protein_type="whey", quality_grade="B", quality_score="3", buy_link="https://hp/2020"),
        R("Optimum Nutrition", "Gold Standard 100% Whey Protein Powder - Banana / 450 g", 450, 28.99, 0.0805, protein_type="whey", quality_grade="B", quality_score="3", buy_link="https://on/b"),
        R("Optimum Nutrition", "Gold Standard 100% Whey Protein Powder - Choc / 450 g", 450, 29.99, 0.0830, protein_type="whey", quality_grade="B", quality_score="3", buy_link="https://on/c"),
        R("HP Nutrition", "Per4m Whey Isolate 900g", 900, 31.9, 0.0412, protein_type="whey_isolate", quality_grade="A", quality_score="4", buy_link="https://hp/p4m"),
    ]
    group.annotate(rows)
    out = tmp_path / "g.html"
    write_html(rows, out, datetime(2026, 11, 3))
    return out.read_text(encoding="utf-8"), rows


def test_grouped_view_has_one_line_per_product_per_retailer(tmp_path):
    page, rows = _grouped_page(tmp_path)
    grouped = page.split('id="gt"')[1].split('id="at"')[0]
    assert grouped.count('<tbody class="grp"') == 3         # HP ON-whey (2 sizes), ON site (2 flavours), HP Per4m
    assert grouped.count('<tr class="parent"') == 3 and grouped.count('<tr class="detail"') == 3
    assert grouped.count('data-type="whey"') == 2 and grouped.count('data-type="whey_isolate"') == 1
    assert "2 sizes · 2 listings" in grouped and "1 size · 2 listings" in grouped
    assert "Optimum Nutrition Gold Standard 100% Whey" in grouped


def test_grouped_view_shows_best_size_cheapest_badge_and_other_retailers(tmp_path):
    page, rows = _grouped_page(tmp_path)
    grouped = page.split('id="gt"')[1].split('id="at"')[0]
    assert "★ best-value size" in grouped                    # HP's 2.02 kg beats its 450 g
    assert grouped.count("★ cheapest for this pack") >= 1    # HP is cheapest for the 450 g pack against ON's own site
    assert "also Optimum Nutrition €28.99" in grouped.replace("EUR", "€") or "also Optimum Nutrition" in grouped
    hp = grouped.split('<tbody class="grp"')[1]              # the first line is HP's whey: its Buy goes to the best-value size
    assert 'href="https://hp/2020"' in hp.split("<tr class=\"detail\"")[0]


def test_both_views_have_the_toggle_and_filters(tmp_path):
    page, _ = _grouped_page(tmp_path)
    for needle in ('id="vg"', 'id="va"', 'id="ft"', 'id="fg"', 'id="xa"', "Expand all", 'id="at" hidden'):
        assert needle in page
