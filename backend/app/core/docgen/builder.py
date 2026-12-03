"""Document generator (Qt-free): new documents, profile/cover application, LibreOffice previews."""
from __future__ import annotations

import copy
import hashlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path

import docx
from docx.document import Document as DocxDocument
from docx.enum.section import WD_ORIENT, WD_SECTION
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH as AL
from docx.enum.text import WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.section import Section
from docx.shared import Mm, Pt
from docx.text.paragraph import Paragraph

from . import ooxml as ox
from .covers import COVERS, COVERS_VERSION, CoverFields, Geom, build_cover
from .profile import FormatProfile, builtin_profiles, default_config_dir, fill_placeholders

SETTINGS_AFTER_UPDATEFIELDS = ("w:hdrShapeDefaults", "w:footnotePr", "w:endnotePr", "w:compat", "w:docVars",
                               "w:rsids", "m:mathPr", "w:attachedSchema", "w:themeFontLang", "w:clrSchemeMapping",
                               "w:doNotIncludeSubdocsInStats", "w:doNotAutoCompressPictures", "w:forceUpgrade",
                               "w:captions", "w:readModeInkLockDown", "w:smartTagType", "w:shapeDefaults",
                               "w:doNotEmbedSmartTags", "w:decimalSymbol", "w:listSeparator")
_PAGE_TOKEN = re.compile(r"(\{page\}|\{pages\})")


@dataclass
class DocSection:
    """One heading plus its content for :func:`new_document`."""

    title: str
    level: int = 1
    paragraphs: list[str] = field(default_factory=list)
    images: list[tuple[str, str]] = field(default_factory=list)  # (path, caption)
    table: list[dict] | None = None
    columns: list[str] | None = None
    table_caption: str = ""


# ---------------------------------------------------------------- styles & sections

def _style(doc: DocxDocument, name: str):
    try:
        return doc.styles[name]
    except KeyError:
        return None


def apply_styles(doc: DocxDocument, profile: FormatProfile) -> None:
    """Set Normal, Heading 1-3 and Caption styles from the profile (style definitions only)."""
    normal = _style(doc, "Normal")
    if normal is not None:
        ox.set_run_font(normal, profile.body_font, profile.body_size)
        pf = normal.paragraph_format
        pf.line_spacing = profile.line_spacing
        pf.space_after = Pt(profile.space_after)
    for lvl in (1, 2, 3):
        st = _style(doc, f"Heading {lvl}")
        if st is None:
            continue
        h = profile.heading(lvl)
        ox.set_run_font(st, h.font, h.size, h.bold, color=h.color or None)
        if not h.color:
            rpr = st.element.rPr
            c = rpr.find(qn("w:color")) if rpr is not None else None
            if c is not None:
                rpr.remove(c)
        st.paragraph_format.space_before = Pt(h.space_before)
        st.paragraph_format.space_after = Pt(h.space_after)
    cap = _style(doc, "Caption")
    if cap is None:
        cap = doc.styles.add_style("Caption", WD_STYLE_TYPE.PARAGRAPH)
        if normal is not None:
            cap.base_style = normal
    ox.set_run_font(cap, profile.caption_font, profile.caption_size, italic=profile.caption_italic)


def apply_section_props(section: Section, profile: FormatProfile, flip: bool = False) -> None:
    """Page size, orientation and margins; ``flip`` keeps a section rotated against the profile."""
    w, h = profile.page_mm()
    if flip:
        w, h = h, w
    section.orientation = WD_ORIENT.LANDSCAPE if w > h else WD_ORIENT.PORTRAIT
    section.page_width, section.page_height = Mm(w), Mm(h)
    section.top_margin, section.bottom_margin = Mm(profile.margin_top), Mm(profile.margin_bottom)
    section.left_margin, section.right_margin = Mm(profile.margin_left), Mm(profile.margin_right)
    section.header_distance, section.footer_distance = Mm(profile.header_distance), Mm(profile.footer_distance)


def _clear(part_el) -> None:
    for child in list(part_el):
        if child.tag in (qn("w:p"), qn("w:tbl"), qn("w:sdt")):
            part_el.remove(child)


def _emit(p: Paragraph, text: str, values: dict[str, str], pages_field: str, font: tuple[str, float],
          color: str) -> None:
    """Write text into ``p``: {page}/{pages} become fields, other placeholders are filled."""
    for part in _PAGE_TOKEN.split(text):
        if part == "{page}":
            ox.add_field(p, "PAGE", "1", font)
        elif part == "{pages}":
            ox.add_field(p, pages_field, "1", font)
        elif part:
            ox.set_run_font(p.add_run(fill_placeholders(part, values)), font[0], font[1], color=color)


def _hf_paragraph(container, section: Section, profile: FormatProfile, text: str, values: dict[str, str],
                  pages_field: str, logo: bool, line_side: str | None) -> None:
    p = container.add_paragraph()
    ox.fmt_para(p, AL.LEFT, 0, 0, 1.0)
    tw = (section.page_width - section.left_margin - section.right_margin) / 36000.0  # EMU -> mm
    ox.add_tab_stops(p, tw / 2, tw)
    font = (profile.body_font, max(profile.body_size - 2, 7))
    if logo and profile.logo_path and Path(profile.logo_path).is_file():
        if ox.add_picture(p, profile.logo_path, 40, 10):
            p.add_run("  ")
    parts = (text or "").split("|")
    if len(parts) == 2:
        parts = [parts[0], "", parts[1]]
    for i, part in enumerate(parts[:3]):
        if i:
            p.add_run("\t")
        _emit(p, part, values, pages_field, font, "404040")
    if line_side and ((line_side == "bottom" and profile.header_line) or (line_side == "top" and profile.footer_line)):
        ox.para_border(p, line_side, 0.75, "808080", 4)


def write_header_footer(section: Section, profile: FormatProfile, values: dict[str, str],
                        pages_field: str = "NUMPAGES") -> None:
    """Replace the section's own header/footer with the profile's texts and page number."""
    foot = (profile.footer_text or "").split("|")
    if profile.page_number_format:
        foot = foot + [""] * (3 - len(foot)) if len(foot) != 2 else [foot[0], "", foot[1]]
        foot[2] = (foot[2] + "   " if foot[2] else "") + profile.page_number_format
    footer_text = "|".join(foot[:3]) if any(foot) else ""
    hdr, ftr = section.header, section.footer
    hdr.is_linked_to_previous = False
    ftr.is_linked_to_previous = False
    _clear(hdr._element)
    _clear(ftr._element)
    _hf_paragraph(hdr, section, profile, profile.header_text, values, pages_field, True, "bottom")
    _hf_paragraph(ftr, section, profile, footer_text, values, pages_field, False, "top")
    if profile.first_page_different:
        section.different_first_page_header_footer = True
        for part in (section.first_page_header, section.first_page_footer):
            part.is_linked_to_previous = False
            _clear(part._element)
            part.add_paragraph()


def _set_update_fields(doc: DocxDocument) -> None:
    st = doc.settings.element
    if st.find(qn("w:updateFields")) is not None:
        return
    el = OxmlElement("w:updateFields")
    el.set(qn("w:val"), "true")
    for tag in SETTINGS_AFTER_UPDATEFIELDS:
        try:
            succ = st.find(qn(tag))
        except KeyError:
            succ = None
        if succ is not None:
            succ.addprevious(el)
            return
    st.append(el)


def _tiny_break(doc: DocxDocument) -> None:
    """Shrink the last section-break paragraph so it never pushes the cover to two pages."""
    ps = doc.element.body.xpath("./w:p[w:pPr/w:sectPr]")
    if ps:
        ox.tiny_paragraph(Paragraph(ps[-1], doc._body))


def _values(fields: CoverFields | dict | None, fallback_title: str = "") -> dict[str, str]:
    if isinstance(fields, CoverFields):
        v = fields.values()
    else:
        v = dict(fields or {})
        v.setdefault("rev", v.get("revision", ""))
    if not v.get("title"):
        v["title"] = fallback_title
    for k in ("title", "subtitle", "project", "customer", "doc_no", "rev", "revision", "date", "company"):
        v.setdefault(k, "")
    return v


# ---------------------------------------------------------------- new documents

def _add_toc(doc: DocxDocument, entries: list[tuple[int, str]]) -> None:
    """TOC heading + complex TOC field; cached result lists the headings (Word refreshes on open)."""
    head = doc.add_paragraph("İçindekiler")
    if _style(doc, "TOC Heading") is not None:
        head.style = "TOC Heading"
    p = doc.add_paragraph()
    r = p.add_run()
    fc = OxmlElement("w:fldChar")
    fc.set(qn("w:fldCharType"), "begin")
    fc.set(qn("w:dirty"), "true")
    r._r.append(fc)
    it = OxmlElement("w:instrText")
    it.set(qn("xml:space"), "preserve")
    it.text = ' TOC \\o "1-3" \\h \\z \\u '
    p.add_run()._r.append(it)
    fc = OxmlElement("w:fldChar")
    fc.set(qn("w:fldCharType"), "separate")
    p.add_run()._r.append(fc)
    entries = entries or [(1, "İçindekiler tablosunu güncellemek için F9'a basın.")]
    for i, (lvl, text) in enumerate(entries):
        if i:
            p = doc.add_paragraph()
        p.paragraph_format.left_indent = Mm(6 * (lvl - 1))
        p.paragraph_format.space_after = Pt(2)
        p.add_run(text)
    fc = OxmlElement("w:fldChar")
    fc.set(qn("w:fldCharType"), "end")
    p.add_run()._r.append(fc)
    p.add_run().add_break(WD_BREAK.PAGE)


def _numbered(sections: list[DocSection], number: bool) -> list[tuple[DocSection, str, int]]:
    """(section, heading text, chapter) with 1. / 1.2 / 1.2.3 numbering."""
    cnt = [0, 0, 0]
    out = []
    for s in sections:
        lvl = min(max(s.level, 1), 3)
        cnt[lvl - 1] += 1
        for i in range(lvl, 3):
            cnt[i] = 0
        num = f"{cnt[0]}." if lvl == 1 else ".".join(str(c) for c in cnt[:lvl])
        out.append((s, f"{num} {s.title}" if number else s.title, max(cnt[0], 1)))
    return out


def _table_style(doc: DocxDocument, name: str) -> str | None:
    for n in (name, "Table Grid"):
        st = _style(doc, n)
        if st is not None and st.type == WD_STYLE_TYPE.TABLE:
            return n
    return None


def _add_table(doc: DocxDocument, profile: FormatProfile, rows: list[dict], columns: list[str] | None) -> None:
    cols = list(columns or [])
    if not cols:
        for r in rows:
            cols += [k for k in r if k not in cols]
    if not cols:
        return
    t = doc.add_table(rows=1 + len(rows), cols=len(cols))
    style = _table_style(doc, profile.table_style)
    if style:
        t.style = style
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    for i, c in enumerate(cols):
        cell = t.rows[0].cells[i]
        cell.text = str(c)
        for r in cell.paragraphs[0].runs:
            r.font.bold = True
    hdr = t.rows[0]._tr.get_or_add_trPr()
    th = OxmlElement("w:tblHeader")
    th.set(qn("w:val"), "true")
    hdr.append(th)
    for ri, row in enumerate(rows, start=1):
        for ci, c in enumerate(cols):
            v = row.get(c, "")
            t.rows[ri].cells[ci].text = "" if v is None else str(v)


def _add_sections(doc: DocxDocument, profile: FormatProfile, items: list[tuple[DocSection, str, int]]) -> None:
    tw = profile.text_width_mm()
    max_h = (profile.page_mm()[1] - profile.margin_top - profile.margin_bottom) * 0.6
    fig: dict[int, int] = {}
    tab: dict[int, int] = {}
    for s, heading, ch in items:
        doc.add_heading(heading, min(max(s.level, 1), 3))
        for text in s.paragraphs:
            doc.add_paragraph(text)
        for path, caption in s.images:
            fig[ch] = fig.get(ch, 0) + 1
            p = doc.add_paragraph()
            p.alignment = AL.CENTER
            p.paragraph_format.keep_with_next = True
            if not ox.add_picture(p, path, min(tw, 170 if tw < 250 else tw * 0.7), max_h):
                p.add_run(f"Foto konulacak: {caption or Path(str(path)).name}").italic = True
                ox.para_border(p, "top")
                ox.para_border(p, "bottom")
            label = f"Şekil {ch}-{fig[ch]}" + (f" – {caption}" if caption else "")
            cap = doc.add_paragraph(label, style="Caption")
            cap.alignment = AL.CENTER
        if s.table:
            tab[ch] = tab.get(ch, 0) + 1
            cap = doc.add_paragraph(f"Tablo {ch}-{tab[ch]} – {s.table_caption or s.title}", style="Caption")
            cap.paragraph_format.keep_with_next = True
            _add_table(doc, profile, s.table, s.columns)
            doc.add_paragraph()


def new_document(profile: FormatProfile, cover_name: str | None, fields: CoverFields,
                 sections: list[DocSection] | None = None, toc: bool = True, accent: str | None = None,
                 number_headings: bool = True) -> DocxDocument:
    """Cover (own section, no header) + optional TOC + numbered body."""
    doc = docx.Document()
    apply_styles(doc, profile)
    toc_h = _style(doc, "TOC Heading")
    if toc_h is not None:
        h1 = profile.heading(1)
        ox.set_run_font(toc_h, h1.font, h1.size, h1.bold, color=h1.color or None)
    apply_section_props(doc.sections[0], profile)
    if cover_name:
        build_cover(doc, cover_name, fields, accent, Geom.from_doc(doc))
        body = doc.add_section(WD_SECTION.NEW_PAGE)
        _tiny_break(doc)
    else:
        body = doc.sections[0]
    # PAGE/NUMPAGES count the cover too; SECTIONPAGES would not be computed by LibreOffice.
    write_header_footer(body, profile, _values(fields), "NUMPAGES")
    items = _numbered(sections or [], number_headings)
    if toc:
        _add_toc(doc, [(min(max(s.level, 1), 3), h) for s, h, _ in items])
        _set_update_fields(doc)
    _add_sections(doc, profile, items)
    if not items and not toc:
        doc.add_paragraph()  # the body section needs at least one paragraph
    cp = doc.core_properties
    cp.title, cp.subject, cp.author, cp.comments = fields.title, fields.subtitle, fields.prepared_by, ""
    cp.last_modified_by, cp.keywords = fields.prepared_by, fields.doc_no
    return doc


# ---------------------------------------------------------------- existing documents

def _check_paths(src: str | Path, dst: str | Path) -> tuple[Path, Path]:
    s, d = Path(src), Path(dst)
    if d.resolve() == s.resolve():
        raise ValueError("Hedef dosya kaynakla aynı olamaz.")
    return s, d


def _has_own_header(section: Section) -> bool:
    return bool(section._sectPr.xpath("./w:headerReference|./w:footerReference"))


def _starts_with_cover(doc: DocxDocument) -> bool:
    """True if section 0 is a cover made here: one frame table, then the section-break paragraph."""
    body = list(doc.element.body)
    for i, e in enumerate(body):
        if e.tag == qn("w:p") and e.xpath("./w:pPr/w:sectPr"):
            return i == 1 and body[0].tag == qn("w:tbl")
    return False


def apply_profile(src_docx: str | Path, profile: FormatProfile, dst_docx: str | Path,
                  fields: CoverFields | dict | None = None, header_footer: bool = True) -> Path:
    """Write ``dst_docx`` = ``src_docx`` with profile styles and section setup; text/runs untouched."""
    src, dst = _check_paths(src_docx, dst_docx)
    doc = docx.Document(str(src))
    apply_styles(doc, profile)
    secs = list(doc.sections)
    base_land = secs[0].page_width is not None and secs[0].page_height is not None and \
        secs[0].page_width > secs[0].page_height
    for s in secs:
        land = s.page_width is not None and s.page_height is not None and s.page_width > s.page_height
        apply_section_props(s, profile, flip=land != base_land)
    if header_footer:
        values = _values(fields, doc.core_properties.title or src.stem)
        cover = _starts_with_cover(doc)
        own = [s for i, s in enumerate(secs) if _has_own_header(s) and not (i == 0 and cover)]
        if not own:  # nothing defined: the first section, or the one after a generated cover
            own = [secs[1] if cover else secs[0]]
        for s in own:
            write_header_footer(s, profile, values, "NUMPAGES")
    dst.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(dst))
    return dst


def add_cover(src_docx: str | Path, cover_name: str, fields: CoverFields, dst_docx: str | Path,
              accent: str | None = None) -> Path:
    """Write ``dst_docx`` = cover section + the untouched content of ``src_docx``."""
    src, dst = _check_paths(src_docx, dst_docx)
    doc = docx.Document(str(src))
    body = doc.element.body
    old = list(body.iterchildren())
    first_sp = body.xpath("./w:p/w:pPr/w:sectPr | ./w:sectPr")[0]
    build_cover(doc, cover_name, fields, accent, _geom(doc, Section(first_sp, doc.part)))
    new = [e for e in body.iterchildren() if not any(e is o for o in old)]
    anchor = old[0]
    for e in new:
        anchor.addprevious(e)
    sp = copy.deepcopy(first_sp)
    for e in sp.xpath("./w:headerReference|./w:footerReference|./w:titlePg|./w:pgNumType|./w:type|./w:cols"
                      "|./w:pgBorders|./w:lnNumType|./w:sectPrChange"):
        sp.remove(e)
    brk = OxmlElement("w:p")
    ppr = OxmlElement("w:pPr")
    ppr.append(sp)
    brk.append(ppr)
    anchor.addprevious(brk)
    ox.tiny_paragraph(Paragraph(brk, doc._body))
    typ = first_sp.find(qn("w:type"))
    if typ is not None and typ.get(qn("w:val")) not in ("nextPage", "evenPage", "oddPage"):
        first_sp.remove(typ)  # body must start on a new page after the cover
    dst.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(dst))
    return dst


def _geom(doc: DocxDocument, s: Section) -> Geom:
    mm = lambda v, d: v.mm if v is not None else d  # noqa: E731
    g = Geom.from_doc(doc)
    g.width, g.height = mm(s.page_width, 210), mm(s.page_height, 297)
    g.left, g.right = mm(s.left_margin, 25), mm(s.right_margin, 20)
    g.top, g.bottom = mm(s.top_margin, 25), mm(s.bottom_margin, 20)
    return g


# ---------------------------------------------------------------- LibreOffice rendering

_LO_LOCK = threading.Lock()


def find_soffice() -> str | None:
    """Path of LibreOffice's soffice, or None."""
    for name in ("soffice", "libreoffice"):
        p = shutil.which(name)
        if p:
            return p
    for p in ("/Applications/LibreOffice.app/Contents/MacOS/soffice",
              r"C:\Program Files\LibreOffice\program\soffice.exe",
              r"C:\Program Files (x86)\LibreOffice\program\soffice.exe"):
        if Path(p).is_file():
            return p
    return None


def docx_to_pdf(docx_path: str | Path, out_dir: str | Path, timeout: float = 180) -> Path | None:
    """Convert with a private LibreOffice profile; None if soffice is missing or fails."""
    exe = find_soffice()
    if not exe:
        return None
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    prof = Path(tempfile.gettempdir()) / "montaj_editor_lo_profile"
    cmd = [exe, f"-env:UserInstallation={prof.as_uri()}", "--headless", "--norestore", "--nologo",
           "--nodefault", "--nolockcheck", "--convert-to", "pdf", "--outdir", str(out_dir), str(docx_path)]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform.startswith("win") else 0
    with _LO_LOCK:
        try:
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout,
                           check=False, creationflags=flags)
        except (OSError, subprocess.SubprocessError):
            return None
    pdf = out_dir / (Path(docx_path).stem + ".pdf")
    return pdf if pdf.is_file() and pdf.stat().st_size > 0 else None


def render_pdf_page(pdf_path: str | Path, page: int = 0, dpi: int = 60) -> tuple[bytes, int] | None:
    """(PNG bytes of ``page``, page count); page is clamped to the document."""
    try:
        import pymupdf
        with pymupdf.open(str(pdf_path)) as pdf:
            n = pdf.page_count
            if n == 0:
                return None
            pix = pdf[min(max(page, 0), n - 1)].get_pixmap(dpi=dpi)
            return pix.tobytes("png"), n
    except Exception:
        return None


def render_preview(docx_path: str | Path, page: int = 0, dpi: int = 60) -> bytes | None:
    """PNG of one page of a .docx via LibreOffice + PyMuPDF; None without LibreOffice."""
    res = render_preview_ex(docx_path, page, dpi)
    return res[0] if res else None


def render_preview_ex(docx_path: str | Path, page: int = 0, dpi: int = 60) -> tuple[bytes, int] | None:
    """Like :func:`render_preview` but also returns the page count."""
    with tempfile.TemporaryDirectory(prefix="docgen_") as tmp:
        pdf = docx_to_pdf(docx_path, tmp)
        return render_pdf_page(pdf, page, dpi) if pdf else None


def save_pdf(docx_path: str | Path, pdf_path: str | Path) -> Path | None:
    """Export a .docx to ``pdf_path``; None without LibreOffice or on failure."""
    with tempfile.TemporaryDirectory(prefix="docgen_") as tmp:
        pdf = docx_to_pdf(docx_path, tmp)
        if not pdf:
            return None
        Path(pdf_path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(pdf, pdf_path)
    return Path(pdf_path)


def sample_sections() -> list[DocSection]:
    """Placeholder body used for previews."""
    lorem = ("Bu paragraf önizleme için örnek metindir. Gövde yazı tipi, satır aralığı ve paragraf "
             "sonrası boşluk seçili profilden gelir.")
    return [
        DocSection("GENEL BİLGİLER", 1, [lorem, lorem]),
        DocSection("Kullanılan Aletler", 2, [lorem],
                   table=[{"No": "1", "Alet": "Alet Adı", "Adet": "1"}, {"No": "2", "Alet": "Alet Adı", "Adet": "2"}],
                   table_caption="Alet listesi"),
        DocSection("MONTAJ", 1, [lorem]),
    ]


def cover_thumbnail(cover_name: str, cache_dir: str | Path | None = None, accent: str | None = None,
                    profile: FormatProfile | None = None, dpi: int = 30) -> bytes | None:
    """PNG of a sample cover (page 1); cached as ``cache_dir/cover_thumbs/*.png``. None without LibreOffice."""
    design = COVERS[cover_name]
    prof = profile or builtin_profiles()["Standart A4"]
    key = hashlib.sha1(repr((cover_name, accent or design.accent, prof.page_size, prof.orientation, prof.body_font,
                             COVERS_VERSION, dpi)).encode()).hexdigest()[:12]
    cache = Path(cache_dir or default_config_dir()) / "cover_thumbs" / f"{key}.png"
    if cache.is_file():
        return cache.read_bytes()
    with tempfile.TemporaryDirectory(prefix="docgen_thumb_") as tmp:
        path = Path(tmp) / "kapak.docx"
        new_document(prof, cover_name, CoverFields.sample(), None, toc=False, accent=accent).save(str(path))
        png = render_preview(path, 0, dpi)
    if png:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(png)
    return png


__all__ = [
    "COVERS", "CoverFields", "DocSection", "FormatProfile", "add_cover", "apply_profile", "apply_styles",
    "cover_thumbnail", "docx_to_pdf", "find_soffice", "new_document", "render_pdf_page", "render_preview",
    "render_preview_ex",
    "sample_sections", "save_pdf", "write_header_footer",
]
