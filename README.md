# Protein price scraper (Ireland)

Scrapes protein powder product pages listed in `sites.csv` and writes a comparison CSV with cost per serving,
price per gram of protein, protein %, calories, protein type, estimated leucine and estimated DIAAS.

## Setup (Windows)

```powershell
cd C:\Users\darra\projects\protein
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt

# Optional, for sites that block plain HTTP requests or render with JavaScript:
pip install playwright
playwright install chromium
```

## Run

```powershell
python scrape.py                    # scrape everything enabled in sites.csv
python scrape.py --from-cache       # re-parse the pages saved last time, no downloading
python scrape.py -i other.csv -v    # different input file, verbose logging
```

Output goes to `output\latest.csv` (plus a dated copy `output\protein_prices_YYYY-MM-DD.csv`) and
`output\latest.html`, sorted cheapest price-per-gram-of-protein first. Double-click the HTML file to open it in
your browser. It opens on the **Grouped** view: one line per product per retailer, with sizes and flavours folded in
(click a line, or "Expand all", to see every size with its own price and Buy button). **All products** lists every
scraped row. In both views the **Type** and **Grade** dropdowns filter (tick as many as you like in each; nothing ticked means all; the two combine, and Reset clears them), columns
sort, and each product has a **Buy** button.

In the grouped view the line's figures are for its **best-value size** (lowest price per gram of protein), a
`★ best-value size` badge marks it inside the line, and `★ cheapest` marks the retailer with the lowest price per
gram of protein when several retailers sell the same pack (sizes within 3% count as the same pack, euro prices
only), with the other retailers' prices alongside. Lines are sorted best value first; the retailers of one product sit together, cheapest first (a retailer whose page gave
no protein figure is ranked using the same product's figure elsewhere). Nothing is removed: grouping only folds rows together. "Cheapest" and "best-value size" are decided on price per
gram of the pack, which orders the same product exactly as price per gram of protein would, so they work even when a
page gives no protein figure.

**Filling gaps.** Listings of the same product share facts. If one listing lacks a serving size, protein %, calories or
protein type, they are filled in from the product's other listings (any retailer, flavour or size), so it gets a price
per gram of protein, a leucine estimate and a grade. Where listings disagree, the brand's own shop wins (Optimum
Nutrition's site for Optimum Nutrition products); otherwise the most common value is used. Only gaps are filled: a figure
a listing states itself is never overwritten, and every filled row says so in its `notes` column. When a shop shows its
nutrition table as an image, two things on the page are used instead: a claim such as "24g of protein per serving", and
the servings count in the name ("1.82 kg (55 servings)" gives a 33 g serving, noted as worked out). These are close,
not exact: check the pack label for anything you will rely on.

**How products are matched.** Brand plus product line, ignoring size, flavour, freebies, and marketing words such as
"Gold Standard", "100%", "Pure" and "Blend" (so HP's "Optimum Nutrition Casein Protein" is Optimum Nutrition's "Gold
Standard 100% Casein Protein Powder"). Different products stay apart: "Impact Whey" and "Impact Whey Isolate" are not
merged. When two listings are the same product but named too differently for a rule to tell, add a line to
`data\product_aliases.csv` (retailer is optional; `contains` is text the product name contains; every listing given the
same `product_group` becomes one product), then run the scraper again, or re-run on the saved pages with
`python scrape.py --from-cache`.
In the CSV the same link is the `buy_link` column, right after the product name. Every downloaded page is saved in `cache\` so you can fix parsing without
hitting the sites again.

Run the tests with `python -m pytest`.

## Input: `sites.csv`

Only `url` is required. Everything else is optional; **any value you fill in overrides what was scraped**, which
is how you fix a product the scraper gets wrong or can't reach.

| column | meaning |
|---|---|
| `enabled` | `no` skips the row |
| `retailer` | label for the output |
| `product_name` | optional: use this name instead of the scraped one (handy when a page can't be read) |
| `url` | a product page, or a category page such as `https://www.hpnutrition.ie/all-protein` (see below) |
| `protein_type` | `whey`, `whey_isolate`, `casein`, `beef`, `soy`, `pea` (also `milk`, `egg`, `rice`, `plant_blend`, `blend`, `collagen`) |
| `pack_size_g` | pack weight in grams. Also used to pick the right size when a page has several |
| `price_eur` | price override |
| `serving_size_g`, `protein_per_serving_g`, `kcal_per_serving` | label values override |
| `protein_per_100g`, `kcal_per_100g`, `leucine_per_100g_g` | per-100g figures, e.g. from a supplier spec sheet. Leucine is converted to your serving size |
| `comparison_note` | text copied into the output `notes` column (use it to flag benchmark rows) |
| `page_type` | `category` to scrape every product linked from the page, `product` to force single-product mode. Blank = detect automatically |
| `max_products` | cap for category pages (default 60) |
| `fetch_method` | `browser` to use headless Chrome (Playwright) instead of a plain request |
| `notes` | free text, not used |

### Category pages

A category row ("All protein", a Shopify `/collections/...` page) expands into one output row per product.
Set `page_type` to `category` for these rows (and `product` for single products; the scraper won't guess
for rows you've labelled).

* **Finding products:** the scraper reads the product cards in the listing grid, so menus, brand lists and footers
  are ignored. Shopify collections without a filter are read in one go from `/collections/<name>/products.json`;
  a collection link with a filter (`?filter...`) is read from the page itself so the filter is respected.
  "Next" / "Show more" links are followed, up to 10 listing pages. `max_products` (default 60) caps the number of
  products per category; the biggest listings (HP Nutrition, Zumub) are set to 200.
* **What gets dropped** (the log says how many): bars, cookies and brownies, ready-to-drink shakes, protein water,
  shakers, samples and sachets, bundles, vitamins and minerals, creatine, amino acids/BCAA/EAA, pre-workout,
  electrolytes, mass gainers, meal replacements, "all in one" mixes, oats and cream of rice, collagen products,
  apparel and gifts. Products with no price are dropped too, and so are products that show no sign of
  being protein (no protein word in the name and under 50% protein once scraped).
* **Offers vs bundles:** "Whey 2kg + Free Shaker" is one product with a gift. So is an offer title where the weight is on
  the main product and the extras have none ("Critical Whey 2kg + Clear Beef Protein + Shaker"): it is kept, and the
  row's `notes` say the price may include the extras. A real combined product, where the weight comes after the plus
  ("Origin Whey + Creatine 1.2kg") or both parts are weighed ("Whey 1kg + Creatine 300g"), is dropped, because its price
  per gram of protein would be meaningless. When a page title rounds the size ("2kg") but the URL says `...-227kg`,
  the pack size is taken from the URL (2.27 kg) and noted.
* Only `retailer`, `protein_type` and `fetch_method` from a category row apply to its products. Price and nutrition
  overrides don't, since they'd be wrong for most products. To correct or force one product, add it as its own row.
* A product that appears in more than one row is only output once.
* **Pack sizes:** when a product page lists several pack sizes (Bulk, Zumub), each size becomes its own row with its
  own price: sizes are read from the page's structured data (a size in the variant name, or the grams at the end
  of a Bulk SKU). Sample/sachet sizes under 100 g are ignored, and a page listing more than 10 "sizes" (a bundle
  builder, like Myprotein's) is treated as unreadable rather than guessed. A `pack_size_g` or `price_eur` you type
  into `sites.csv` pins the row to one size. The Protein Works shows its live price beside a shake-count table; the
  pack that matches is used.
* **Protein %:** three-column nutrition tables ("per serving | % of daily intake | per 100 g", used by OstroVit)
  are read correctly.
* If a product you want is being dropped, add its page as its own `product` row: explicit rows are never filtered.

## Output columns

| column | how it's worked out |
|---|---|
| `buy_link` | product page URL. On Shopify stores it includes `?variant=` so it opens on the exact size/flavour priced |
| `product_group` | the product with size, flavour and freebies removed, e.g. `Optimum Nutrition Gold Standard 100% Whey`. The same product at different retailers, sizes or flavours shares it (`product_group_id` is its slug) |
| `pack_class_g` | pack size, with sizes within 3% treated as one pack |
| `best_size` | `yes` on the best-value size where a retailer sells 2+ sizes |
| `cheapest_for_pack` | `yes` on the cheapest retailer for that product and pack when 2+ retailers sell it (euro prices only) |
| `same_pack_elsewhere` | the other retailers' price for that pack |
| `price`, `currency` | pack price (Shopify JSON → schema.org data → meta tags → page text). Non-EUR rows are flagged and sorted last |
| `price_per_kg` | price ÷ pack weight |
| `servings_per_pack` | pack ÷ serving size |
| `protein_pct` | protein per 100 g of powder (or protein per serving ÷ serving size) |
| `cost_per_serving` | price ÷ servings |
| `price_per_g_protein` | price ÷ (pack weight × protein %) |
| `cost_per_25g_protein` | the same, scaled to 25 g of protein, so different scoop sizes compare fairly |
| `est_leucine_per_serving_g` | from the label if the page states it, otherwise protein per serving × typical leucine % for the protein type (`leucine_source` says which) |
| `leucine_ge_2_5g` | `yes` if the leucine figure is at least 2.5 g |
| `est_diaas`, `diaas_confidence` | typical DIAAS for the protein type |
| `quality_score`, `quality_grade` | 0-4 points and an A-D grade from DIAAS and leucine (see below). Blank when there is no protein-per-serving figure to work leucine out from |
| `status` | `ok`, `partial` (price found but something missing) or `error` |
| `missing`, `notes` | what couldn't be found, and anything worth checking |

### Quality grade

Each product gets up to 2 points for DIAAS and up to 2 for leucine per serving, so both count equally:

| points | DIAAS (FAO bands) | leucine per serving |
|---|---|---|
| 2 | 1.00 or more ("excellent") | 2.5 g or more |
| 1 | 0.75 - 0.99 ("good") | 2.0 - 2.49 g |
| 0 | below 0.75 | below 2.0 g |

Total 4 = **A**, 3 = **B**, 2 = **C**, 0-1 = **D**. The grade uses the leucine figure shown in the CSV. In the HTML a
dashed badge means the grade is provisional (protein type unknown, or low-confidence DIAAS such as beef). The grade
says nothing about price. The thresholds are constants at the top of `protein_scraper/metrics.py`.

Leucine and DIAAS values live in `data/protein_reference.csv` so you can edit them. They are literature
averages per protein type, not product measurements. Beef protein isolate is low-confidence: these powders are
mostly hydrolysed collagen, so their real leucine and DIAAS are well below muscle meat.

## Data checks (sanity.py)

Every product is checked before it is written, and anything repaired or dropped is explained in the `notes` column:

- **Currency**: prices in another currency are converted to EUR using `data/fx_rates.csv` (`currency,eur_per_unit,as_of,note`; edit the GBP rate when it drifts, or pass `--fx other.csv`). Shipping and import charges are not included.
- **Multi-packs**: "450g 2 Pack" is priced and sized as 900 g.
- **Protein %** outside the believable range for the protein type is dropped; a per-serving figure that disagrees with the protein % is recalculated from it.
- **Calories**: kJ mistaken for kcal is converted; implausible kcal per g is dropped.
- **Label leucine** far from the type's usual share of protein is ignored and estimated instead.
- **Out of stock**: sold-out sizes and listings stay in the list (`in_stock` column: `yes` / `no`; a page that doesn't state availability counts as `yes`). They are greyed and tagged "Out of stock" in the HTML, and the **Stock** filter (In stock / Out of stock, tick one or both) controls what shows. The page opens with **In stock** ticked; untick it to see sold-out items too, and Reset goes back to that default. A sold-out listing never counts as the cheapest, a best-value size, or another retailer's price to beat, and a product line's headline figures come from what can be bought. A sold-out flavour doesn't hide a size that another flavour has in stock. Sources: JSON-LD availability and Shopify `available`.
- **Near-identical sizes** at one price (Myprotein lists 2.7 / 2.52 / 2.34 kg at the same price) are folded to one.
- **Flavours** of one product at the same shop, pack size and price become one row ("N flavour listings at this price"). A flavour at a different price keeps its own row.
- A flavour priced under 60% of its siblings (same shop and pack) is kept but flagged.

## When a site doesn't work

* **HTTP 403 / empty results**: bigger shops (Myprotein, Holland & Barrett, Bulk) often block scripts.
  Set `fetch_method` to `browser` for that row.
* **Wrong size or flavour price**: put the pack size in `pack_size_g`, or use a URL that selects the variant
  (`?variant=...` works on Shopify stores).
* **Nutrition not found** (often hidden in images or tabs): fill in `serving_size_g`, `protein_per_serving_g`
  and `kcal_per_serving` once; the price will still update on every run.
* **robots.txt**: the scraper respects it by default. `--ignore-robots` turns that off; check the site's terms first.
* Look at the saved page in `cache\` to see what the scraper actually received.

## Code layout

```
scrape.py                  entry point
protein_scraper/
  fetch.py                 HTTP / Playwright, robots.txt, rate limit (2 s per site), cache
  parse.py                 schema.org JSON-LD, meta tags, nutrition-table regexes
  shopify.py               Shopify /products/<handle>.js variant prices
  category.py              category pages -> product links, pagination, non-protein filter
  classify.py              protein type from name / ingredients
  data/product_aliases.csv  your overrides for products the grouping can't match by name
  group.py                 product groups, pack classes, best size, cheapest retailer for a pack
  report.py                writes output/latest.html (grouped + all-products views, filters, Buy buttons)
  metrics.py               all calculations (pure functions - reuse these for the website)
  cli.py                   reads sites.csv, writes the output CSV
data/protein_reference.csv leucine % and DIAAS per protein type
tests/                     pytest suite with sample pages
```

## Towards a website

`metrics.compute()` has no I/O, so a site can reuse it directly. A simple path:
1. Schedule `python scrape.py` daily (Windows Task Scheduler, or a GitHub Action).
2. Keep the dated CSVs as price history (or load them into SQLite).
3. Serve `output/latest.csv` as a sortable, filterable table: a static page reading the CSV is enough to start;
   move to FastAPI + SQLite when you want price-history charts and search.
