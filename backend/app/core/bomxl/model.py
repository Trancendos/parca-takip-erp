"""SolidWorks BOM -> parts list + fastener list. Pure logic, no Excel, no GUI.

Two input layouts:
  A) a Level column ("1", "1.1", "1.3.5.1"),
  B) no Level column; the depth comes from the leading spaces of the file name (2 spaces = 1 level).
Delimiter (comma, tab, semicolon) and encoding (UTF-8, UTF-8-BOM, UTF-16, Windows-1254) are detected.
Columns are matched by header name, never by position.
"""
from __future__ import annotations

import csv
import io
import json
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

CONFIG_PATH = Path(__file__).with_name("fasteners.json")

NOT_SPECIFIED = "Belirtilmemiş"
BLANK_TEMIN = "Belirtilmemiş"
ASM_EXTS = (".sldasm", ".asm")


def load_config(path: str | Path | None = None) -> dict:
    return json.loads(Path(path or CONFIG_PATH).read_text(encoding="utf-8"))


# ------------------------------------------------------------ text helpers

_FOLD = str.maketrans({"ı": "i", "İ": "i", "ş": "s", "Ş": "s", "ğ": "g", "Ğ": "g", "ü": "u", "Ü": "u",
                       "ö": "o", "Ö": "o", "ç": "c", "Ç": "c"})


def fold(s: str) -> str:
    """Header key: Turkish letters folded, lower case, only letters and digits."""
    s = unicodedata.normalize("NFC", str(s or "")).translate(_FOLD).lower()
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", s)


HEADERS = {
    "level": ["level", "seviye", "duzey", "lvl"],
    "name": ["dosyaadi", "filename", "dosya", "file", "name", "parcaadi", "componentname"],
    "qty": ["referencecount", "refcount", "adet", "qty", "quantity", "miktar"],
    "material": ["malzeme", "material"],
    "weight": ["agirlik", "weight", "kutle", "mass"],
    "revision": ["revizyon", "revision", "rev"],
    "temin": ["teminsekli", "temin", "teminturu", "procurement"],
    "coating": ["kaplamabilgisi", "kaplama", "coating", "finish", "yuzeyislem"],
}


def map_header(cells: list[str]) -> dict[str, int]:
    keys = [fold(c) for c in cells]
    out: dict[str, int] = {}
    for field_, aliases in HEADERS.items():
        for alias in aliases:
            if alias in keys and keys.index(alias) not in out.values():
                out[field_] = keys.index(alias)
                break
    return out


def decode(data: bytes) -> str:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16")
    if data[:3] == b"\xef\xbb\xbf":
        return data[3:].decode("utf-8")
    if len(data) > 3 and data[1:2] == b"\x00" and data[3:4] == b"\x00":
        return data.decode("utf-16-le")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1254")


def sniff_delimiter(text: str) -> str:
    for line in text.splitlines():
        if line.strip():
            counts = {d: line.count(d) for d in ("\t", ";", ",")}
            best = max(counts, key=counts.get)
            return best if counts[best] else ","
    return ","


def num(v) -> float | None:
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(" ", "")
    if not s:
        return None
    if "," in s and "." in s:          # 1.819,64 or 1,819.64
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    else:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def num_text(x: float) -> str:
    """3.0 -> '3', 3.20 -> '3.2'."""
    return f"{x:.4f}".rstrip("0").rstrip(".")


# ------------------------------------------------------------ data

@dataclass
class Line:
    """One BOM row."""
    index: int
    level: str
    depth: int
    name: str
    qty: float
    material: str = ""
    weight: float | None = None
    revision: str = ""
    temin: str = ""
    coating: str = ""
    parent: int | None = None          # index of the parent line
    parent_name: str = ""              # parent assembly without extension
    total: float = 0.0                 # qty x all parent quantities

    @property
    def is_assembly(self) -> bool:
        return self.name.lower().endswith(ASM_EXTS)

    @property
    def stem(self) -> str:
        return strip_ext(self.name)


@dataclass
class Fastener:
    category: str
    size: str
    standard: str
    definition: str
    qty: float
    d: float = 0.0                     # thread / bolt diameter
    length: float = 0.0
    parts: list[float] = field(default_factory=list)   # quantities of the merged rows
    note: str = ""
    names: list[str] = field(default_factory=list)

    @property
    def key(self) -> tuple[str, str, str]:
        return self.category, self.standard, self.size


@dataclass
class Warning_:
    kind: str                          # no_temin | no_washer | maybe_fastener | bad_row
    name: str
    detail: str = ""

    def text(self) -> str:
        return {
            "no_temin": f"Temin şekli boş: {self.name}",
            "no_washer": f"Listede pulu yok: {self.name} cıvatalar",
            "maybe_fastener": f"Bağlantı elemanı olabilir, kalıba uymadı: {self.name}",
            "bad_row": f"Okunamayan satır: {self.name} {self.detail}".strip(),
        }.get(self.kind, f"{self.kind}: {self.name}")


@dataclass
class Bom:
    source: str
    lines: list[Line]
    parts: list[Line]
    fasteners: list[Fastener]
    warnings: list[Warning_]

    @property
    def root(self) -> str:
        for ln in self.lines:
            if ln.depth == 0:
                return ln.stem
        return Path(self.source).stem

    @property
    def short_root(self) -> str:
        """T01_0700_0000 -> T01_0700 (trailing all-zero group dropped)."""
        r = re.sub(r"[_\-]0+$", "", self.root)
        return r or self.root

    def fastener_totals(self) -> dict[str, tuple[int, float]]:
        out: dict[str, tuple[int, float]] = {}
        for f in self.fasteners:
            n, q = out.get(f.category, (0, 0.0))
            out[f.category] = (n + 1, q + f.qty)
        return out

    def temin_counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for p in self.parts:
            k = p.temin or BLANK_TEMIN
            out[k] = out.get(k, 0) + 1
        return out


def strip_ext(name: str) -> str:
    return re.sub(r"\.(sldasm|sldprt|asm|prt|step|stp)$", "", name.strip(), flags=re.I)


# ------------------------------------------------------------ reading

def read_table(data: bytes, filename: str = "") -> list[list[str]]:
    """Rows of cells as text. .xlsx through openpyxl, everything else as delimited text."""
    if filename.lower().endswith((".xlsx", ".xlsm")) or data[:2] == b"PK":
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        ws = wb.worksheets[0]
        rows = []
        for r in ws.iter_rows(values_only=True):
            rows.append(["" if v is None else (num_text(v) if isinstance(v, float) else str(v)) for v in r])
        wb.close()
        return rows
    text = decode(data)
    delim = sniff_delimiter(text)
    return [row for row in csv.reader(io.StringIO(text), delimiter=delim)]


def parse_lines(rows: list[list[str]], warnings: list[Warning_] | None = None) -> list[Line]:
    """Rows -> lines with depth, parent and total quantity."""
    warnings = warnings if warnings is not None else []
    hdr_i, cols = -1, {}
    for i, r in enumerate(rows[:30]):
        m = map_header(r)
        if "name" in m:
            hdr_i, cols = i, m
            break
    if hdr_i < 0:
        raise ValueError("Başlık satırı bulunamadı (Dosya Adı sütunu yok).")

    def cell(r: list[str], key: str) -> str:
        i = cols.get(key)
        return r[i] if i is not None and i < len(r) and r[i] is not None else ""

    has_level = "level" in cols and any(cell(r, "level").strip() for r in rows[hdr_i + 1:])
    lines: list[Line] = []
    for r in rows[hdr_i + 1:]:
        raw_name = cell(r, "name")
        name = raw_name.strip()
        if not name:
            continue
        level = cell(r, "level").strip() if has_level else ""
        if has_level and level:
            depth = level.count(".")
        else:
            indent = len(raw_name) - len(raw_name.lstrip(" "))
            depth = indent // 2
        qty = num(cell(r, "qty"))
        if qty is None or qty <= 0:
            if cell(r, "qty").strip():
                warnings.append(Warning_("bad_row", name, f"adet '{cell(r, 'qty')}'"))
            qty = 1.0
        mat = cell(r, "material").strip()
        if mat.lower().replace(" ", "") in ("material<notspecified>", "malzeme<belirtilmemiş>"):
            mat = NOT_SPECIFIED
        lines.append(Line(index=len(lines), level=level, depth=depth, name=name, qty=qty, material=mat,
                          weight=num(cell(r, "weight")), revision=cell(r, "revision").strip(),
                          temin=cell(r, "temin").strip(), coating=cell(r, "coating").strip()))
    _link(lines)
    if not has_level:
        _number_levels(lines)
    return lines


def _link(lines: list[Line]) -> None:
    stack: list[Line] = []
    for ln in lines:
        while stack and stack[-1].depth >= ln.depth:
            stack.pop()
        if stack:
            p = stack[-1]
            ln.parent, ln.parent_name, ln.total = p.index, p.stem, ln.qty * p.total
        else:
            ln.total = ln.qty
        stack.append(ln)


def _number_levels(lines: list[Line]) -> None:
    """Format B: SolidWorks-style level numbers from the tree (1, 1.1, 1.2, 1.2.1 ...)."""
    counters: list[int] = []
    for ln in lines:
        d = ln.depth
        counters = counters[: d + 1]
        while len(counters) <= d:
            counters.append(0)
        counters[d] += 1
        ln.level = ".".join(str(c) for c in counters)


# ------------------------------------------------------------ classification

class Classifier:
    def __init__(self, config: dict | None = None):
        self.cfg = config or load_config()
        self.rules = [(re.compile(f["pattern"], re.I), f) for f in self.cfg["fasteners"]]
        words = "|".join(re.escape(w) for w in self.cfg.get("maybe_fastener_words", []))
        self.maybe = re.compile(rf"\b(?:{words})\b", re.I) if words else None

    def match(self, name: str) -> Fastener | None:
        for rx, f in self.rules:
            m = rx.search(name)
            if not m:
                continue
            groups = [num_text(num(g)) if g and num(g) is not None else (g or "") for g in m.groups()]
            size = f["size"]
            for i, g in enumerate(groups, 1):
                size = size.replace(f"{{inner{i}}}", self.cfg["washer_inner"].get(g, g)).replace(f"{{{i}}}", g)
            d = num(groups[0]) or 0.0
            length = (num(groups[1]) or 0.0) if len(groups) > 1 else 0.0
            if f["category"] == "Pul":       # sort washers by their bolt size
                bolt = self.cfg["washer_to_bolt"].get(size.split()[-1], "")
                d = num(bolt[1:]) if bolt else d
            return Fastener(category=f["category"], size=size, standard=f["standard"],
                            definition=f["definition"], qty=0.0, d=d or 0.0, length=length)
        return None

    def maybe_fastener(self, name: str) -> bool:
        return bool(self.maybe and self.maybe.search(name))

    def washer_bolt(self, f: Fastener) -> str:
        return self.cfg["washer_to_bolt"].get(f.size.split()[-1], "")


def build_bom(lines: list[Line], source: str = "", config: dict | None = None,
              warnings: list[Warning_] | None = None) -> Bom:
    clf = Classifier(config)
    cfg = clf.cfg
    warnings = list(warnings or [])
    parts: list[Line] = []
    merged: dict[tuple, Fastener] = {}
    for ln in lines:
        f = clf.match(ln.name)
        if f is None:
            if ln.is_assembly and not ln.temin:
                ln.temin = "Montaj"
            parts.append(ln)
            if clf.maybe_fastener(ln.name):
                warnings.append(Warning_("maybe_fastener", ln.name))
            elif not ln.temin and not ln.is_assembly:
                warnings.append(Warning_("no_temin", ln.name))
            continue
        g = merged.get(f.key)
        if g is None:
            merged[f.key] = g = f
        g.parts.append(ln.total)
        g.names.append(ln.name)
        g.qty += ln.total

    order = {c: i for i, c in enumerate(cfg.get("category_order", []))}
    fasteners = sorted(merged.values(), key=lambda f: (order.get(f.category, 99), f.d, f.length, f.size, f.standard))
    for f in fasteners:
        if len(f.parts) > 1:
            n = len(f.parts)
            word = "İki" if n == 2 else str(n)
            f.note = f"{word} satır birleştirildi ({' + '.join(num_text(q) for q in f.parts)})"
    washer_bolts = {clf.washer_bolt(f) for f in fasteners if f.category == "Pul"}
    missing: list[str] = []
    for f in fasteners:
        if f.category == "Cıvata":
            bolt = f"M{num_text(f.d)}"
            if bolt not in washer_bolts:
                f.note = "; ".join(x for x in (f.note, "Listede pulu yok") if x)
                if bolt not in missing:
                    missing.append(bolt)
    warnings += [Warning_("no_washer", b) for b in missing]
    return Bom(source=source, lines=lines, parts=parts, fasteners=fasteners, warnings=warnings)


def load_bom(data: bytes, filename: str = "", config: dict | None = None) -> Bom:
    warnings: list[Warning_] = []
    lines = parse_lines(read_table(data, filename), warnings)
    if not lines:
        raise ValueError("BOM'da satır yok.")
    return build_bom(lines, filename, config, warnings)


def load_bom_file(path: str | Path, config: dict | None = None) -> Bom:
    p = Path(path)
    return load_bom(p.read_bytes(), p.name, config)


def preview(bom: Bom) -> dict:
    """Small summary for the UI."""
    ft = bom.fastener_totals()
    return {
        "source": bom.source, "root": bom.root, "short_root": bom.short_root,
        "parts": len(bom.parts), "fastener_kinds": len(bom.fasteners),
        "fastener_total": sum(f.qty for f in bom.fasteners),
        "by_category": {k: {"kinds": v[0], "qty": v[1]} for k, v in ft.items()},
        "by_temin": bom.temin_counts(),
        "warnings": [{"kind": w.kind, "name": w.name, "detail": w.detail, "text": w.text()} for w in bom.warnings],
    }
