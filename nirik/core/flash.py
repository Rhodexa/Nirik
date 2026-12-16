"""Read a symbol object converted from Flash (draft 0, Flank/format/symbol-object.md).

It is read into memory in the same shape as draft 2, and never written back:

- Flash's edges become closed shapes, one per fill, the way Flank's renderers
  build them. The edges stay the stored data.
- A key's pieces are listed back to front; they become that key's order, front
  first. A Flash mask piece becomes a hidden line, and the pieces it clips are
  kept inside it.
- Colour effects and classic tweens are worked out here, with Flash's rules.

Reworked from Flank's render/ (render.py, timing.py, document.py); Nirik
never imports Flank. Pixels stay pixels and y stays down: `FLIP` turns the
whole picture the right way up.
"""
import json
import math
import re
from pathlib import Path

FLIP = (1, 0, 0, -1, 0, 0)
PIXEL = 0.0254 / 90                         # one Flash pixel in Blender units (Blender's SVG import: 90 pixels per inch)
NO_COLOR = (1, 1, 1, 1, 0, 0, 0, 0)         # r, g, b, a multipliers, then r, g, b, a offsets (0–255)

# Flash edge commands: ! move, | or / line, [ or ] curve.
TOKEN = re.compile(r'[!|/\[\]]|S\d+|#[0-9A-Fa-f]+(?:\.[0-9A-Fa-f]+)?|[-+]?\d+(?:\.\d+)?')


def read(folder):
    """(symbols, drawings, notes) from a draft 0 folder, in draft 2's shape."""
    folder, notes = Path(folder), set()
    drawings = {}
    for path in sorted((folder / 'drawings').rglob('*.json')):
        name = path.relative_to(folder / 'drawings').with_suffix('').as_posix()
        drawings[name] = _drawing(name, json.loads(path.read_text(encoding='utf-8')), notes)
    symbols = {}
    for path in sorted((folder / 'symbols').rglob('*.json')):
        data = json.loads(path.read_text(encoding='utf-8'))
        symbols[data['name']] = _symbol(data, notes)
    return symbols, drawings, sorted(notes)


def _symbol(data, notes):
    keys, order = [], []
    for key in data['keys']:
        pieces = []
        for piece in key['pieces']:
            if 'text' in piece:
                continue                    # production notes, carried as data, never drawn
            piece = dict(piece)
            if 'color' in piece:
                piece['color'] = color_transform(piece['color'])
            if 'tween' in piece:
                if 'morph' in piece['tween']:
                    notes.add('shape tweens are not read yet: those parts show their key drawing')
                end = piece['tween'].get('to', {})
                if 'color' in end:
                    end['color'] = color_transform(end['color'])
            pieces.append(piece)
        keys.append({'frame': key['frame'], 'duration': key['duration'], 'pieces': pieces,
                     **({'labels': key['labels']} if 'labels' in key else {})})
        order.append({'frame': key['frame'], 'front': _order(pieces)})
    return {'id': data['name'], 'length': data['length'], 'keys': keys, 'order': order}


def _order(pieces):
    """Back to front → front first. A mask piece clips the pieces marked with its name."""
    masks = {}
    for piece in pieces:
        if 'mask' in piece:
            masks.setdefault(piece['mask'], []).append(piece['id'])
    front = []
    for piece in reversed(pieces):
        if 'mask' in piece:
            front.append({'show': piece['id'], 'hidden': True})
        elif piece.get('clip') in masks:    # an empty mask masks nothing
            front.append({'show': piece['id'], 'masks': [{'keep inside': masks[piece['clip']]}]})
        else:
            front.append(piece['id'])
    return front


def shapes(data, notes, scale=1.0):
    """A drawing's edges → its shapes. With a `scale`, in Blender units and y up; else Flash's pixels, y down."""
    found = _drawing(None, data, notes)['shapes']
    if scale == 1.0:
        return found
    for shape in found:
        if 'line' in shape:
            shape['line'] *= scale
        for island in shape['islands']:
            for point in island:
                for field in ('at', 'in', 'out'):
                    point[field] = [point[field][0] * scale, -point[field][1] * scale]
    return found


def _drawing(name, data, notes):
    """Flash's edges → one shape per line style, and one per fill. Front first: Flash draws a drawing's lines over its fills."""
    fills, lines = {}, {}
    for left, right, line, path in data['edges']:
        segments = _segments(path)
        if left:
            fills.setdefault(left, []).extend(segments)
        if right:
            fills.setdefault(right, []).extend(_reverse(s) for s in segments)
        if line:
            lines.setdefault(line, []).extend(segments)
    lines_first, shapes = [], []
    for fill, segments in fills.items():
        style = data['fills'].get(str(fill), {'color': '#000000'})
        shapes.append({'id': f'fill {fill}', 'color': _paint(style, notes), 'alpha': style.get('alpha', 1),
                       'edges': True, 'islands': [_island(loop) for loop in _chain(segments)]})
    for line, segments in lines.items():
        style = data['strokes'].get(str(line), {'color': '#000000', 'weight': 1})
        if 'brush' in style:
            notes.add('art brushes are not read yet: those lines are drawn plain')
        lines_first.append({'id': f'line {line}', 'color': _paint(style, notes), 'alpha': style.get('alpha', 1),
                       'line': max(style.get('weight', 1), 0.1), 'islands': [_island([s]) for s in segments]})
    return {'id': name, 'shapes': lines_first + shapes}


def _paint(style, notes):
    if 'color' in style:
        return style['color']
    gradient = style.get('linear') or style.get('radial')
    if gradient:
        notes.add('gradients are not read yet: they show their middle colour')
        return gradient['stops'][len(gradient['stops']) // 2][1]
    notes.add('a fill this code can\'t read shows magenta')
    return '#FF00FF'


# ---- edges

def _number(token):
    if token[0] != '#':
        return float(token) / 20
    whole, _, fraction = token[1:].partition('.')
    value = int(whole, 16)
    if value >= 0x800000:                   # 24-bit two's complement
        value -= 0x1000000
    # the fraction is two hex digits with trailing zeros dropped: '.D' is 0xD0
    return (value + int(fraction.ljust(2, '0'), 16) / 256) / 20


def _segments(path):
    """An edge string → segments, each starting with ('M', x, y), then ('L', x, y) or ('Q', cx, cy, x, y)."""
    tokens = [t for t in TOKEN.findall(path) if t[0] != 'S']
    segments, current, k = [], None, 0
    while k < len(tokens):
        t = tokens[k]
        if t == '!':
            current = [('M', _number(tokens[k + 1]), _number(tokens[k + 2]))]
            segments.append(current)
            k += 3
        elif t in '|/':
            current.append(('L', _number(tokens[k + 1]), _number(tokens[k + 2])))
            k += 3
        elif t in '[]':
            current.append(('Q', *(_number(v) for v in tokens[k + 1:k + 5])))
            k += 5
        else:
            k += 1
    return [s for s in segments if len(s) > 1]


def _reverse(segment):
    points = [segment[0][1:]] + [c[-2:] for c in segment[1:]]
    out = [('M', *points[-1])]
    for k in range(len(segment) - 1, 0, -1):
        c = segment[k]
        out.append(('L', *points[k - 1]) if c[0] == 'L' else ('Q', c[1], c[2], *points[k - 1]))
    return out


def _chain(segments, near=0.1):
    """Join segments end to start into loops: [[segment, ...], ...]."""
    spot = lambda x, y: (round(x / near), round(y / near))
    starts = {}
    for k, s in enumerate(segments):
        starts.setdefault(spot(*s[0][1:]), []).append(k)
    used, loops = set(), []
    for k in range(len(segments)):
        if k in used:
            continue
        loop = [k]
        used.add(k)
        while True:
            end = spot(*segments[loop[-1]][-1][-2:])
            following = [j for j in starts.get(end, []) if j not in used]
            if not following or end == spot(*segments[loop[0]][0][1:]):
                break
            used.add(following[0])
            loop.append(following[0])
        loops.append([segments[j] for j in loop])
    return loops


def _island(loop):
    """Segments end to end → island points. A curve with one handle is exactly one with two."""
    points = []
    for segment in loop:
        x, y = segment[0][1:]
        if not points:
            points.append({'at': [x, y], 'in': [x, y], 'out': [x, y], 'thickness': 0})
        for c in segment[1:]:
            end = list(c[-2:])
            point = {'at': end, 'in': end, 'out': end, 'thickness': 0}
            if c[0] == 'Q':
                here = points[-1]['at']
                points[-1]['out'] = [here[i] + 2 / 3 * (c[1 + i] - here[i]) for i in (0, 1)]
                point['in'] = [end[i] + 2 / 3 * (c[1 + i] - end[i]) for i in (0, 1)]
            points.append(point)
    first, last = points[0]['at'], points[-1]['at']
    if len(points) > 1 and math.dist(first, last) < 0.1:       # closed: the last point is the first
        points[0]['in'] = points.pop()['in']
    return points


# ---- colour

def color_transform(effect):
    """A colour effect as the file writes it → the numbers to multiply and add with."""
    if 'multiply' in effect:
        return tuple(effect['multiply']) + tuple(effect['add'])
    transform = list(NO_COLOR)
    if 'tint' in effect:
        amount, color = effect.get('amount', 1), effect['tint']
        transform[:3] = [1 - amount] * 3
        transform[4:7] = [int(color[i:i + 2], 16) * amount for i in (1, 3, 5)]
    if 'alpha' in effect:
        transform[3] = effect['alpha']
    return tuple(transform)


def combine_colors(outer, inner):
    """One colour effect that does `inner`, then `outer`."""
    return tuple(outer[k] * inner[k] for k in range(4)) + tuple(outer[k] * inner[4 + k] + outer[4 + k] for k in range(4))


def colored(color, alpha, transform):
    """A colour and alpha, through a colour effect: (#RRGGBB, alpha)."""
    rgb = [int(color[i:i + 2], 16) for i in (1, 3, 5)]
    rgb = [max(0, min(255, round(v * transform[k] + transform[4 + k]))) for k, v in enumerate(rgb)]
    return '#%02X%02X%02X' % tuple(rgb), max(0.0, min(1.0, alpha * transform[3] + transform[7] / 255))


# ---- classic tweens (Flash splits a pose into scale, skew and turn, and blends those)

def placed(piece, frame):
    """(matrix, colour effect or None) of a piece at `frame` of its symbol."""
    matrix, color, tween = tuple(piece.get('matrix', (1, 0, 0, 1, 0, 0))), piece.get('color'), piece.get('tween')
    if isinstance(color, dict):             # as a file writes it
        color = color_transform(color)
    if not tween or 'to' not in tween:
        return matrix, color
    progress = (frame - tween['frame']) / tween['length']
    k = {what: _eased(progress, tween.get('ease', 0), what) for what in ('position', 'rotation', 'scale', 'color')}
    end = tween['to']
    pivot = tuple(tween.get('pivot', (0, 0)))
    matrix = _tween_matrix(matrix, tuple(end.get('matrix', (1, 0, 0, 1, 0, 0))), pivot, tuple(end.get('pivot', pivot)),
                           k, tween.get('rotate', 'auto'), tween.get('turns', 0))
    if color is not None or 'color' in end:
        finish = end.get('color', NO_COLOR)
        finish = color_transform(finish) if isinstance(finish, dict) else finish
        start = color or NO_COLOR
        color = tuple(a + (b - a) * k['color'] for a, b in zip(start, finish))
    return matrix, color


def _eased(progress, ease, what):
    """Flash's stored `acceleration`: 100 is a slow start, -100 a slow end. Or custom curves."""
    if isinstance(ease, dict):
        curve = ease.get(what) or ease.get('all')
        return _curve_at(curve, progress) if curve else progress
    e = -ease / 100
    return (1 + e) * progress - e * progress * progress


def _curve_at(points, x):
    """y of a custom ease curve at x: anchor, handle, handle, anchor, ... (cubic Béziers end to end)."""
    for k in range(0, len(points) - 3, 3):
        p0, p1, p2, p3 = points[k:k + 4]
        if x <= p3[0] or k + 4 >= len(points):
            low, high = 0.0, 1.0
            for _ in range(40):
                t = (low + high) / 2
                if _bezier(p0[0], p1[0], p2[0], p3[0], t) < x:
                    low = t
                else:
                    high = t
            return _bezier(p0[1], p1[1], p2[1], p3[1], (low + high) / 2)
    return x


def _bezier(a, b, c, d, t):
    u = 1 - t
    return u * u * u * a + 3 * u * u * t * b + 3 * u * t * t * c + t * t * t * d


def _apply(m, x, y):
    a, b, c, d, tx, ty = m
    return a * x + c * y + tx, b * x + d * y + ty


def _decompose(m):
    """(scale x, scale y, skew x, skew y), as Flash's Transform panel sees it."""
    a, b, c, d = m[:4]
    return math.hypot(a, b), math.hypot(c, d), math.atan2(-c, d), math.atan2(b, a)


def _tween_matrix(m0, m1, pivot0, pivot1, k, rotate, turns):
    sx0, sy0, kx0, ky0 = _decompose(m0)
    sx1, sy1, kx1, ky1 = _decompose(m1)
    wrap = lambda angle: math.remainder(angle, math.tau)
    turn = wrap(ky1 - ky0)                  # the short way round, unless told otherwise
    if rotate == 'clockwise':
        turn = (turn if turn > 0 else turn + math.tau) + math.tau * turns
    elif rotate in ('counter-clockwise', 'counterclockwise'):
        turn = (turn if turn < 0 else turn - math.tau) - math.tau * turns
    skew = wrap((kx1 - ky1) - (kx0 - ky0))
    sx, sy = sx0 + (sx1 - sx0) * k['scale'], sy0 + (sy1 - sy0) * k['scale']
    kx, ky = kx0 + turn * k['rotation'] + skew * k['scale'], ky0 + turn * k['rotation']
    m = (sx * math.cos(ky), sx * math.sin(ky), -sy * math.sin(kx), sy * math.cos(kx), 0.0, 0.0)
    # the pivot travels in a straight line; everything else hangs off it
    w0, w1, kp = _apply(m0, *pivot0), _apply(m1, *pivot1), k['position']
    px, py = pivot0[0] + (pivot1[0] - pivot0[0]) * kp, pivot0[1] + (pivot1[1] - pivot0[1]) * kp
    wx, wy = w0[0] + (w1[0] - w0[0]) * kp, w0[1] + (w1[1] - w0[1]) * kp
    lx, ly = _apply(m, px, py)
    return m[:4] + (wx - lx, wy - ly)
