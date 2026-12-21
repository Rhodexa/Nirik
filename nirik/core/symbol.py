"""Read a symbol's files, work out what to draw, take edits back.

The files are the symbol object, draft 2 (Flank/format/symbol-object-draft-2.md):

    object.json           which symbol is the top one
    drawings/X.json       shapes drawn by hand
    symbols/X.json        pieces, and where each sits; recipes: shapes made from
                          them; and the order they are drawn in

Every symbol has two sides, front and back, and orders its own pieces in them.
A symbol that places another one can show it whole, or put its two sides at
different depths. Links name a piece, never a shape inside it, so a piece can
be swapped for another.

`Symbol.compose(frame)` flattens all those orders into one list, front first,
with everything already in place. Nothing disappears in silence: what has no
place in an order is still drawn, and `problems` says so. Fields this code
doesn't know are listed in `unknown`. No Blender and no window here.
"""
import json
import os
import secrets
from pathlib import Path

import numpy as np

from . import flash
from .grow import grow_island

DECIMALS = 6      # of a Blender unit: a thousandth of a millimetre
IDENTITY = (1, 0, 0, 1, 0, 0)
SIDES = ('front', 'back')
MASK_MODES = ('keep inside', 'cut away')
HANDLES = ('free', 'aligned', 'vector', 'auto')     # how a point's two handles behave (auto: smooth, set by its neighbours)

ID_LETTERS, ID_LENGTH = '23456789abcdefghjkmnpqrstuvwxyz', 8     # no 0/o or 1/l/i: easy to read aloud

KNOWN = {       # every field this code understands, by where it appears
    'symbol': {'id', 'titles', 'length', 'recipes', 'keys', 'order'}, 'key': {'frame', 'duration', 'pieces', 'labels'},
    'piece': {'id', 'symbol', 'drawing', 'matrix', 'pivot', 'start', 'loop', 'color', 'tween'},
    'recipe': {'id', 'color', 'from', 'grow', 'copy'}, 'grow': {'weight', 'width', 'style'},
    'order key': {'frame', *SIDES}, 'entry': {'show', 'masks', 'hidden'}, 'mask step': set(MASK_MODES),
    'drawing': {'id', 'titles', 'shapes'}, 'shape': {'id', 'color', 'islands', 'lines'},
    'point': {'at', 'in', 'out', 'thickness', 'handles'},
}


def new_id():
    """An id for something new. Long enough that two never meet, even between different rigs."""
    return ''.join(secrets.choice(ID_LETTERS) for _ in range(ID_LENGTH))


class Island:
    """A Bézier curve: n points, their two handles, thickness, and handle types.

    Closed, it is a region to fill. Open, it is a line, as wide as its points are thick.
    """

    def __init__(self, at, into, out, thickness, handles, closed=True):
        self.at, self.into, self.out = (np.asarray(x, float).reshape(-1, 2) for x in (at, into, out))
        self.thickness = np.asarray(thickness, float)
        self.handles = list(handles)
        self.closed = closed

    @classmethod
    def from_json(cls, points, closed=True):
        return cls([p['at'] for p in points], [p['in'] for p in points], [p['out'] for p in points],
                   [p.get('thickness', 0) for p in points], [p.get('handles', 'free') for p in points], closed)

    def copy(self):
        return Island(self.at.copy(), self.into.copy(), self.out.copy(), self.thickness.copy(), list(self.handles), self.closed)

    def to_json(self):
        points = []
        for k in range(len(self.at)):
            point = {'at': _numbers(self.at[k]), 'in': _numbers(self.into[k]), 'out': _numbers(self.out[k]),
                     'thickness': _number(self.thickness[k])}
            if self.handles[k] != 'free':
                point['handles'] = self.handles[k]
            points.append(point)
        return points

    def moved(self, matrix):
        """The island placed by a matrix. Its lines scale along with it."""
        return Island(move(self.at, matrix), move(self.into, matrix), move(self.out, matrix),
                      self.thickness * scale_of(matrix), self.handles, self.closed)

    def taken_back(self, matrix, shown, stored, tolerance):
        """This edited island in its drawing's own space (it was shown through `matrix`).

        What still sits where it was `shown` keeps its exact `stored` numbers,
        so a turned or scaled part doesn't drift by rounding.
        """
        back = self.moved(undo(matrix))
        for field in ('at', 'into', 'out', 'thickness'):
            still = np.isclose(getattr(self, field), getattr(shown, field), rtol=0, atol=tolerance)
            if still.ndim == 2:     # a place counts as a whole: in a turned part, x here isn't x there
                still = still.all(axis=1, keepdims=True)
            setattr(back, field, np.where(still, getattr(stored, field), getattr(back, field)))
        return back


class Drawn:
    """One shape in the picture: where it came from, and its islands in place."""

    def __init__(self, pieces, drawing, shape, color, matrix):
        self.pieces = pieces      # the ids of every piece on the way down to it
        self.shape = shape        # the id of the shape or recipe
        self.path = '/'.join([*pieces, shape])
        self.drawing = drawing    # None when it is made by a recipe: shown, never edited
        self.color, self.matrix = color, matrix
        self.alpha = 1
        self.line = None          # a width: drawn as a line along open islands (Flash only)
        self.edges = False        # built from Flash edges: islands turn both ways, so holes stay holes
        self.local = []           # drawn islands, in their drawing's own space (shared: never change them)
        self.lines = ()           # drawn open curves, the same way (one shared empty one, so caches know it)
        self._islands = None if drawing else []
        self.polygons = []        # grown outlines, as plain points, in place
        self.masks = []           # [(mode, [Drawn])]: the innermost symbol's come first

    @property
    def made(self):
        return self.drawing is None

    @property
    def islands(self):
        """Bézier islands in place. Worked out only when someone asks."""
        if self._islands is None:
            self._islands = [i.moved(self.matrix) for i in self.local]
        return self._islands


class Part:
    """A piece or recipe, worked out: what its front and its back show, front first.

    A drawing or a recipe is all front.
    """

    def __init__(self, id, pieces, shapes=(), front=(), back=()):
        self.id, self.pieces, self.shapes = id, pieces, list(shapes)
        self.entries = {'front': list(front), 'back': list(back)}       # only a symbol has these

    def items(self, side=None):
        if side is None:
            return self.items('front') + self.items('back')
        return (self.shapes if side == 'front' else []) + [d for e in self.entries[side] for d in e.items]


class Entry:
    """One line of a symbol's order: a part, or one side of it, with its masks."""

    def __init__(self, part, side, masks=(), hidden=False):
        self.part, self.side, self.hidden = part, side, hidden
        self.masks = list(masks)                # [(mode, [(link, its shapes)])]
        self.items = [] if hidden else part.items(side)
        for mode, sources in self.masks:
            shapes = [d for _, found in sources for d in found]
            for item in self.items:
                item.masks.append((mode, shapes))


class ChangedOnDisk(Exception):
    """Someone else changed files since they were read. `names` says which."""

    def __init__(self, names):
        super().__init__(', '.join(names))
        self.names = names


class Symbol:
    def __init__(self, folder):
        self.folder = Path(folder)
        about = _load(self.folder / 'object.json')
        self.root = about['root']
        self.symbols, self.drawings = {}, {}
        self.paths = {}                     # each file's name in the folder: {'symbols/forelock': its data}
        self.lasting = []                   # problems that no edit in here can solve
        # Flank's output (draft 0): shown as it is, nothing can be saved
        self.read_only = 'flank' in about
        self.base = flash.FLIP if self.read_only else IDENTITY
        self._read = {} if self.read_only else self._on_disk()  # what the files said when last read or saved
        notes, self._file_titles = set(), {}
        if self.read_only:
            self.symbols, self.drawings, read = flash.read(self.folder)
            notes.update(read)
        for name, text in self._read.items():
            data = json.loads(text)
            found = self.symbols if name.startswith('symbols/') else self.drawings
            if data['id'] in found:
                self.lasting.append(f'{name} has the same id as another file (a copy?): not read')
                continue
            self._file_titles[data['id']] = name.split('/', 1)[1]
            if 'edges' in data:     # drawn in Flash: kept as edges, never edited, never written
                found[data['id']] = {'id': data['id'], 'flash': True, 'shapes': flash.shapes(data, notes, flash.PIXEL)}
                continue
            found[data['id']] = self.paths[name] = data
        self.lasting += [f'from Flash: {note}' for note in sorted(notes)]
        if self.root not in self.symbols:
            raise ValueError('the top symbol is missing')
        self._saved = {name: json.loads(self._read[name]) for name in self.paths}
        self._titles = self._find_titles()
        self._find_repeated_ids()
        self.problems = list(self.lasting)
        self.unknown = self._find_unknown()
        self.grown = self.reused = 0        # outlines computed / taken from the last time, in the last compose
        self._outlines, self._islands = {}, {}

    # ---- titles and ids

    def title(self, link):
        """What people call it: "main · front" for a link, main/fill for a path. Without a title, the id itself."""
        def one(step):
            id, side = split(step)
            return self._titles.get(id, id) + (f' · {side}' if side else '')
        return '/'.join(map(one, link.split('/')))

    def _find_titles(self):
        titles = dict(self._file_titles)
        for data in self.paths.values():
            titles.update(data.get('titles', {}))
        return titles

    def editable(self, drawing):
        """Whether a drawing's curves can be edited: not one drawn in Flash."""
        return drawing in self.drawings and not self.read_only and not self.drawings[drawing].get('flash')

    def _find_repeated_ids(self):
        """Two things with one id would be taken for each other."""
        seen = {}
        for name, data in self.paths.items():
            here = [data['id']] + [x['id'] for x in data.get('shapes', []) + data.get('recipes', [])]
            # a piece comes back in every key: that's one thing, unless it's twice in the same key
            keys = [[p['id'] for p in key['pieces']] for key in data.get('keys', [])]
            here += {i for ids in keys for i in ids}
            here += {i for ids in keys for i in ids if ids.count(i) > 1}
            for i in here:
                if i in seen:
                    self.lasting.append(f'the id {i} ("{self.title(i)}") is used twice: in {seen[i]} and {name}')
                seen[i] = name

    def shape(self, drawing, shape):
        """A drawn shape's data, or None."""
        return next((x for x in self.drawings.get(drawing, {}).get('shapes', []) if x['id'] == shape), None)

    # ---- what a frame looks like

    def compose(self, frame=0):
        """Everything a frame shows, as one list of Drawn, front first."""
        self.problems, self.grown, self.reused = list(self.lasting), 0, 0
        self._before, self._outlines = self._outlines, {}
        self._islands_before, self._islands = self._islands, {}
        self.top = self._symbol(self.root, self.root, frame, self.base, [], [], flash.NO_COLOR)      # the same, still as a tree
        return self.top.items()

    def _pieces(self, symbol, frame):
        """The pieces a symbol shows at a frame, and how long ago their key began."""
        key = _key_at(self.symbols[symbol]['keys'], frame)
        return key['pieces'], frame - key['frame']

    def _inner_frame(self, piece, elapsed):
        """Which frame of its symbol a piece shows (Flash's rules, as in Flank's timing.py)."""
        length = self.symbols[piece['symbol']].get('length', 1)
        start, loop = piece.get('start', 0), piece.get('loop', 'loop')
        if loop == 'play once':
            return min(start + elapsed, length - 1)
        return (start if loop == 'single frame' else start + elapsed) % length

    def _symbol(self, id, symbol, frame, matrix, walked, above, color):
        """Work out one placement of a symbol. `id` is the piece, `above` the symbols it is inside of."""
        data = self.symbols[symbol]
        pieces, elapsed = self._pieces(symbol, frame)
        parts = {}
        for piece in pieces:
            part = self._piece(piece, frame, elapsed, matrix, walked, above + [symbol], color)
            if part:
                parts[piece['id']] = part
        for recipe in data.get('recipes', []):
            parts[recipe['id']] = Part(recipe['id'], walked, [self._make(recipe, parts, symbol, matrix, walked)])
        return Part(id, walked, **self._order(symbol, parts, frame))

    def _piece(self, piece, frame, elapsed, outer, walked, above, color):
        own, effect = flash.placed(piece, frame)        # a Flash tween moves it between its keys
        matrix, walked = combine(outer, own), walked + [piece['id']]
        if effect is not None:
            color = flash.combine_colors(color, effect)
        title = self.title(piece['id'])
        if 'drawing' in piece:
            if piece['drawing'] not in self.drawings:
                self.problems.append(f'"{title}" shows a drawing that is gone')
                return None
            return Part(piece['id'], walked, [self._drawn(piece['drawing'], shape, matrix, walked, color)
                                              for shape in self.drawings[piece['drawing']]['shapes']])
        symbol = piece['symbol']
        if symbol not in self.symbols:
            self.problems.append(f'"{title}" shows a symbol that is gone')
            return None
        if symbol in above:
            self.problems.append(f'"{title}" places "{self.title(symbol)}" inside itself: not drawn')
            return None
        return self._symbol(piece['id'], symbol, self._inner_frame(piece, elapsed), matrix, walked, above, color)

    def _order(self, symbol, parts, frame):
        """Put a symbol's parts in its order: {'front': [Entry], 'back': [Entry]}."""
        data, sides = self.symbols[symbol], {'front': [], 'back': []}
        recipes = [r['id'] for r in data.get('recipes', [])]
        if 'order' not in data:         # the pieces as listed, and what is made from them behind
            sides['front'] = [Entry(part, None) for id, part in parts.items() if id not in recipes]
            sides['back'] = [Entry(parts[id], None) for id in recipes]
            return sides
        known, shown = self._ids(symbol), set()
        key = _key_at(data['order'], frame)
        for side in SIDES:
            for entry in key.get(side, []):
                entry = entry if isinstance(entry, dict) else {'show': entry}
                id, which = split(entry['show'])
                if id not in parts:
                    if id not in known:     # a piece that only isn't here now is fine
                        self.problems.append(f'the order of "{self.title(symbol)}" lists "{self.title(id)}", which is gone')
                    continue
                wanted = {(id, s) for s in SIDES if which in (None, s)}
                if wanted & shown:
                    self.problems.append(f'the order of "{self.title(symbol)}" lists "{self.title(entry["show"])}" twice')
                    continue
                shown |= wanted
                sides[side].append(Entry(parts[id], which, self._masks(entry, parts, symbol, known), entry.get('hidden', False)))
        for id, part in parts.items():
            missing = [s for s in SIDES if (id, s) not in shown and part.items(s)]
            if missing:
                self._place_anyway(symbol, sides, part, missing, id in recipes)
        return sides

    def _place_anyway(self, symbol, sides, part, missing, made):
        """What an order forgot is still drawn: beside its other side, or else in front (a recipe: behind)."""
        for entries in sides.values():
            for k, entry in enumerate(entries):
                if entry.part is part:
                    entries.insert(k if missing == ['front'] else k + 1, Entry(part, missing[0]))
                    self.problems.append(f'"{self.title(symbol)}" doesn\'t say where "{self.title(part.id)} · {missing[0]}" goes: '
                                         'drawn next to its other side')
                    return
        if made:
            sides['back'].append(Entry(part, None))
        else:
            sides['front'].insert(0, Entry(part, None))
        self.problems.append(f'"{self.title(symbol)}" doesn\'t say where "{self.title(part.id)}" goes: '
                             f'drawn {"behind" if made else "in front of"} everything')

    def _masks(self, entry, parts, symbol, known):
        """A mask uses whole shapes: how its source is masked itself doesn't matter."""
        steps = []
        for step in entry.get('masks', []):
            for mode, links in step.items():
                if mode not in MASK_MODES:
                    continue
                sources = []
                for link in links:
                    id, side = split(link)
                    if id in known:
                        sources.append((link, parts[id].items(side) if id in parts else []))
                    else:
                        self.problems.append(f'in "{self.title(symbol)}", "{self.title(entry["show"])}" is masked by '
                                             f'"{self.title(link)}", which is gone')
                if sources:
                    steps.append((mode, sources))
        return steps

    def _ids(self, symbol):
        """Everything a symbol's links can name: its pieces, in any key, and its recipes."""
        data = self.symbols[symbol]
        return {p['id'] for key in data['keys'] for p in key['pieces']} | {r['id'] for r in data.get('recipes', [])}

    def _drawn(self, drawing, shape, matrix, walked, color):
        drawn = Drawn(walked, drawing, shape['id'], shape['color'], matrix)
        drawn.color, drawn.alpha = flash.colored(shape['color'], shape.get('alpha', 1), color)
        drawn.line, drawn.edges = shape.get('line'), shape.get('edges', False)
        drawn.local = self._read_islands(shape['islands'])
        if shape.get('lines'):
            drawn.lines = self._read_islands(shape['lines'], closed=False)
        return drawn

    def _read_islands(self, points, closed=True):
        """A shape's islands (or lines) as numbers, read again only when the shape was edited."""
        key = id(points)
        found = self._islands.get(key) or self._islands_before.get(key)
        if found is None or found[0] is not points:
            found = (points, [Island.from_json(i, closed) for i in points])     # the points are kept, so their id stays theirs
        self._islands[key] = found
        return found[1]

    def _make(self, recipe, parts, symbol, matrix, walked):
        """Follow a recipe: copy or grow the drawn shapes of pieces in its own symbol."""
        made = Drawn(walked, None, recipe['id'], recipe['color'], matrix)
        title, recipes = self.title(recipe['id']), [r['id'] for r in self.symbols[symbol]['recipes']]
        for link in recipe['from']:
            id, side = split(link)
            if id in recipes:
                self.problems.append(f'"{title}" is made from "{self.title(link)}", which is made itself: only drawn shapes can be used')
                continue
            if id not in parts:
                if id not in self._ids(symbol):
                    self.problems.append(f'"{title}" is made from "{self.title(link)}", which is gone')
                continue
            for source in parts[id].items(side):
                for island in source.local:         # what is made has none, so it is skipped
                    if recipe.get('copy'):
                        made.islands.append(island.moved(source.matrix))
                        continue
                    grow = recipe['grow']
                    widths = np.full(len(island.at), grow['width']) if 'width' in grow else island.thickness * grow['weight']
                    if grow.get('style') == 'inside':
                        widths = -widths
                    # grown before it is moved, so a scaled part keeps the same look
                    polygon = self._grow(island, widths)
                    if len(polygon):
                        made.polygons.append(move(polygon, source.matrix))
        return made

    def _grow(self, island, widths):
        """Grow an island, unless this or the last compose already grew this exact one."""
        key = b''.join(x.tobytes() for x in (island.at, island.into, island.out, widths))
        if key not in self._outlines:
            if key in self._before:
                self._outlines[key] = self._before[key]
                self.reused += 1
            else:
                self._outlines[key] = grow_island(island.at, island.into, island.out, widths)
                self.grown += 1
        return self._outlines[key]

    # ---- going inside pieces

    def enter(self, inside, frame=0):
        """What is at a list of piece ids: ('pieces', its pieces, matrix) or ('drawing', its id, matrix).

        A symbol that shows a single drawing counts as that drawing, so its curves can be
        edited straight away; not in a read-only puppet, where there is nothing to edit.
        """
        kind, what, matrix, _ = self._enter(inside, frame)
        return kind, what, matrix

    def contents(self, symbol, frame):
        """What a symbol shows at a frame: [(piece, the frame of its own symbol, or None for a drawing)]."""
        pieces, elapsed = self._pieces(symbol, frame)
        return [(p, self._inner_frame(p, elapsed) if p.get('symbol') in self.symbols else None)
                for p in pieces if 'symbol' in p or 'drawing' in p]

    def recipes(self, inside, frame=0):
        """The shapes made by the symbol at a list of piece ids."""
        symbol = self._enter(inside, frame)[3]
        return self.symbols[symbol].get('recipes', []) if symbol else []

    def reach(self, inside, frame=0):
        """As much of a list of piece ids as exists at this frame."""
        for n in range(len(inside), 0, -1):
            try:
                self._enter(inside[:n], frame)
                return inside[:n]
            except KeyError:
                pass
        return []

    def _enter(self, inside, frame):
        symbol, matrix = self.root, self.base
        pieces, elapsed = self._pieces(symbol, frame)
        for step in inside:
            piece = next((p for p in pieces if p['id'] == step), None)
            if piece is None:
                raise KeyError(step)
            matrix = combine(matrix, piece.get('matrix', IDENTITY))
            if 'drawing' in piece:
                self.drawings[piece['drawing']]         # a KeyError when it's gone
                return 'drawing', piece['drawing'], matrix, None
            symbol = piece['symbol']
            pieces, elapsed = self._pieces(symbol, self._inner_frame(piece, elapsed))
        if inside and len(pieces) == 1 and self.editable(pieces[0].get('drawing')):
            return 'drawing', pieces[0]['drawing'], combine(matrix, pieces[0].get('matrix', IDENTITY)), symbol
        return 'pieces', pieces, matrix, symbol

    # ---- edits and files

    def place(self, piece, matrix):
        """Put a piece (one `enter` returned) somewhere else."""
        piece['matrix'] = _numbers(matrix)

    def set_pivot(self, piece, point):
        """Choose the point a piece turns around, in the piece's own space (before its matrix)."""
        piece['pivot'] = _numbers(point)

    def swaps(self, inside, piece, frame=0):
        """What a piece could show instead: (what it shows now, [ids of the same kind])."""
        parent = self._enter(inside, frame)[3]
        data = next(p for p in self._enter(inside, frame)[1] if p['id'] == piece)
        if 'drawing' in data:
            return data['drawing'], list(self.drawings)
        return data['symbol'], [s for s in self.symbols if s != self.root and not self._contains(s, parent)]

    def swap(self, inside, piece, other, frame=0):
        """Show another symbol (or drawing) in a piece's place, in every key of the symbol it belongs to."""
        for key in self.symbols[self._enter(inside, frame)[3]]['keys']:
            for data in key['pieces']:
                if data['id'] == piece:
                    data['drawing' if 'drawing' in data else 'symbol'] = other

    def _contains(self, symbol, other, seen=()):
        """Whether `other` is this symbol, or somewhere inside it."""
        if symbol == other:
            return True
        if symbol not in self.symbols or symbol in seen:
            return False
        inner = {p['symbol'] for key in self.symbols[symbol]['keys'] for p in key['pieces'] if 'symbol' in p}
        return any(self._contains(s, other, (*seen, symbol)) for s in inner)

    def _find_unknown(self):
        """Fields in the files that this code would ignore."""
        found = []

        def look(kind, data, where):
            found.extend(f'{where}: "{field}"' for field in data if field not in KNOWN[kind])

        for name, data in self.paths.items():
            at = lambda thing: f'{name}/{self.title(thing["id"])}'
            look('drawing' if name.startswith('drawings/') else 'symbol', data, name)
            for recipe in data.get('recipes', []):
                look('recipe', recipe, at(recipe))
                look('grow', recipe.get('grow', {}), at(recipe))
            for key in data.get('keys', []):
                look('key', key, name)
                for piece in key['pieces']:
                    look('piece', piece, at(piece))
            for key in data.get('order', []):
                look('order key', key, name)
                for entry in (e for side in SIDES for e in key.get(side, []) if isinstance(e, dict)):
                    where = f'{name}/{self.title(entry["show"])}'
                    look('entry', entry, where)
                    for step in entry.get('masks', []):
                        look('mask step', step, where)
            for shape in data.get('shapes', []):
                look('shape', shape, at(shape))
                for island in shape['islands'] + shape.get('lines', []):
                    for point in island:
                        look('point', point, at(shape))
        return sorted(set(found))

    # ---- making new things

    def new_symbol(self, inside, frame, title='symbol'):
        """A new symbol with one empty drawing, placed in front of everything in the symbol
        at `inside`, for that symbol's key at this frame. Returns the piece id."""
        kind, pieces, _, parent = self._enter(inside, frame)
        if kind != 'pieces' or self.read_only or self._file_of(parent) is None:
            raise ValueError('a new symbol can only go inside a symbol that can be saved')
        drawing, symbol, inner, piece = (new_id() for _ in range(4))
        name = self._add_file('symbols', title, {
            'id': symbol, 'titles': {inner: 'drawing'}, 'length': 1,
            'keys': [{'frame': 0, 'duration': 1, 'pieces': [{'id': inner, 'drawing': drawing}]}]})
        title = name.split('/', 1)[1]
        self._add_file('drawings', title, {'id': drawing, 'titles': {}, 'shapes': []})
        data = self.symbols[parent]
        data.setdefault('titles', {})[piece] = title
        self._titles[piece] = title
        local = self._local_frame(inside, frame)
        key = _key_at(data['keys'], local)
        key['pieces'].insert(0, {'id': piece, 'symbol': symbol, 'matrix': list(IDENTITY)})
        for order in self._order_keys(data, key):
            order.setdefault('front', []).insert(0, piece)
        return piece

    def _outline_color(self):
        """The colour most outlines here already have."""
        colors = [r['color'] for data in self.paths.values() for r in data.get('recipes', []) if 'grow' in r]
        return max(set(colors), key=colors.count) if colors else '#18181C'

    def _add_file(self, kind, title, data):
        """A new file, under a name no other file has."""
        name, n = f'{kind}/{title}', 1
        while name in self.paths or name in self._read or (self.folder / f'{name}.json').exists():
            n += 1
            name = f'{kind}/{title} {n}'
        self.paths[name] = data
        (self.symbols if kind == 'symbols' else self.drawings)[data['id']] = data
        self._file_titles[data['id']] = self._titles[data['id']] = name.split('/', 1)[1]
        self._titles.update(data.get('titles', {}))
        return name

    def _file_of(self, id):
        return next((name for name, data in self.paths.items() if data['id'] == id), None)

    def _local_frame(self, inside, frame):
        """The frame the symbol at `inside` is showing."""
        symbol, pieces, elapsed, local = self.root, *self._pieces(self.root, frame), frame
        for step in inside:
            piece = next(p for p in pieces if p['id'] == step)
            symbol, local = piece['symbol'], self._inner_frame(piece, elapsed)
            pieces, elapsed = self._pieces(symbol, local)
        return local

    def _order_keys(self, data, key):
        """The order keys that are in use while a key of pieces shows."""
        if 'order' not in data:
            return []
        end = key['frame'] + key.get('duration', 1)
        return [o for o in data['order'] if key['frame'] < o['frame'] < end] + [_key_at(data['order'], key['frame'])]

    def restack(self, inside, piece, frame, step):
        """Move a piece one place towards the front (step -1) or the back (+1) of its symbol's order.

        Past the last thing in front, it goes to the back side, and the other way round:
        which side a piece is in decides where the symbol's own parent can put it.
        Returns where it is now: 'front' or 'back', or None when it couldn't move.
        """
        parent = self._enter(inside, frame)[3]
        data = self.symbols[parent]
        if 'order' not in data:         # the pieces as listed are the order: write it down first
            key = _key_at(data['keys'], self._local_frame(inside, frame))
            recipes = [r['id'] for r in data.get('recipes', [])]
            data['order'] = [{'frame': 0, 'front': [p['id'] for p in key['pieces']], 'back': recipes}]
        key = _key_at(data['keys'], self._local_frame(inside, frame))
        side = None
        for order in self._order_keys(data, key):
            line = order.get('front', []) + ['|'] + order.get('back', [])
            at = next((k for k, e in enumerate(line) if split(e if isinstance(e, str) else e['show'])[0] == piece), None)
            if at is None or not 0 <= at + step < len(line):
                continue
            line.insert(at + step, line.pop(at))
            middle = line.index('|')
            order['front'], order['back'] = line[:middle], line[middle + 1:]
            if not order['back']:
                del order['back']
            side = 'front' if at + step < middle else 'back'
        return side

    def add_outline(self, inside, piece, frame):
        """Give the symbol a piece shows an outline drawn inside its edge: the drawn shapes take
        the outline colour, and a copy shrunk by their thickness, in their own colour, goes in front.
        Returns the new recipe id, or None when the piece doesn't show one drawing."""
        data = next(p for p in self._enter(inside, frame)[1] if p['id'] == piece)
        symbol = self.symbols.get(data.get('symbol'))
        drawn = [p for key in symbol['keys'] for p in key['pieces']] if symbol else []
        if not drawn or any('drawing' not in p for p in drawn) or len({p['id'] for p in drawn}) != 1:
            return None
        inner, drawing = drawn[0]['id'], drawn[0]['drawing']
        shapes = self.drawings[drawing]['shapes']
        if not shapes:
            return None
        fill, recipe = shapes[0]['color'], new_id()
        for shape in shapes:
            shape['color'] = self._outline_color()
        symbol.setdefault('recipes', []).append({'id': recipe, 'color': fill, 'from': [inner], 'grow': {'weight': 1, 'style': 'inside'}})
        symbol.setdefault('titles', {})[recipe] = 'fill'
        self._titles[recipe] = 'fill'
        order = symbol.setdefault('order', [{'frame': 0, 'front': [inner]}])
        for key in order:
            key.setdefault('front', []).insert(0, recipe)
        return recipe

    def rename(self, inside, piece, frame, title):
        """What a piece is called in the symbol it is in."""
        parent = self._enter(inside, frame)[3]
        self.symbols[parent].setdefault('titles', {})[piece] = title
        self._titles[piece] = title

    def curves(self, drawing, shape):
        """A drawn shape's curves: its closed islands, then its open lines."""
        data = self.shape(drawing, shape)
        return [Island.from_json(p) for p in data['islands']] + [Island.from_json(p, False) for p in data.get('lines', [])]

    def set_curves(self, drawing, shape, curves):
        """Take a shape's curves back: closed ones are islands, open ones lines. Returns whether anything changed."""
        target = self.shape(drawing, shape)
        islands = [c.to_json() for c in curves if c.closed]
        lines = [c.to_json() for c in curves if not c.closed]
        if islands == target['islands'] and lines == target.get('lines', []):
            return False
        target['islands'] = islands
        if lines:
            target['lines'] = lines
        else:
            target.pop('lines', None)
        return True

    def add_curve(self, drawing, shape, curve, color):
        """Add a curve to a shape, or to a new shape of this colour (shape None). Returns the shape id."""
        if shape is None or self.shape(drawing, shape) is None:
            shape = new_id()
            self.drawings[drawing]['shapes'].insert(0, {'id': shape, 'color': color, 'islands': []})
        self.set_curves(drawing, shape, self.curves(drawing, shape) + [curve])
        return shape

    def add_island(self, drawing, shape, island, color):
        """Add a closed island to a shape, or to a new shape of this colour (shape None). Returns the shape id."""
        shapes = self.drawings[drawing]['shapes']
        if shape is None:
            shape = new_id()
            shapes.insert(0, {'id': shape, 'color': color, 'islands': []})
        self.shape(drawing, shape)['islands'].append(island.to_json())
        return shape

    def set_color(self, drawing, shape, color):
        self.shape(drawing, shape)['color'] = color

    def set_islands(self, drawing, shape, islands):
        """Take an edited shape back. Returns whether anything changed."""
        target = self.shape(drawing, shape)
        new = [i.to_json() for i in islands]
        if new == target['islands']:
            return False
        target['islands'] = new
        return True

    def files(self):
        """Every file that can change, by its name in the folder: {'drawings/stripe': data}."""
        return dict(self.paths)

    def restore(self, files):
        """Put back what `files` returned earlier (a copy of it). Files made since then go away again."""
        for name in set(self.paths) - set(files):
            data = self.paths.pop(name)
            (self.symbols if name.startswith('symbols/') else self.drawings).pop(data['id'], None)
        for name, data in files.items():
            self.paths[name] = data
            (self.symbols if name.startswith('symbols/') else self.drawings)[data['id']] = data
        self._titles = self._find_titles()

    def unsaved(self):
        """The files edited or made in here since they were read or saved."""
        return [name for name, data in self.paths.items() if data != self._saved.get(name)]

    def changed_on_disk(self):
        """The files someone else changed, added or removed since they were read or saved."""
        if self.read_only:
            return []
        now = self._on_disk()
        return sorted(name for name in now.keys() | self._read.keys() if now.get(name) != self._read.get(name))

    def save(self, anyway=False):
        """Write the files edited in here. Returns their names.

        Raises ChangedOnDisk, and writes nothing, when someone else changed any
        file in the meantime; `anyway` writes over their version of the files
        edited in here, and leaves the others alone.
        """
        theirs = self.changed_on_disk()
        if theirs and not anyway:
            raise ChangedOnDisk(theirs)
        names = self.unsaved()
        for name in names:
            path = self.folder / f'{name}.json'
            write_json(path, self.paths[name])
            self._read[name] = path.read_text(encoding='utf-8')
            self._saved[name] = json.loads(self._read[name])
        return names

    def _on_disk(self):
        """The text of every file in the folder, by name: 'drawings/IUC02_Ear/Layer 1'. Folders inside are fine."""
        return {file.relative_to(self.folder).with_suffix('').as_posix(): file.read_text(encoding='utf-8')
                for kind in ('symbols', 'drawings') for file in sorted((self.folder / kind).rglob('*.json'))}


def split(link):
    """A link's piece id and side: 'b2c2hr8e.front' → ('b2c2hr8e', 'front'); without a side, None."""
    id, _, side = link.partition('.')
    return (id, side) if side in SIDES else (link, None)        # a misspelt side: an id nobody has


def move(points, matrix):
    a, b, c, d, x, y = matrix
    return np.asarray(points, float) @ np.array([[a, b], [c, d]]) + (x, y)


def combine(outer, inner):
    """One matrix that does `inner`, then `outer`."""
    a, b, c, d, _, _ = inner
    linear = np.array([[a, b], [c, d]]) @ np.array([[outer[0], outer[1]], [outer[2], outer[3]]])
    x, y = move([inner[4:]], outer)[0]
    return (*linear.ravel().tolist(), float(x), float(y))


def undo(matrix):
    """The matrix that takes a placed part back to its own drawing."""
    a, b, c, d, x, y = matrix
    back = np.linalg.inv([[a, b], [c, d]])
    x, y = -np.array([x, y]) @ back
    return (*back.ravel().tolist(), float(x), float(y))


def scale_of(matrix):
    a, b, c, d, _, _ = matrix
    return abs(a * d - b * c) ** 0.5


def write_json(path, data):
    """Readable JSON: one point, piece or order line per line. Replaces the file in one step."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(_text(data) + '\n', encoding='utf-8')
    os.replace(temporary, path)


def _text(value, indent=''):
    line = json.dumps(value, ensure_ascii=False)
    if not isinstance(value, (dict, list)) or len(indent) + len(line) <= 150:
        return line
    deeper = indent + '  '
    if isinstance(value, dict):
        inside = [f'{json.dumps(k, ensure_ascii=False)}: {_text(v, deeper)}' for k, v in value.items()]
    else:
        inside = [_text(v, deeper) for v in value]
    start, end = '{}' if isinstance(value, dict) else '[]'
    return f'{start}\n{deeper}' + f',\n{deeper}'.join(inside) + f'\n{indent}{end}'


def _key_at(keys, frame):
    """The key showing at a frame: the last one that has started."""
    return max((k for k in keys if k['frame'] <= frame), key=lambda k: k['frame'], default=keys[0])


def _load(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def _number(x):
    x = round(float(x), DECIMALS)
    return int(x) if x == int(x) else x


def _numbers(xs):
    return [_number(x) for x in xs]
