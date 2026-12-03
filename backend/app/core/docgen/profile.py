"""Document format profiles (Qt-free): page setup, fonts, header/footer, JSON storage."""
from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Iterable

PAGE_SIZES_MM: dict[str, tuple[float, float]] = {
    "A4": (210.0, 297.0),
    "A3": (297.0, 420.0),
    "Letter": (215.9, 279.4),
}
ORIENTATIONS = ("portrait", "landscape")
# Table styles that exist in python-docx's default template (and in Word's built-ins).
TABLE_STYLES: dict[str, str] = {
    "Table Grid": "Izgara",
    "Light Grid Accent 1": "Açık ızgara",
    "Light List Accent 1": "Açık liste",
    "Light Shading Accent 1": "Açık gölgeli",
    "Medium Shading 1 Accent 1": "Orta gölgeli",
}
PROFILES_FILE = "docgen_profiles.json"
_PLACEHOLDER = re.compile(r"\{(\w+)\}")


@dataclass
class HeadingFormat:
    """Font settings of one heading level."""

    font: str = "Calibri"
    size: float = 14.0
    bold: bool = True
    color: str = "1F3864"  # hex RRGGBB, "" = automatic
    space_before: float = 12.0  # pt
    space_after: float = 6.0  # pt

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> "HeadingFormat":
        return cls(**_known(cls, d or {}))


def _default_headings() -> list[HeadingFormat]:
    return [HeadingFormat(size=16), HeadingFormat(size=13, color="2E5395"), HeadingFormat(size=12)]


@dataclass
class FormatProfile:
    """A complete document format: page, fonts, styles, header/footer."""

    name: str = "Yeni profil"
    page_size: str = "A4"
    orientation: str = "portrait"
    margin_top: float = 25.0  # mm
    margin_bottom: float = 20.0
    margin_left: float = 25.0
    margin_right: float = 20.0
    header_distance: float = 10.0
    footer_distance: float = 10.0
    body_font: str = "Calibri"
    body_size: float = 11.0
    line_spacing: float = 1.15  # multiple
    space_after: float = 6.0  # pt
    headings: list[HeadingFormat] = field(default_factory=_default_headings)
    caption_font: str = "Calibri"
    caption_size: float = 9.0
    caption_italic: bool = True
    table_style: str = "Table Grid"
    # Header/footer: "|" splits left|center|right parts. Placeholders: {title} {doc_no} {rev} {date} ...
    header_text: str = "{title}|{doc_no} Rev. {rev}"
    footer_text: str = "{date}"
    page_number_format: str = "Sayfa {page} / {pages}"
    first_page_different: bool = False
    header_line: bool = False
    footer_line: bool = False
    logo_path: str = ""

    # ---------------------------------------------------------------- geometry
    def page_mm(self) -> tuple[float, float]:
        """(width, height) in mm after orientation."""
        w, h = PAGE_SIZES_MM.get(self.page_size, PAGE_SIZES_MM["A4"])
        return (max(w, h), min(w, h)) if self.orientation == "landscape" else (min(w, h), max(w, h))

    def text_width_mm(self) -> float:
        return self.page_mm()[0] - self.margin_left - self.margin_right

    def heading(self, level: int) -> HeadingFormat:
        hs = self.headings or _default_headings()
        return hs[min(max(level, 1), len(hs)) - 1]

    # ---------------------------------------------------------------- json
    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "FormatProfile":
        kw = _known(cls, d)
        kw["headings"] = [HeadingFormat.from_dict(h) for h in (d.get("headings") or [])][:3]
        while len(kw["headings"]) < 3:
            kw["headings"].append(_default_headings()[len(kw["headings"])])
        p = cls(**kw)
        if p.page_size not in PAGE_SIZES_MM:
            p.page_size = "A4"
        if p.orientation not in ORIENTATIONS:
            p.orientation = "portrait"
        return p

    def copy(self, name: str | None = None) -> "FormatProfile":
        p = FormatProfile.from_dict(json.loads(json.dumps(self.to_dict())))
        if name is not None:
            p.name = name
        return p


def _known(cls: type, d: dict[str, Any]) -> dict[str, Any]:
    names = {f.name for f in fields(cls)} - {"headings"}
    return {k: v for k, v in d.items() if k in names}


def fill_placeholders(text: str, values: dict[str, str]) -> str:
    """Replace {key} with values[key]; unknown keys stay as-is."""
    return _PLACEHOLDER.sub(lambda m: str(values.get(m.group(1), m.group(0))), text or "")


# ---------------------------------------------------------------- built-ins

def builtin_profiles() -> dict[str, FormatProfile]:
    """The read-only profiles shipped with the app."""
    std = FormatProfile(name="Standart A4")
    compact = FormatProfile(
        name="Kompakt", margin_top=15, margin_bottom=15, margin_left=18, margin_right=15,
        header_distance=7, footer_distance=7, body_font="Arial", body_size=10, line_spacing=1.0,
        space_after=3,
        headings=[HeadingFormat("Arial", 13, True, "1F3864", 8, 4), HeadingFormat("Arial", 11.5, True, "1F3864", 6, 3),
                  HeadingFormat("Arial", 10.5, True, "404040", 4, 2)],
        caption_font="Arial", caption_size=8.5, table_style="Light Grid Accent 1",
        header_text="{title}||{doc_no} Rev. {rev}", footer_text="", page_number_format="{page}/{pages}",
    )
    corporate = FormatProfile(
        name="Kurumsal", margin_top=28, margin_bottom=22, margin_left=25, margin_right=20,
        header_distance=12, footer_distance=10, body_font="Arial", body_size=10.5, line_spacing=1.2,
        space_after=6,
        headings=[HeadingFormat("Arial", 18, True, "0B5394", 18, 8), HeadingFormat("Arial", 14, True, "0B5394", 12, 6),
                  HeadingFormat("Arial", 12, True, "595959", 8, 4)],
        caption_font="Arial", caption_size=9, caption_italic=False, table_style="Medium Shading 1 Accent 1",
        header_text="{company}|{title}|{doc_no}", footer_text="Rev. {rev} – {date}",
        header_line=True, footer_line=True,
    )
    tech = FormatProfile(
        name="A3 Yatay Teknik", page_size="A3", orientation="landscape", margin_top=15, margin_bottom=15,
        margin_left=20, margin_right=15, header_distance=7, footer_distance=7, body_font="Arial",
        body_size=10, line_spacing=1.0, space_after=4,
        headings=[HeadingFormat("Arial", 16, True, "000000", 10, 4), HeadingFormat("Arial", 13, True, "000000", 8, 4),
                  HeadingFormat("Arial", 11, True, "000000", 6, 2)],
        caption_font="Arial", caption_size=9, caption_italic=False, table_style="Table Grid",
        header_text="{title}|{project}|{doc_no} Rev. {rev}", footer_text="{date}",
        header_line=True, footer_line=True,
    )
    return {p.name: p for p in (std, compact, corporate, tech)}


BUILTIN_NAMES = frozenset(builtin_profiles())


def is_builtin(name: str) -> bool:
    return name in BUILTIN_NAMES


# ---------------------------------------------------------------- storage

def default_config_dir() -> Path:
    """Qt-free guess of the app config dir (matches QStandardPaths.AppConfigLocation)."""
    env = os.environ.get("MONTAJ_EDITOR_CONFIG_DIR")
    if env:
        p = Path(env)
    elif sys.platform == "darwin":
        p = Path.home() / "Library" / "Preferences" / "ErdevirLabs" / "MontajEditor"
    elif sys.platform.startswith("win"):
        p = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "ErdevirLabs" / "MontajEditor"
    else:
        p = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "ErdevirLabs" / "MontajEditor"
    p.mkdir(parents=True, exist_ok=True)
    return p


def load_user_profiles(path: str | Path) -> dict[str, FormatProfile]:
    """Read user profiles; a missing or broken file gives an empty dict."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    items = data.get("profiles", []) if isinstance(data, dict) else data
    out: dict[str, FormatProfile] = {}
    for d in items if isinstance(items, list) else []:
        if isinstance(d, dict) and d.get("name") and not is_builtin(d["name"]):
            out[d["name"]] = FormatProfile.from_dict(d)
    return out


def save_user_profiles(path: str | Path, profiles: Iterable[FormatProfile]) -> None:
    """Write user profiles (built-ins are skipped) atomically."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"version": 1, "profiles": [p.to_dict() for p in profiles if not is_builtin(p.name)]}
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def all_profiles(config_dir: str | Path) -> dict[str, FormatProfile]:
    """Built-ins first, then the user's profiles from ``config_dir/docgen_profiles.json``."""
    out = builtin_profiles()
    out.update(load_user_profiles(Path(config_dir) / PROFILES_FILE))
    return out
