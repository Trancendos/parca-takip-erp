"""Blocks -> Word (.docx). Uses the montaj_editor docgen pieces (profiles, covers, header/footer, styles).

Numbers (headings, Şekil 1-2, A7 labels) are written as text, computed by blocks.py, so the file reads the same
in Word and LibreOffice. The table of contents and the figure list are Word fields with a cached list of entries;
Word fills in the page numbers when it opens the file (updateFields is set).
"""
from __future__ import annotations

import io
from dataclasses import dataclass, field, fields
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import docx
from docx.document import Document as DocxDocument
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT as VA
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH as AL
from docx.enum.text import WD_BREAK, WD_TAB_ALIGNMENT, WD_TAB_LEADER
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor
from docx.table import Table, _Cell
from docx.text.paragraph import Paragraph

from . import blocks as B
from . import ooxml as ox
from .builder import _set_update_fields, _tiny_break, apply_section_props, apply_styles, write_header_footer
from .covers import COVERS, GREY, CoverDesign, CoverFields, Geom, _kv_table, _write, build_cover, frame, tint
from .profile import FormatProfile, HeadingFormat, builtin_profiles

HEAD_FILL = "D9D9D9"
LABEL_FILL = "F2F2F2"


# ---------------------------------------------------------------- profiles and the approval cover

def profiles() -> dict[str, FormatProfile]:
    ps = builtin_profiles()
    montaj = FormatProfile(
        name="Montaj (Times)", margin_top=22, margin_bottom=18, margin_left=22, margin_right=18,
        header_distance=8, footer_distance=8, body_font="Times New Roman", body_size=12, line_spacing=1.0,
        space_after=4,
        headings=[HeadingFormat("Times New Roman", 12, True, "", 12, 6),
                  HeadingFormat("Times New Roman", 12, True, "", 10, 6),
                  HeadingFormat("Times New Roman", 12, True, "", 8, 4)],
        caption_font="Times New Roman", caption_size=11, caption_italic=False, table_style="Table Grid",
        header_text="{title}||Doküman No: {doc_no}   Rev.: {rev}", footer_text="|Sayfa {page} / {pages}|",
        page_number_format="", header_line=True)
    return {montaj.name: montaj, **ps}


@dataclass
class Fields(CoverFields):
    """Cover values plus the title and date of each signer (approval-table cover)."""
    prepared_title: str = ""
    checked_title: str = ""
    approved_title: str = ""
    prepared_date: str = ""
    checked_date: str = ""
    approved_date: str = ""


def _onay(doc: DocxDocument, f: CoverFields, accent: str, g: Geom) -> None:
    """Centred title, project line, document info table and a Hazırlayan / Kontrol Eden / Onaylayan grid."""
    top, mid, bot = frame(doc, g, [(0.16, VA.TOP), (0.34, VA.CENTER), (0.5, VA.TOP)])
    if f.logo_path:
        top.picture(f.logo_path, min(60, top.width), 22)
    if f.company:
        top.para(f.company, 13, True, before=4)
    mid.para(f.title or " ", 24, True, after=6)
    if f.subtitle:
        mid.para(f.subtitle, 13, after=2)
    if f.project:
        mid.para(f"Proje: {f.project}", 13, after=2)
    if f.customer:
        mid.para(f"Müşteri: {f.customer}", 12, after=2)
    w = min(120, bot.width)
    _kv_table(bot, g, [("Doküman No", f.doc_no), ("Revizyon", f.revision), ("Tarih", f.date)], w, HEAD_FILL,
              "808080")
    bot.para(size=22)
    get = lambda k: getattr(f, k, "")   # noqa: E731  (plain CoverFields has no signer titles)
    t = bot.table(5, 4, [bot.width * 0.16] + [bot.width * 0.28] * 3)
    ox.table_borders(t, "single", 0.5, "808080")
    heads = ["", "Hazırlayan", "Kontrol Eden", "Onaylayan"]
    rows = [("Ad Soyad", ("prepared_by", "checked_by", "approved_by")),
            ("Unvan", ("prepared_title", "checked_title", "approved_title")),
            ("Tarih", ("prepared_date", "checked_date", "approved_date")),
            ("İmza", ("", "", ""))]
    for i, h in enumerate(heads):
        _write(t.rows[0].cells[i], g, h, 9, True, align=AL.CENTER)
        ox.cell_shade(t.rows[0].cells[i], HEAD_FILL)
    for r, (label, keys) in enumerate(rows, 1):
        _write(t.rows[r].cells[0], g, label, 9, True)
        ox.cell_shade(t.rows[r].cells[0], LABEL_FILL)
        for c, k in enumerate(keys, 1):
            _write(t.rows[r].cells[c], g, get(k) if k else "", 9, align=AL.CENTER)
    ox.row_height(t.rows[4], 14, exact=False)
    if f.notes:
        bot.para(f.notes, 8, color=GREY, before=6, italic=True)


COVERS.setdefault("Onay Tablolu", CoverDesign(
    "Onay Tablolu", "Ortalanmış başlık, doküman bilgi tablosu ve Ad Soyad / Unvan / Tarih / İmza onay tablosu.",
    _onay, "000000"))


def cover_list() -> list[dict]:
    return [{"name": c.name, "description": c.description} for c in COVERS.values()]


# ---------------------------------------------------------------- rich text

@dataclass
class _Run:
    text: str
    b: bool = False
    i: bool = False
    u: bool = False
    sub: bool = False
    sup: bool = False
    br: bool = False


@dataclass
class _Para:
    runs: list[_Run]
    kind: str = "p"            # p | li
    depth: int = 0
    ordered: bool = False
    index: int = 0


class _Html(HTMLParser):
    """Cleaned HTML (blocks.clean_html) -> paragraphs of runs; lists keep depth and item number."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.paras: list[_Para] = []
        self.fmt = {"b": 0, "i": 0, "u": 0, "sub": 0, "sup": 0}
        self.lists: list[list] = []      # [ordered, counter]
        self.cur: _Para | None = None

    def _para(self, kind: str = "p") -> _Para:
        if kind == "li" and self.lists:
            lst = self.lists[-1]
            lst[1] += 1
            p = _Para([], "li", len(self.lists) - 1, lst[0], lst[1])
        else:
            p = _Para([], "p", max(len(self.lists) - 1, 0))
        self.paras.append(p)
        self.cur = p
        return p

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in self.fmt:
            self.fmt[tag] += 1
        elif tag == "p":
            self._para("p")
        elif tag in ("ol", "ul"):
            self.lists.append([tag == "ol", 0])
            self.cur = None
        elif tag == "li":
            self._para("li")
        elif tag == "br":
            (self.cur or self._para()).runs.append(_Run("", br=True))

    def handle_endtag(self, tag: str) -> None:
        if tag in self.fmt:
            self.fmt[tag] = max(0, self.fmt[tag] - 1)
        elif tag in ("ol", "ul"):
            if self.lists:
                self.lists.pop()
            self.cur = None
        elif tag in ("p", "li"):
            self.cur = None

    def handle_data(self, data: str) -> None:
        if not data:
            return
        if self.cur is None:
            if not data.strip():
                return
            self._para("li" if False else "p")
        f = self.fmt
        self.cur.runs.append(_Run(data, f["b"] > 0, f["i"] > 0, f["u"] > 0, f["sub"] > 0, f["sup"] > 0))


def parse_html(raw: str) -> list[_Para]:
    p = _Html()
    p.feed(raw or "")
    p.close()
    return p.paras


def _alpha(n: int) -> str:
    return B.letters(n).lower()


class Out:
    """Where paragraphs go: the document body or a table cell (reusing the cell's first empty paragraph)."""

    def __init__(self, target: Any):
        self.target = target
        self.fresh = isinstance(target, _Cell)

    def para(self, style: str | None = None) -> Paragraph:
        if self.fresh:
            self.fresh = False
            p = self.target.paragraphs[0]
            if style:
                p.style = style
            return p
        return self.target.add_paragraph(style=style)


def write_rich(out: Out, raw: str, empty_ok: bool = True) -> int:
    """Write rich text; returns the number of paragraphs. Lists are numbered as text (1. 2. / a) b) / •)."""
    paras = parse_html(raw)
    n = 0
    for pr in paras:
        if not pr.runs and pr.kind == "p" and not empty_ok:
            continue
        p = out.para()
        n += 1
        pf = p.paragraph_format
        if pr.kind == "li":
            ind = 7 + 7 * pr.depth
            pf.left_indent, pf.first_line_indent = Mm(ind), Mm(-7)
            pf.tab_stops.add_tab_stop(Mm(ind))
            if pr.ordered:
                mark = f"{pr.index}." if pr.depth % 2 == 0 else f"{_alpha(pr.index)})"
            else:
                mark = "•" if pr.depth % 2 == 0 else "–"
            p.add_run(mark + "\t")
            pf.space_after = Pt(2)
        elif pr.depth:
            pf.left_indent = Mm(7 + 7 * pr.depth)
        for r in pr.runs:
            if r.br:
                p.add_run().add_break()
                continue
            run = p.add_run(r.text)
            run.bold, run.italic, run.underline = r.b or None, r.i or None, r.u or None
            if r.sub:
                run.font.subscript = True
            if r.sup:
                run.font.superscript = True
    if not n and empty_ok:
        out.para()
        n = 1
    return n


# ---------------------------------------------------------------- tables

def _repeat_header(row) -> None:
    trpr = row._tr.get_or_add_trPr()
    el = OxmlElement("w:tblHeader")
    el.set(qn("w:val"), "true")
    trpr.append(el)


def _cant_split(row) -> None:
    trpr = row._tr.get_or_add_trPr()
    el = OxmlElement("w:cantSplit")
    el.set(qn("w:val"), "true")
    trpr.insert(0, el)


def _cell_text(cell: _Cell, text: str, bold: bool = False, align=AL.CENTER, size: float | None = None) -> None:
    p = cell.paragraphs[0]
    p.alignment = align
    pf = p.paragraph_format
    pf.space_before, pf.space_after = Pt(1), Pt(1)
    lines = str(text or "").split("\n")
    for k, line in enumerate(lines):
        r = p.add_run(line)
        r.bold = bold or None
        if size:
            r.font.size = Pt(size)
        if k < len(lines) - 1:
            r.add_break()
    cell.vertical_alignment = VA.CENTER


def _grid(doc: DocxDocument, nrows: int, widths: list[float]) -> Table:
    t = doc.add_table(rows=nrows, cols=len(widths))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    ox.table_fixed(t, widths)
    return t


def _title_row(t: Table, text: str) -> None:
    row = t.rows[0]
    merged = row.cells[0].merge(row.cells[-1])
    _cell_text(merged, text, True)
    _repeat_header(row)
    _cant_split(row)


@dataclass
class Ctx:
    doc: DocxDocument
    profile: FormatProfile
    meta: dict
    blocks: list[dict]
    images: dict[int, bytes]          # image id -> picture bytes (balloons already drawn)
    labels: dict[str, str]
    figs: dict[str, str]
    heads: dict[str, dict]
    cells: dict[int, bytes] = field(default_factory=dict)   # smaller pictures for parts-table cells
    orphans: list[str] = field(default_factory=list)       # pictures with balloons whose row is gone
    body_started: bool = False
    after_front: bool = False         # the last block was a front-matter page (toc, figure list ...)

    @property
    def text_w(self) -> float:
        return self.profile.text_width_mm()

    @property
    def text_h(self) -> float:
        return self.profile.page_mm()[1] - self.profile.margin_top - self.profile.margin_bottom


def _picture(p: Paragraph, data: bytes, max_w: float, max_h: float) -> bool:
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as im:
            w, h = im.size
    except Exception:                       # noqa: BLE001 - a broken picture becomes a placeholder
        return False
    if not w or not h:
        return False
    k = min(max_w / w, max_h / h)
    p.add_run().add_picture(io.BytesIO(data), width=Mm(w * k), height=Mm(h * k))
    return True


def _placeholder(out: Out, text: str) -> None:
    p = out.para()
    p.alignment = AL.CENTER
    p.paragraph_format.space_before = Pt(18)
    p.paragraph_format.space_after = Pt(18)
    r = p.add_run(f"Foto konulacak: {text}" if text else "Foto konulacak")
    r.italic = True
    for side in ("top", "bottom", "left", "right"):
        ox.para_border(p, side, 0.75, "808080", 6)


def _parts(ctx: Ctx, b: dict) -> None:
    rows = b.get("rows", [])
    tw = ctx.text_w
    widths = [tw * x for x in (0.11, 0.19, 0.23, 0.11, 0.13, 0.23)]
    t = _grid(ctx.doc, 2 + len(rows), widths)
    _title_row(t, b.get("title") or "")
    for i, h in enumerate(B.PARTS_COLUMNS):
        c = t.rows[1].cells[i]
        _cell_text(c, h, True, AL.CENTER, size=max(ctx.profile.body_size - 2, 8))
        ox.cell_shade(c, LABEL_FILL)
    _repeat_header(t.rows[1])
    _cant_split(t.rows[1])
    for r, row in zip(rows, t.rows[2:]):
        _cant_split(row)
        vals = [ctx.labels.get(r["id"], ""), r.get("part_no") or "-", r.get("name") or "", r.get("qty") or "",
                r.get("torque") or "-"]
        for i, v in enumerate(vals):
            _cell_text(row.cells[i], v)
        cell = row.cells[5]
        cell.vertical_alignment = VA.CENTER
        img = ctx.cells.get(r.get("image_id") or 0) or ctx.images.get(r.get("image_id") or 0)
        p = cell.paragraphs[0]
        p.alignment = AL.CENTER
        if not (img and _picture(p, img, widths[5] - 4, 24)):
            ox.row_height(row, 14, exact=False)
    ctx.doc.add_paragraph()


def _table(ctx: Ctx, b: dict) -> None:
    rows = b.get("rows") or [[""]]
    ncol = max(len(r) for r in rows)
    title = (b.get("title") or "").strip()
    off = 1 if title else 0
    t = _grid(ctx.doc, len(rows) + off, [ctx.text_w / ncol] * ncol)
    if title:
        _title_row(t, title)
    hr = b.get("header_rows", 1)
    for ri, (vals, row) in enumerate(zip(rows, t.rows[off:])):
        head = ri < hr
        if head:
            _repeat_header(row)
        _cant_split(row)
        for ci in range(ncol):
            v = vals[ci] if ci < len(vals) else ""
            _cell_text(row.cells[ci], v, head, AL.CENTER if head else AL.LEFT)
            if head:
                ox.cell_shade(row.cells[ci], LABEL_FILL)
    ctx.doc.add_paragraph()


def _box(ctx: Ctx, b: dict) -> None:
    t = _grid(ctx.doc, 1, [ctx.text_w])
    ox.table_cell_margins(t, 2.5, 2.5, 1.5, 1.5)
    write_rich(Out(t.rows[0].cells[0]), b.get("html", ""))
    ctx.doc.add_paragraph()


def _figure(ctx: Ctx, b: dict) -> None:
    cap = b.get("caption") or ""
    img = ctx.images.get(b.get("image_id") or 0)
    p = ctx.doc.add_paragraph()
    p.alignment = AL.CENTER
    p.paragraph_format.keep_with_next = True
    w = ctx.text_w * (b.get("width") or 80) / 100
    if not (img and _picture(p, img, w, ctx.text_h * 0.62)):
        p._p.getparent().remove(p._p)
        _placeholder(Out(ctx.doc), cap)
    c = ctx.doc.add_paragraph(style="Caption")
    c.alignment = AL.CENTER
    _bookmark(c, _mark(b["id"]), len(ctx.figs) + 1 + list(ctx.figs).index(b["id"]))
    c.add_run(f"Şekil {ctx.figs[b['id']]}" + (f" – {cap}" if cap else ""))
    _bookmark_end(c, len(ctx.figs) + 1 + list(ctx.figs).index(b["id"]))


def _title(ctx: Ctx, text: str) -> Paragraph:
    """Front-matter title: looks like a heading, stays out of the table of contents."""
    p = ctx.doc.add_paragraph()
    p.alignment = AL.CENTER
    h = ctx.profile.heading(1)
    ox.set_run_font(p.add_run(text), h.font, h.size, True, color=h.color or None)
    p.paragraph_format.space_after = Pt(12)
    if ctx.body_started:
        p.paragraph_format.page_break_before = True
    ctx.body_started = True
    return p


def _field(p: Paragraph, instr: str) -> None:
    def fc(kind: str) -> None:
        el = OxmlElement("w:fldChar")
        el.set(qn("w:fldCharType"), kind)
        if kind == "begin":
            el.set(qn("w:dirty"), "true")
        p.add_run()._r.append(el)
    fc("begin")
    it = OxmlElement("w:instrText")
    it.set(qn("xml:space"), "preserve")
    it.text = f" {instr} "
    p.add_run()._r.append(it)
    fc("separate")


def _field_end(p: Paragraph) -> None:
    el = OxmlElement("w:fldChar")
    el.set(qn("w:fldCharType"), "end")
    p.add_run()._r.append(el)


def _field_list(ctx: Ctx, instr: str, entries: list[tuple[int, str]], empty: str) -> None:
    p = ctx.doc.add_paragraph()
    _field(p, instr)
    entries = entries or [(1, empty)]
    tw = ctx.text_w
    for i, (lvl, text) in enumerate(entries):
        if i:
            p = ctx.doc.add_paragraph()
        pf = p.paragraph_format
        pf.left_indent = Mm(6 * (lvl - 1))
        pf.space_after = Pt(2)
        pf.tab_stops.add_tab_stop(Mm(16 + 6 * (lvl - 1)))
        pf.tab_stops.add_tab_stop(Mm(tw))
        p.add_run(text)
    _field_end(p)


def _toc(ctx: Ctx) -> None:
    _title(ctx, "İÇİNDEKİLER")
    entries = [(h["level"], f"{h['number']}\t{h['text']}" if h["number"] else h["text"])
               for h in ctx.heads.values()]
    _field_list(ctx, 'TOC \\o "1-3" \\h \\z \\u', entries, "İçindekiler için alanları güncelleyin (F9).")


def _mark(block_id: str) -> str:
    return f"_Sekil{block_id}"[:40]


def _bookmark(p: Paragraph, name: str, bid: int) -> None:
    el = OxmlElement("w:bookmarkStart")
    el.set(qn("w:id"), str(bid))
    el.set(qn("w:name"), name)
    p._p.append(el)


def _bookmark_end(p: Paragraph, bid: int) -> None:
    el = OxmlElement("w:bookmarkEnd")
    el.set(qn("w:id"), str(bid))
    p._p.append(el)


def _figures(ctx: Ctx) -> None:
    """Figure list: one line per caption with a PAGEREF to the caption's bookmark. Unlike TOC \\t "Caption",
    this does not depend on the style name or list separator of the Word language that opens the file."""
    _title(ctx, "ŞEKİLLER LİSTESİ")
    figs = [b for b in ctx.blocks if b["type"] == "figure"]
    if not figs:
        ctx.doc.add_paragraph("Dokümanda şekil yok.")
        return
    tw = ctx.text_w
    for b in figs:
        p = ctx.doc.add_paragraph()
        pf = p.paragraph_format
        pf.space_after = Pt(2)
        pf.left_indent, pf.first_line_indent = Mm(0), Mm(0)
        pf.tab_stops.add_tab_stop(Mm(tw), WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS)
        p.add_run(f"Şekil {ctx.figs[b['id']]}" + (f" – {b['caption']}" if b.get("caption") else "") + "\t")
        _field(p, f"PAGEREF {_mark(b['id'])} \\h")
        p.add_run("")
        _field_end(p)


def _revisions(ctx: Ctx) -> None:
    _title(ctx, "REVİZYON GEÇMİŞİ")
    revs = ctx.meta.get("revisions") or []
    tw = ctx.text_w
    t = _grid(ctx.doc, 1 + max(len(revs), 1), [tw * 0.1, tw * 0.18, tw * 0.47, tw * 0.25])
    for i, h in enumerate(("Rev.", "Tarih", "Açıklama", "Hazırlayan")):
        _cell_text(t.rows[0].cells[i], h, True)
        ox.cell_shade(t.rows[0].cells[i], LABEL_FILL)
    _repeat_header(t.rows[0])
    for r, row in zip(revs, t.rows[1:]):
        for i, k in enumerate(("rev", "date", "desc", "by")):
            _cell_text(row.cells[i], r.get(k, ""), align=AL.LEFT if k == "desc" else AL.CENTER)
    ctx.doc.add_paragraph()


def _unit_order(ctx: Ctx) -> None:
    units = [h for h in ctx.heads.values() if h.get("unit")]
    by_pno = {h["unit"]["part_no"]: h for h in units}
    tw = ctx.text_w
    t = _grid(ctx.doc, 1 + max(len(units), 1), [tw * 0.12, tw * 0.24, tw * 0.3, tw * 0.34])
    for i, h in enumerate(("Bölüm No", "Parça Numarası", "Birim Adı", "Bağlı Olduğu Üst Birim")):
        _cell_text(t.rows[0].cells[i], h, True)
        ox.cell_shade(t.rows[0].cells[i], LABEL_FILL)
    _repeat_header(t.rows[0])
    for h, row in zip(units, t.rows[1:]):
        _cant_split(row)
        u = h["unit"]
        par = by_pno.get(u.get("parent") or "")
        if par:
            parent = f"{par['number']} ({u['parent']}) {par['unit'].get('name') or ''}".strip()
        else:
            parent = " ".join(x for x in (u.get("parent"), u.get("parent_name")) if x) or "-"
        for i, v in enumerate((h["number"], u["part_no"], u.get("name") or "", parent)):
            _cell_text(row.cells[i], v, align=AL.CENTER if i == 0 else AL.LEFT)
    ctx.doc.add_paragraph()


def _missing(ctx: Ctx) -> None:
    groups = B.missing(ctx.blocks, ctx.meta.get("number_start", 1),
                       lambda i: bool(i) and (i in ctx.images or i in ctx.cells))
    if ctx.orphans:
        groups.append({"section": "Satırı silinmiş balonlar", "items": ctx.orphans})
    if not groups:
        ctx.doc.add_paragraph("Eksik görsel yok.")
        return
    for g in groups:
        p = ctx.doc.add_paragraph()
        p.add_run(g["section"] or "Bölüm dışı").bold = True
        p.paragraph_format.keep_with_next = True
        for item in g["items"]:
            q = ctx.doc.add_paragraph()
            q.paragraph_format.left_indent, q.paragraph_format.first_line_indent = Mm(7), Mm(-7)
            q.paragraph_format.tab_stops.add_tab_stop(Mm(7))
            q.paragraph_format.space_after = Pt(1)
            q.add_run("•\t" + item)


def _heading(ctx: Ctx, b: dict) -> None:
    h = ctx.heads[b["id"]]
    text = f"{h['number']}\t{b['text']}" if h["number"] else b["text"]
    p = ctx.doc.add_heading(text, h["level"])
    p.paragraph_format.tab_stops.add_tab_stop(Mm(16))
    p.paragraph_format.keep_with_next = True
    if ctx.after_front or (h["level"] == 1 and ctx.meta.get("chapter_new_page") and ctx.body_started):
        p.paragraph_format.page_break_before = True
        prev = p._p.getprevious()     # LibreOffice adds a blank page for an empty spacer before the break
        if prev is not None and prev.tag == qn("w:p") and prev.find(qn("w:pPr") + "/" + qn("w:sectPr")) is None \
                and not "".join(x.text or "" for x in prev.iter(qn("w:t"))) and prev.find(".//" + qn("w:drawing")) is None:
            prev.getparent().remove(prev)
    ctx.body_started = True


def build(meta: dict, content: dict, images: dict[int, bytes] | None = None,
          logo: bytes | None = None, cover_image: bytes | None = None, cell_images: dict[int, bytes] | None = None,
          orphans: list[str] | None = None) -> bytes:
    """The .docx file of a document. `images` maps image ids to picture bytes (with balloons drawn)."""
    meta = {**B.clean_meta(meta), **{k: v for k, v in meta.items() if k == "template"}}
    blocks = B.clean_content(content)["blocks"]
    allp = profiles()
    profile = allp.get(meta.get("profile") or "") or next(iter(allp.values()))
    if meta.get("header_text"):
        profile.header_text = meta["header_text"]
    if meta.get("footer_text"):
        profile.footer_text = meta["footer_text"]
    start = meta.get("number_start", 1)
    doc = docx.Document()
    apply_styles(doc, profile)
    cap = doc.styles["Caption"]
    cap.font.color.rgb = RGBColor(0, 0, 0)
    cap.font.bold = False
    cap.paragraph_format.space_after = Pt(8)
    apply_section_props(doc.sections[0], profile)
    tmp: list[Path] = []
    try:
        f = Fields.from_dict({k: meta.get(k, "") for k in (fl.name for fl in fields(Fields))})
        for data, attr in ((logo, "logo_path"), (cover_image, "image_path")):
            if data:
                import tempfile
                fd = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
                fd.write(data)
                fd.close()
                tmp.append(Path(fd.name))
                setattr(f, attr, fd.name)
        cover = meta.get("cover")
        if cover and cover in COVERS:
            build_cover(doc, cover, f, meta.get("accent") or None, Geom.from_doc(doc))
            body = doc.add_section(WD_SECTION.NEW_PAGE)
            _tiny_break(doc)
        else:
            body = doc.sections[0]
        values = f.values()
        write_header_footer(body, profile, values, "NUMPAGES")
        _set_update_fields(doc)
        heads = {h["id"]: h for h in B.outline(blocks, start)}
        ctx = Ctx(doc, profile, meta, blocks, images or {}, B.row_labels(blocks, start),
                  B.figure_numbers(blocks, start), heads, cell_images or {}, list(orphans or []))
        for b in blocks:
            t = b["type"]
            front = ctx.after_front
            ctx.after_front = False
            if t == "heading":
                ctx.after_front = front
                _heading(ctx, b)
                ctx.after_front = False
            elif t == "text":
                write_rich(Out(doc), b.get("html", ""))
                ctx.body_started = True
            elif t == "box":
                _box(ctx, b)
            elif t == "table":
                _table(ctx, b)
            elif t == "figure":
                _figure(ctx, b)
            elif t == "parts":
                _parts(ctx, b)
            elif t in ("toc", "figures", "revisions"):
                {"toc": _toc, "figures": _figures, "revisions": _revisions}[t](ctx)
                ctx.after_front = True
            elif t == "unit_order":
                _unit_order(ctx)
            elif t == "missing":
                _missing(ctx)
            elif t == "page_break":
                doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
        if not blocks:
            doc.add_paragraph()
        cp = doc.core_properties
        cp.title, cp.subject, cp.author = f.title, f.subtitle, f.prepared_by
        cp.keywords, cp.comments = f.doc_no, ""
        buf = io.BytesIO()
        doc.save(buf)
        return buf.getvalue()
    finally:
        for p in tmp:
            p.unlink(missing_ok=True)
