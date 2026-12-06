"""Geometrie der 2D-Skizzenwerkzeuge (ohne GUI-Abhängigkeit).

Alle Koordinaten sind Bildpixelkoordinaten (x nach rechts, y nach unten).
Gekrümmte Elemente (Kreis, 3-Punkt-Rundung, Spline) werden beim Erzeugen in
Polygonzüge umgewandelt; dadurch arbeiten Spiegeln, Kopieren und die
Maskenberechnung im Kern für alle Elemente identisch.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Sequence, Tuple

import numpy as np

from .core import Point, Polygon, points_in_polygon

EPS = 1e-9


# --------------------------------------------------------------------- Form


@dataclass
class Shape:
    """Eine geschlossene Skizze: Polygonzug plus Fangpunkte für den Objektfang."""

    points: Polygon
    snap_points: List[Point] = field(default_factory=list)
    kind: str = "polygon"
    # Hilfsgeometrie: wird angezeigt und beim Fang berücksichtigt, begrenzt aber
    # kein Lithophan und wird nicht exportiert.
    construction: bool = False

    def transformed(self, fn: Callable[[Point], Point]) -> "Shape":
        return Shape(
            [fn(p) for p in self.points],
            [fn(p) for p in self.snap_points],
            self.kind,
            self.construction,
        )

    def extent(self) -> Tuple[float, float]:
        """Breite und Höhe der Hüllbox."""
        if not self.points:
            return (0.0, 0.0)
        xs = [p[0] for p in self.points]
        ys = [p[1] for p in self.points]
        return (max(xs) - min(xs), max(ys) - min(ys))


@dataclass(frozen=True)
class Guide:
    """Unendlich lange Hilfslinie durch `point` mit Einheitsrichtung `direction`."""

    point: Point
    direction: Point

    @staticmethod
    def through(p: Point, q: Point) -> Optional["Guide"]:
        length = dist(p, q)
        if length < EPS:
            return None
        return Guide(p, ((q[0] - p[0]) / length, (q[1] - p[1]) / length))

    @staticmethod
    def from_angle(p: Point, angle_deg: float) -> "Guide":
        """Hilfslinie durch p; 0° = waagerecht, 90° = senkrecht, gegen den Uhrzeigersinn."""
        a = math.radians(angle_deg)
        return Guide(p, (math.cos(a), -math.sin(a)))   # y zeigt im Bild nach unten


# ------------------------------------------------------------ Grundfunktionen


def dist(a: Point, b: Point) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def translate_point(p: Point, dx: float, dy: float) -> Point:
    return (p[0] + dx, p[1] + dy)


def mirror_point(p: Point, a: Point, b: Point) -> Point:
    """Punkt p an der Geraden durch a und b spiegeln."""
    length = dist(a, b)
    if length < EPS:
        return p
    dx, dy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
    vx, vy = p[0] - a[0], p[1] - a[1]
    along = vx * dx + vy * dy
    return (a[0] + 2 * along * dx - vx, a[1] + 2 * along * dy - vy)


def dist_point_segment(p: Point, a: Point, b: Point) -> float:
    abx, aby = b[0] - a[0], b[1] - a[1]
    length_sq = abx * abx + aby * aby
    if length_sq < EPS:
        return dist(p, a)
    t = ((p[0] - a[0]) * abx + (p[1] - a[1]) * aby) / length_sq
    t = max(0.0, min(1.0, t))
    return dist(p, (a[0] + t * abx, a[1] + t * aby))


def hit_test(points: Sequence[Point], p: Point, tol: float) -> bool:
    """True, wenn p im Polygon liegt oder höchstens `tol` von dessen Rand entfernt ist."""
    count = len(points)
    if count < 3:
        return False
    if bool(points_in_polygon(np.asarray(p[0]), np.asarray(p[1]), points)):
        return True
    return any(
        dist_point_segment(p, points[i], points[(i + 1) % count]) <= tol
        for i in range(count)
    )


# ------------------------------------------------------------- Formerzeuger


def circle_points(center: Point, radius: float, tol: float = 0.1) -> Polygon:
    """Kreis als Polygon; die Segmentzahl richtet sich nach der Sehnenabweichung `tol`."""
    if radius <= EPS:
        return []
    if radius > tol:
        n = int(math.ceil(math.pi / math.acos(1.0 - tol / radius)))
    else:
        n = 32
    n = max(32, min(360, n))
    return [
        (center[0] + radius * math.cos(2 * math.pi * k / n),
         center[1] + radius * math.sin(2 * math.pi * k / n))
        for k in range(n)
    ]


def circle_snap_points(center: Point, radius: float) -> List[Point]:
    cx, cy = center
    return [center, (cx + radius, cy), (cx, cy + radius),
            (cx - radius, cy), (cx, cy - radius)]


def rectangle_from_size(
    anchor: Point, width: float, height: float, anchor_is_center: bool = True
) -> Tuple[Point, Point]:
    """Gegenüberliegende Ecken eines Rechtecks fester Größe um/ab `anchor`."""
    if anchor_is_center:
        return ((anchor[0] - width / 2, anchor[1] - height / 2),
                (anchor[0] + width / 2, anchor[1] + height / 2))
    return (anchor, (anchor[0] + width, anchor[1] + height))


def rectangle_points(p1: Point, p2: Point) -> Polygon:
    (x1, y1), (x2, y2) = p1, p2
    return [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]


def rectangle_snap_points(p1: Point, p2: Point) -> List[Point]:
    return rectangle_points(p1, p2) + [((p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2)]


def arc_through_three_points(
    p1: Point, p2: Point, p3: Point, max_step_deg: float = 4.0
) -> Polygon:
    """Kreisbogen von p1 über p2 nach p3 als Polygonzug (inkl. Start- und Endpunkt).

    Liegen die Punkte auf einer Geraden, ergibt sich die gerade Strecke p1 -> p3.
    """
    ax, ay = p1
    bx, by = p2
    cx, cy = p3
    cross = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)
    scale = dist(p1, p2) * dist(p2, p3)
    if abs(cross) <= 1e-9 * scale + 1e-12:
        return [p1, p3]

    d = 2.0 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    a2, b2, c2 = ax * ax + ay * ay, bx * bx + by * by, cx * cx + cy * cy
    ux = (a2 * (by - cy) + b2 * (cy - ay) + c2 * (ay - by)) / d
    uy = (a2 * (cx - bx) + b2 * (ax - cx) + c2 * (bx - ax)) / d
    radius = math.hypot(ax - ux, ay - uy)

    ang1 = math.atan2(ay - uy, ax - ux)
    ang2 = math.atan2(by - uy, bx - ux)
    ang3 = math.atan2(cy - uy, cx - ux)
    two_pi = 2 * math.pi
    ccw = (ang3 - ang1) % two_pi
    to_mid = (ang2 - ang1) % two_pi
    sweep = ccw if to_mid < ccw else ccw - two_pi

    n = max(2, int(math.ceil(abs(sweep) / math.radians(max_step_deg))))
    pts = [
        (ux + radius * math.cos(ang1 + sweep * k / n),
         uy + radius * math.sin(ang1 + sweep * k / n))
        for k in range(n + 1)
    ]
    pts[0], pts[-1] = p1, p3
    return pts


def _dedupe(points: Sequence[Point], closed: bool) -> List[Point]:
    out: List[Point] = []
    for p in points:
        if not out or dist(out[-1], p) > EPS:
            out.append(p)
    if closed and len(out) > 1 and dist(out[0], out[-1]) <= EPS:
        out.pop()
    return out


def _catmull_rom_segment(
    p0: Point, p1: Point, p2: Point, p3: Point, samples: int, alpha: float
) -> List[Point]:
    """Zentripetaler Catmull-Rom-Abschnitt p1 -> p2 (ohne den Endpunkt p2)."""

    def knot(t: float, a: Point, b: Point) -> float:
        return t + max(dist(a, b), 1e-9) ** alpha

    t0 = 0.0
    t1 = knot(t0, p0, p1)
    t2 = knot(t1, p1, p2)
    t3 = knot(t2, p2, p3)

    def mix(a: Point, b: Point, wa: float, wb: float) -> Point:
        return (wa * a[0] + wb * b[0], wa * a[1] + wb * b[1])

    out: List[Point] = []
    for k in range(samples):
        t = t1 + (t2 - t1) * k / samples
        a1 = mix(p0, p1, (t1 - t) / (t1 - t0), (t - t0) / (t1 - t0))
        a2 = mix(p1, p2, (t2 - t) / (t2 - t1), (t - t1) / (t2 - t1))
        a3 = mix(p2, p3, (t3 - t) / (t3 - t2), (t - t2) / (t3 - t2))
        b1 = mix(a1, a2, (t2 - t) / (t2 - t0), (t - t0) / (t2 - t0))
        b2 = mix(a2, a3, (t3 - t) / (t3 - t1), (t - t1) / (t3 - t1))
        out.append(mix(b1, b2, (t2 - t) / (t2 - t1), (t - t1) / (t2 - t1)))
    return out


def catmull_rom(
    points: Sequence[Point],
    closed: bool = False,
    samples: Optional[int] = None,
    alpha: float = 0.5,
) -> Polygon:
    """Spline durch alle Stützpunkte (zentripetaler Catmull-Rom-Spline).

    Die Kurve läuft exakt durch jeden Stützpunkt und neigt nicht zum Überschwingen.
    `closed=True` liefert eine geschlossene Kurve (letzter Punkt wird nicht
    wiederholt). `samples=None` wählt die Unterteilung je Abschnitt nach Länge.
    """
    pts = _dedupe(points, closed)
    n = len(pts)
    if n < 2 or (closed and n < 3):
        return list(pts)
    if n == 2 and not closed:
        return list(pts)

    if closed:
        ext = [pts[-1]] + pts + [pts[0], pts[1]]
        segments = n
    else:
        first = (2 * pts[0][0] - pts[1][0], 2 * pts[0][1] - pts[1][1])
        last = (2 * pts[-1][0] - pts[-2][0], 2 * pts[-1][1] - pts[-2][1])
        ext = [first] + pts + [last]
        segments = n - 1

    out: List[Point] = []
    for i in range(segments):
        p0, p1, p2, p3 = ext[i:i + 4]
        count = samples or max(8, min(48, int(math.ceil(dist(p1, p2) / 3.0))))
        out.extend(_catmull_rom_segment(p0, p1, p2, p3, count, alpha))
    if not closed:
        out.append(pts[-1])
    return out


# ------------------------------------------------------ Hilfslinien und Fang


def project_on_guide(p: Point, guide: Guide) -> Point:
    (gx, gy), (dx, dy) = guide.point, guide.direction
    t = (p[0] - gx) * dx + (p[1] - gy) * dy
    return (gx + t * dx, gy + t * dy)


def distance_to_guide(p: Point, guide: Guide) -> float:
    return dist(p, project_on_guide(p, guide))


def guide_intersection(g1: Guide, g2: Guide) -> Optional[Point]:
    (x1, y1), (dx1, dy1) = g1.point, g1.direction
    (x2, y2), (dx2, dy2) = g2.point, g2.direction
    denom = dx1 * dy2 - dy1 * dx2
    if abs(denom) < 1e-9:
        return None
    t = ((x2 - x1) * dy2 - (y2 - y1) * dx2) / denom
    return (x1 + t * dx1, y1 + t * dy1)


def nearest_guide(p: Point, guides: Sequence[Guide], tol: float) -> Optional[Guide]:
    best, best_d = None, tol
    for g in guides:
        d = distance_to_guide(p, g)
        if d <= best_d:
            best, best_d = g, d
    return best


def clip_guide_to_rect(
    guide: Guide, width: float, height: float
) -> Optional[Tuple[Point, Point]]:
    """Hilfslinie auf das Rechteck (0,0)-(width,height) zuschneiden (Liang-Barsky)."""
    (px, py), (dx, dy) = guide.point, guide.direction
    t0, t1 = -math.inf, math.inf
    for p, q in ((-dx, px), (dx, width - px), (-dy, py), (dy, height - py)):
        if abs(p) < EPS:
            if q < 0:
                return None
            continue
        r = q / p
        if p < 0:
            t0 = max(t0, r)
        else:
            t1 = min(t1, r)
    if t0 > t1:
        return None
    return ((px + t0 * dx, py + t0 * dy), (px + t1 * dx, py + t1 * dy))


def snap_point(
    p: Point,
    tol: float,
    key_points: Sequence[Point] = (),
    guides: Sequence[Guide] = (),
    grid: Optional[float] = None,
) -> Tuple[Point, Optional[str]]:
    """Punkt fangen. Rückgabe: (Punkt, Art) mit Art in point/intersection/guide/grid/None.

    Priorität: Objektpunkte > Hilfslinien-Schnittpunkte > Hilfslinie > Raster.
    """
    best, best_d = None, tol
    for k in key_points:
        d = dist(p, k)
        if d <= best_d:
            best, best_d = k, d
    if best is not None:
        return best, "point"

    for i in range(len(guides)):
        for j in range(i + 1, len(guides)):
            ip = guide_intersection(guides[i], guides[j])
            if ip is not None:
                d = dist(p, ip)
                if d <= best_d:
                    best, best_d = ip, d
    if best is not None:
        return best, "intersection"

    g = nearest_guide(p, guides, tol)
    if g is not None:
        return project_on_guide(p, g), "guide"

    if grid and grid > EPS:
        return (round(p[0] / grid) * grid, round(p[1] / grid) * grid), "grid"
    return p, None
