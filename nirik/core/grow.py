"""Grow a closed Bézier island outward by a thickness that can change along it.

Pure math: no Blender here. An island is one closed Bézier curve given as
its points, their left and right handles, and a width per point (how far
the edge moves out at that point). The result is a closed polygon: the
grown island, ready to fill.

How it works, in words:
1. Each Bézier segment is sampled, and every sample is pushed outward
   (away from the island) by the width there. Width runs linearly from one
   point's value to the next, so a point with width 0 makes a taper.
2. Where two segments meet smoothly, their ends are merged. Where they meet
   at a corner (a sharp tip), the grown edges are extended until they meet,
   so tips stay sharp: each grown edge keeps following its own curve past
   the point (Rhode's rule, from drawing them by hand), up to TIP_LENGTH
   widths. Where they meet, that's the tip. Where they run side by side
   and never meet, the tip is midway between them, and each edge is bent
   just enough to arrive there. The bend runs along the outline through
   smooth points, starting halfway to the neighbouring corner; it blends
   in without a seam and only ever grows toward the tip.
3. Growing can make the edge cross itself (small inside-out loops at tight
   inner curves). Those loops are cut off.
"""
import numpy as np

SAMPLES = 48          # samples per Bézier segment
THIN = 0.01           # drop dots that move the outline by less than this much of its width
CORNER_DEGREES = 8.0  # a bend sharper than this at a point is a corner
TIP_LENGTH = 4.0      # longest a tip's spike may reach past its point, in widths


def _bezier(a, b, c, d, t):
    t = t[:, None]
    u = 1 - t
    return u ** 3 * a + 3 * u * u * t * b + 3 * u * t * t * c + t ** 3 * d


def _bezier_tangent(a, b, c, d, t):
    t = t[:, None]
    u = 1 - t
    return 3 * u * u * (b - a) + 6 * u * t * (c - b) + 3 * t * t * (d - c)


def _unit(v):
    n = np.linalg.norm(v, axis=-1, keepdims=True)
    return v / np.where(n < 1e-12, 1, n)


def _end_tangents(a, b, c, d):
    """Direction leaving a and arriving at d, robust to handles that sit on their point."""
    start = next((p - a for p in (b, c, d) if np.linalg.norm(p - a) > 1e-9), np.array([1.0, 0.0]))
    end = next((d - p for p in (c, b, a) if np.linalg.norm(d - p) > 1e-9), np.array([1.0, 0.0]))
    return _unit(start), _unit(end)


def _signed_area(poly):
    x, y = poly[:, 0], poly[:, 1]
    return 0.5 * float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))


def grow_island(points, left, right, widths, samples=SAMPLES, tip_length=None, trace=None):
    """Closed Bézier island → grown polygon (N×2 array).

    points, left, right: (n, 2) arrays: points and their left/right handles.
    widths: (n,) how far to grow at each point (0 keeps the edge where it is).
    tip_length: how far a sharp tip may reach past its point, in widths.
    trace: a dict to fill with what happened, to be drawn (changes nothing):
      dots: every pushed dot before tips; arcs: each tip's two continued
      edges, whole; tips: where continued edges crossed; targets: where
      edges that didn't cross were bent to; moves: (from, to) of each dot
      the bend moved; final: the result.
    """
    tip_length = TIP_LENGTH if tip_length is None else tip_length
    P, L, R = (np.asarray(x, float)[:, :2] for x in (points, left, right))
    W = np.asarray(widths, float)
    n = len(P)
    # which way is "out": sample the island itself to learn its winding
    ts = np.linspace(0, 1, samples, endpoint=False)
    outline = np.vstack([_bezier(P[i], R[i], L[(i + 1) % n], P[(i + 1) % n], ts) for i in range(n)])
    out_sign = 1.0 if _signed_area(outline) > 0 else -1.0   # +1: counter-clockwise

    t_full = np.linspace(0, 1, samples + 1)
    pieces, ends = [], []
    for i in range(n):
        a, b, c, d = P[i], R[i], L[(i + 1) % n], P[(i + 1) % n]
        pts = _bezier(a, b, c, d, t_full)
        tan = _unit(_bezier_tangent(a, b, c, d, t_full))
        t0, t1 = _end_tangents(a, b, c, d)
        tan[0], tan[-1] = t0, t1           # exact ends, even with handles on points
        w = W[i] + (W[(i + 1) % n] - W[i]) * t_full
        normal = out_sign * np.stack([tan[:, 1], -tan[:, 0]], axis=-1)
        pieces.append(pts + normal * w[:, None])
        ends.append((t0, t1))

    if trace is not None:
        trace.update(dots=np.vstack(pieces), arcs=[], tips=[], targets=[], moves=[])
    # corners: extra points after piece i's end (arriving) and before piece j's start (leaving)
    arrive = [np.zeros((0, 2))] * n
    leave = [np.zeros((0, 2))] * n
    corners, targets = [], {}       # corner point numbers; tips whose edges must be bent to meet
    for j in range(n):
        i = (j - 1) % n
        t_in, t_out = ends[i][1], ends[j][0]
        bend = np.degrees(np.arccos(np.clip(np.dot(t_in, t_out), -1, 1)))
        if bend < CORNER_DEGREES:
            continue    # smooth join: the next piece starts where this one ended
        corners.append(j)
        convex = (t_in[0] * t_out[1] - t_in[1] * t_out[0]) * out_sign > 0
        if convex and W[j] > 1e-12:
            arrive[i], leave[j], target = _tip(pieces[i], pieces[j], P[j], _unit(t_in - t_out), W[j], tip_length,
                                               trace=trace)
            if target is not None:
                targets[j] = target
            elif trace is not None:
                trace['tips'].append(arrive[i][-1])
        # concave corners: the two grown edges overlap; the loop is cut below

    poly, starts = [], []
    for i in range(n):
        starts.append(len(poly))      # where the points leaving point i begin
        poly.extend(leave[i])
        poly.extend(pieces[i])
        poly.extend(arrive[i])
    poly = np.array(poly)
    # bend the edges of tips that don't meet on their own, along the whole
    # stretch of outline up to halfway to the neighbouring corner
    m = len(poly)
    for k, j in enumerate(corners):
        if j not in targets:
            continue
        here_in, here_out = (starts[j] - 1) % m, starts[j]
        prev_out = starts[corners[k - 1]]
        next_in = (starts[corners[(k + 1) % len(corners)]] - 1) % m
        back = [(here_in - s) % m for s in range((here_in - prev_out) % m + 1)][::-1]
        ahead = [(here_out + s) % m for s in range((next_in - here_out) % m + 1)][::-1]
        for run in (back, ahead):     # each run ends at the tip
            path = poly[run]
            poly[run] = _bend_to(path, targets[j], 0.5 * _arc(path)[-1])
            if trace is not None:
                trace['moves'].append((path, poly[run]))
        if trace is not None:
            trace['targets'].append(targets[j])
    result = _remove_loops(_drop_repeats(poly), out_sign)
    if len(result) < 3 or _signed_area(result) * out_sign <= 0:
        # shrunk by more than half its thickness: the edges passed each other and
        # what is left is inside-out, so nothing of the shape remains
        result = np.zeros((0, 2))
    result = _thin(result, THIN * np.abs(W).max())
    if trace is not None:
        trace['final'] = result
    return result


def _keep_bending(p0, p1, p2, length, steps):
    """Continue a curve past p2 with the bend it has at its end (a circular arc).

    The bend is read from its last three points; a straight end continues
    straight. A very tight bend is eased so the continuation turns at most a
    quarter turn: it must not curl back on itself. Returns steps+1 points
    starting at p2.
    """
    u = _unit(p2 - p1)
    a, b, c = np.linalg.norm(p1 - p0), np.linalg.norm(p2 - p1), np.linalg.norm(p2 - p0)
    cross = (p1[0] - p0[0]) * (p2[1] - p1[1]) - (p1[1] - p0[1]) * (p2[0] - p1[0])
    k = 2 * cross / (a * b * c) if a * b * c > 1e-18 else 0.0     # signed bend (1/radius)
    if abs(k) * length > np.pi / 2:      # keep bending, but never curl past a quarter turn
        k = np.sign(k) * (np.pi / 2) / length
    s = np.linspace(0, length, steps + 1)[:, None]
    left = np.array([-u[1], u[0]])
    if abs(k) * length < 1e-6:
        return p2 + s * u
    turn = k * s
    return p2 + np.sin(turn) / k * u + (1 - np.cos(turn)) / k * left


def _arc(path):
    """Distance along a path from its start, at each of its points."""
    return np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(path, axis=0), axis=1))])


def _bend_to(path, target, span):
    """Bend the end of a path so it arrives at target.

    Nothing moves further than span from the end. From there the shift
    grows as a cube: it starts with no change in direction or in bend, so
    it blends into the curve without a seam, and keeps growing up to the
    end, so the path only bends one way toward the target (no S, no dip).
    """
    from_end = _arc(path)[-1] - _arc(path)
    u = np.clip(1 - from_end / span, 0, 1) ** 3
    return path + (target - path[-1]) * u[:, None]


def _tip(piece_in, piece_out, point, ahead, width, tip_length, steps=64, trace=None):
    """A sharp tip: both grown edges keep following their curves to a point.

    piece_in arrives at the tip, piece_out leaves it (both already grown);
    point is the strand's own tip and ahead the direction its point faces.
    Each edge is continued past the point with its own bend, up to
    tip_length widths. Where the two meet, that's the tip.
    Returns (points after piece_in, points before piece_out, target):
    target is None when they meet; otherwise (both sides curve the same
    way and run side by side) it is where both edges must be bent to meet:
    on the tip's centre line, tip_length widths out, as Rhode draws it.
    That point is always outside the strand, so the bend never drags the
    outline across it.
    """
    reach = tip_length * width
    side_a = _keep_bending(piece_in[-3], piece_in[-2], piece_in[-1], reach, steps)
    side_b = _keep_bending(piece_out[2], piece_out[1], piece_out[0], reach, steps)
    if trace is not None:
        trace['arcs'].append((side_a, side_b))
    for m in range(steps):        # first crossing along side a, nearest the point on side b
        t = _segments_cross(side_a[m], side_a[m + 1], side_b[:-1], side_b[1:], touching=True)
        hits = np.where(~np.isnan(t))[0]
        if len(hits):
            q = hits[0]
            tip = side_a[m] + t[q] * (side_a[m + 1] - side_a[m])
            return np.vstack([side_a[1:m + 1], [tip]]), side_b[1:q + 1][::-1], None
    return side_a[1:], side_b[1:][::-1], point + ahead * reach


def _drop_repeats(poly, eps=1e-10):
    """Remove points sitting on the previous one (a zero-width tip makes them)."""
    keep = np.linalg.norm(poly - np.roll(poly, 1, axis=0), axis=1) > eps
    return poly[keep] if keep.sum() >= 3 else poly


def _segments_cross(p, q, r, s, touching=False):
    """For segment p→q against many segments r→s: where along p→q they cross (nan if not).

    touching: also count meeting exactly at an end (two edges reaching a tip).
    """
    d1 = q - p
    d2 = s - r
    cross = d1[0] * d2[:, 1] - d1[1] * d2[:, 0]
    with np.errstate(divide='ignore', invalid='ignore'):
        rp = r - p
        t = (rp[:, 0] * d2[:, 1] - rp[:, 1] * d2[:, 0]) / cross
        u = (rp[:, 0] * d1[1] - rp[:, 1] * d1[0]) / cross
    e = -1e-12 if touching else 1e-9
    ok = (np.abs(cross) > 1e-15) & (t > e) & (t < 1 - e) & (u > e) & (u < 1 - e)
    return np.where(ok, t, np.nan)


def _first_crossing(poly, block=256):
    """The first place a closed polygon crosses itself: (i, j, point), or None.

    Segment i runs from poly[i] to poly[i+1]. All pairs are checked at once,
    in blocks, with neighbours skipped; a quick box test rules out most.
    """
    n = len(poly)
    p, q = poly, np.roll(poly, -1, axis=0)
    lo, hi = np.minimum(p, q), np.maximum(p, q)
    j = np.arange(n)
    for start in range(0, n, block):
        i = np.arange(start, min(start + block, n))[:, None]
        near = (j > i + 1) & ~((i == 0) & (j == n - 1))
        near &= (lo[i, 0] <= hi[None, :, 0]) & (lo[None, :, 0] <= hi[i, 0])
        near &= (lo[i, 1] <= hi[None, :, 1]) & (lo[None, :, 1] <= hi[i, 1])
        ii, jj = np.nonzero(near)
        if not len(ii):
            continue
        a, b = p[ii + start], q[ii + start]
        c, d = p[jj], q[jj]
        d1, d2 = b - a, d - c
        cross = d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0]
        ca = c - a
        with np.errstate(divide='ignore', invalid='ignore'):
            t = (ca[:, 0] * d2[:, 1] - ca[:, 1] * d2[:, 0]) / cross
            u = (ca[:, 0] * d1[:, 1] - ca[:, 1] * d1[:, 0]) / cross
        e = 1e-9
        hit = (np.abs(cross) > 1e-15) & (t > e) & (t < 1 - e) & (u > e) & (u < 1 - e)
        if hit.any():
            k = np.flatnonzero(hit)
            k = k[np.lexsort((jj[k], ii[k]))][0]       # lowest i, then lowest j: same order as before
            return ii[k] + start, jj[k], a[k] + t[k] * d1[k]
    return None


def _thin(poly, tolerance):
    """Keep only the dots a closed polygon needs to stay within `tolerance` of its shape.

    Corners always stay. Between them, straight stretches keep few dots and
    bends keep more: a stretch is split at its farthest dot until none is
    too far off.
    """
    n = len(poly)
    if n < 4 or tolerance <= 0:
        return poly
    steps = _unit(np.roll(poly, -1, axis=0) - poly)
    straight = np.sum(steps * np.roll(steps, 1, axis=0), axis=1)     # 1: no turn at this dot
    start = int(np.argmin(straight))
    poly, straight = np.roll(poly, -start, axis=0), np.roll(straight, -start)
    ring = np.vstack([poly, poly[:1]])
    keep = np.append(straight < np.cos(np.radians(CORNER_DEGREES)), True)
    keep[[0, int(np.argmax(np.linalg.norm(poly - poly[0], axis=1)))]] = True
    kept = np.flatnonzero(keep).tolist()
    stretches = list(zip(kept, kept[1:]))
    while stretches:
        a, b = stretches.pop()
        if b - a < 2:
            continue
        line, dots = ring[b] - ring[a], ring[a + 1:b] - ring[a]
        along = np.clip(dots @ line / max(line @ line, 1e-30), 0, 1)
        off = np.linalg.norm(dots - along[:, None] * line, axis=1)
        k = int(np.argmax(off))
        if off[k] > tolerance:
            keep[a + 1 + k] = True
            stretches += [(a, a + 1 + k), (a + 1 + k, b)]
    return ring[:-1][keep[:-1]]


def _remove_loops(poly, out_sign, max_rounds=200):
    """Cut off the parts of a closed polygon that cross over themselves.

    At each crossing the polygon splits into two loops. A loop turning the
    other way round than the island is inside-out: growing folded the edge
    back, so it goes. Otherwise the smaller loop goes.
    """
    for _ in range(max_rounds):
        n = len(poly)
        if n < 4:
            return poly
        found = _first_crossing(poly)
        if found is None:
            return poly
        i, j, x = found
        loop_a = np.vstack([[x], poly[i + 1:j + 1]])
        loop_b = np.vstack([[x], poly[j + 1:], poly[:i + 1]])
        area_a, area_b = _signed_area(loop_a) * out_sign, _signed_area(loop_b) * out_sign
        if area_a < 0 <= area_b:
            poly = loop_b
        elif area_b < 0 <= area_a:
            poly = loop_a
        else:
            poly = loop_a if abs(area_a) >= abs(area_b) else loop_b
    return poly


def stroke_line(points, left, right, widths, samples=SAMPLES // 2):
    """An open Bézier curve drawn as a line: a closed polygon reaching `widths` to each side
    of it (a point with width 0 makes a taper), with round ends."""
    points, left, right = (np.asarray(x, float).reshape(-1, 2) for x in (points, left, right))
    widths = np.asarray(widths, float)
    if len(points) == 1:        # a single point: a dot
        angles = np.linspace(0, 2 * np.pi, 24, endpoint=False)
        return points[0] + widths[0] * np.stack([np.cos(angles), np.sin(angles)], axis=1)
    middle, sides = [], []
    for k in range(len(points) - 1):
        a, b, c, d = points[k], right[k], left[k + 1], points[k + 1]
        t = np.linspace(0, 1, samples, endpoint=k == len(points) - 2)
        middle.append(_bezier(a, b, c, d, t))
        tangent = _unit(_bezier_tangent(a, b, c, d, t))
        zero = np.linalg.norm(_bezier_tangent(a, b, c, d, t), axis=1) < 1e-12
        tangent[zero] = (_unit(d - a) if np.linalg.norm(d - a) > 1e-12 else np.array([1.0, 0.0]))
        sides.append(np.stack([-tangent[:, 1], tangent[:, 0]], axis=1) * (widths[k] + (widths[k + 1] - widths[k]) * t)[:, None])
    middle, sides = np.concatenate(middle), np.concatenate(sides)
    arc = np.linspace(0, np.pi, 12)[1:-1]

    def cap(at, side):         # half a circle around an end, from one side to the other
        turn = np.stack([np.cos(arc), np.sin(arc)], axis=1)
        x, y = side
        return at + np.stack([x * turn[:, 0] + y * turn[:, 1], y * turn[:, 0] - x * turn[:, 1]], axis=1)   # turning clockwise
    return np.concatenate([middle + sides, cap(middle[-1], sides[-1]), (middle - sides)[::-1], cap(middle[0], -sides[0])])
