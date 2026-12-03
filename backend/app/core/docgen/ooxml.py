"""Small WordprocessingML helpers on top of python-docx (Qt-free)."""
from __future__ import annotations

from pathlib import Path

from docx.enum.text import WD_LINE_SPACING
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor
from docx.table import Table, _Cell
from docx.text.paragraph import Paragraph

TWIPS_PER_MM = 56.6929


def twips(mm: float) -> int:
    return int(round(mm * TWIPS_PER_MM))


def _child(parent, tag: str, before: tuple[str, ...] = ()):
    """Get or create child ``tag``; new child goes before the first of ``before`` (schema order)."""
    el = parent.find(qn(tag))
    if el is None:
        el = OxmlElement(tag)
        for b in before:
            succ = parent.find(qn(b))
            if succ is not None:
                succ.addprevious(el)
                break
        else:
            parent.append(el)
    return el


# ---------------------------------------------------------------- runs & paragraphs

def set_run_font(run_or_rpr_owner, name: str | None = None, size: float | None = None, bold: bool | None = None,
                 italic: bool | None = None, color: str | None = None) -> None:
    """Explicit font on a run (or a style's font object owner), theme fonts removed."""
    f = run_or_rpr_owner.font
    if name:
        set_rfonts(run_or_rpr_owner.element.get_or_add_rPr(), name)
    if size:
        f.size = Pt(size)
    if bold is not None:
        f.bold = bold
    if italic is not None:
        f.italic = italic
    if color:
        f.color.rgb = RGBColor.from_string(color.upper())


def set_rfonts(rpr, name: str) -> None:
    """Set all four rFonts slots and drop theme-font attributes (they would win in Word)."""
    rf = rpr.find(qn("w:rFonts"))
    if rf is None:
        rf = OxmlElement("w:rFonts")
        rstyle = rpr.find(qn("w:rStyle"))
        if rstyle is not None:
            rstyle.addnext(rf)
        else:
            rpr.insert(0, rf)
    for a in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
        rf.attrib.pop(qn(a), None)
    for a in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
        rf.set(qn(a), name)


def fmt_para(p: Paragraph, align=None, before: float = 0, after: float = 0, line: float | None = 1.0,
             exact_mm: float | None = None) -> Paragraph:
    """Explicit paragraph formatting so cover layout does not depend on the document's Normal style."""
    pf = p.paragraph_format
    if align is not None:
        p.alignment = align
    pf.space_before = Pt(before)
    pf.space_after = Pt(after)
    pf.left_indent = Pt(0)
    pf.right_indent = Pt(0)
    pf.first_line_indent = Pt(0)
    if exact_mm is not None:
        pf.line_spacing_rule = WD_LINE_SPACING.EXACTLY
        pf.line_spacing = Mm(exact_mm)
    elif line is not None:
        pf.line_spacing = line
    return p


def tiny_paragraph(p: Paragraph) -> None:
    """Make an empty paragraph ~1pt tall (also its paragraph mark)."""
    fmt_para(p, exact_mm=0.4)
    ppr = p._p.get_or_add_pPr()
    rpr = _child(ppr, "w:rPr", ("w:sectPr", "w:pPrChange"))
    sz = _child(rpr, "w:sz")
    sz.set(qn("w:val"), "2")


def para_border(p: Paragraph, side: str = "bottom", size_pt: float = 1.0, color: str = "000000",
                space_pt: int = 1) -> None:
    """Paragraph border line (side = top/bottom/left/right)."""
    ppr = p._p.get_or_add_pPr()
    pbdr = _child(ppr, "w:pBdr", ("w:shd", "w:tabs", "w:suppressAutoHyphens", "w:spacing", "w:ind", "w:jc",
                                  "w:rPr", "w:sectPr"))
    b = _child(pbdr, f"w:{side}")
    b.set(qn("w:val"), "single")
    b.set(qn("w:sz"), str(int(size_pt * 8)))
    b.set(qn("w:space"), str(space_pt))
    b.set(qn("w:color"), color)


def add_tab_stops(p: Paragraph, center_mm: float, right_mm: float) -> None:
    from docx.enum.text import WD_TAB_ALIGNMENT
    ts = p.paragraph_format.tab_stops
    ts.add_tab_stop(Mm(center_mm), WD_TAB_ALIGNMENT.CENTER)
    ts.add_tab_stop(Mm(right_mm), WD_TAB_ALIGNMENT.RIGHT)


def add_field(p: Paragraph, instr: str, cached: str = "1", font: tuple[str, float] | None = None) -> None:
    """Complex field (begin / instrText / separate / cached result / end) at the end of ``p``."""
    def run():
        r = p.add_run()
        if font:
            set_run_font(r, font[0], font[1])
        return r

    r = run()
    fc = OxmlElement("w:fldChar")
    fc.set(qn("w:fldCharType"), "begin")
    fc.set(qn("w:dirty"), "true")
    r._r.append(fc)
    r = run()
    it = OxmlElement("w:instrText")
    it.set(qn("xml:space"), "preserve")
    it.text = f" {instr} "
    r._r.append(it)
    r = run()
    fc = OxmlElement("w:fldChar")
    fc.set(qn("w:fldCharType"), "separate")
    r._r.append(fc)
    run().text = cached
    r = run()
    fc = OxmlElement("w:fldChar")
    fc.set(qn("w:fldCharType"), "end")
    r._r.append(fc)


# ---------------------------------------------------------------- tables

def table_fixed(table: Table, widths_mm: list[float], indent_mm: float = 0.0) -> None:
    """Fixed layout, explicit grid/cell widths, optional (negative) indent."""
    tbl = table._tbl
    tblpr = tbl.tblPr
    total = sum(widths_mm)
    w = _child(tblpr, "w:tblW", ("w:jc", "w:tblCellSpacing", "w:tblInd", "w:tblBorders", "w:shd", "w:tblLayout",
                                 "w:tblCellMar", "w:tblLook"))
    w.set(qn("w:w"), str(twips(total)))
    w.set(qn("w:type"), "dxa")
    if indent_mm:
        ind = _child(tblpr, "w:tblInd", ("w:tblBorders", "w:shd", "w:tblLayout", "w:tblCellMar", "w:tblLook"))
        ind.set(qn("w:w"), str(twips(indent_mm)))
        ind.set(qn("w:type"), "dxa")
    lay = _child(tblpr, "w:tblLayout", ("w:tblCellMar", "w:tblLook"))
    lay.set(qn("w:type"), "fixed")
    table.autofit = False
    for i, col in enumerate(table.columns):
        col.width = Mm(widths_mm[i])
    for row in table.rows:
        for i, cell in enumerate(row.cells):
            if i < len(widths_mm):
                cell.width = Mm(widths_mm[i])


def table_align(table: Table, val: str = "center") -> None:
    jc = _child(table._tbl.tblPr, "w:jc", ("w:tblCellSpacing", "w:tblInd", "w:tblBorders", "w:shd", "w:tblLayout",
                                          "w:tblCellMar", "w:tblLook"))
    jc.set(qn("w:val"), val)


def table_cell_margins(table: Table, left_mm: float = 0, right_mm: float = 0, top_mm: float = 0,
                       bottom_mm: float = 0) -> None:
    tblpr = table._tbl.tblPr
    mar = _child(tblpr, "w:tblCellMar", ("w:tblLook",))
    for side, v in (("top", top_mm), ("left", left_mm), ("bottom", bottom_mm), ("right", right_mm)):
        e = _child(mar, f"w:{side}")
        e.set(qn("w:w"), str(twips(v)))
        e.set(qn("w:type"), "dxa")


def table_borders(table: Table, val: str = "none", size_pt: float = 0.5, color: str = "000000",
                  sides: tuple[str, ...] = ("top", "left", "bottom", "right", "insideH", "insideV")) -> None:
    tblpr = table._tbl.tblPr
    bd = _child(tblpr, "w:tblBorders", ("w:shd", "w:tblLayout", "w:tblCellMar", "w:tblLook"))
    for side in sides:
        e = _child(bd, f"w:{side}")
        e.set(qn("w:val"), val)
        e.set(qn("w:sz"), str(int(size_pt * 8)))
        e.set(qn("w:space"), "0")
        e.set(qn("w:color"), color)


def cell_shade(cell: _Cell, fill: str) -> None:
    tcpr = cell._tc.get_or_add_tcPr()
    shd = _child(tcpr, "w:shd", ("w:noWrap", "w:tcMar", "w:textDirection", "w:tcFitText", "w:vAlign", "w:hideMark"))
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)


def cell_borders(cell: _Cell, val: str = "single", size_pt: float = 0.5, color: str = "000000",
                 sides: tuple[str, ...] = ("top", "left", "bottom", "right")) -> None:
    tcpr = cell._tc.get_or_add_tcPr()
    bd = _child(tcpr, "w:tcBorders", ("w:shd", "w:noWrap", "w:tcMar", "w:textDirection", "w:tcFitText",
                                      "w:vAlign", "w:hideMark"))
    for side in sides:
        e = _child(bd, f"w:{side}")
        e.set(qn("w:val"), val)
        e.set(qn("w:sz"), str(int(size_pt * 8)))
        e.set(qn("w:space"), "0")
        e.set(qn("w:color"), color)


def cell_margins(cell: _Cell, left_mm: float = 0, right_mm: float = 0, top_mm: float = 0,
                 bottom_mm: float = 0) -> None:
    tcpr = cell._tc.get_or_add_tcPr()
    mar = _child(tcpr, "w:tcMar", ("w:textDirection", "w:tcFitText", "w:vAlign", "w:hideMark"))
    for side, v in (("top", top_mm), ("left", left_mm), ("bottom", bottom_mm), ("right", right_mm)):
        e = _child(mar, f"w:{side}")
        e.set(qn("w:w"), str(twips(v)))
        e.set(qn("w:type"), "dxa")


def row_height(row, mm: float, exact: bool = True) -> None:
    trpr = row._tr.get_or_add_trPr()
    h = _child(trpr, "w:trHeight")
    h.set(qn("w:val"), str(twips(mm)))
    h.set(qn("w:hRule"), "exact" if exact else "atLeast")
    cant = _child(trpr, "w:cantSplit")
    cant.set(qn("w:val"), "1")


# ---------------------------------------------------------------- images

def image_size_mm(path: str | Path, max_w: float, max_h: float) -> tuple[float, float] | None:
    """Fit an image inside max_w x max_h (mm) keeping aspect; None if unreadable."""
    try:
        from PIL import Image
        with Image.open(path) as im:
            w, h = im.size
    except Exception:
        return None
    if w <= 0 or h <= 0:
        return None
    s = min(max_w / w, max_h / h)
    return w * s, h * s


def add_picture(p: Paragraph, path: str | Path, max_w: float, max_h: float) -> bool:
    """Insert a picture fitted in the box; False if the file is missing or not an image."""
    if not path or not Path(path).is_file():
        return False
    size = image_size_mm(path, max_w, max_h)
    if size is None:
        return False
    try:
        p.add_run().add_picture(str(path), width=Mm(size[0]), height=Mm(size[1]))
    except Exception:
        return False
    return True
