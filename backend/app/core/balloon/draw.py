"""Balloon data, occupancy mask, clockwise order and drawing (Pillow only, no DB).

Balloon JSON stored on a document image:

    {"style": {"print_width_mm": 80, "circle_mm": 6, "font_mm": 2.5, "line_mm": 0.25, "dot_mm": 1,
               "color": "#000000", "fill": "#FFFFFF", "auto_grow": true},
     "items": [{"row": "<parts row id>" | null, "text": "free label", "target": [x, y], "circle": [x, y]}]}

Coordinates are original image pixels. A balloon tied to a parts-table row shows that row's label (A7 ...), which
the document computes when it is drawn, so reordering units or rows never leaves a stale number on an image.
"""
from __future__ import annotations

import io
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps

from .layout import OccMap, auto_layout, place_one

FONT = Path(__file__).resolve().parents[2] / "assets" / "fonts" / "DejaVuSans.ttf"
MAX_ITEMS = 300
MASK_SIDE = 360


@dataclass
class Style:
    print_width_mm: float = 80.0   # printed image width; sizes below are mm on paper
    circle_mm: float = 6.0
    font_mm: float = 2.5
    line_mm: float = 0.25
    dot_mm: float = 1.0
    color: str = "#000000"
    fill: str = "#FFFFFF"
    auto_grow: bool = True

    @staticmethod
    def from_dict(d: dict | None) -> "Style":
        s = Style()
        for k, v in (d or {}).items():
            if k in Style.__dataclass_fields__:
                cur = getattr(s, k)
                try:
                    setattr(s, k, type(cur)(v) if not isinstance(cur, bool) else bool(v))
                except (TypeError, ValueError):
                    pass
        s.print_width_mm = min(max(s.print_width_mm, 10.0), 1000.0)
        s.circle_mm = min(max(s.circle_mm, 1.0), 50.0)
        s.font_mm = min(max(s.font_mm, 0.5), 30.0)
        s.line_mm = min(max(s.line_mm, 0.05), 5.0)
        s.dot_mm = min(max(s.dot_mm, 0.0), 10.0)
        for k in ("color", "fill"):
            v = str(getattr(s, k))
            if not (len(v) == 7 and v.startswith("#") and all(c in "0123456789abcdefABCDEF" for c in v[1:])):
                setattr(s, k, getattr(Style(), k))
        return s

    def ppm(self, image_w: int) -> float:
        return image_w / max(self.print_width_mm, 1e-6)


@dataclass
class Item:
    target: tuple[float, float]
    circle: tuple[float, float]
    row: str | None = None
    text: str = ""

    @staticmethod
    def from_dict(d: dict) -> "Item":
        t, c = d.get("target") or [0, 0], d.get("circle") or [0, 0]
        row = d.get("row")
        return Item((float(t[0]), float(t[1])), (float(c[0]), float(c[1])),
                    str(row)[:40] if row else None, str(d.get("text") or "")[:20])


@dataclass
class Balloons:
    style: Style = field(default_factory=Style)
    items: list[Item] = field(default_factory=list)

    @staticmethod
    def from_dict(d: dict | None) -> "Balloons":
        d = d if isinstance(d, dict) else {}
        raw = d.get("items") if isinstance(d.get("items"), list) else []
        items = []
        for x in raw[:MAX_ITEMS]:
            try:
                items.append(Item.from_dict(x))
            except (TypeError, ValueError, IndexError, AttributeError):
                continue
        return Balloons(Style.from_dict(d.get("style")), items)

    def to_dict(self) -> dict[str, Any]:
        return {"style": asdict(self.style),
                "items": [{"row": i.row, "text": i.text, "target": list(i.target), "circle": list(i.circle)}
                          for i in self.items]}


def diameter(style: Style, image_w: int, label: str) -> float:
    """Circle diameter in px; long labels grow the circle when auto_grow is on (same rule as montaj_editor)."""
    ppm = style.ppm(image_w)
    d = style.circle_mm * ppm
    if style.auto_grow:
        d = max(d, 0.62 * style.font_mm * ppm * len(label) + 0.9 * style.font_mm * ppm * 0.6)
    return d


def clockwise(points: list[tuple[float, float]], w: float, h: float) -> list[int]:
    """Indexes sorted by angle around the image centre, clockwise from the top-left corner."""
    cx, cy = w / 2.0, h / 2.0
    start = math.atan2(-cy, -cx)
    return sorted(range(len(points)), key=lambda i: (math.atan2(points[i][1] - cy, points[i][0] - cx) - start)
                  % (2 * math.pi))


# ---------------------------------------------------------------- occupancy

def occupancy(img: Image.Image, thresh: int = 28) -> OccMap:
    """Pixels that differ from the border colour, plus edges; closed outlines are filled."""
    rgb = img.convert("RGB")
    s = min(1.0, MASK_SIDE / max(rgb.size))
    small = rgb.resize((max(1, int(rgb.width * s)), max(1, int(rgb.height * s))), Image.BILINEAR) if s < 1 else rgb
    w, h = small.size
    px = small.load()
    border = [px[x, 0] for x in range(w)] + [px[x, h - 1] for x in range(w)] + \
             [px[0, y] for y in range(h)] + [px[w - 1, y] for y in range(h)]
    bg = tuple(sorted(c[k] for c in border)[len(border) // 2] for k in range(3))
    diff = ImageChops.difference(small, Image.new("RGB", small.size, bg))
    r, g, b = diff.split()
    mx = ImageChops.lighter(ImageChops.lighter(r, g), b)
    mask = mx.point(lambda v: 255 if v > thresh else 0)
    edges = ImageOps.grayscale(small).filter(ImageFilter.FIND_EDGES).point(lambda v: 255 if v > 40 else 0)
    ImageDraw.Draw(edges).rectangle([0, 0, w - 1, h - 1], outline=0, width=2)   # the filter marks the image border
    mask = ImageChops.lighter(mask, edges)
    mask = mask.filter(ImageFilter.MaxFilter(7)).filter(ImageFilter.MinFilter(7))   # close small gaps
    # fill closed outlines: whatever the border background cannot reach is object
    pad = ImageOps.expand(mask, 1, 0)
    ImageDraw.floodfill(pad, (0, 0), 128)
    filled = pad.crop((1, 1, w + 1, h + 1)).point(lambda v: 0 if v == 128 else 255)
    filled = filled.filter(ImageFilter.MaxFilter(3))
    return OccMap(filled.convert("1"), s)


def open_image(data: bytes | str | Path) -> Image.Image:
    img = Image.open(io.BytesIO(data) if isinstance(data, bytes) else data)
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA", "P"):
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[3])
        return bg
    return img.convert("RGB")


def layout(img: Image.Image, targets: list[tuple[float, float]], labels: list[str], style: Style,
           fixed: list[tuple[tuple[float, float], tuple[float, float], str]] | None = None) -> list[tuple[float, float]]:
    """Circle centres for `targets`. With `fixed` (target, circle, label) balloons, each new one is placed
    around them one at a time; without, all are laid out together."""
    w, h = img.size
    occ = occupancy(img)
    radii = [diameter(style, w, lb) / 2 for lb in labels]
    if not fixed:
        return auto_layout(list(targets), radii, w, h, occ)
    ft = [f[0] for f in fixed]
    fc = [f[1] for f in fixed]
    fr = [diameter(style, w, f[2]) / 2 for f in fixed]
    out = []
    for t, r in zip(targets, radii):
        c = place_one(t, r, ft, fc, fr, w, h, occ)
        out.append(c)
        ft, fc, fr = ft + [t], fc + [c], fr + [r]
    return out


# ---------------------------------------------------------------- drawing

def _font(px: float) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    try:
        return ImageFont.truetype(str(FONT), max(6, int(round(px))))
    except OSError:
        return ImageFont.load_default(max(6, int(round(px))))


def draw(img: Image.Image, data: Balloons, label_of: Callable[[Item], str]) -> Image.Image:
    """The image with its balloons drawn; the source image is not changed."""
    out = img.convert("RGB").copy()
    if not data.items:
        return out
    st = data.style
    w = out.width
    ppm = st.ppm(w)
    lw = max(1, int(round(st.line_mm * ppm)))
    dot = st.dot_mm * ppm / 2
    font = _font(st.font_mm * ppm * 1.35)   # font_mm is the cap height; the em is about 1.35x
    d = ImageDraw.Draw(out)
    labels = [label_of(i) or "?" for i in data.items]
    for it, lb in zip(data.items, labels):
        r = diameter(st, w, lb) / 2
        (tx, ty), (cx, cy) = it.target, it.circle
        dist = math.hypot(tx - cx, ty - cy)
        if dist > r:
            ex, ey = cx + (tx - cx) * r / dist, cy + (ty - cy) * r / dist
            d.line([(ex, ey), (tx, ty)], fill=st.color, width=lw)
        if dot > 0.5:
            d.ellipse([tx - dot, ty - dot, tx + dot, ty + dot], fill=st.color)
    for it, lb in zip(data.items, labels):
        r = diameter(st, w, lb) / 2
        cx, cy = it.circle
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=st.fill, outline=st.color, width=lw)
        d.text((cx, cy), lb, fill=st.color, font=font, anchor="mm")
    return out


def to_png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=False)
    return buf.getvalue()
