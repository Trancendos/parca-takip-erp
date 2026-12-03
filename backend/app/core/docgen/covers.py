"""Cover page designs built with python-docx only (Qt-free).

Every design draws into an invisible "frame" table whose rows have exact heights that add up
to a little less than the text area, so a cover can never spill onto a second page.
Only direct formatting is used (no named styles), so a cover also works inside foreign .docx files.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from datetime import date
from typing import Callable

from docx.document import Document as DocxDocument
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT as VA
from docx.enum.text import WD_ALIGN_PARAGRAPH as AL
from docx.oxml.ns import qn
from docx.shared import Mm
from docx.table import Table, _Cell
from docx.text.paragraph import Paragraph

from . import ooxml as ox

GREY = "595959"
LIGHT = "F2F2F2"
FRAME_RESERVE_MM = 8.0  # room left for the section-break paragraph after the frame


@dataclass
class CoverFields:
    """Values shown on a cover; every field is optional."""

    title: str = ""
    subtitle: str = ""
    project: str = ""
    customer: str = ""
    doc_no: str = ""
    revision: str = ""
    date: str = ""
    prepared_by: str = ""
    checked_by: str = ""
    approved_by: str = ""
    company: str = ""
    logo_path: str = ""
    image_path: str = ""
    notes: str = ""

    @classmethod
    def sample(cls) -> "CoverFields":
        """Placeholder values for previews and thumbnails."""
        return cls(title="Doküman Başlığı", subtitle="Montaj Talimatı", project="Proje Adı", customer="Müşteri Adı",
                   doc_no="DOK-0001", revision="00", date=date.today().strftime("%d.%m.%Y"),
                   prepared_by="Ad Soyad", checked_by="Ad Soyad", approved_by="Ad Soyad", company="Firma Adı",
                   notes="")

    @classmethod
    def from_dict(cls, d: dict) -> "CoverFields":
        names = {f.name for f in fields(cls)}
        return cls(**{k: str(v) for k, v in (d or {}).items() if k in names and v is not None})

    def to_dict(self) -> dict:
        return asdict(self)

    def values(self) -> dict[str, str]:
        """Placeholder map for header/footer texts ({title}, {doc_no}, {rev}, {date}, ...)."""
        d = self.to_dict()
        d["rev"] = self.revision
        return d


@dataclass
class Geom:
    """Page geometry (mm) of the section the cover goes into, plus the base font."""

    width: float = 210.0
    height: float = 297.0
    left: float = 25.0
    right: float = 20.0
    top: float = 25.0
    bottom: float = 20.0
    font: str = "Calibri"

    @property
    def text_w(self) -> float:
        return self.width - self.left - self.right

    @property
    def text_h(self) -> float:
        return self.height - self.top - self.bottom

    @classmethod
    def from_doc(cls, doc: DocxDocument) -> "Geom":
        s = doc.sections[0]
        mm = lambda v, d: v.mm if v is not None else d  # noqa: E731
        return cls(mm(s.page_width, 210), mm(s.page_height, 297), mm(s.left_margin, 25), mm(s.right_margin, 20),
                   mm(s.top_margin, 25), mm(s.bottom_margin, 20), _normal_font(doc))


def _normal_font(doc: DocxDocument) -> str:
    try:
        rpr = doc.styles["Normal"].element.rPr
        rf = rpr.find(qn("w:rFonts")) if rpr is not None else None
        if rf is not None and rf.get(qn("w:ascii")):
            return rf.get(qn("w:ascii"))
    except KeyError:
        pass
    return "Calibri"


def tint(hex_color: str, k: float = 0.85) -> str:
    """Blend a hex colour with white (k=1 gives white)."""
    try:
        r, g, b = (int(hex_color[i:i + 2], 16) for i in (0, 2, 4))
    except (ValueError, IndexError):
        return LIGHT
    return "".join(f"{int(c + (255 - c) * k):02X}" for c in (r, g, b))


# ---------------------------------------------------------------- drawing helpers

class Box:
    """A cell that hands out paragraphs and nested tables, reusing its initial empty paragraph."""

    def __init__(self, cell: _Cell, g: Geom, width: float, indent: tuple[float, float] = (0.0, 0.0)):
        self.cell, self.g, self.width, self.indent = cell, g, width, indent
        self._fresh = True

    def para(self, text: str = "", size: float = 11, bold: bool = False, color: str | None = None,
             align=AL.CENTER, before: float = 0, after: float = 0, italic: bool = False) -> Paragraph:
        if self._fresh:
            p = self.cell.paragraphs[0]
            self._fresh = False
        else:
            p = self.cell.add_paragraph()
        ox.fmt_para(p, align, before, after)
        if any(self.indent):
            p.paragraph_format.left_indent = Mm(self.indent[0])
            p.paragraph_format.right_indent = Mm(self.indent[1])
        if text:
            ox.set_run_font(p.add_run(text), self.g.font, size, bold, italic, color)
        else:  # size the empty paragraph mark too
            ox.set_run_font(p.add_run(""), self.g.font, size)
        return p

    def table(self, rows: int, cols: int, widths: list[float], center: bool = True) -> Table:
        first = self.cell.paragraphs[0] if self._fresh else None
        t = self.cell.add_table(rows, cols)
        if first is not None:
            first._p.getparent().remove(first._p)
            self._fresh = False
        ox.tiny_paragraph(self.cell.paragraphs[-1])
        ox.table_fixed(t, widths)
        ox.table_borders(t, "none")
        ox.table_cell_margins(t, 1.5, 1.5, 0.8, 0.8)
        if center:
            ox.table_align(t, "center")
        return t

    def picture(self, path: str, max_w: float, max_h: float, align=AL.CENTER) -> bool:
        p = self.para(align=align)
        return ox.add_picture(p, path, max_w, max_h)


def frame(doc: DocxDocument, g: Geom, fracs: list[tuple[float, object]], bleed: bool = False,
          inset_mm: float = 0.0, outline_pt: float = 0.0) -> list[Box]:
    """Borderless 1-column table filling the text area; returns one Box per row.

    ``fracs`` = [(height fraction, vertical alignment)], ``bleed`` stretches it to the page edges.
    """
    total = sum(f for f, _ in fracs) or 1.0
    avail = g.text_h - FRAME_RESERVE_MM
    t = doc.add_table(rows=len(fracs), cols=1)
    width = g.width if bleed else g.text_w
    ox.table_fixed(t, [width], indent_mm=-g.left if bleed else 0.0)
    ox.table_borders(t, "none")
    if outline_pt:
        ox.table_borders(t, "single", outline_pt, "000000", ("top", "left", "bottom", "right"))
    # Bleed: cell margins stay 0 and paragraphs get side indents instead, because Word (compat 15)
    # and LibreOffice disagree on whether a table indent is measured to the border or to the text.
    lm, rm = (g.left, g.right) if bleed else (inset_mm, inset_mm)
    ox.table_cell_margins(t, 0 if bleed else lm, 0 if bleed else rm, 0 if bleed else inset_mm, 0)
    boxes = []
    for (f, va), row in zip(fracs, t.rows):
        ox.row_height(row, avail * f / total)
        cell = row.cells[0]
        cell.vertical_alignment = va
        boxes.append(Box(cell, g, width - lm - rm, (lm, rm) if bleed else (0.0, 0.0)))
    return boxes


def _rule(box: Box, color: str, width_frac: float = 0.4, size_pt: float = 2.0, align=AL.CENTER) -> None:
    """Short horizontal accent line (bottom border of an empty paragraph with side indents)."""
    p = box.para(size=4, align=align, after=6)
    ox.para_border(p, "bottom", size_pt, color)
    side = box.width * (1 - width_frac)
    if align == AL.CENTER:
        p.paragraph_format.left_indent = Mm(side / 2)
        p.paragraph_format.right_indent = Mm(side / 2)
    else:
        p.paragraph_format.right_indent = Mm(side)


def _write(cell: _Cell, g: Geom, text: str, size: float = 10, bold: bool = False, color: str | None = None,
           align=AL.LEFT, label: str = "", italic: bool = False) -> None:
    """Fill a table cell: optional small grey label line, then the value."""
    b = Box(cell, g, 0)
    if label:
        b.para(label, 7, False, GREY, align)
    b.para(text, size, bold, color, align, italic=italic)


def _kv_table(box: Box, g: Geom, rows: list[tuple[str, str]], width: float, label_fill: str,
              border: str = "BFBFBF", label_color: str = "000000") -> Table:
    t = box.table(len(rows), 2, [width * 0.38, width * 0.62])
    ox.table_borders(t, "single", 0.5, border)
    for (k, v), row in zip(rows, t.rows):
        _write(row.cells[0], g, k, 10, True, label_color)
        ox.cell_shade(row.cells[0], label_fill)
        _write(row.cells[1], g, v, 10)
    return t


def _sign_table(box: Box, g: Geom, f: CoverFields, width: float, head_fill: str, head_color: str,
                sign_row: bool = True) -> Table:
    names = [("Hazırlayan", f.prepared_by), ("Kontrol Eden", f.checked_by), ("Onaylayan", f.approved_by)]
    t = box.table(3 if sign_row else 2, 3, [width / 3] * 3)
    ox.table_borders(t, "single", 0.5, "BFBFBF")
    for i, (k, v) in enumerate(names):
        _write(t.rows[0].cells[i], g, k, 9, True, head_color, AL.CENTER)
        ox.cell_shade(t.rows[0].cells[i], head_fill)
        _write(t.rows[1].cells[i], g, v, 10, align=AL.CENTER)
        if sign_row:
            _write(t.rows[2].cells[i], g, "İmza:", 8, color=GREY)
    if sign_row:
        ox.row_height(t.rows[2], 12, exact=False)
    return t


def _info(f: CoverFields) -> list[tuple[str, str]]:
    return [("Doküman No", f.doc_no), ("Revizyon", f.revision), ("Tarih", f.date)]


# ---------------------------------------------------------------- designs

def _klasik(doc: DocxDocument, f: CoverFields, accent: str, g: Geom) -> None:
    top, mid, bot = frame(doc, g, [(0.2, VA.TOP), (0.42, VA.CENTER), (0.38, VA.BOTTOM)])
    if f.logo_path:
        top.picture(f.logo_path, min(60, top.width), 22)
    if f.company:
        top.para(f.company, 14, True, accent, before=4)
    mid.para(f.title or " ", 28, True, accent, after=6)
    if f.subtitle:
        mid.para(f.subtitle, 15, False, GREY, after=6)
    _rule(mid, accent)
    for k, v in (("Proje", f.project), ("Müşteri", f.customer)):
        if v:
            mid.para(f"{k}: {v}", 12, after=2)
    w = min(110, bot.width)
    _kv_table(bot, g, _info(f), w, tint(accent, 0.85))
    bot.para(size=6)
    _sign_table(bot, g, f, bot.width, tint(accent, 0.85), "000000")
    if f.notes:
        bot.para(f.notes, 8, color=GREY, before=4, italic=True)


def _modern_bant(doc: DocxDocument, f: CoverFields, accent: str, g: Geom) -> None:
    top, gap, band, det, foot = frame(
        doc, g, [(0.10, VA.BOTTOM), (0.12, VA.TOP), (0.30, VA.CENTER), (0.38, VA.TOP), (0.10, VA.CENTER)], bleed=True)
    if f.logo_path:
        top.picture(f.logo_path, 50, 16, AL.LEFT)
    if f.company:
        top.para(f.company.upper(), 11, True, accent, AL.LEFT)
    ox.cell_shade(band.cell, accent)
    band.para(f.title or " ", 30, True, "FFFFFF", AL.LEFT, after=4)
    if f.subtitle:
        band.para(f.subtitle, 15, False, "FFFFFF", AL.LEFT)
    det.para(size=8)
    for k, v in (("Proje", f.project), ("Müşteri", f.customer), ("Hazırlayan", f.prepared_by),
                 ("Kontrol Eden", f.checked_by), ("Onaylayan", f.approved_by)):
        if v:
            p = det.para("", 11, align=AL.LEFT, after=3)
            ox.set_run_font(p.add_run(f"{k}: "), g.font, 11, True, color=accent)
            ox.set_run_font(p.add_run(v), g.font, 11)
    if f.notes:
        det.para(f.notes, 9, color=GREY, align=AL.LEFT, before=6, italic=True)
    ox.cell_shade(foot.cell, tint(accent, 0.8))
    parts = [p for p in (f.doc_no, f"Rev. {f.revision}" if f.revision else "", f.date) if p]
    foot.para("   |   ".join(parts) or " ", 10, True, accent, AL.LEFT)


def _minimal(doc: DocxDocument, f: CoverFields, accent: str, g: Geom) -> None:
    head, mid, bot = frame(doc, g, [(0.55, VA.BOTTOM), (0.25, VA.TOP), (0.20, VA.BOTTOM)])
    _rule(head, accent, 0.15, 3.0, AL.LEFT)
    head.para(f.title or " ", 34, False, "202020", AL.LEFT, after=4)
    if f.subtitle:
        head.para(f.subtitle, 14, False, GREY, AL.LEFT)
    mid.para(size=10)
    for v in (f.project, f.customer):
        if v:
            mid.para(v, 11, False, GREY, AL.LEFT, after=2)
    if f.company:
        bot.para(f.company, 10, True, align=AL.LEFT, after=2)
    line = "  ·  ".join(p for p in (f.doc_no, f"Rev. {f.revision}" if f.revision else "", f.date) if p)
    if line:
        bot.para(line, 9, color=GREY, align=AL.LEFT)
    if f.prepared_by:
        bot.para(f"Hazırlayan: {f.prepared_by}", 9, color=GREY, align=AL.LEFT)


def _kurumsal_logo(doc: DocxDocument, f: CoverFields, accent: str, g: Geom) -> None:
    top, mid, info, sign = frame(doc, g, [(0.13, VA.TOP), (0.37, VA.CENTER), (0.28, VA.CENTER), (0.22, VA.BOTTOM)])
    w = top.width
    t = top.table(1, 2, [w * 0.5, w * 0.5])
    ox.table_borders(t, "single", 2.25, accent, ("bottom",))
    c0, c1 = t.rows[0].cells
    c0.vertical_alignment = c1.vertical_alignment = VA.BOTTOM
    b0 = Box(c0, g, w * 0.5)
    if not (f.logo_path and b0.picture(f.logo_path, w * 0.45, 20, AL.LEFT)):
        b0.para("LOGO", 16, True, tint(accent, 0.5), AL.LEFT)
    Box(c1, g, w * 0.5).para(f.company or " ", 13, True, accent, AL.RIGHT, after=3)
    tb = mid.table(1, 1, [mid.width])
    cell = tb.rows[0].cells[0]
    ox.cell_borders(cell, "single", 6, accent, ("left",))
    ox.cell_shade(cell, LIGHT)
    ox.cell_margins(cell, 8, 4, 6, 6)
    b = Box(cell, g, mid.width)
    b.para(f.title or " ", 26, True, accent, AL.LEFT, after=4)
    if f.subtitle:
        b.para(f.subtitle, 14, False, GREY, AL.LEFT)
    rows = [("Proje", f.project), ("Müşteri", f.customer)] + _info(f)
    _kv_table(info, g, rows, info.width * 0.8, tint(accent, 0.85), label_color=accent)
    _sign_table(sign, g, f, sign.width, accent, "FFFFFF")


def _teknik_antet(doc: DocxDocument, f: CoverFields, accent: str, g: Geom) -> None:
    inset = 5.0
    top, mid, bot = frame(doc, g, [(0.12, VA.TOP), (0.43, VA.CENTER), (0.45, VA.BOTTOM)], inset_mm=inset,
                          outline_pt=1.5)
    if f.logo_path:
        top.picture(f.logo_path, 45, 16, AL.LEFT)
    if f.company:
        top.para(f.company, 11, True, align=AL.LEFT)
    mid.para(f.title or " ", 26, True, accent, after=6)
    if f.subtitle:
        mid.para(f.subtitle, 14, color=GREY, after=4)
    if f.project:
        mid.para(f.project, 12)
    w = bot.width
    t = bot.table(5, 4, [w * 0.27, w * 0.27, w * 0.23, w * 0.23])
    ox.table_borders(t, "single", 0.75, "000000")
    ox.table_borders(t, "single", 1.5, "000000", ("top", "left", "bottom", "right"))
    r = t.rows
    _write(r[0].cells[0], g, f.company, 10, True, label="Firma")
    title_cell = r[0].cells[1].merge(r[0].cells[2])
    _write(title_cell, g, f.title, 11, True, accent, label="Doküman Adı")
    _write(r[0].cells[3], g, f.doc_no, 10, True, label="Doküman No")
    for i, (k, v) in enumerate((("Proje", f.project), ("Müşteri", f.customer), ("Revizyon", f.revision),
                                ("Tarih", f.date))):
        _write(r[1].cells[i], g, v, 10, label=k)
    for i, k in enumerate(("Hazırlayan", "Kontrol Eden", "Onaylayan", "Notlar")):
        _write(r[2].cells[i], g, k, 8, True, align=AL.CENTER)
        ox.cell_shade(r[2].cells[i], tint(accent, 0.85) if accent.upper() != "000000" else "E7E6E6")
    for i, v in enumerate((f.prepared_by, f.checked_by, f.approved_by)):
        _write(r[3].cells[i], g, v, 10, align=AL.CENTER)
        _write(r[4].cells[i], g, "İmza / Tarih:", 7, color=GREY)
    notes = r[3].cells[3].merge(r[4].cells[3])
    _write(notes, g, f.notes, 8, italic=True)
    ox.row_height(r[4], 14, exact=False)


def _buyuk_gorsel(doc: DocxDocument, f: CoverFields, accent: str, g: Geom) -> None:
    top, img, bot = frame(doc, g, [(0.22, VA.TOP), (0.62, VA.CENTER), (0.16, VA.BOTTOM)])
    if f.company:
        top.para(f.company.upper(), 10, True, accent, AL.LEFT, after=2)
    top.para(f.title or " ", 26, True, "202020", AL.LEFT, after=2)
    if f.subtitle:
        top.para(f.subtitle, 13, color=GREY, align=AL.LEFT)
    avail_h = (g.text_h - FRAME_RESERVE_MM) * 0.62 - 6
    if not (f.image_path and img.picture(f.image_path, img.width, avail_h)):
        t = img.table(1, 1, [img.width])
        ox.row_height(t.rows[0], avail_h)
        c = t.rows[0].cells[0]
        c.vertical_alignment = VA.CENTER
        ox.cell_shade(c, tint(accent, 0.9))
        Box(c, g, img.width).para("Görsel", 20, True, tint(accent, 0.45))
    w = bot.width
    t = bot.table(1, 4, [w * 0.34, w * 0.26, w * 0.14, w * 0.26])
    ox.table_borders(t, "single", 2.0, accent, ("top",))
    for cell, (k, v) in zip(t.rows[0].cells, [("Proje", f.project), ("Doküman No", f.doc_no),
                                              ("Rev.", f.revision), ("Tarih", f.date)]):
        _write(cell, g, v, 10, True, label=k)
    if f.logo_path:
        bot.picture(f.logo_path, 40, 12, AL.RIGHT)


@dataclass(frozen=True)
class CoverDesign:
    """A registered cover design."""

    name: str
    description: str
    build: Callable[[DocxDocument, CoverFields, str, Geom], None]
    accent: str = "1F3864"


COVERS: dict[str, CoverDesign] = {c.name: c for c in (
    CoverDesign("Klasik", "Ortalanmış başlık, bilgi tablosu ve imza satırı.", _klasik, "1F3864"),
    CoverDesign("Modern Bant", "Sayfa genişliğinde renkli başlık bandı.", _modern_bant, "0B5394"),
    CoverDesign("Minimal", "Sola dayalı, bol boşluklu sade kapak.", _minimal, "2E75B6"),
    CoverDesign("Kurumsal Logo", "Üstte logo ve firma, kutulu başlık, imza tablosu.", _kurumsal_logo, "0B5394"),
    CoverDesign("Teknik Antet", "Çerçeve ve teknik resim antedi (Hazırlayan/Kontrol/Onay).", _teknik_antet,
                "000000"),
    CoverDesign("Büyük Görsel", "Büyük kapak görseli, altta bilgi şeridi.", _buyuk_gorsel, "1F6F5C"),
)}
COVERS_VERSION = 1  # bump when designs change (thumbnail cache key)


def build_cover(doc: DocxDocument, cover_name: str, fields: CoverFields, accent: str | None = None,
                geom: Geom | None = None) -> None:
    """Append the cover's content to the end of ``doc``'s body (caller adds the section break)."""
    design = COVERS[cover_name]
    acc = (accent or design.accent).lstrip("#").upper()
    if len(acc) != 6:
        acc = design.accent
    design.build(doc, fields, acc, geom or Geom.from_doc(doc))
