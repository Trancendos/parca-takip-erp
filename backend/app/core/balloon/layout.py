"""Automatic balloon placement (pure Python, no Qt; copied from montaj_editor, OccMap on Pillow).

Algorithm (see DESIGN.md):
1. Build a band rectangle around the object (bbox of the occupancy mask, or
   of the targets), clamped inside the image.
2. Each target is projected on the band along the ray from the object centre,
   giving a perimeter coordinate s. Sorting by s keeps the angular order, so
   leader lines rarely cross.
3. Circles are spread along the perimeter with an exact cyclic isotonic
   regression (pool-adjacent-violators): minimal total shift that keeps
   neighbours at least r_i + r_j + gap apart.
4. Local search (move along band, move outward/inward, swap neighbours)
   reduces a cost of line length + crossings + overlaps + circles on the
   object + lines through other circles.
"""
from __future__ import annotations

import math
from dataclasses import dataclass



Pt = tuple[float, float]


# ---------------------------------------------------------------- occupancy

class OccMap:
    """'Busy' pixels (the object) as a downsampled 1-bit Pillow image (ERP version: no NumPy)."""

    def __init__(self, mask, scale: float):
        self.mask = mask.convert("1") if mask.mode != "1" else mask
        self.scale = scale  # mask px per image px
        self._px = self.mask.load()

    def bbox(self) -> tuple[float, float, float, float] | None:
        bb = self.mask.getbbox()
        if bb is None:
            return None
        s = self.scale
        return bb[0] / s, bb[1] / s, bb[2] / s, bb[3] / s

    def fraction(self, cx: float, cy: float, r: float) -> float:
        w, h = self.mask.size
        hits = tot = 0
        for rr, k in ((0.0, 1), (0.55, 8), (0.95, 12)):
            for j in range(k):
                a = 2 * math.pi * j / k
                x = int((cx + rr * r * math.cos(a)) * self.scale)
                y = int((cy + rr * r * math.sin(a)) * self.scale)
                tot += 1
                if 0 <= x < w and 0 <= y < h and self._px[x, y]:
                    hits += 1
        return hits / tot


# ---------------------------------------------------------------- band rectangle

@dataclass
class Band:
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def length(self) -> float:
        return 2 * ((self.x1 - self.x0) + (self.y1 - self.y0))

    def point(self, s: float) -> tuple[Pt, Pt]:
        """Point and outward normal at perimeter coordinate s (clockwise from top-left)."""
        W, H = self.x1 - self.x0, self.y1 - self.y0
        s = s % self.length
        if s < W:
            return (self.x0 + s, self.y0), (0.0, -1.0)
        s -= W
        if s < H:
            return (self.x1, self.y0 + s), (1.0, 0.0)
        s -= H
        if s < W:
            return (self.x1 - s, self.y1), (0.0, 1.0)
        s -= W
        return (self.x0, self.y1 - s), (-1.0, 0.0)

    def s_of_ray(self, c: Pt, p: Pt) -> float:
        """Perimeter coordinate where the ray c->p leaves the rectangle."""
        dx, dy = p[0] - c[0], p[1] - c[1]
        if abs(dx) < 1e-9 and abs(dy) < 1e-9:
            dy = -1.0
        ts = []
        if dx > 1e-12:
            ts.append((self.x1 - c[0]) / dx)
        if dx < -1e-12:
            ts.append((self.x0 - c[0]) / dx)
        if dy > 1e-12:
            ts.append((self.y1 - c[1]) / dy)
        if dy < -1e-12:
            ts.append((self.y0 - c[1]) / dy)
        t = min(t for t in ts if t > 0) if any(t > 0 for t in ts) else 0
        x, y = c[0] + t * dx, c[1] + t * dy
        return self.s_of_point((x, y))

    def s_of_point(self, q: Pt) -> float:
        W, H = self.x1 - self.x0, self.y1 - self.y0
        x = min(max(q[0], self.x0), self.x1)
        y = min(max(q[1], self.y0), self.y1)
        d = [abs(y - self.y0), abs(x - self.x1), abs(y - self.y1), abs(x - self.x0)]
        e = d.index(min(d))
        if e == 0:
            return x - self.x0
        if e == 1:
            return W + (y - self.y0)
        if e == 2:
            return W + H + (self.x1 - x)
        return 2 * W + H + (self.y1 - y)


# ---------------------------------------------------------------- 1D spacing

def _pav(values: list[float]) -> list[float]:
    """Isotonic (non-decreasing) least-squares fit, pool adjacent violators."""
    blocks: list[list[float]] = []  # [sum, count]
    for v in values:
        blocks.append([v, 1])
        while len(blocks) > 1 and blocks[-2][0] / blocks[-2][1] > blocks[-1][0] / blocks[-1][1]:
            s, c = blocks.pop()
            blocks[-1][0] += s
            blocks[-1][1] += c
    out = []
    for s, c in blocks:
        out += [s / c] * c
    return out


def spread_cyclic(desired: list[float], gaps: list[float], length: float) -> list[float]:
    """Positions on a circle of given length, in the order of `desired`
    (must be sorted), with p[i+1]-p[i] >= gaps[i] and minimal squared shift.
    gaps[i] is the gap between item i and i+1 (last one wraps to 0)."""
    n = len(desired)
    if n == 0:
        return []
    if n == 1:
        return [desired[0] % length]
    total = sum(gaps)
    if total > length:  # not enough room: shrink gaps proportionally
        gaps = [g * length / total for g in gaps]
    # cut the cycle at the widest free gap (largest desired spacing minus need)
    best, cut = -1e18, 0
    for i in range(n):
        j = (i + 1) % n
        span = (desired[j] - desired[i]) % length if n > 1 else length
        if j == 0:
            span = (desired[0] + length - desired[i]) % length or length
        slack = span - gaps[i]
        if slack > best:
            best, cut = slack, j
    order = [(cut + k) % n for k in range(n)]
    unwrapped = []
    base = desired[order[0]]
    for idx in order:
        v = desired[idx]
        while v < base - 1e-9:
            v += length
        unwrapped.append(v)
    # make monotone in case of wrap noise
    for k in range(1, n):
        if unwrapped[k] < unwrapped[k - 1]:
            unwrapped[k] += length
    offs = [0.0]
    for k in range(n - 1):
        offs.append(offs[-1] + gaps[order[k]])
    q = _pav([unwrapped[k] - offs[k] for k in range(n)])
    pos = [q[k] + offs[k] for k in range(n)]
    # enforce the closing gap (last -> first + length)
    over = (pos[-1] - pos[0]) + gaps[order[-1]] - length
    if over > 0:
        pos = [p - over * k / max(n - 1, 1) for k, p in enumerate(pos)]
    result = [0.0] * n
    for k, idx in enumerate(order):
        result[idx] = pos[k] % length
    return result


# ---------------------------------------------------------------- geometry

def _seg_cross(a: Pt, b: Pt, c: Pt, d: Pt) -> bool:
    def orient(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    o1, o2, o3, o4 = orient(a, b, c), orient(a, b, d), orient(c, d, a), orient(c, d, b)
    return (o1 * o2 < 0) and (o3 * o4 < 0)


def _seg_circle_dist(a: Pt, b: Pt, c: Pt) -> float:
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((c[0] - ax) * dx + (c[1] - ay) * dy) / L2))
    px, py = ax + t * dx, ay + t * dy
    return math.hypot(c[0] - px, c[1] - py)


@dataclass
class Weights:
    length: float = 1.0
    cross: float = 4000.0
    overlap: float = 60.0
    outside: float = 200.0
    occupied: float = 4000.0
    line_circle: float = 40.0


class Problem:
    def __init__(self, targets: list[Pt], radii: list[float], w: float, h: float,
                 occ: OccMap | None, margin: float, weights: Weights | None = None,
                 gap: float | None = None):
        self.t = targets
        self.r = radii
        self.w, self.h = w, h
        self.occ = occ
        self.margin = margin
        self.wt = weights or Weights()
        self.gap = gap if gap is not None else 0.25 * (max(radii) if radii else 10)
        self.scale_len = 1.0 / max(w, h)  # normalise lengths

    def pair_cost(self, i: int, ci: Pt, j: int, cj: Pt) -> float:
        wt = self.wt
        cost = 0.0
        d = math.hypot(ci[0] - cj[0], ci[1] - cj[1])
        need = self.r[i] + self.r[j] + self.gap
        if d < need:
            cost += wt.overlap * (need - d) / need * 10
        if _seg_cross(self.t[i], ci, self.t[j], cj):
            cost += wt.cross
        # line i through circle j and vice versa
        if _seg_circle_dist(self.t[i], ci, cj) < self.r[j]:
            cost += wt.line_circle * 10
        if _seg_circle_dist(self.t[j], cj, ci) < self.r[i]:
            cost += wt.line_circle * 10
        return cost

    def self_cost(self, i: int, c: Pt) -> float:
        wt = self.wt
        r = self.r[i]
        t = self.t[i]
        cost = wt.length * 1000 * math.hypot(c[0] - t[0], c[1] - t[1]) * self.scale_len
        m = self.margin
        out = max(0, m + r - c[0]) + max(0, c[0] + r + m - self.w) + max(0, m + r - c[1]) + max(0, c[1] + r + m - self.h)
        cost += wt.outside * out / r * 10
        if self.occ is not None:
            cost += wt.occupied * self.occ.fraction(c[0], c[1], r)
        # the circle should not sit on its own target
        if math.hypot(c[0] - t[0], c[1] - t[1]) < r * 1.6:
            cost += 500
        return cost

    def local_cost(self, i: int, c: Pt, cs: list[Pt]) -> float:
        tot = self.self_cost(i, c)
        for j, cj in enumerate(cs):
            if j != i:
                tot += self.pair_cost(i, c, j, cj)
        return tot

    def total(self, cs: list[Pt]) -> float:
        tot = sum(self.self_cost(i, c) for i, c in enumerate(cs))
        for i in range(len(cs)):
            for j in range(i + 1, len(cs)):
                tot += self.pair_cost(i, cs[i], j, cs[j])
        return tot

    def crossings(self, cs: list[Pt]) -> int:
        n = 0
        for i in range(len(cs)):
            for j in range(i + 1, len(cs)):
                if _seg_cross(self.t[i], cs[i], self.t[j], cs[j]):
                    n += 1
        return n


# ---------------------------------------------------------------- band construction

def make_band(targets: list[Pt], radii: list[float], w: float, h: float,
              occ: OccMap | None, margin: float) -> Band:
    rmax = max(radii) if radii else 10.0
    bb = occ.bbox() if occ is not None else None
    if bb is None:
        xs = [p[0] for p in targets] or [w / 2]
        ys = [p[1] for p in targets] or [h / 2]
        bb = (min(xs), min(ys), max(xs), max(ys))
    off = rmax * 1.5
    x0, y0, x1, y1 = bb[0] - off, bb[1] - off, bb[2] + off, bb[3] + off
    lo_x, lo_y = margin + rmax, margin + rmax
    hi_x, hi_y = w - margin - rmax, h - margin - rmax
    x0, y0 = max(x0, lo_x), max(y0, lo_y)
    x1, y1 = min(x1, hi_x), min(y1, hi_y)
    if x1 - x0 < 2 * rmax:
        x0, x1 = lo_x, max(hi_x, lo_x + 1)
    if y1 - y0 < 2 * rmax:
        y0, y1 = lo_y, max(hi_y, lo_y + 1)
    return Band(x0, y0, x1, y1)


# ---------------------------------------------------------------- public API

def auto_layout(targets: list[Pt], radii: list[float], w: float, h: float,
                occ: OccMap | None = None, margin: float | None = None,
                iterations: int = 40, weights: Weights | None = None) -> list[Pt]:
    """Return circle centres for the given targets."""
    n = len(targets)
    if n == 0:
        return []
    if margin is None:
        margin = 0.01 * max(w, h)
    band = make_band(targets, radii, w, h, occ, margin)
    centre = ((band.x0 + band.x1) / 2, (band.y0 + band.y1) / 2)
    s_des = [band.s_of_ray(centre, t) for t in targets]
    order = sorted(range(n), key=lambda i: s_des[i])
    prob = Problem(targets, radii, w, h, occ, margin, weights)
    gaps_sorted = [radii[order[k]] + radii[order[(k + 1) % n]] + prob.gap for k in range(n)]
    pos_sorted = spread_cyclic([s_des[i] for i in order], gaps_sorted, band.length)
    s = [0.0] * n
    for k, i in enumerate(order):
        s[i] = pos_sorted[k]
    off = [0.0] * n

    def centre_of(i: int, si: float, oi: float) -> Pt:
        (px, py), (nx, ny) = band.point(si)
        return (px + nx * oi, py + ny * oi)

    cs = [centre_of(i, s[i], off[i]) for i in range(n)]
    rmax = max(radii)
    steps = [rmax * 2.0, rmax * 0.8, rmax * 0.3]
    for it in range(iterations):
        improved = False
        step = steps[min(it // 8, len(steps) - 1)]
        for i in range(n):
            cur = prob.local_cost(i, cs[i], cs)
            best = (cur, s[i], off[i])
            for ds, do in ((step, 0), (-step, 0), (0, step), (0, -step), (step, step), (-step, step)):
                ns, no = s[i] + ds, max(-rmax * 1.0, min(rmax * 6, off[i] + do))
                c = centre_of(i, ns, no)
                v = prob.local_cost(i, c, cs)
                if v < best[0] - 1e-6:
                    best = (v, ns, no)
            if best[0] < cur - 1e-6:
                s[i], off[i] = best[1], best[2]
                cs[i] = centre_of(i, s[i], off[i])
                improved = True
        # neighbour swaps along the band order
        order = sorted(range(n), key=lambda i: s[i] % band.length)
        for k in range(n):
            i, j = order[k], order[(k + 1) % n]
            if i == j:
                continue
            before = prob.local_cost(i, cs[i], cs) + prob.local_cost(j, cs[j], cs)
            trial = list(cs)
            trial[i], trial[j] = cs[j], cs[i]
            after = prob.local_cost(i, trial[i], trial) + prob.local_cost(j, trial[j], trial)
            if after < before - 1e-6:
                s[i], s[j] = s[j], s[i]
                off[i], off[j] = off[j], off[i]
                cs = trial
                improved = True
        if not improved and step == steps[-1]:
            break
    return [(float(x), float(y)) for x, y in cs]


def place_one(target: Pt, radius: float, existing_targets: list[Pt], existing_centres: list[Pt],
              existing_radii: list[float], w: float, h: float, occ: OccMap | None = None,
              margin: float | None = None) -> Pt:
    """Best circle centre for one new balloon, keeping the others fixed."""
    if margin is None:
        margin = 0.01 * max(w, h)
    targets = list(existing_targets) + [target]
    radii = list(existing_radii) + [radius]
    prob = Problem(targets, radii, w, h, occ, margin)
    i = len(targets) - 1
    cs = list(existing_centres) + [(0.0, 0.0)]
    cands: list[Pt] = []
    band = make_band(targets, radii, w, h, occ, margin)
    edge = Band(margin + radius, margin + radius, w - margin - radius, h - margin - radius)
    for b in (band, edge):
        if b.x1 <= b.x0 or b.y1 <= b.y0:
            continue
        steps = max(24, int(b.length / max(radius, 1)))
        for k in range(steps):
            (px, py), (nx, ny) = b.point(b.length * k / steps)
            for o in (0.0, radius * 1.5):
                cands.append((px + nx * o, py + ny * o))
    # rings around the target as fallback
    for rr in (4, 7, 11):
        for k in range(16):
            a = 2 * math.pi * k / 16
            cands.append((target[0] + rr * radius * math.cos(a), target[1] + rr * radius * math.sin(a)))
    best, best_c = 1e18, cands[0] if cands else (target[0], target[1] - 4 * radius)
    for c in cands:
        v = prob.local_cost(i, c, cs)
        if v < best:
            best, best_c = v, c
    return best_c
