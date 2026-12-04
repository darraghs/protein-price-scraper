"""Static HTML version of the results. No dependencies, opens by double-click. A starting point for the website.

Two views of the same rows, with the same Type and Grade filters:
  Grouped (default)  one line per product per retailer; sizes and flavours folded in, click a line to expand it,
                     with a best-value size and a "cheapest" badge where several retailers sell the same pack
  All products       every scraped row
"""

from __future__ import annotations

import html
from datetime import datetime

from .metrics import DIAAS_EXCELLENT, DIAAS_GOOD, LEUCINE_NEAR_G, LEUCINE_THRESHOLD_G

TYPE_LABELS = {
    "whey": "Whey", "whey_isolate": "Whey isolate", "casein": "Casein", "beef": "Beef", "soy": "Soy", "pea": "Pea",
    "milk": "Milk protein", "egg": "Egg", "rice": "Rice", "plant_blend": "Plant blend", "blend": "Blend / other",
    "collagen": "Collagen",
}
TYPE_ORDER = list(TYPE_LABELS)  # filter menu order: the main types first

COLUMNS = [  # (csv field, header, kind)
    ("retailer", "Retailer", "text"),
    ("product_name", "Product", "text"),
    ("protein_type", "Type", "type"),
    ("quality_grade", "Grade", "grade"),
    ("price", "Price", "money"),
    ("pack_size_g", "Pack (g)", "num"),
    ("price_per_g_protein", "€ / g protein", "money4"),
    ("cost_per_25g_protein", "€ / 25g protein", "money"),
    ("cost_per_serving", "€ / serving", "money"),
    ("protein_per_serving_g", "Protein / serving (g)", "num"),
    ("protein_pct", "Protein %", "num"),
    ("kcal_per_serving", "kcal / serving", "num"),
    ("est_leucine_per_serving_g", "Leucine (g)", "num"),
    ("leucine_ge_2_5g", "≥2.5g leu", "text"),
    ("est_diaas", "DIAAS", "num"),
]
COLUMN_NAME_AT = 1  # index of the Product cell (Buy is inserted after it)
BUY_AT = 2  # Buy button goes right after Product so it is always on screen

CSS = """body{font:14px system-ui,sans-serif;margin:1.5rem;color:#222}h1{font-size:1.3rem;margin:0 0 .3rem}
.sub{color:#666;margin-bottom:.8rem}table{border-collapse:collapse;width:100%}th,td{padding:.4rem .6rem;
border-bottom:1px solid #e3e3e3;text-align:left;white-space:nowrap}th{position:sticky;top:0;background:#f5f5f5;
cursor:pointer}td.n{text-align:right;font-variant-numeric:tabular-nums}td.name{white-space:normal;min-width:16rem}
tr:hover td{background:#fafafa}tr[hidden]{display:none}.yes{color:#0a7d33;font-weight:600}.warn{color:#b26a00}
a.buy{display:inline-block;background:#0b5fff;color:#fff;text-decoration:none;padding:.25rem .7rem;border-radius:4px}
a.buy:hover{background:#0847c4}
.bar{display:flex;gap:1.2rem;align-items:center;flex-wrap:wrap;margin:0 0 .8rem;padding:.6rem .8rem;background:#f7f8fa;
border:1px solid #e3e3e3;border-radius:6px}.bar label{display:flex;gap:.4rem;align-items:center;font-weight:600}
.bar select{font:inherit;padding:.25rem .4rem}
.ms{position:relative}.ms>summary{list-style:none;border:1px solid #b8bec9;background:#fff;border-radius:4px;padding:.25rem .6rem;cursor:pointer;font-weight:400;min-width:7rem}.ms>summary::after{content:' ▾'}.ms[open]>summary{border-color:#0b5fff}.ms .opts{position:absolute;z-index:5;top:100%;left:0;margin-top:2px;background:#fff;border:1px solid #b8bec9;border-radius:6px;box-shadow:0 4px 12px #0002;padding:.3rem;min-width:100%;white-space:nowrap}.ms .opts label{display:flex;gap:.5rem;font-weight:400;padding:.2rem .5rem;cursor:pointer}.ms .opts label:hover{background:#f0f3f9}.bar button{font:inherit;padding:.25rem .6rem;cursor:pointer}#cnt{color:#555}
.g{display:inline-block;min-width:1.7rem;text-align:center;font-weight:700;border-radius:4px;padding:.1rem .4rem;color:#fff}
.gA{background:#1b8a3f}.gB{background:#5aa02c}.gC{background:#d99a00}.gD{background:#c0392b}
.g.lo{background:#fff;border:2px dashed currentColor;padding:0 .3rem}.gA.lo{color:#1b8a3f}.gB.lo{color:#5aa02c}
.gC.lo{color:#b07c00}.gD.lo{color:#c0392b}.na{color:#aaa}
.seg{display:inline-flex;border:1px solid #b8bec9;border-radius:6px;overflow:hidden}.seg button{border:0;background:#fff;padding:.3rem .8rem;cursor:pointer;font:inherit}
.seg button.on{background:#0b5fff;color:#fff}table[hidden]{display:none}
tbody.grp>tr.parent{cursor:pointer}tbody.grp>tr.parent td:first-child{width:1.2rem;color:#888}tbody.grp[hidden]{display:none}
tbody.grp>tr.parent.open td:first-child::before{content:"▾"}tbody.grp>tr.parent:not(.open) td:first-child::before{content:"▸"}
tbody.grp>tr.detail>td{background:#f7f8fa;padding:.4rem .6rem .8rem 2.4rem;white-space:normal}
table.sub td:last-child{white-space:normal;min-width:18rem}table.sub{width:auto;min-width:60%;background:#fff;border:1px solid #e3e3e3}table.sub th{position:static;cursor:default;background:#eef0f4}
.star{display:inline-block;background:#fff3cd;color:#7a5b00;border:1px solid #f0d58a;border-radius:10px;padding:0 .45rem;font-size:.8rem;margin-left:.3rem}
.star.best{background:#e5f4ea;color:#1b6b38;border-color:#b6dcc3}.muted{color:#777;font-size:.85rem}.oos td{color:#999}.oos td a.buy{background:#9aa3b2}.oos-tag{display:inline-block;background:#f3e1e1;color:#9b2c2c;border:1px solid #e3b5b5;border-radius:10px;padding:0 .45rem;font-size:.8rem;margin-left:.3rem}
details{margin:0 0 1rem;color:#444}summary{cursor:pointer;font-weight:600}details p{margin:.4rem 0;max-width:60rem}"""

JS = r"""(function(){
const $=id=>document.getElementById(id);
const ft=$('ft'),fg=$('fg'),fs=$('fs'),cnt=$('cnt'),gt=$('gt'),at=$('at'),bg=$('vg'),ba=$('va'),bx=$('xa');
const gbodies=[...gt.tBodies],arows=[...at.tBodies[0].rows];let view='grouped';
const boxes=m=>[...m.querySelectorAll('input')];
const chosen=m=>new Set(boxes(m).filter(c=>c.checked).map(c=>c.value));
const pass=el=>{const t=chosen(ft),g=chosen(fg),k=chosen(fs);return(!t.size||t.has(el.dataset.type))&&(!g.size||g.has(el.dataset.grade))&&(!k.size||k.has(el.dataset.stock))};
function label(m){const on=boxes(m).filter(c=>c.checked);const sm=m.querySelector('summary');
 sm.textContent=on.length===0?m.dataset.all:on.length<=2?on.map(c=>c.nextElementSibling.textContent).join(', '):on.length+' selected'}
function apply(){let n=0;
 if(view==='grouped'){gbodies.forEach(b=>{const ok=pass(b);b.hidden=!ok;if(ok)n++});
  cnt.textContent='Showing '+n+' of '+gbodies.length+' product lines (click a line for its sizes and flavours)'}
 else{arows.forEach(r=>{const ok=pass(r);r.hidden=!ok;if(ok)n++});cnt.textContent='Showing '+n+' of '+arows.length+' listings'}}
function counts(){const els=view==='grouped'?gbodies:arows,tc={},gc={};
 const sc={};els.forEach(e=>{tc[e.dataset.type]=(tc[e.dataset.type]||0)+1;gc[e.dataset.grade]=(gc[e.dataset.grade]||0)+1;sc[e.dataset.stock]=(sc[e.dataset.stock]||0)+1});
 boxes(fs).forEach(c=>c.parentNode.querySelector('b').textContent=sc[c.value]||0);
 boxes(ft).forEach(c=>c.parentNode.querySelector('b').textContent=tc[c.value]||0);
 boxes(fg).forEach(c=>c.parentNode.querySelector('b').textContent=gc[c.value]||0)}
function setView(v){view=v;counts();gt.hidden=v!=='grouped';at.hidden=v==='grouped';bx.hidden=v!=='grouped';
 bg.classList.toggle('on',v==='grouped');ba.classList.toggle('on',v!=='grouped');apply()}
bg.onclick=()=>setView('grouped');ba.onclick=()=>setView('all');
[ft,fg,fs].forEach(m=>{m.onchange=()=>{label(m);apply()};label(m)});
document.addEventListener('click',e=>[ft,fg,fs].forEach(m=>{if(!m.contains(e.target))m.open=false}));
$('reset').onclick=()=>{[ft,fg,fs].forEach(m=>{boxes(m).forEach(c=>c.checked=c.defaultChecked);label(m)});apply()};
let open=false;bx.onclick=()=>{open=!open;gbodies.forEach(b=>{b.rows[0].classList.toggle('open',open);b.rows[1].hidden=!open});bx.textContent=open?'Collapse all':'Expand all'};
gt.addEventListener('click',e=>{const tr=e.target.closest('tr.parent');if(!tr||e.target.closest('a'))return;
 const d=tr.nextElementSibling;d.hidden=!d.hidden;tr.classList.toggle('open',!d.hidden)});
function sortBy(units,key,i,th){const asc=th.dataset.asc!=='1';th.dataset.asc=asc?'1':'0';
 const par=units[0].parentNode;
 [...units].sort((x,y)=>{const a=key(x,i),c=key(y,i);const an=parseFloat(a),cn=parseFloat(c);
  if(a===''&&c==='')return 0;if(a==='')return 1;if(c==='')return -1;
  const r=(isNaN(an)||isNaN(cn))?a.localeCompare(c):an-cn;return asc?r:-r}).forEach(u=>u.parentNode.appendChild(u))}
gt.tHead.querySelectorAll('th').forEach((th,i)=>th.onclick=()=>sortBy(gbodies,(b,i)=>b.rows[0].cells[i].dataset.v||'',i,th));
at.tHead.querySelectorAll('th').forEach((th,i)=>th.onclick=()=>sortBy(arows,(r,i)=>r.cells[i].dataset.v||'',i,th));
setView('grouped')})();"""


def _fmt(v: str, kind: str) -> str:
    if v == "":
        return ""
    try:
        f = float(v)
    except ValueError:
        return html.escape(v)
    return {"money": f"{f:.2f}", "money4": f"{f:.4f}", "num": f"{f:g}"}.get(kind, html.escape(v))


def _type_key(r: dict) -> str:
    return r.get("protein_type") or "unknown"


def _grade_cell(r: dict) -> str:
    grade, score = r.get("quality_grade") or "", r.get("quality_score") or ""
    if not grade:
        return '<td data-v="" title="Not graded: needs protein per serving"><span class="na">–</span></td>'
    low = (r.get("diaas_confidence") == "low") or not r.get("protein_type")
    tip = f"DIAAS {r.get('est_diaas') or '?'}, leucine {r.get('est_leucine_per_serving_g') or '?'} g/serving"
    tip += f" ({r.get('leucine_source') or 'leucine unknown'})"
    if low:
        tip += " - provisional: protein type unknown or low-confidence DIAAS"
    return (f'<td data-v="{html.escape(score)}" title="{html.escape(tip, quote=True)}">'
            f'<span class="g g{html.escape(grade)}{" lo" if low else ""}">{html.escape(grade)}</span></td>')


def _f(v) -> float | None:
    try:
        return float(v) if v not in ("", None) else None
    except (TypeError, ValueError):
        return None


def _size(g) -> str:
    g = _f(g)
    return "" if g is None else (f"{g:g}g" if g < 1000 else f"{g / 1000:g}kg")


def _money(v, cur: str = "EUR") -> str:
    v = _f(v)
    return "" if v is None else (f"€{v:.2f}" if cur in ("", "EUR") else f"{v:.2f} {cur}")


def _unit(c: dict) -> float | None:
    price, pack = _f(c.get("price")), _f(c.get("pack_size_g"))
    return price / pack if price is not None and pack else None


def _best(children: list[dict]) -> dict:
    """The row that represents a group: best price per gram of protein among euro prices; failing that (no protein
    figure on the page) the best price per gram of pack; failing that the first."""
    eur = [c for c in children if (c.get("currency") or "EUR") == "EUR"]
    priced = [c for c in eur if _f(c.get("price_per_g_protein")) is not None]
    if priced:
        return min(priced, key=lambda c: _f(c["price_per_g_protein"]))
    by_pack = [c for c in eur if _unit(c) is not None]
    return min(by_pack, key=_unit) if by_pack else children[0]


def _order_lines(lines: dict[tuple, list[dict]]) -> list[list[dict]]:
    """Lines sorted so that the retailers of one product sit together, cheapest retailer first, and products run
    from the best value down. Ranking uses price per gram of protein; where a retailer's page gave no protein
    figure it is worked out from the same product's figure at another retailer (same product, same protein content),
    so a missing figure never pushes the cheaper retailer down. Non-euro and unpriced lines go last."""
    best = {key: _best(ch) for key, ch in lines.items()}
    ratio: dict = {}  # per product: price per g of protein / price per g of pack, from any listing that has both
    for (gid, _), ch in lines.items():
        for c in ch:
            pg, u = _f(c.get("price_per_g_protein")), _unit(c)
            if pg is not None and u and gid not in ratio:
                ratio[gid] = pg / u

    def rank(key):
        b, gid = best[key], key[0]
        if (b.get("currency") or "EUR") != "EUR":
            return None
        pg = _f(b.get("price_per_g_protein"))
        if pg is not None:
            return pg
        u = _unit(b)
        return u * ratio[gid] if u is not None and gid in ratio else None

    ranks = {key: rank(key) for key in lines}
    inf = float("inf")
    top: dict = {}  # product -> its best (lowest) line rank
    for (gid, _), rk in ranks.items():
        top[gid] = min(top.get(gid, inf), rk if rk is not None else inf)
    order = sorted(lines, key=lambda k: (top[k[0]], str(k[0]), ranks[k] if ranks[k] is not None else inf, str(k[1])))
    return [lines[k] for k in order]


def _group_body(children: list[dict], others: list[str] | None = None) -> str:
    children = sorted(children, key=lambda c: (_f(c.get("pack_size_g")) or 0, _f(c.get("price")) or 0))
    live = [c for c in children if c.get("in_stock") != "no"]
    pool = live or children  # a line's headline figures come from what can be bought; all sold out: from what is listed
    all_children, children = children, pool
    best = _best(children)
    e = lambda x: html.escape(str(x), quote=True)
    cur = best.get("currency") or "EUR"
    sizes = sorted({_f(c.get("pack_size_g")) for c in children if _f(c.get("pack_size_g"))})
    prices = [_f(c.get("price")) for c in children if _f(c.get("price")) is not None]
    n_sizes = len({c.get("pack_class_g") for c in children if c.get("pack_class_g")})
    single = len(children) == 1
    title = best.get("product_name") if single else (best.get("product_group") or best.get("product_name"))
    pg = _f(best.get("price_per_g_protein"))
    star = ' <span class="star">★ cheapest</span>' if best.get("cheapest_for_pack") == "yes" else ""
    best_note = f'<span class="muted"> at {_size(best.get("pack_size_g"))}</span>' if len(sizes) > 1 and best.get("pack_size_g") else ""
    pack_txt = "–" if not sizes else (_size(sizes[0]) if len(sizes) == 1 or sizes[0] == sizes[-1] else f"{_size(sizes[0])}–{_size(sizes[-1])}")
    price_txt = "" if not prices else (_money(min(prices), cur) if min(prices) == max(prices) else f"{_money(min(prices), cur)}–{_money(max(prices), cur)}")
    single = len(all_children) == 1
    listing_txt = "1 listing" if single else (f"{n_sizes} size{'s' if n_sizes != 1 else ''} · {len(all_children)} listings" if n_sizes else f"{len(all_children)} listings")
    ty = _type_key(best)
    also = f'<div class="muted">also at {html.escape(", ".join(others))}</div>' if others else ""
    link = best.get("buy_link") or ""
    num = lambda v, kind, extra="": f'<td class="n" data-v="{e(v)}">{_fmt(str(v), kind) if v not in ("", None) else ""}{extra}</td>'
    out_tag = "" if live else ' <span class="oos-tag">Out of stock</span>'
    some_out = f'<div class="muted">{len(all_children) - len(live)} of {len(all_children)} listings out of stock</div>' if live and len(live) < len(all_children) else ""
    parent = (
        f'<tr class="parent{"" if live else " oos"}" title="{e(best.get("notes") or "")}"><td data-v=""></td>'
        f'<td data-v="{e(best.get("retailer") or "")}">{html.escape(best.get("retailer") or "")}</td>'
        f'<td class="name" data-v="{e(title or "")}">{html.escape(title or "")}{out_tag}{also}{some_out}</td>'
        f'<td data-v=""><a class="buy" href="{e(link)}" target="_blank" rel="noopener nofollow">Buy</a></td>'
        f'<td data-v="{e(best.get("protein_type") or "")}">{html.escape(TYPE_LABELS.get(best.get("protein_type") or "", best.get("protein_type") or "")) if best.get("protein_type") else "<span class=na>unknown</span>"}</td>'
        f'{_grade_cell(best)}'
        f'<td class="n" data-v="{"" if pg is None else pg}">{"" if pg is None else f"{pg:.4f}"}{best_note}{star}</td>'
        f'<td data-v="{"" if not sizes else f"{sizes[0]:g}"}">{html.escape(pack_txt)}</td>'
        f'<td class="n" data-v="{"" if not prices else min(prices)}">{html.escape(price_txt)}</td>'
        f'<td data-v="{len(all_children)}">{html.escape(listing_txt)}</td>'
        f'{num(best.get("protein_per_serving_g"), "num")}{num(best.get("est_leucine_per_serving_g"), "num")}{num(best.get("est_diaas"), "num")}</tr>')
    sub = []
    for c in all_children:
        ccur = c.get("currency") or "EUR"
        flags = ""
        if c.get("best_size") == "yes":
            flags += '<span class="star best">★ best-value size</span>'
        if c.get("cheapest_for_pack") == "yes":
            flags += '<span class="star">★ cheapest for this pack</span>'
        if c.get("same_pack_elsewhere"):
            flags += f' <span class="muted">also {html.escape(c["same_pack_elsewhere"].replace("EUR", "€"))}</span>'
        gone = c.get("in_stock") == "no"
        sub.append(
            f'<tr{" class=\"oos\"" if gone else ""}><td class="name">{html.escape(c.get("product_name") or "")}'
            f'{"<span class=\"oos-tag\">Out of stock</span>" if gone else ""}</td>'
            f'<td><a class="buy" href="{e(c.get("buy_link") or "")}" target="_blank" rel="noopener nofollow">Buy</a></td>'
            f'<td class="n">{html.escape(_size(c.get("pack_size_g")))}</td>'
            f'<td class="n{" warn" if ccur != "EUR" else ""}">{html.escape(_money(c.get("price"), ccur))}</td>'
            f'<td class="n">{_fmt(c.get("price_per_g_protein") or "", "money4")}</td>'
            f'<td class="n">{_fmt(c.get("cost_per_25g_protein") or "", "money")}</td>'
            f'<td class="n">{_fmt(c.get("cost_per_serving") or "", "money")}</td>'
            f'<td class="n">{_fmt(c.get("protein_pct") or "", "num")}</td>'
            f'<td class="n">{_fmt(c.get("kcal_per_serving") or "", "num")}</td><td>{flags}</td></tr>')
    sub_head = "".join(f"<th>{h}</th>" for h in ["Listing", "Buy", "Pack", "Price", "€ / g protein", "€ / 25g protein", "€ / serving", "Protein %", "kcal / serving", ""])
    detail = (f'<tr class="detail" hidden><td colspan="13"><table class="sub"><thead><tr>{sub_head}</tr></thead>'
              f'<tbody>{"".join(sub)}</tbody></table></td></tr>')
    return (f'<tbody class="grp" data-type="{e(ty)}" data-grade="{e(best.get("quality_grade") or "none")}" '
            f'data-stock="{"in" if live else "out"}">'
            f'{parent}{detail}</tbody>')


def write_html(rows: list[dict], path, generated: datetime) -> None:
    rows = [{k: ("" if v is None else str(v)) for k, v in r.items()} for r in rows]

    # filter menus: only types / grades that actually occur, with counts
    counts: dict[str, int] = {}
    for r in rows:
        counts[_type_key(r)] = counts.get(_type_key(r), 0) + 1
    ordered = [t for t in TYPE_ORDER if t in counts] + sorted(t for t in counts if t not in TYPE_ORDER)
    type_opts = "".join(
        f'<label><input type="checkbox" value="{html.escape(t, quote=True)}">'
        f'<span>{html.escape(TYPE_LABELS.get(t, "Unknown" if t == "unknown" else t))}</span> (<b>{counts[t]}</b>)</label>'
        for t in ordered)
    gcounts: dict[str, int] = {}
    for r in rows:
        g = r.get("quality_grade") or "none"
        gcounts[g] = gcounts.get(g, 0) + 1
    grade_opts = "".join(
        f'<label><input type="checkbox" value="{g}"><span>{"Grade " + g if g != "none" else "Not graded"}</span> (<b>{gcounts[g]}</b>)</label>'
        for g in ["A", "B", "C", "D", "none"] if g in gcounts)

    n_out = sum(1 for r in rows if r.get("in_stock") == "no")
    stock_opts = (f'<label><input type="checkbox" value="in" checked><span>In stock</span> (<b>{len(rows) - n_out}</b>)</label>'
                  f'<label><input type="checkbox" value="out"><span>Out of stock</span> (<b>{n_out}</b>)</label>')

    heads = [f"<th>{h}</th>" for _, h, _ in COLUMNS]
    heads.insert(BUY_AT, "<th>Buy</th>")
    body = []
    for r in rows:
        cells = []
        for field, _, kind in COLUMNS:
            v = r.get(field) or ""
            if kind == "grade":
                cells.append(_grade_cell(r))
                continue
            cls = "n" if kind in ("money", "money4", "num") else ("name" if field == "product_name" else "")
            text = _fmt(v, kind)
            if kind == "type":
                text = html.escape(TYPE_LABELS.get(v, v)) if v else '<span class="na">unknown</span>'
            if field == "leucine_ge_2_5g" and v == "yes":
                cls += " yes"
            if field == "price" and v and r.get("currency") not in ("", "EUR", None):
                text += f" {html.escape(r['currency'])}"
                cls += " warn"
            cells.append(f'<td class="{cls.strip()}" data-v="{html.escape(v)}">{text}</td>')
        link = r.get("buy_link") or ""
        cells.insert(BUY_AT, f'<td data-v=""><a class="buy" href="{html.escape(link, quote=True)}" target="_blank" '
                             f'rel="noopener nofollow">Buy</a></td>')
        gone = r.get("in_stock") == "no"
        if gone:
            cells[COLUMN_NAME_AT] = cells[COLUMN_NAME_AT].replace("</td>", '<span class="oos-tag">Out of stock</span></td>')
        body.append(f'<tr{" class=\"oos\"" if gone else ""} data-stock="{"out" if gone else "in"}" '
                    f'data-type="{html.escape(_type_key(r), quote=True)}" '
                    f'data-grade="{html.escape(r.get("quality_grade") or "none", quote=True)}" '
                    f'title="{html.escape(r.get("notes") or "", quote=True)}">{"".join(cells)}</tr>')

    legend = (
        "<details><summary>How to read this page</summary>"
        "<p><b>Grouped view</b> shows one line per product per retailer. Sizes and flavours are folded into the line: "
        "click it to see every size, with its price and price per gram of protein. The line's figures are for its "
        "best-value size. <span class=\"star best\">★ best-value size</span> marks the cheapest size per gram of "
        "protein at that retailer. <span class=\"star\">★ cheapest</span> means the lowest price per gram of protein "
        "among retailers selling the same pack (within 3% of the same weight, euro prices only); the other "
        "retailers' prices are shown beside it. Nothing is hidden: <b>All products</b> lists every scraped row. Sold-out sizes stay in the list, greyed and tagged &quot;Out of stock&quot;; they never count as cheapest, and the <b>Stock</b> filter controls whether they show. <b>In stock</b> is ticked when the page opens: untick it to see sold-out items, or tick Out of stock to see only those.</p>"
        f"<p><b>Grades.</b> Each product scores up to 2 points for <b>DIAAS</b> (protein digestibility, FAO bands: "
        f"{DIAAS_EXCELLENT:.2f} or more = 2, {DIAAS_GOOD:.2f}-{DIAAS_EXCELLENT - 0.01:.2f} = 1, lower = 0) and up to "
        f"2 points for <b>leucine per serving</b> ({LEUCINE_THRESHOLD_G:g} g or more = 2, "
        f"{LEUCINE_NEAR_G:g}-{LEUCINE_THRESHOLD_G - 0.01:g} g = 1, lower = 0). "
        "<b>A</b> = 4 points, <b>B</b> = 3, <b>C</b> = 2, <b>D</b> = 0-1.</p>"
        "<p>DIAAS is a typical value for the protein type, and leucine is read from the label when the page gives it, "
        "otherwise estimated from the type, so treat grades as a guide. A dashed badge means the grade is provisional "
        "(protein type unknown or low-confidence DIAAS, e.g. beef). Grades say nothing about price; sort the "
        "€ columns for that. Delivery charges and free-delivery thresholds are not included, so check the "
        "retailer before deciding which is cheapest.</p></details>")

    # grouped table: one tbody (parent line + hidden detail) per product per retailer
    lines: dict[tuple, list[dict]] = {}
    for r in rows:
        lines.setdefault((r.get("product_group_id") or r.get("product_name"), r.get("retailer")), []).append(r)
    ordered_lines = _order_lines(lines)
    g_heads = "".join(f"<th>{h}</th>" for h in ["", "Retailer", "Product", "Buy", "Type", "Grade", "€ / g protein (best size)",
                                                  "Pack sizes", "Price", "Listings", "Protein / serving (g)", "Leucine (g)", "DIAAS"])
    sold_by: dict[str, set] = {}
    for (gid, ret) in lines:
        sold_by.setdefault(gid, set()).add(ret)
    g_body = "".join(_group_body(ch, sorted(sold_by.get(_best(ch).get("product_group_id") or "", set()) - {_best(ch).get("retailer")}))
                     for ch in ordered_lines)

    page = (f'<!doctype html><meta charset="utf-8"><title>Protein prices - Ireland</title><style>{CSS}</style>'
            f'<h1>Protein prices - Ireland</h1><div class="sub">Scraped {generated:%d %b %Y %H:%M}. Click a column to '
            f'sort, hover a row for notes. Prices change: check the retailer before buying.</div>{legend}'
            f'<div class="bar"><span class="seg"><button id="vg" type="button" class="on">Grouped</button>'
            f'<button id="va" type="button">All products</button></span>'
            f'<label>Type <details class="ms" id="ft" data-all="All types"><summary></summary><div class="opts">{type_opts}</div></details></label>'
            f'<label>Grade <details class="ms" id="fg" data-all="All grades"><summary></summary><div class="opts">{grade_opts}</div></details></label>'
            f'<label>Stock <details class="ms" id="fs" data-all="All stock"><summary></summary><div class="opts">{stock_opts}</div></details></label>'
            f'<button id="reset" type="button">Reset</button><button id="xa" type="button">Expand all</button>'
            f'<span id="cnt"></span></div>'
            f'<table id="gt"><thead><tr>{g_heads}</tr></thead>{g_body}</table>'
            f'<table id="at" hidden><thead><tr>{"".join(heads)}</tr></thead><tbody>{"".join(body)}</tbody></table>'
            f'<script>{JS}</script>')
    path.write_text(page, encoding="utf-8")
