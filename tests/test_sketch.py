"""Tests der Skizzen-Geometrie: python tests/test_sketch.py"""

import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lithophane.sketch import (  # noqa: E402
    Guide,
    Shape,
    arc_through_three_points,
    catmull_rom,
    circle_points,
    clip_guide_to_rect,
    dist,
    guide_intersection,
    hit_test,
    mirror_point,
    rectangle_from_size,
    rectangle_points,
    snap_point,
)


def close(a, b, tol=1e-6):
    return abs(a[0] - b[0]) < tol and abs(a[1] - b[1]) < tol


def test_circle() -> None:
    pts = circle_points((10, 20), 5)
    assert len(pts) >= 32
    assert all(abs(dist(p, (10, 20)) - 5) < 1e-9 for p in pts)


def test_arc_three_points() -> None:
    # Halbkreis um (0,0), Radius 10, über den oberen Scheitel (y nach unten)
    pts = arc_through_three_points((-10, 0), (0, -10), (10, 0))
    assert close(pts[0], (-10, 0)) and close(pts[-1], (10, 0))
    assert all(abs(dist(p, (0, 0)) - 10) < 1e-6 for p in pts)
    assert min(p[1] for p in pts) < -9.99      # läuft wirklich über den Scheitel
    # Gegenrichtung: Bogen unten herum
    pts2 = arc_through_three_points((-10, 0), (0, 10), (10, 0))
    assert max(p[1] for p in pts2) > 9.99
    # Großer Bogen (> 180°)
    pts3 = arc_through_three_points((10, 0), (0, 10), (0, -10))
    assert all(abs(dist(p, (0, 0)) - 10) < 1e-6 for p in pts3)
    assert max(p[1] for p in pts3) > 9.99 and min(p[0] for p in pts3) < -9.99  # 270°-Bogen
    # Kollinear -> Strecke
    assert arc_through_three_points((0, 0), (1, 1), (2, 2)) == [(0, 0), (2, 2)]


def test_spline_passes_through_points() -> None:
    ctrl = [(0, 0), (20, 15), (40, -5), (60, 10)]
    curve = catmull_rom(ctrl)
    assert close(curve[0], ctrl[0]) and close(curve[-1], ctrl[-1])
    for c in ctrl:
        assert min(dist(c, p) for p in curve) < 1e-6
    closed = catmull_rom([(0, 0), (30, 0), (30, 30), (0, 30)], closed=True)
    assert len(closed) > 4
    assert not close(closed[0], closed[-1])
    for c in [(0, 0), (30, 0), (30, 30), (0, 30)]:
        assert min(dist(c, p) for p in closed) < 1e-6
    # doppelte Punkte dürfen nicht abstürzen
    assert catmull_rom([(0, 0), (0, 0), (5, 5)])


def test_mirror() -> None:
    assert close(mirror_point((3, 4), (0, 0), (1, 0)), (3, -4))
    assert close(mirror_point((3, 4), (5, 0), (5, 9)), (7, 4))
    assert close(mirror_point((1, 0), (0, 0), (1, 1)), (0, 1))
    shape = Shape(rectangle_points((0, 0), (2, 1)), [(0, 0)])
    m = shape.transformed(lambda p: mirror_point(p, (0, 0), (0, 1)))
    assert close(m.points[1], (-2, 0)) and close(m.snap_points[0], (0, 0))


def test_guides_and_snap() -> None:
    h = Guide((0, 5), (1, 0))
    v = Guide((7, 0), (0, 1))
    assert close(guide_intersection(h, v), (7, 5))
    assert guide_intersection(h, Guide((0, 9), (1, 0))) is None
    assert Guide.through((1, 1), (1, 1)) is None

    assert snap_point((7.2, 5.1), 1.0, [(7.0, 5.0)], [h, v]) == ((7.0, 5.0), "point")
    p, kind = snap_point((7.2, 5.1), 1.0, [], [h, v])
    assert kind == "intersection" and close(p, (7, 5))
    p, kind = snap_point((20, 5.4), 1.0, [], [h, v])
    assert kind == "guide" and close(p, (20, 5))
    p, kind = snap_point((12.4, 3.6), 1.0, [], [], grid=5)
    assert kind == "grid" and close(p, (10, 5))
    assert snap_point((30, 30), 1.0, [], [h, v]) == ((30, 30), None)

    seg = clip_guide_to_rect(Guide((0, 0), (1 / math.sqrt(2), 1 / math.sqrt(2))), 100, 50)
    assert seg is not None and close(seg[0], (0, 0)) and close(seg[1], (50, 50))
    assert clip_guide_to_rect(Guide((0, -5), (1, 0)), 100, 50) is None


def test_hit() -> None:
    sq = rectangle_points((0, 0), (10, 10))
    assert hit_test(sq, (5, 5), 1)
    assert hit_test(sq, (10.5, 5), 1)       # knapp neben dem Rand
    assert not hit_test(sq, (13, 5), 1)


def test_fixed_sizes_and_guides() -> None:
    a, b = rectangle_from_size((50, 40), 30, 20, anchor_is_center=True)
    assert close(a, (35, 30)) and close(b, (65, 50))
    a, b = rectangle_from_size((10, 10), 30, 20, anchor_is_center=False)
    assert close(a, (10, 10)) and close(b, (40, 30))
    g = Guide.from_angle((5, 5), 90)                 # senkrecht
    assert abs(g.direction[0]) < 1e-9 and close((0, g.direction[1]), (0, -1))
    g = Guide.from_angle((0, 0), 45)                 # nach rechts oben (y nach unten)
    assert close(g.direction, (math.sqrt(0.5), -math.sqrt(0.5)))
    shape = Shape(rectangle_points((0, 0), (30, 20)), construction=True)
    assert shape.extent() == (30, 20)
    assert shape.transformed(lambda p: (p[0] + 1, p[1])).construction is True


if __name__ == "__main__":
    test_fixed_sizes_and_guides()
    test_circle()
    test_arc_three_points()
    test_spline_passes_through_points()
    test_mirror()
    test_guides_and_snap()
    test_hit()
    print("Alle Skizzen-Tests bestanden.")
