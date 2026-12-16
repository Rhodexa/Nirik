"""The picture. Draws what a symbol shows, and lets you move pieces or edit the source curves.

What is drawn (the render) can never be selected or edited. Entering a piece
shows its source curves on top; those are what you edit, and the render is
made again from them.
"""
import math

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPainterPathStroker, QPen, QTransform
from PySide6.QtWidgets import QWidget

from nirik.core.symbol import IDENTITY, Island, combine, move, scale_of, undo

NEAR = 9        # pixels: how close a click must be to grab something
BLUE, ORANGE, GREEN, PAPER = QColor('#4AA3FF'), QColor('#FF9D3C'), QColor('#5FD38D'), QColor('#5A5A5A')


def shape_path(drawn, cache=None):
    """Everything one shape covers, as a Qt path. Islands add up, they never cut each other.

    A drawn shape is built in its drawing's own space, once (`cache`), and then moved.
    """
    if drawn.made or cache is None:
        return _shape_path(drawn, drawn.islands, scale_of(drawn.matrix))
    key = id(drawn.local)
    if key not in cache or cache[key][0] is not drawn.local:
        cache[key] = (drawn.local, _shape_path(drawn, drawn.local, 1))      # kept, so the id stays theirs
    a, b, c, d, x, y = drawn.matrix
    return QTransform(a, b, c, d, x, y).map(cache[key][1])


def _shape_path(drawn, islands, scale):
    whole = QPainterPath()
    if drawn.line:          # a Flash line: open, and as wide as it says
        for island in islands:
            whole.addPath(island_path(island, closed=False))
        stroker = QPainterPathStroker()
        stroker.setWidth(drawn.line * scale)
        stroker.setCapStyle(Qt.RoundCap)
        stroker.setJoinStyle(Qt.RoundJoin)
        return stroker.createStroke(whole)
    if drawn.edges:         # Flash fills: holes go the other way round, and stay holes
        whole.setFillRule(Qt.OddEvenFill)
        for island in islands:
            whole.addPath(island_path(island))
        return whole
    whole.setFillRule(Qt.WindingFill)
    for island in islands:
        whole.addPath(_same_way_round(island_path(island)))
    for polygon in drawn.polygons:
        path = QPainterPath(QPointF(*polygon[0]))
        for point in polygon[1:]:
            path.lineTo(*point)
        path.closeSubpath()
        whole.addPath(_same_way_round(path))
    return whole


def island_path(island, closed=True):
    n = len(island.at)
    path = QPainterPath(QPointF(*island.at[0]))
    for k in range(n if closed else n - 1):
        j = (k + 1) % n
        path.cubicTo(*island.out[k], *island.into[j], *island.at[j])
    if closed:
        path.closeSubpath()
    return path


def _same_way_round(path):
    """Islands drawn in opposite directions would cancel out where they overlap."""
    points = np.array([(p.x(), p.y()) for p in path.toFillPolygon()])
    x, y = points.T
    return path if np.dot(x, np.roll(y, -1)) >= np.dot(y, np.roll(x, -1)) else path.toReversed()


class Canvas(QWidget):
    selected = Signal(list)         # the piece ids clicked, from the root
    entered = Signal(list)          # where we are now
    edited = Signal(str, bool)      # what was done; whether the gesture is over

    def __init__(self):
        super().__init__()
        self.setMinimumSize(200, 200)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.symbol, self.frame, self.paths = None, 0, {}
        self.local_paths = {}                   # drawn shapes as Qt paths, in their own space
        self.items = []                         # [(Drawn, its outline as a Qt path)], front first
        self.inside, self.piece = [], None      # where we are; the piece selected there
        self.points = set()                     # selected points: (shape, island, point)
        self.view = QTransform()
        self.drag = None

    # ---- what is shown

    def show_symbol(self, symbol):
        self.symbol, self.inside, self.piece, self.points = symbol, [], None, set()
        self.compose()
        self.fit()

    def compose(self):
        before, self.local_paths = self.local_paths, {}
        drawn = self.symbol.compose(self.frame)
        self.local_paths = {id(d.local): before[id(d.local)] for d in drawn if id(d.local) in before}
        self.items = [(d, shape_path(d, self.local_paths)) for d in drawn]
        self.paths = dict(self.items)           # masks can use shapes that aren't shown: added when needed
        inside = self.symbol.reach(self.inside, self.frame)
        if inside != self.inside:               # what we were in isn't there any more: step out of it
            self.enter(inside)
        kind, pieces, _ = self.symbol.enter(self.inside, self.frame)
        if self.piece and (kind != 'pieces' or self.piece not in [p['id'] for p in pieces]):
            self.piece = None
        self.update()

    def path(self, drawn):
        if drawn not in self.paths:
            self.paths[drawn] = shape_path(drawn, self.local_paths)
        return self.paths[drawn]

    def fit(self):
        box = QRectF()
        for _, path in self.items:
            box = box.united(path.boundingRect())
        if box.isEmpty() or not self.width():
            return
        zoom = 0.75 * min(self.width() / box.width(), self.height() / box.height())
        middle = box.center()
        # the files' y goes up, the screen's goes down
        self.view = QTransform(zoom, 0, 0, -zoom, self.width() / 2 - zoom * middle.x(), self.height() / 2 + zoom * middle.y())
        self.update()

    def enter(self, inside):
        self.inside, self.piece, self.points = list(inside), None, set()
        self.entered.emit(self.inside)
        self.update()

    def select_piece(self, piece):
        kind, pieces, _ = self.symbol.enter(self.inside, self.frame)
        if kind != 'pieces' or piece not in [p['id'] for p in pieces]:
            piece = None                        # nothing to select at this level
        self.piece = piece
        self.selected.emit(self.inside + ([piece] if piece else []))
        self.update()

    def editing(self):
        """The drawing being edited and its matrix, or None while placing pieces."""
        kind, what, matrix = self.symbol.enter(self.inside, self.frame)
        return (what, matrix) if kind == 'drawing' and self.symbol.editable(what) else None

    def sources(self):
        """The drawn shapes of the drawing being edited, in place: {(shape id, island number): Island}."""
        if not self.symbol or not self.editing():
            return {}
        name, matrix = self.editing()
        return {(shape['id'], k): Island.from_json(points).moved(matrix)
                for shape in self.symbol.drawings[name]['shapes']
                for k, points in enumerate(shape['islands'])}

    # ---- painting

    def paintEvent(self, event):
        painter = QPainter(self)
        try:            # a painter left open would take the whole window down with any mistake
            self._paint(painter)
        finally:
            painter.end()

    def _paint(self, painter):
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), PAPER)
        if not self.symbol:
            return
        masks = {}                              # each group of masking shapes is drawn once per picture
        for drawn, path in reversed(self.items):        # back to front
            self._paint_item(painter, drawn, path, masks)
        if self.editing():
            self._paint_curves(painter)
        elif self.piece:
            self._paint_piece_box(painter, knobs=not self.symbol.read_only)

    def _paint_item(self, painter, drawn, path, masks):
        path, color = self.view.map(path), self._color(drawn)
        if not drawn.masks:
            painter.fillPath(path, color)
            return
        picture = self._layer(lambda p: p.fillPath(path, color))
        for mode, shapes in drawn.masks:
            group = tuple(shapes)
            if group not in masks:
                masks[group] = self._layer(lambda p: [p.fillPath(self.view.map(self.path(d)), Qt.black) for d in group])
            p = QPainter(picture)
            p.setCompositionMode(QPainter.CompositionMode_DestinationIn if mode == 'keep inside'
                                 else QPainter.CompositionMode_DestinationOut)
            p.drawImage(0, 0, masks[group])
            p.end()
        painter.drawImage(0, 0, picture)

    def _color(self, drawn):
        color = QColor(drawn.color)
        if drawn.pieces[:len(self.inside)] != self.inside:      # outside what we entered: faded, like Flash
            color = QColor(*(round(0.35 * c + 0.65 * p) for c, p in zip(color.getRgb()[:3], PAPER.getRgb()[:3])))
        color.setAlphaF(drawn.alpha)
        return color

    def _layer(self, paint):
        """A see-through picture the size of the window."""
        ratio = self.devicePixelRatioF()
        picture = QImage(self.size() * ratio, QImage.Format_ARGB32_Premultiplied)
        picture.setDevicePixelRatio(ratio)
        picture.fill(0)
        p = QPainter(picture)
        p.setRenderHint(QPainter.Antialiasing)
        paint(p)
        p.end()
        return picture

    def _paint_curves(self, painter):
        for (shape, number), island in self.sources().items():
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(BLUE, 1.5))
            painter.drawPath(self.view.map(island_path(island)))
            for k in range(len(island.at)):
                at, on = self.to_screen(island.at[k]), (shape, number, k) in self.points
                if on:
                    for handle in (island.into[k], island.out[k]):
                        painter.setPen(QPen(ORANGE, 1))
                        painter.drawLine(at, self.to_screen(handle))
                        painter.setBrush(ORANGE)
                        painter.drawEllipse(self.to_screen(handle), 3.5, 3.5)
                    # thickness: a ring as wide as the line, with a knob to pull
                    painter.setBrush(Qt.NoBrush)
                    painter.setPen(QPen(GREEN, 1, Qt.DashLine))
                    radius = island.thickness[k] * self.zoom()
                    painter.drawEllipse(at, radius, radius)
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(GREEN)
                    painter.drawEllipse(self._knob(island, k), 4, 4)
                painter.setPen(QPen(QColor('white'), 1))
                painter.setBrush(ORANGE if on else BLUE)
                painter.drawRect(QRectF(at.x() - 3.5, at.y() - 3.5, 7, 7))

    def _paint_piece_box(self, painter, knobs):
        box = self._piece_box()
        if box is None:
            return
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(BLUE, 1.5))
        painter.drawRect(box)
        if not knobs:           # it can't be turned
            return
        knob, pivot = self._turn_knob(box), self.to_screen(self._pivot())
        painter.drawLine(QPointF(box.center().x(), box.top()), knob)
        painter.setBrush(BLUE)
        painter.drawEllipse(knob, 5, 5)
        painter.setBrush(Qt.white)
        painter.drawEllipse(pivot, 4.5, 4.5)

    # ---- places

    def zoom(self):
        return self.view.m11()

    def to_screen(self, point):
        return self.view.map(QPointF(float(point[0]), float(point[1])))

    def to_picture(self, position):
        p = self.view.inverted()[0].map(QPointF(position))
        return np.array([p.x(), p.y()])

    def _knob(self, island, k):
        """Where a point's thickness knob is: never on top of the point itself."""
        reach = max(island.thickness[k] * self.zoom(), 0) + 10
        return self.to_screen(island.at[k]) + QPointF(reach, 0)

    def _piece_box(self):
        box = QRectF()
        here = self.inside + [self.piece]
        for drawn, path in self.items:
            if drawn.pieces[:len(here)] == here:
                box = box.united(self.view.map(path).boundingRect())
        return None if box.isEmpty() else box

    def _turn_knob(self, box):
        return QPointF(box.center().x(), box.top() - 22)

    def _pivot(self):
        """Where the selected piece turns around, in the picture. Its middle, until one is chosen."""
        piece = self._piece()[0]
        if 'pivot' in piece:
            return move([piece['pivot']], self._piece_matrix())[0]
        return self.to_picture(self._piece_box().center())

    def _set_pivot(self, place):
        self.symbol.set_pivot(self._piece()[0], undone(self._piece_matrix(), place))

    def _piece(self):
        kind, pieces, matrix = self.symbol.enter(self.inside, self.frame)
        return next(p for p in pieces if p['id'] == self.piece), matrix

    def _piece_matrix(self):
        piece, outer = self._piece()
        return combine(outer, piece.get('matrix', IDENTITY))

    def piece_at(self, position):
        """The frontmost visible piece here, at the level we are in."""
        spot = QPointF(*self.to_picture(position))
        depth = len(self.inside)
        for drawn, path in self.items:          # front to back
            if len(drawn.pieces) <= depth or drawn.pieces[:depth] != self.inside or not path.contains(spot):
                continue
            if all(any(self.path(d).contains(spot) for d in shapes) == (mode == 'keep inside') for mode, shapes in drawn.masks):
                return drawn.pieces[depth]
        return None

    # ---- mouse and keys

    def mousePressEvent(self, event):
        position = event.position()
        if event.button() in (Qt.MiddleButton, Qt.RightButton):
            self.drag = ('pan', position)
        elif event.button() == Qt.LeftButton and self.symbol:
            if self.editing():
                self._press_curves(position, event.modifiers() & Qt.ShiftModifier)
            else:
                self._press_pieces(position)
        self.update()

    def _press_pieces(self, position):
        box = self._piece_box() if self.piece else None
        if box is not None and not self.symbol.read_only:
            start, outer = self._piece()[0].get('matrix', IDENTITY), self._piece()[1]
            if near(position, self._turn_knob(box)):
                self.drag = ('turn', position, start, outer, self._pivot())
                return
            if near(position, self.to_screen(self._pivot())):
                self.drag = ('pivot', position)
                return
        self.select_piece(self.piece_at(position))
        if self.piece and not self.symbol.read_only:
            piece, outer = self._piece()
            self.drag = ('move', position, piece.get('matrix', IDENTITY), outer)

    def _press_curves(self, position, add):
        islands = self.sources()
        for key in self.points:                 # handles and thickness of what is selected come first
            island, k = islands[key[:2]], key[2]
            grabs = [('thickness', self._knob(island, k))]
            if not near(self.to_screen(island.at[k]), position):
                grabs += [('into', self.to_screen(island.into[k])), ('out', self.to_screen(island.out[k]))]
            for what, place in grabs:
                if near(position, place):
                    self.drag = (what, position, islands, key)
                    return
        hit = min(((length(self.to_screen(i.at[k]) - position), (*key, k)) for key, i in islands.items()
                   for k in range(len(i.at))), default=(NEAR + 1, None))
        if hit[0] <= NEAR:
            if add:
                self.points ^= {hit[1]}
            elif hit[1] not in self.points:
                self.points = {hit[1]}
            self.drag = ('points', position, islands)
        else:
            self.drag = ('box', position, set(self.points) if add else set())
            self.points = set(self.drag[2])

    def mouseMoveEvent(self, event):
        if not self.drag:
            return
        position, what = event.position(), self.drag[0]
        if what == 'pan':
            shift = position - self.drag[1]
            self.view = self.view * QTransform.fromTranslate(shift.x(), shift.y())
            self.drag = ('pan', position)
            self.update()
        elif what == 'box':
            box = QRectF(self.drag[1], position).normalized()
            self.points = self.drag[2] | {(*key, k) for key, i in self.sources().items()
                                          for k in range(len(i.at)) if box.contains(self.to_screen(i.at[k]))}
            self.update()
        elif what == 'pivot':
            self._set_pivot(self.to_picture(position))
            self.edited.emit(f'moved the turning point of {self.symbol.title(self.piece)}', False)
        elif what in ('move', 'turn'):
            self._drag_piece(position)
        else:
            self._drag_curves(position)

    def _drag_piece(self, position):
        what, start, matrix, outer = self.drag[:4]
        if what == 'move':
            x, y = self.to_picture(position) - self.to_picture(start)
            change = (1, 0, 0, 1, x, y)
        else:
            pivot = self.drag[4]
            if 'pivot' not in self._piece()[0]:     # keep it, or the next turn would be around another middle
                self._set_pivot(pivot)
            a, b = self.to_picture(start) - pivot, self.to_picture(position) - pivot
            angle = math.atan2(b[1], b[0]) - math.atan2(a[1], a[0])
            c, s = math.cos(angle), math.sin(angle)
            turn = (c, s, -s, c, 0, 0)
            change = (c, s, -s, c, *(pivot - move([pivot], turn)[0]))
        # the change is in the picture's space; the piece is stored in its symbol's
        self.symbol.place(self._piece()[0], combine(undo(outer), combine(change, combine(outer, matrix))))
        self.edited.emit(f'{"moved" if what == "move" else "turned"} {self.symbol.title(self.piece)}', False)

    def _drag_curves(self, position):
        what, start, islands = self.drag[:3]
        islands = {key: Island(i.at, i.into, i.out, i.thickness, i.handles) for key, i in islands.items()}
        for i in islands.values():              # work on copies: every move starts from the press
            i.at, i.into, i.out, i.thickness = i.at.copy(), i.into.copy(), i.out.copy(), i.thickness.copy()
        here, delta = self.to_picture(position), self.to_picture(position) - self.to_picture(start)
        touched = self.points if what == 'points' else {self.drag[3]}
        if what == 'thickness':                 # pulling one knob changes every selected point alike
            touched = self.points
        for shape, number, k in touched:
            island = islands[shape, number]
            if what == 'points':
                for array in (island.at, island.into, island.out):
                    array[k] += delta
            elif what == 'thickness':
                island.thickness[k] = max(0, island.thickness[k] + delta[0])
            else:
                drag_handle(island, k, what, here)
        for key in {t[:2] for t in touched}:
            aim_vectors(islands[key])
        self._store(islands, {t[:2] for t in touched})
        name = {'points': 'moved a point', 'thickness': 'changed the thickness'}.get(what, 'moved a handle')
        self.edited.emit(f'{name} of {self.symbol.title(self.editing()[0])}', False)

    def _store(self, islands, touched):
        """Put edited islands back into the drawing, in its own space."""
        name, matrix = self.editing()
        for label in {shape for shape, _ in touched}:
            stored = [Island.from_json(p) for p in self.symbol.shape(name, label)['islands']]
            for k in range(len(stored)):
                if (label, k) not in touched:
                    continue
                stored[k] = islands[label, k].taken_back(matrix, stored[k].moved(matrix), stored[k], 1e-12)
            self.symbol.set_islands(name, label, stored)

    def mouseReleaseEvent(self, event):
        drag, self.drag = self.drag, None
        if drag and drag[0] not in ('pan', 'box'):
            self.edited.emit('', True)
        self.update()

    def mouseDoubleClickEvent(self, event):
        if event.button() != Qt.LeftButton or not self.symbol:
            return
        self.drag = None
        if self.editing():
            spot = QPointF(*self.to_picture(event.position()))
            if not any(island_path(i).contains(spot) for i in self.sources().values()):
                self.enter(self.inside[:-1])
            return
        piece = self.piece_at(event.position())
        if piece:
            self.enter(self.inside + [piece])
        elif self.inside:
            self.enter(self.inside[:-1])

    def wheelEvent(self, event):
        zoom = 1.0015 ** event.angleDelta().y()
        at = event.position()
        self.view = self.view * QTransform(zoom, 0, 0, zoom, at.x() * (1 - zoom), at.y() * (1 - zoom))
        self.update()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape and self.inside:
            self.enter(self.inside[:-1])
        elif event.key() == Qt.Key_F:
            self.fit()
        elif event.key() == Qt.Key_V and self.points:
            self._next_handle_type()
        else:
            super().keyPressEvent(event)

    def _next_handle_type(self):
        """Free → aligned → vector → free, for the selected points."""
        islands = self.sources()
        first = min(self.points)
        kind = {'free': 'aligned', 'aligned': 'vector', 'vector': 'free'}[islands[first[:2]].handles[first[2]]]
        for shape, number, k in self.points:
            island = islands[shape, number]
            island.handles[k] = kind
            if kind == 'aligned':
                drag_handle(island, k, 'out', island.out[k].copy())
            aim_vectors(island)
        self._store(islands, {p[:2] for p in self.points})
        self.edited.emit(f'made the handles {kind}', True)


def drag_handle(island, k, side, place):
    """Move one handle. An aligned partner turns with it; a vector point lets go and becomes free."""
    other = {'into': 'out', 'out': 'into'}[side]
    getattr(island, side)[k] = place
    if island.handles[k] == 'vector':
        island.handles[k] = 'free'
    away = island.at[k] - place
    if island.handles[k] == 'aligned' and np.linalg.norm(away) > 1e-12:
        reach = np.linalg.norm(getattr(island, other)[k] - island.at[k])
        getattr(island, other)[k] = island.at[k] + away / np.linalg.norm(away) * reach


def aim_vectors(island):
    """Vector handles always point at the neighbouring points, a third of the way."""
    n = len(island.at)
    for k in range(n):
        if island.handles[k] == 'vector':
            island.into[k] = island.at[k] + (island.at[k - 1] - island.at[k]) / 3
            island.out[k] = island.at[k] + (island.at[(k + 1) % n] - island.at[k]) / 3


def undone(matrix, point):
    return move([point], undo(matrix))[0]


def length(q):
    return math.hypot(q.x(), q.y())


def near(a, b):
    return length(QPointF(a) - QPointF(b)) <= NEAR
