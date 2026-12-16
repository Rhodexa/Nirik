"""The growing math on shapes with known answers. Run: python3 -m pytest tests -q"""
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nirik.core import grow  # noqa: E402
from nirik.core.grow import grow_island, _signed_area  # noqa: E402


def straight(points):
    """Bézier points with handles on the points: straight edges, sharp corners."""
    p = np.array(points, float)
    return p, p.copy(), p.copy()


def circle(r, n=4):
    k = 4 / 3 * math.tan(math.pi / (2 * n))
    pts, left, right = [], [], []
    for i in range(n):
        a = 2 * math.pi * i / n
        p = np.array([math.cos(a), math.sin(a)]) * r
        t = np.array([-math.sin(a), math.cos(a)]) * r * k
        pts.append(p), left.append(p - t), right.append(p + t)
    return np.array(pts), np.array(left), np.array(right)


def test_square_grows_with_sharp_corners():
    p, l, r = straight([[0, 0], [10, 0], [10, 10], [0, 10]])
    g = grow_island(p, l, r, [1, 1, 1, 1])
    assert abs(abs(_signed_area(g)) - 144) < 1e-6          # 12 × 12, corners mitred
    assert np.allclose(g.min(axis=0), [-1, -1]) and np.allclose(g.max(axis=0), [11, 11])


def test_winding_does_not_matter():
    p, l, r = straight([[0, 0], [0, 10], [10, 10], [10, 0]])  # clockwise
    g = grow_island(p, l, r, [1, 1, 1, 1])
    assert abs(abs(_signed_area(g)) - 144) < 1e-6


def test_circle_grows_evenly():
    p, l, r = circle(10)
    g = grow_island(p, l, r, [2, 2, 2, 2])
    radii = np.linalg.norm(g, axis=1)
    assert np.all(np.abs(radii - 12) < 0.05)


def test_zero_width_point_stays_put():
    p, l, r = straight([[0, 0], [10, 0], [10, 10], [0, 10]])
    g = grow_island(p, l, r, [0, 1, 1, 1])
    assert np.min(np.linalg.norm(g - [0, 0], axis=1)) < 1e-9   # the outline touches the corner


def test_tip_where_edges_meet_soon_is_their_meeting_point():
    # a right-angle corner: the grown edges meet sqrt(2) widths out
    p, l, r = straight([[0, 0], [10, 0], [10, 10], [0, 10]])
    g = grow_island(p, l, r, [1, 1, 1, 1])
    assert np.min(np.linalg.norm(g - [11, 11], axis=1)) < 1e-6


def test_thin_tip_draws_together_to_a_point_at_tip_length(monkeypatch):
    monkeypatch.setattr(grow, "THIN", 0)     # look at every dot of the curve
    # a long thin spike: straight edges would only meet 20 widths out
    p, l, r = straight([[0, -5], [100, 0], [0, 5]])
    g = grow_island(p, l, r, [1, 1, 1], tip_length=4)
    k = int(np.argmax(g[:, 0]))
    assert abs(g[k, 0] - 104) < 0.05 and abs(g[k, 1]) < 1e-6
    turn = lambda a, b, c: (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])
    n = len(g)
    turns = [turn(g[(k + i - 1) % n], g[(k + i) % n], g[(k + i + 1) % n]) for i in range(-8, 9)]
    side = turns[:8] + turns[9:]
    assert max(abs(x) for x in side) < abs(turns[8]) / 100    # no step: only the point itself turns


def test_hooked_tip_bends_one_way_into_its_point(monkeypatch):
    monkeypatch.setattr(grow, "THIN", 0)     # look at every dot of the curve
    # both sides of the tip curve the same way (a hook): the grown edges run
    # side by side and never meet, so each is bent just enough to arrive
    p = np.array([[0, -5], [100, 0], [0, 5]], float)
    l = np.array([[0, -5], [80, 4], [0, 5]], float)
    r = np.array([[0, -5], [80, 14], [0, 5]], float)
    g = grow_island(p, l, r, [1, 1, 1], tip_length=4)
    k = int(np.argmax(g[:, 0]))
    assert 3 < np.linalg.norm(g[k] - [100, 0]) < 4.5     # about 4 widths past the point
    turn = lambda a, b, c: (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])
    n = len(g)
    for step in (1, -1):        # walk each side away from the tip: no S, no dip
        side = [g[(k + step * i) % n] for i in range(1, 60)]
        turns = [turn(*side[i:i + 3]) for i in range(len(side) - 2)]
        big = [t for t in turns if abs(t) > 1e-9]
        assert all(t > 0 for t in big) or all(t < 0 for t in big)


def test_zero_width_tip_leaves_no_repeated_points():
    p, l, r = straight([[0, -5], [100, 0], [0, 5]])
    g = grow_island(p, l, r, [1, 0, 1])
    steps = np.linalg.norm(g - np.roll(g, 1, axis=0), axis=1)
    assert steps.min() > 1e-10


def test_tight_inner_curve_has_no_crossings():
    # a C shape whose mouth is narrower than the growth
    p, l, r = straight([[0, 0], [10, 0], [10, 3], [3, 3], [3, 7], [10, 7], [10, 10], [0, 10]])
    g = grow_island(p, l, r, [2.5] * 8)
    n = len(g)
    for i in range(n):
        a, b = g[i], g[(i + 1) % n]
        for j in range(i + 2, n if i else n - 1):
            c, d = g[j], g[(j + 1) % n]
            def side(p, q, x):
                return (q[0] - p[0]) * (x[1] - p[1]) - (q[1] - p[1]) * (x[0] - p[0])
            assert not (side(a, b, c) * side(a, b, d) < -1e-12 and side(c, d, a) * side(c, d, b) < -1e-12)


def test_inside_shrinks_a_square_with_sharp_corners():
    """Negative widths shrink: the Inside style, where the drawn shape is the silhouette."""
    p, l, r = straight([[0, 0], [10, 0], [10, 10], [0, 10]])
    g = grow_island(p, l, r, [-1, -1, -1, -1])
    assert abs(abs(_signed_area(g)) - 64) < 1e-6           # 8 × 8
    assert np.allclose(g.min(axis=0), [1, 1]) and np.allclose(g.max(axis=0), [9, 9])


def test_inside_shrinks_a_circle_evenly():
    g = grow_island(*circle(10), [-2, -2, -2, -2])
    assert np.allclose(np.linalg.norm(g, axis=1), 8, atol=0.05)


def test_inside_a_shape_thinner_than_two_widths_vanishes():
    # shrinking a 1-thick bar by 1 on each side would turn it inside out
    p, l, r = straight([[0, 0], [10, 0], [10, 1], [0, 1]])
    assert len(grow_island(p, l, r, [-1, -1, -1, -1])) == 0


def test_outline_has_few_dots_and_keeps_its_shape():
    # dots that don't change the shape are dropped: 4 for a square, and a
    # circle stays round to a hundredth of the width
    p, l, r = straight([[0, 0], [10, 0], [10, 10], [0, 10]])
    assert len(grow_island(p, l, r, [1, 1, 1, 1])) == 4
    g = grow_island(*circle(10), [1, 1, 1, 1])
    middles = (g + np.roll(g, 1, axis=0)) / 2
    assert len(g) < 150 and np.abs(np.linalg.norm(middles, axis=1) - 11).max() < 0.02
