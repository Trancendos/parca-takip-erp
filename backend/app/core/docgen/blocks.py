"""Document content model, HTML clean-up, numbering/labels and the ready-made templates (no DB).

A document is `meta` (cover and header values, format, revisions) plus `content = {"blocks": [...]}`. Every
block has `id` and `type`:

    heading     {level 1-3, text, numbered (default true), unit?: {part_no, name, parent, parent_name}}
    text        {html}                 rich text: p, br, b, i, u, sub, sup, ol, ul, li (nothing else survives)
    box         {html}                 the same text inside a framed box (montaj adımları, özel hususlar)
    table       {title, rows: [[str]], header_rows}
    figure      {image_id | null, caption, width (% of the text width)}   no image = "Foto konulacak" frame
    parts       {title, rows: [{id, part_no, name, qty, torque, image_id}]}  labels come from the unit letter
    toc, figures, revisions, unit_order, missing, page_break   generated when the document is written

A level-1 heading with `unit` starts a unit section; unit sections get letters A, B ... Z, AA ... in document
order, and a parts table inside one labels its rows <letter><n>. Labels are never stored: balloons keep the row
id and every view computes the label, so moving a unit or a row cannot leave an old number behind.
"""
from __future__ import annotations

import html
import re
import uuid
from html.parser import HTMLParser
from typing import Any, Iterable

MAX_BLOCKS = 5000
MAX_HTML = 200_000
MAX_TEXT = 1000
MAX_ROWS = 2000
MAX_COLS = 20
BLOCK_TYPES = ("heading", "text", "box", "table", "figure", "parts", "toc", "figures", "revisions", "unit_order",
               "missing", "page_break")
AUTO_TYPES = ("toc", "figures", "revisions", "unit_order", "missing", "page_break")
PARTS_COLUMNS = ("Montaj Sıra Nu.", "Parça Numarası", "Parça Tanımı", "Parça Miktarı", "Cıvata Tork Değerleri (Nm)",
                 "Ürün Görseli")


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def letters(n: int) -> str:
    """1 -> A, 26 -> Z, 27 -> AA (spreadsheet column style)."""
    out = ""
    while n > 0:
        n, r = divmod(n - 1, 26)
        out = chr(65 + r) + out
    return out


# ---------------------------------------------------------------- HTML clean-up

_ALLOWED = {"p", "br", "b", "i", "u", "sub", "sup", "ol", "ul", "li"}
_ALIAS = {"strong": "b", "em": "i", "div": "p", "ins": "u", "h1": "p", "h2": "p", "h3": "p", "h4": "p",
          "blockquote": "p", "pre": "p"}
_VOID = {"br"}
_DROP_CONTENT = {"script", "style", "head", "title", "template", "iframe", "object", "noscript", "svg", "math"}


class _Cleaner(HTMLParser):
    """Keeps a small tag set without attributes; everything else becomes plain text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.stack: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in _DROP_CONTENT:
            self.skip += 1
            return
        if self.skip:
            return
        t = _ALIAS.get(tag, tag)
        if t not in _ALLOWED:
            return
        if t in _VOID:
            self.out.append("<br>")
            return
        if t == "p" and "p" in self.stack:          # no nested paragraphs: close the open one
            self._close("p")
        if t == "li" and self.stack and self.stack[-1] == "li":
            self._close("li")
        self.out.append(f"<{t}>")
        self.stack.append(t)

    def handle_startendtag(self, tag: str, attrs) -> None:
        if _ALIAS.get(tag, tag) == "br" and not self.skip:
            self.out.append("<br>")

    def handle_endtag(self, tag: str) -> None:
        if tag in _DROP_CONTENT:
            self.skip = max(0, self.skip - 1)
            return
        if self.skip:
            return
        t = _ALIAS.get(tag, tag)
        if t in self.stack and t not in _VOID:
            self._close(t)

    def _close(self, t: str) -> None:
        while self.stack:
            top = self.stack.pop()
            self.out.append(f"</{top}>")
            if top == t:
                break

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self.out.append(html.escape(data, quote=False))

    def result(self) -> str:
        while self.stack:
            self.out.append(f"</{self.stack.pop()}>")
        return "".join(self.out)


def clean_html(raw: Any) -> str:
    """Rich text from the editor reduced to the allowed tags (stored XSS cannot get through)."""
    if not isinstance(raw, str) or not raw:
        return ""
    c = _Cleaner()
    c.feed(raw[:MAX_HTML])
    c.close()
    out = c.result()
    return re.sub(r"<(b|i|u|sub|sup)></\1>", "", out)


def html_text(raw: str) -> str:
    """Plain text of cleaned HTML (for warnings and search)."""
    return html.unescape(re.sub(r"<[^>]+>", " ", raw or "")).strip()


# ---------------------------------------------------------------- validation

def _s(v: Any, n: int = MAX_TEXT) -> str:
    return ("" if v is None else str(v)).replace("\x00", "")[:n]


def _int_or_none(v: Any) -> int | None:
    try:
        i = int(v)
    except (TypeError, ValueError):
        return None
    return i if i > 0 else None


def _unit(v: Any) -> dict | None:
    if not isinstance(v, dict) or not _s(v.get("part_no")).strip():
        return None
    return {k: _s(v.get(k), 300).strip() for k in ("part_no", "name", "parent", "parent_name")}


def clean_block(b: Any) -> dict | None:
    if not isinstance(b, dict) or b.get("type") not in BLOCK_TYPES:
        return None
    t = b["type"]
    bid = _s(b.get("id"), 40).strip() or new_id()
    out: dict[str, Any] = {"id": bid, "type": t}
    if t == "heading":
        try:
            level = int(b.get("level") or 1)
        except (TypeError, ValueError):
            level = 1
        out.update(level=min(max(level, 1), 3), text=_s(b.get("text"), 500), numbered=b.get("numbered") is not False)
        u = _unit(b.get("unit")) if out["level"] == 1 else None
        if u:
            out["unit"] = u
    elif t in ("text", "box"):
        out["html"] = clean_html(b.get("html"))
    elif t == "table":
        rows = b.get("rows") if isinstance(b.get("rows"), list) else []
        rows = [[_s(c, 4000) for c in (r if isinstance(r, list) else [])[:MAX_COLS]] for r in rows[:MAX_ROWS]]
        width = max((len(r) for r in rows), default=1) or 1
        rows = [r + [""] * (width - len(r)) for r in rows] or [[""]]
        try:
            hr = int(b.get("header_rows", 1))
        except (TypeError, ValueError):
            hr = 1
        out.update(title=_s(b.get("title"), 300), rows=rows, header_rows=min(max(hr, 0), len(rows)))
    elif t == "figure":
        try:
            width = float(b.get("width") or 80)
        except (TypeError, ValueError):
            width = 80.0
        out.update(image_id=_int_or_none(b.get("image_id")), caption=_s(b.get("caption"), 500),
                   width=min(max(width, 10.0), 100.0))
    elif t == "parts":
        rows = []
        for r in (b.get("rows") if isinstance(b.get("rows"), list) else [])[:MAX_ROWS]:
            if not isinstance(r, dict):
                continue
            rows.append({"id": _s(r.get("id"), 40).strip() or new_id(), "part_no": _s(r.get("part_no"), 200),
                         "name": _s(r.get("name"), 500), "qty": _s(r.get("qty"), 40),
                         "torque": _s(r.get("torque"), 40), "image_id": _int_or_none(r.get("image_id"))})
        out.update(title=_s(b.get("title"), 300), rows=rows)
    return out


def clean_content(content: Any) -> dict:
    blocks = content.get("blocks") if isinstance(content, dict) else None
    out, seen = [], set()
    for b in (blocks if isinstance(blocks, list) else [])[:MAX_BLOCKS]:
        c = clean_block(b)
        if c is None:
            continue
        if c["id"] in seen:            # duplicated ids (copy/paste) get a new one
            c["id"] = new_id()
        seen.add(c["id"])
        if c["type"] == "parts":
            for r in c["rows"]:
                if r["id"] in seen:
                    r["id"] = new_id()
                seen.add(r["id"])
        out.append(c)
    return {"blocks": out}


META_TEXT = ("title", "subtitle", "project", "customer", "doc_no", "revision", "date", "company", "prepared_by",
             "checked_by", "approved_by", "prepared_title", "checked_title", "approved_title", "prepared_date",
             "checked_date", "approved_date", "notes", "header_text", "footer_text")


def clean_meta(meta: Any) -> dict:
    m = meta if isinstance(meta, dict) else {}
    out: dict[str, Any] = {k: _s(m.get(k), 500) for k in META_TEXT}
    out["profile"] = _s(m.get("profile"), 100)
    out["cover"] = _s(m.get("cover"), 100)
    accent = _s(m.get("accent"), 7)
    out["accent"] = accent if re.fullmatch(r"#?[0-9A-Fa-f]{6}", accent or "") else ""
    try:
        out["number_start"] = min(max(int(m.get("number_start", 1)), 0), 1)
    except (TypeError, ValueError):
        out["number_start"] = 1
    out["chapter_new_page"] = bool(m.get("chapter_new_page", False))
    out["logo_image_id"] = _int_or_none(m.get("logo_image_id"))
    out["cover_image_id"] = _int_or_none(m.get("cover_image_id"))
    revs = m.get("revisions") if isinstance(m.get("revisions"), list) else []
    out["revisions"] = [{k: _s(r.get(k), 500) for k in ("rev", "date", "desc", "by")}
                        for r in revs[:200] if isinstance(r, dict)]
    return out


# ---------------------------------------------------------------- numbering and labels

def outline(blocks: list[dict], number_start: int = 1) -> list[dict]:
    """Headings with their numbers: {id, level, number, text, chapter, letter}. `chapter` is the level-1 number
    figures count under; `letter` is the unit letter of the section the heading belongs to."""
    cnt = [number_start - 1, 0, 0]
    chapter, letter, units = 0, "", 0
    out = []
    for b in blocks:
        if b.get("type") != "heading":
            continue
        lvl = b.get("level", 1)
        number = ""
        if b.get("numbered", True):
            cnt[lvl - 1] += 1
            for i in range(lvl, 3):
                cnt[i] = 0
            number = f"{cnt[0]}." if lvl == 1 else ".".join(str(c) for c in cnt[:lvl])
        if lvl == 1:
            chapter = cnt[0] if b.get("numbered", True) else chapter
            if b.get("unit"):
                units += 1
                letter = letters(units)
            else:
                letter = ""
        out.append({"id": b["id"], "level": lvl, "number": number, "text": b.get("text", ""), "chapter": chapter,
                    "letter": letter, "unit": b.get("unit")})
    return out


def walk(blocks: list[dict], number_start: int = 1) -> Iterable[tuple[dict, dict | None]]:
    """(block, current heading info) in order; the info of a heading block is its own."""
    info = {h["id"]: h for h in outline(blocks, number_start)}
    cur: dict | None = None
    for b in blocks:
        if b.get("type") == "heading":
            cur = info.get(b["id"])
        yield b, cur


def row_labels(blocks: list[dict], number_start: int = 1) -> dict[str, str]:
    """Parts-table row id -> label (A1, A2 ... inside unit A; 1, 2 ... outside a unit section)."""
    labels: dict[str, str] = {}
    for b, h in walk(blocks, number_start):
        if b.get("type") == "parts":
            letter = h["letter"] if h else ""
            for i, r in enumerate(b.get("rows", []), 1):
                labels[r["id"]] = f"{letter}{i}"
    return labels


def figure_numbers(blocks: list[dict], number_start: int = 1) -> dict[str, str]:
    """Figure block id -> "1-2" (chapter-sequence)."""
    out, seq = {}, {}
    for b, h in walk(blocks, number_start):
        if b.get("type") == "figure":
            ch = h["chapter"] if h else 0
            seq[ch] = seq.get(ch, 0) + 1
            out[b["id"]] = f"{ch}-{seq[ch]}"
    return out


def missing(blocks: list[dict], number_start: int = 1, image_ok=lambda i: i is not None) -> list[dict]:
    """Missing pictures per level-1 section: figures without an image and parts rows without a picture."""
    out: dict[str, dict] = {}
    labels = row_labels(blocks, number_start)
    figs = figure_numbers(blocks, number_start)
    sec = None
    for b, h in walk(blocks, number_start):
        if b.get("type") == "heading" and b.get("level") == 1:
            sec = h
        title = f"{sec['number']} {sec['text']}".strip() if sec else ""
        if b.get("type") == "figure" and not image_ok(b.get("image_id")):
            out.setdefault(title, {"section": title, "items": []})["items"].append(
                f"Şekil {figs[b['id']]} – {b.get('caption') or ''}".rstrip(" –"))
        elif b.get("type") == "parts":
            for r in b.get("rows", []):
                if not image_ok(r.get("image_id")):
                    out.setdefault(title, {"section": title, "items": []})["items"].append(
                        f"{labels[r['id']]} {r.get('part_no') or '-'} {r.get('name') or ''}".strip())
    return list(out.values())


# ---------------------------------------------------------------- templates

def _h(text: str, level: int = 1, numbered: bool = True, unit: dict | None = None) -> dict:
    b = {"id": new_id(), "type": "heading", "level": level, "text": text, "numbered": numbered}
    if unit:
        b["unit"] = unit
    return b


def _t(html_: str = "<p></p>") -> dict:
    return {"id": new_id(), "type": "text", "html": html_}


def _box(html_: str) -> dict:
    return {"id": new_id(), "type": "box", "html": html_}


def _table(header: list[str], rows: int = 3, title: str = "") -> dict:
    return {"id": new_id(), "type": "table", "title": title, "header_rows": 1,
            "rows": [list(header)] + [[""] * len(header) for _ in range(rows)]}


def _fig(caption: str = "") -> dict:
    return {"id": new_id(), "type": "figure", "image_id": None, "caption": caption, "width": 80}


def _auto(t: str) -> dict:
    return {"id": new_id(), "type": t}


def _list(title: str | None = None, n: int = 1) -> str:
    head = f"<p><b>{html.escape(title)}</b></p>" if title else ""
    return head + "<ol>" + "<li></li>" * n + "</ol>"


def _front() -> list[dict]:
    return [_auto("revisions"), _auto("toc"), _auto("figures")]


def _montaj() -> list[dict]:
    return _front() + [
        _h("GENEL"),
        _h("AMAÇ", 2), _t(),
        _h("KAPSAM", 2), _t(),
        _h("ÜRÜN KIRILIMI", 2), _t(),
        _h("DOKÜMANIN KULLANIMI", 2), _t(),
        _h("MONTAJ SIRASI", 2), _t(), _auto("unit_order"),
        _h("GENEL CAN GÜVENLİĞİ", 2), _t("<ol><li></li></ol>"),
        _h("GENEL MALZEME GÜVENLİĞİ", 2), _t("<ol><li></li></ol>"),
        _h("GENEL ALET LİSTESİ", 2), _table(["Alet / Malzeme", "Ölçü / Özellik", "Açıklama"]),
        _h("TORK TABLOSU", 2), _table(["Cıvata", "Kalite", "Tork (Nm)"]),
        _h("KISALTMALAR", 2), _table(["Kısaltma", "Açıklama"], 2),
        _h("EKLER", numbered=False),
        _h("Ek-1 Eksik Görseller", 2, numbered=False), _auto("missing"),
    ]


def _bakim() -> list[dict]:
    return _front() + [
        _h("GENEL"), _h("AMAÇ", 2), _t(), _h("KAPSAM", 2), _t(), _h("SORUMLULUKLAR", 2), _t(),
        _h("EMNİYET TEDBİRLERİ"), _t(_list("Can güvenliği:") + _list("Malzeme güvenliği:")),
        _h("GEREKLİ ALET VE MALZEMELER"), _table(["Alet / Malzeme", "Ölçü / Özellik", "Adet"]),
        _h("PERİYODİK BAKIM TABLOSU"), _table(["Periyot", "Bakım işlemi", "Sorumlu", "Not"], 4),
        _h("BAKIM ADIMLARI"), _fig(), _box(_list("Bakım adımları:") + _list("Özel hususlar:")),
        _h("BAKIM SONRASI KONTROLLER"), _t("<ol><li></li></ol>"),
        _h("KAYITLAR"), _table(["Tarih", "Yapılan işlem", "Yapan", "İmza"], 4),
    ]


def _test() -> list[dict]:
    return _front() + [
        _h("AMAÇ"), _t(), _h("KAPSAM"), _t(),
        _h("REFERANS DOKÜMANLAR"), _table(["Doküman No", "Doküman Adı", "Rev."], 2),
        _h("TEST DÜZENEĞİ VE EKİPMANLAR"), _fig(), _table(["Ekipman", "Model / Seri No", "Kalibrasyon tarihi"], 2),
        _h("EMNİYET TEDBİRLERİ"), _t("<ol><li></li></ol>"),
        _h("TEST ADIMLARI"), _table(["Adım", "İşlem", "Beklenen sonuç", "Ölçülen", "Sonuç (U/UD)"], 5),
        _h("KABUL KRİTERLERİ"), _t("<ol><li></li></ol>"),
        _h("TEST SONUÇ KAYDI"), _table(["Test eden", "Tarih", "Sonuç", "İmza"], 1),
    ]


def _rapor() -> list[dict]:
    return [_auto("toc"), _h("ÖZET"), _t(), _h("GİRİŞ"), _t(), _h("YÖNTEM"), _t(), _h("BULGULAR"), _t(), _fig(),
            _h("SONUÇ VE ÖNERİLER"), _t(), _h("EKLER", numbered=False), _t()]


def _kilavuz() -> list[dict]:
    return _front() + [
        _h("GİRİŞ"), _t(), _h("GÜVENLİK UYARILARI"), _t("<ol><li></li></ol>"),
        _h("ÜRÜN TANITIMI"), _fig(), _t(), _h("Teknik özellikler", 2), _table(["Özellik", "Değer"], 4),
        _h("KURULUM"), _t("<ol><li></li></ol>"), _h("KULLANIM"), _t("<ol><li></li></ol>"),
        _h("BAKIM VE TEMİZLİK"), _t(), _h("ARIZA GİDERME"), _table(["Belirti", "Olası neden", "Çözüm"], 3),
    ]


# key: (name, description, profile, cover, number_start, chapter_new_page, blocks)
TEMPLATES: dict[str, tuple[str, str, str, str, int, bool, Any]] = {
    "montaj": ("Montaj Dokümanı", "Kapak, revizyon geçmişi, içindekiler, şekiller listesi, GENEL bölümü ve BOM'dan "
               "birim bölümleri (ürün tablosu, yeri, emniyet, birleştirme, kontroller).",
               "Montaj (Times)", "Onay Tablolu", 0, True, _montaj),
    "bakim": ("Bakım Talimatı", "Emniyet, alet listesi, periyodik bakım tablosu, adımlar ve kayıt tablosu.",
              "Standart A4", "Klasik", 1, False, _bakim),
    "test": ("Test Prosedürü", "Referanslar, test düzeneği, adım/sonuç tablosu ve kabul kriterleri.",
             "Kurumsal", "Kurumsal Logo", 1, False, _test),
    "kilavuz": ("Kullanım Kılavuzu", "Güvenlik, ürün tanıtımı, kurulum, kullanım ve arıza giderme.",
                "Standart A4", "Büyük Görsel", 1, False, _kilavuz),
    "rapor": ("Teknik Rapor", "Özet, giriş, yöntem, bulgular, sonuç; kapaksız sade rapor.",
              "Kompakt", "Minimal", 1, False, _rapor),
    "bos": ("Boş Doküman", "Yalnızca kapak ve içindekiler.", "Standart A4", "Klasik", 1, False,
            lambda: [_auto("toc"), _h("BAŞLIK"), _t()]),
}


def template_list() -> list[dict]:
    return [{"key": k, "name": v[0], "description": v[1], "profile": v[2], "cover": v[3]} for k, v in TEMPLATES.items()]


def from_template(key: str, title: str) -> tuple[dict, dict]:
    """(meta, content) of a new document."""
    name, _desc, profile, cover, start, new_page, make = TEMPLATES.get(key) or TEMPLATES["bos"]
    meta = clean_meta({"title": title, "revision": "00", "profile": profile, "cover": cover, "number_start": start,
                       "chapter_new_page": new_page,
                       "revisions": [{"rev": "00", "date": "", "desc": "İlk yayın", "by": ""}]})
    meta["template"] = key
    return meta, clean_content({"blocks": make()})


def unit_blocks(part_no: str, name: str, parent: str, parent_name: str, rows: list[dict],
                title: str | None = None) -> list[dict]:
    """The standard unit section (montaj template). `rows` = [{part_no, name, qty, torque, image_id}]."""
    where = parent or "üst montaj"
    unit = {"part_no": part_no, "name": name, "parent": parent, "parent_name": parent_name}
    prow = [{"id": new_id(), **{k: str(r.get(k) or "") for k in ("part_no", "name", "qty", "torque")},
             "image_id": r.get("image_id")} for r in rows]
    blocks = [
        _h(title or f"{part_no} MONTAJI", unit=unit),
        _h("KULLANILACAK ALET ve MALZEME LİSTESİ", 2),
        _table(["Alet / Malzeme", "Ölçü / Özellik", "Adet"]),
        _h(f"{part_no} ÜRÜN LİSTESİ", 2),
        {"id": new_id(), "type": "parts", "title": f"{part_no} MONTAJI", "rows": prow},
        _h(f"{part_no} – {where} ÜZERİNDEKİ YERİ", 2),
        _fig(f"{part_no} – {where} üzerindeki yeri"), _t(),
        _h("EMNİYET TEDBİRLERİ", 2), _t(_list("Can güvenliği:") + _list("Malzeme güvenliği:")),
        _h("MONTAJ ÖNCESİ YAPILACAK İŞLEMLER", 2), _t("<ol><li></li></ol>"),
        _h(f"{part_no} BİRLEŞTİRİLMESİ", 2),
        _fig(f"{part_no} – patlatılmış izometrik gösterim"),
        _box(_list("Montaj adımları:") + _list("Özel hususlar:")),
        _h(f"{part_no} – {where} ÜZERİNE MONTAJ", 2),
        _box(_list("Montaj adımları:") + _list("Özel hususlar:")),
        _h("MONTAJ ESNASINDA YAPILACAK ARA KONTROLLER", 2), _t("<ol><li></li></ol>"),
        _h("MONTAJ SONRASI YAPILACAK KONTROLLER", 2), _t("<ol><li></li></ol>"),
    ]
    return clean_content({"blocks": blocks})["blocks"]
