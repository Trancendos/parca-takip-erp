"""Write parsed BOMs to one .xlsx: per BOM a fastener sheet and a parts sheet, optionally a merged fastener sheet.

All summary values are formulas. Status columns have drop-down lists; the parts list status list depends on the
row's temin şekli (one validation per list, covering exactly the cells of that temin).
"""
from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from openpyxl import Workbook
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.worksheet import Worksheet

from .model import BLANK_TEMIN, Bom, load_config, num_text

BOLD = Font(bold=True)
TOP_LINE = Border(top=Side(style="thin"))
LAST_ROW = 1000                     # formulas and lists reach this row, so rows added by hand count too
SHEET_MAX = 31


# ------------------------------------------------------------ helpers

def _fill(hex6: str) -> PatternFill:
    return PatternFill("solid", start_color=hex6, end_color=hex6)


def _header(ws: Worksheet, row: int, titles: list[str], cfg: dict) -> None:
    for i, t in enumerate(titles, 1):
        c = ws.cell(row=row, column=i, value=t)
        c.font = BOLD
        c.fill = _fill(cfg["colors"]["header"])


def _list_validation(ws: Worksheet, options: list[str], cells: list[str], blank_ok: bool = True) -> None:
    if not cells:
        return
    dv = DataValidation(type="list", formula1='"' + ",".join(options) + '"', allow_blank=blank_ok)
    dv.error = "Listeden bir değer seçin."
    dv.errorTitle = "Geçersiz değer"
    dv.showErrorMessage = True
    ws.add_data_validation(dv)
    for ref in _ranges(cells):
        dv.add(ref)


def _ranges(cells: list[str]) -> list[str]:
    """['C12','C13','C15'] -> ['C12:C13','C15'] (same column only)."""
    out: list[str] = []
    rows = sorted((re.match(r"[A-Z]+", c).group(), int(re.search(r"\d+", c).group())) for c in cells)
    start = prev = None
    col = ""
    for col_, r in rows:
        if start is None:
            col, start, prev = col_, r, r
        elif col_ == col and r == prev + 1:
            prev = r
        else:
            out.append(f"{col}{start}" if start == prev else f"{col}{start}:{col}{prev}")
            col, start, prev = col_, r, r
    if start is not None:
        out.append(f"{col}{start}" if start == prev else f"{col}{start}:{col}{prev}")
    return out


def _color_rules(ws: Worksheet, ref: str, colors: dict[str, str]) -> None:
    for value, hex6 in colors.items():
        ws.conditional_formatting.add(ref, CellIsRule(operator="equal", formula=[f'"{value}"'], fill=_fill(hex6)))


def _autosize(ws: Worksheet, wrap_cols: dict[int, int] | None = None, first_row: int = 1) -> None:
    wrap_cols = wrap_cols or {}
    widths: dict[int, int] = {}
    for row in ws.iter_rows(min_row=first_row):
        for c in row:
            if c.value is None or (isinstance(c.value, str) and c.value.startswith("=")):
                continue
            n = len(num_text(c.value)) if isinstance(c.value, float) else len(str(c.value))
            widths[c.column] = max(widths.get(c.column, 0), n)
    for col, n in widths.items():
        letter = get_column_letter(col)
        if col in wrap_cols:
            ws.column_dimensions[letter].width = wrap_cols[col]
            for cell in ws[letter]:
                cell.alignment = Alignment(wrap_text=True, vertical="top")
        else:
            ws.column_dimensions[letter].width = min(max(n + 2, 8), 60)


def sheet_title(root: str, suffix: str, used: set[str]) -> str:
    room = SHEET_MAX - len(suffix) - 1
    base = f"{root[:room]} {suffix}" if root and room > 0 else suffix[:SHEET_MAX]
    title, n = base, 2
    while title.lower() in used:
        tag = f" ({n})"
        title = f"{root[:room - len(tag)]}{tag} {suffix}"
        n += 1
    used.add(title.lower())
    return title


def _put(ws: Worksheet, row: int, col: int, value):
    """Data cell: text from the BOM never becomes a formula (formula injection)."""
    cell = ws.cell(row, col, value)
    if isinstance(value, str) and value.startswith("="):
        cell.data_type = "s"
    return cell


def _qty(q: float):
    return int(q) if float(q).is_integer() else q


# ------------------------------------------------------------ sheets

def write_fasteners(ws: Worksheet, bom: Bom, cfg: dict) -> None:
    cats = cfg["category_order"]
    st = cfg["fastener_status"]
    first = 10
    last = max(LAST_ROW, first + len(bom.fasteners))
    a, c, g = f"A{first}:A{last}", f"C{first}:C{last}", f"G{first}:G{last}"
    ws["A1"] = "Özet"
    ws["A1"].font = BOLD
    _header(ws, 2, ["Kategori", "Çeşit", "Toplam Adet", "Alınan Adet", "Bekleyen Adet"], cfg)
    for i, cat in enumerate(cats):
        r = 3 + i
        ws.cell(r, 1, cat)
        ws.cell(r, 2, f"=COUNTIF({a},A{r})")
        ws.cell(r, 3, f"=SUMIF({a},A{r},{c})")
        ws.cell(r, 4, f'=SUMIFS({c},{a},A{r},{g},"{cfg["done_states"][0]}")')
        ws.cell(r, 5, f"=C{r}-D{r}")
    tr = 3 + len(cats)
    ws.cell(tr, 1, "GENEL TOPLAM")
    for col in range(2, 6):
        L = get_column_letter(col)
        ws.cell(tr, col, f"=SUM({L}3:{L}{tr - 1})")
    for col in range(1, 6):
        ws.cell(tr, col).font = BOLD
        ws.cell(tr, col).border = TOP_LINE

    title_row = tr + 2
    ws.cell(title_row, 1, "Detay Listesi").font = BOLD
    hdr = title_row + 1
    assert hdr + 1 == first, "layout: detail data must start at row 10"
    _header(ws, hdr, ["Kategori", "Ölçü", "Adet", "Standart", "Tanım", "Not", "Durum"], cfg)
    for i, f in enumerate(bom.fasteners):
        r = first + i
        for col, v in enumerate([f.category, f.size, _qty(f.qty), f.standard, f.definition, f.note or None,
                                 st["default"]], 1):
            _put(ws, r, col, v)
    _list_validation(ws, cats, [f"A{r}" for r in range(first, last + 1)])
    _list_validation(ws, st["options"], [f"G{r}" for r in range(first, last + 1)])
    _color_rules(ws, a, cfg["colors"]["category"])
    _color_rules(ws, g, cfg["colors"]["status"])
    end = first + max(len(bom.fasteners), 1) - 1
    ws.auto_filter.ref = f"A{hdr}:G{end}"
    _autosize(ws, {6: 35})


def write_parts(ws: Worksheet, bom: Bom, cfg: dict) -> None:
    temins = list(cfg["summary_temins"])
    extra = sorted({p.temin for p in bom.parts if p.temin and p.temin not in temins})
    temins += extra + [BLANK_TEMIN]
    first_sum = 3
    total_row = first_sum + len(temins)
    title_row = total_row + 2
    hdr = title_row + 1
    first = hdr + 1
    last = max(LAST_ROW, first + len(bom.parts))
    A, C, D = (f"{x}{first}:{x}{last}" for x in "ACD")
    done, todo = cfg["done_states"], cfg["open_states"]

    ws["A1"] = "Özet"
    ws["A1"].font = BOLD
    _header(ws, 2, ["Temin Şekli", "Kalem", "Alındı / Üretildi", "Alınmadı / Üretilmedi"], cfg)
    for i, t in enumerate(temins):
        r = first_sum + i
        ws.cell(r, 1, t)
        crit = f'{D},"",{A},"<>"' if t == BLANK_TEMIN else f"{D},A{r}"
        ws.cell(r, 2, f"=COUNTIFS({crit})")
        ws.cell(r, 3, "=" + "+".join(f'COUNTIFS({crit},{C},"{s}")' for s in done))
        ws.cell(r, 4, "=" + "+".join(f'COUNTIFS({crit},{C},"{s}")' for s in todo))
    ws.cell(total_row, 1, "TOPLAM")
    for col in range(2, 5):
        L = get_column_letter(col)
        ws.cell(total_row, col, f"=SUM({L}{first_sum}:{L}{total_row - 1})")
    for col in range(1, 5):
        ws.cell(total_row, col).font = BOLD
        ws.cell(total_row, col).border = TOP_LINE

    ws.cell(title_row, 1, "Parça Listesi").font = BOLD
    _header(ws, hdr, ["Dosya Adı", "Adet", "Durum", "Temin Şekli", "Malzeme", "Ağırlık", "Revizyon",
                      "Kaplama Bilgisi", "Seviye", "Üst Montaj"], cfg)
    status = cfg["status"]
    by_list: dict[tuple[str, ...], list[str]] = {}
    for i, p in enumerate(bom.parts):
        r = first + i
        rule = status["_blank"] if not p.temin else status.get(p.temin, status["_other"])
        values = [p.name, _qty(p.total), rule["default"] or None, p.temin or None, p.material or None, p.weight,
                  p.revision or None, p.coating or None, p.level, p.parent_name or None]
        for col, v in enumerate(values, 1):
            cell = _put(ws, r, col, v)
            if p.is_assembly:
                cell.font = BOLD
        ws.cell(r, 6).number_format = "0.00"
        ws.cell(r, 9).number_format = "@"          # 1.10 must stay 1.10
        by_list.setdefault(tuple(rule["options"]), []).append(f"C{r}")
    # rows added later by hand get every option
    spare = [f"C{r}" for r in range(first + len(bom.parts), last + 1)]
    by_list.setdefault(tuple(status["_blank"]["options"]), []).extend(spare)
    for options, cells in by_list.items():
        _list_validation(ws, list(options), cells)
    temin_list = list(dict.fromkeys(cfg["temin_types"] + extra))
    _list_validation(ws, temin_list, [f"D{r}" for r in range(first, last + 1)])
    _color_rules(ws, C, cfg["colors"]["status"])
    _color_rules(ws, D, cfg["colors"]["temin"])
    end = first + max(len(bom.parts), 1) - 1
    ws.auto_filter.ref = f"A{hdr}:J{end}"
    _autosize(ws)


def write_merged(ws: Worksheet, boms: list[Bom], cfg: dict) -> None:
    """All BOMs' fasteners side by side: one quantity column per assembly plus a total."""
    st = cfg["fastener_status"]
    order = {c: i for i, c in enumerate(cfg["category_order"])}
    rows: dict[tuple, dict] = {}
    for bi, b in enumerate(boms):
        for f in b.fasteners:
            e = rows.setdefault(f.key, {"f": f, "q": [0.0] * len(boms)})
            e["q"][bi] += f.qty
    ws["A1"] = "Toplam Bağlantı Elemanları"
    ws["A1"].font = BOLD
    names = [b.short_root for b in boms]
    n = len(boms)
    tot_col = 5 + n
    _header(ws, 3, ["Kategori", "Ölçü", "Standart", "Tanım"] + names + ["Toplam", "Durum"], cfg)
    items = sorted(rows.values(), key=lambda e: (order.get(e["f"].category, 99), e["f"].d, e["f"].length,
                                                 e["f"].size, e["f"].standard))
    first = 4
    for i, e in enumerate(items):
        r = first + i
        f = e["f"]
        for col, v in enumerate([f.category, f.size, f.standard, f.definition], 1):
            _put(ws, r, col, v)
        for j, q in enumerate(e["q"]):
            ws.cell(r, 5 + j, _qty(q) if q else None)
        ws.cell(r, tot_col, f"=SUM({get_column_letter(5)}{r}:{get_column_letter(4 + n)}{r})").font = BOLD
        ws.cell(r, tot_col + 1, st["default"])
    last = max(LAST_ROW, first + len(items))
    s = get_column_letter(tot_col + 1)
    _list_validation(ws, cfg["category_order"], [f"A{r}" for r in range(first, last + 1)])
    _list_validation(ws, st["options"], [f"{s}{r}" for r in range(first, last + 1)])
    _color_rules(ws, f"A{first}:A{last}", cfg["colors"]["category"])
    _color_rules(ws, f"{s}{first}:{s}{last}", cfg["colors"]["status"])
    ws.auto_filter.ref = f"A3:{s}{first + max(len(items), 1) - 1}"
    _autosize(ws)


def build_workbook(boms: list[Bom], merge_fasteners: bool = False, config: dict | None = None) -> Workbook:
    cfg = config or load_config()
    wb = Workbook()
    wb.remove(wb.active)
    used: set[str] = set()
    if merge_fasteners and len(boms) > 1:
        write_merged(wb.create_sheet(sheet_title("", "Toplam Bağlantı Elemanları", used)), boms, cfg)
    for b in boms:
        write_fasteners(wb.create_sheet(sheet_title(b.short_root, "Bağlantı Elemanları", used)), b, cfg)
        write_parts(wb.create_sheet(sheet_title(b.short_root, "Parça Listesi", used)), b, cfg)
    return wb


def default_filename(boms: list[Bom], day: date | None = None) -> str:
    root = boms[0].root if boms else "BOM"
    safe = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in root)
    return f"{safe}_BOM_{(day or date.today()).isoformat()}.xlsx"


def write_xlsx(boms: list[Bom], path: str | Path, merge_fasteners: bool = False, config: dict | None = None) -> Path:
    wb = build_workbook(boms, merge_fasteners, config)
    p = Path(path)
    wb.save(p)
    return p
