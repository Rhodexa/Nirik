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

from nirik.core.grow import stroke_line
from nirik.core.symbol import IDENTITY, Island, combine, move, scale_of, undo

NEAR = 9        # pixels: how close a click must be to grab something
CHANGING = ('points', 'thickness', 'into', 'out', 'move', 'turn', 'pivot')   # drags that change the picture
BLUE, ORANGE, GREEN, PAPER = QColor('#4AA3FF'), QColor('#FF9D3C'), QColor('#5FD38D'), QColor('#5A5A5A')


def shape_path(drawn, cache=None):
    """Everything one shape covers, as a Qt path. Islands add up, they never cut each other.

    A drawn shape is built in its drawing's own space, once (`cache`), and then moved.
    """
    if drawn.made or cache is None:
        return _shape_path(drawn, drawn.islands, scale_of(drawn.matrix), [i.moved(drawn.matrix) for i in drawn.lines])
    key = (id(drawn.local), id(drawn.lines))
    if key not in cache or cache[key][0] is not drawn.local or cache[key][1] is not drawn.lines:
        # kept, so the ids stay theirs
        cache[key] = (drawn.local, drawn.lines, _shape_path(drawn, drawn.local, 1, drawn.lines))
    a, b, c, d, x, y = drawn.matrix
    return QTransform(a, b, c, d, x, y).map(cache[key][2])


def _shape_path(drawn, islands, scale, lines=()):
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
    polygons = list(drawn.polygons) + [stroke_line(i.at, i.into, i.out, i.thickness) for i in lines]
    for polygon in polygons:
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
    reference_moved = Signal()      # the reference picture was moved or sized
    told = Signal(str)              # something to say that isn't an edit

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
        self.target, self.pen_color = None, '#343438'   # the shape new curves go into (None: a new one); its colour
        self.cutting, self.ghost = False, None  # subdividing (Ctrl+R): where the new point would go
        self.cache = None                       # while dragging: what doesn't change, as pictures
        self.reference = None                   # {'image', 'rect' (in the picture), 'opacity', 'front', 'moving'}

    # ---- what is shown

    def show_symbol(self, symbol):
        self.symbol, self.inside, self.piece, self.points = symbol, [], None, set()
        self.compose()
        self.fit()

    def compose(self):
        before, self.local_paths = self.local_paths, {}
        drawn = self.symbol.compose(self.frame)
        self.local_paths = {k: before[k] for d in drawn for k in [(id(d.local), id(d.lines))] if k in before}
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
        self.target, self.cutting, self.ghost = None, False, None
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
        """The curves of the drawing being edited, in place: {(shape id, curve number): Island}.
        A shape's closed islands come first, then its open lines."""
        if not self.symbol or not self.editing():
            return {}
        name, matrix = self.editing()
        return {(shape['id'], k): curve.moved(matrix)
                for shape in self.symbol.drawings[name]['shapes']
                for k, curve in enumerate(self.symbol.curves(name, shape['id']))}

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
        reference = self.reference
        masks = {}                              # each group of masking shapes is drawn once per picture
        cache = self._still() if self.drag and self.drag[0] in CHANGING else None
        if cache:               # while dragging, only what changes is drawn again
            _, low, high, behind, ahead = cache
            painter.drawImage(0, 0, behind)
            for drawn, path in reversed(self.items[low:high + 1]):
                self._paint_item(painter, drawn, path, masks)
            painter.drawImage(0, 0, ahead)
        else:
            if reference and not reference['front']:
                self._paint_reference(painter)
            for drawn, path in reversed(self.items):        # back to front
                self._paint_item(painter, drawn, path, masks)
            if reference and reference['front']:
                self._paint_reference(painter)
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

    def _still(self):
        """While a drag changes part of the picture: everything behind it and in front of it, drawn once.
        (key, first changing item, last changing item, picture behind, picture in front)"""
        prefix = self.inside + ([self.piece] if self.drag[0] in ('move', 'turn', 'pivot') and self.piece else [])
        key = (tuple(self.view.map(QPointF(0, 0)).toTuple()), self.zoom(), self.size().toTuple(), self.frame, len(self.items), tuple(prefix))
        if self.cache and self.cache[0] == key:
            return self.cache
        mine = lambda d: d.pieces[:len(prefix)] == prefix
        changing = [k for k, (d, _) in enumerate(self.items) if mine(d) or any(mine(m) for _, shapes in d.masks for m in shapes)]
        if not changing:
            return None
        low, high = changing[0], changing[-1]
        reference = self.reference

        def paint(items, before, after):
            def draw(p):
                if before:
                    self._paint_reference(p)
                masks = {}
                for drawn, path in reversed(items):
                    self._paint_item(p, drawn, path, masks)
                if after:
                    self._paint_reference(p)
            return draw
        behind = self._layer(paint(self.items[high + 1:], reference and not reference['front'], False))
        ahead = self._layer(paint(self.items[:low], False, reference and reference['front']))
        self.cache = (key, low, high, behind, ahead)
        return self.cache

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
            painter.drawPath(self.view.map(island_path(island, island.closed)))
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
                size = 9 if not island.closed and k in (0, len(island.at) - 1) else 7     # a line's ends: bigger
                painter.drawRect(QRectF(at.x() - size / 2, at.y() - size / 2, size, size))
        if self.cutting and self.ghost:
            at = self.to_screen(self.ghost[5])
            painter.setPen(QPen(QColor('white'), 1))
            painter.setBrush(GREEN)
            painter.drawEllipse(at, 5, 5)

    def _paint_reference(self, painter):
        r = self.reference
        painter.save()
        painter.setOpacity(r['opacity'])
        painter.drawImage(self.view.mapRect(r['rect']), r['image'])
        if r['moving']:
            painter.setOpacity(1)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(GREEN, 1.5, Qt.DashLine))
            painter.drawRect(self.view.mapRect(r['rect']))
        painter.restore()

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
        if event.button() == Qt.RightButton and self.cutting:
            self.cutting, self.ghost = False, None
            self.update()
        elif event.button() in (Qt.MiddleButton, Qt.RightButton):
            self.drag = ('pan', position)
        elif event.button() == Qt.LeftButton and self.reference and self.reference['moving']:
            self.drag = ('reference', position, QRectF(self.reference['rect']))
        elif event.button() == Qt.LeftButton and self.symbol:
            if self.editing() and self.cutting:
                self.subdivide()
            elif self.editing() and event.modifiers() & Qt.ControlModifier:
                self.add_point(position)
            elif self.editing():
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
        if self.cutting:
            self.ghost = self._nearest_on_curve(event.position())
            self.update()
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
        elif what == 'reference':
            shift = self.to_picture(position) - self.to_picture(self.drag[1])
            self.reference['rect'] = self.drag[2].translated(*shift)
            self.update()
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
        islands = {key: i.copy() for key, i in islands.items()}     # work on copies: every move starts from the press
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
            aim_handles(islands[key])
        self._store(islands, {t[:2] for t in touched})
        name = {'points': 'moved a point', 'thickness': 'changed the thickness'}.get(what, 'moved a handle')
        self.edited.emit(f'{name} of {self.symbol.title(self.editing()[0])}', False)

    def _store(self, islands, touched):
        """Put edited islands back into the drawing, in its own space."""
        name, matrix = self.editing()
        for label in {shape for shape, _ in touched}:
            stored = self.symbol.curves(name, label)
            for k in range(len(stored)):
                if (label, k) not in touched:
                    continue
                stored[k] = islands[label, k].taken_back(matrix, stored[k].moved(matrix), stored[k], 1e-12)
            self.symbol.set_curves(name, label, stored)

    def mouseReleaseEvent(self, event):
        drag, self.drag, self.cache = self.drag, None, None
        if drag and drag[0] == 'reference':
            self.reference_moved.emit()
        elif drag and drag[0] not in ('pan', 'box'):
            self.edited.emit('', True)
        self.update()

    def mouseDoubleClickEvent(self, event):
        if event.button() != Qt.LeftButton or not self.symbol:
            return
        self.drag = None
        if self.editing():
            spot = QPointF(*self.to_picture(event.position()))
            if not any(island_path(i).contains(spot) for i in self.sources().values()):
                self.leave()
            return
        piece = self.piece_at(event.position())
        if piece:
            self.enter(self.inside + [piece])
        elif self.inside:
            self.enter(self.inside[:-1])

    def wheelEvent(self, event):
        zoom = 1.0015 ** event.angleDelta().y()
        at = event.position()
        if self.reference and self.reference['moving']:     # size the reference around the mouse
            middle = self.to_picture(at)
            rect = self.reference['rect']
            self.reference['rect'] = QRectF(middle[0] + (rect.x() - middle[0]) * zoom, middle[1] + (rect.y() - middle[1]) * zoom,
                                            rect.width() * zoom, rect.height() * zoom)
            self.reference_moved.emit()
            self.update()
            return
        self.view = self.view * QTransform(zoom, 0, 0, zoom, at.x() * (1 - zoom), at.y() * (1 - zoom))
        self.update()

    def focusNextPrevChild(self, forward):
        return False            # Tab is ours: it goes in and out of editing

    def keyPressEvent(self, event):
        key, mods = event.key(), event.modifiers()
        editing = self.symbol is not None and self.editing()
        if key == Qt.Key_Escape and self.cutting:
            self.cutting, self.ghost = False, None
            self.update()
        elif key == Qt.Key_Tab:
            self.tab()
        elif key in (Qt.Key_Home, Qt.Key_Period) or (key == Qt.Key_F and not editing):
            self.fit()
        elif not editing:
            if key == Qt.Key_Escape and self.inside:
                self.leave()
            else:
                super().keyPressEvent(event)
        elif key == Qt.Key_R and mods & Qt.ControlModifier:
            self.cutting, self.ghost = True, None
            self.told.emit('subdivide: move along a curve, click to put a point there (Esc or right-click: never mind)')
        elif key in (Qt.Key_Delete, Qt.Key_Backspace, Qt.Key_X) and self.points:
            self.delete_points()
        elif key == Qt.Key_F:
            self.close_line()
        elif key == Qt.Key_A and mods & Qt.AltModifier:
            self.points = set()
            self.update()
        elif key == Qt.Key_A:
            self.points = {(*k, n) for k, i in self.sources().items() for n in range(len(i.at))}
            self.update()
        elif key == Qt.Key_V and self.points:
            self._next_handle_type()
        elif key == Qt.Key_Escape and self.inside:
            self.leave()
        else:
            super().keyPressEvent(event)

    def tab(self):
        """Into the selected thing's curves, or back out of them."""
        if self.editing() or (self.inside and not self.piece):
            if self.inside:
                self.leave()
        elif self.piece:
            self.enter(self.inside + [self.piece])
            if self.symbol.enter(self.inside, self.frame)[0] == 'drawing' and not self.editing():
                self.told.emit('drawn in Flash: its curves can\'t be edited yet')

    def leave(self):
        """Step out of what we are in, with it selected."""
        came_from = self.inside[-1]
        self.enter(self.inside[:-1])
        self.select_piece(came_from)

    def _thickness(self):
        """How thick a new point is, in the picture: like the other drawn curves here, or 3 pixels on screen."""
        widths = [t * scale_of(d.matrix) for d, _ in self.items if not d.made and self.symbol.editable(d.drawing)
                  for i in [*d.local, *d.lines] for t in i.thickness]
        return float(np.median(widths)) if widths else 3 / self.zoom()

    def add_point(self, position):
        """Ctrl+click: a point after the selected end of a line, or a new line. Clicking a line's
        other end closes it into a shape."""
        name, matrix = self.editing()
        here = self.to_picture(position)
        at, width = undone(matrix, here), self._thickness() / scale_of(matrix)
        end = next(iter(self.points)) if len(self.points) == 1 else None
        curves = self.symbol.curves(name, end[0]) if end else []
        line = curves[end[1]] if end else None
        if line is not None and not line.closed and end[2] in (0, len(line.at) - 1):
            other = len(line.at) - 1 - end[2]
            if len(line.at) > 2 and near(position, self.to_screen(move([line.at[other]], matrix)[0])):
                self.close_line()
                return
            k = len(line.at) if end[2] == len(line.at) - 1 else 0
            line = Island(np.insert(line.at, k, at, axis=0), np.insert(line.into, k, at, axis=0), np.insert(line.out, k, at, axis=0),
                          np.insert(line.thickness, k, width), line.handles[:k] + ['vector'] + line.handles[k:], closed=False)
            aim_handles(line)
            curves[end[1]] = line
            self.symbol.set_curves(name, end[0], curves)
            self.points = {(end[0], end[1], k)}
        else:
            self.target = self.symbol.add_curve(name, self.target, Island([at], [at], [at], [width], ['vector'], closed=False),
                                                self.pen_color)
            self.points = {(self.target, len(self.symbol.curves(name, self.target)) - 1, 0)}
        self.edited.emit(f'added a point to {self.symbol.title(name)}', True)

    def close_line(self):
        """F: the line a selected point is on becomes a closed shape."""
        name, _ = self.editing()
        found = {(label, number) for label, number, _ in self.points}
        for label, number in found:
            curves = self.symbol.curves(name, label)
            if not curves[number].closed and len(curves[number].at) > 2:
                curves[number].closed = True
                aim_handles(curves[number])
                self.symbol.set_curves(name, label, curves)
                self.points = set()
                self.edited.emit(f'closed a shape in {self.symbol.title(name)}', True)
                return
        self.told.emit('to close a line, select a point on it (it needs three points or more)')

    def delete_points(self):
        """Take the selected points out. A shape left with fewer than three points goes, a line with none."""
        name, matrix = self.editing()
        for label in {p[0] for p in self.points}:
            kept = []
            for number, curve in enumerate(self.symbol.curves(name, label)):
                keep = [k for k in range(len(curve.at)) if (label, number, k) not in self.points]
                if len(keep) == len(curve.at):
                    kept.append(curve)
                elif len(keep) > (2 if curve.closed else 0):
                    curve = Island(curve.at[keep], curve.into[keep], curve.out[keep], curve.thickness[keep],
                                   [curve.handles[k] for k in keep], curve.closed)
                    aim_handles(curve)
                    kept.append(curve)
            self.symbol.set_curves(name, label, kept)
        count, self.points = len(self.points), set()
        self.edited.emit(f'deleted {count} point{"s" if count > 1 else ""}', True)

    def _nearest_on_curve(self, position, reach=40):
        """The spot on a curve nearest the mouse: (gap, shape, curve, segment, t, place in the picture), or None."""
        best = None
        for (label, number), curve in self.sources().items():
            n = len(curve.at)
            for k in range(n if curve.closed else n - 1):
                j = (k + 1) % n
                segment = (curve.at[k], curve.out[k], curve.into[j], curve.at[j])
                for t in np.linspace(0.03, 0.97, 48):
                    place = bezier(segment, t)
                    gap = length(self.to_screen(place) - position)
                    if best is None or gap < best[0]:
                        best = (gap, label, number, k, t, place)
        return best if best and best[0] <= reach else None

    def subdivide(self):
        """Put a point where the ghost is, without changing the curve's shape (de Casteljau)."""
        if not self.ghost:
            return
        _, label, number, k, t, _ = self.ghost
        self.cutting, self.ghost = False, None
        name, _ = self.editing()
        curves = self.symbol.curves(name, label)
        curve = curves[number]
        n, j = len(curve.at), (k + 1) % len(curve.at)
        p0, p1, p2, p3 = curve.at[k], curve.out[k], curve.into[j], curve.at[j]
        a, b, c = p0 + (p1 - p0) * t, p1 + (p2 - p1) * t, p2 + (p3 - p2) * t
        d, e = a + (b - a) * t, b + (c - b) * t
        middle = d + (e - d) * t
        straight = curve.handles[k] == curve.handles[j] == 'vector'
        out, into = curve.out.copy(), curve.into.copy()
        out[k], into[j] = a, c
        handles = list(curve.handles)
        if not straight:        # handles that set themselves would undo the split: they keep their place now
            for m in (k, j):
                handles[m] = {'vector': 'free', 'auto': 'aligned'}.get(handles[m], handles[m])
        place = k + 1
        thickness = curve.thickness[k] + (curve.thickness[j] - curve.thickness[k]) * t
        curves[number] = Island(np.insert(curve.at, place, middle, axis=0), np.insert(into, place, d, axis=0),
                                np.insert(out, place, e, axis=0), np.insert(curve.thickness, place, thickness),
                                handles[:place] + ['vector' if straight else 'aligned'] + handles[place:], curve.closed)
        self.symbol.set_curves(name, label, curves)
        self.points = {(label, number, place)}
        self.edited.emit(f'subdivided a curve in {self.symbol.title(name)}', True)

    def _next_handle_type(self):
        """Vector → auto → aligned → free → vector, for the selected points."""
        islands = self.sources()
        first = min(self.points)
        kind = {'vector': 'auto', 'auto': 'aligned', 'aligned': 'free', 'free': 'vector'}[islands[first[:2]].handles[first[2]]]
        for shape, number, k in self.points:
            island = islands[shape, number]
            island.handles[k] = kind
            aim_handles(island)
        self._store(islands, {p[:2] for p in self.points})
        self.edited.emit(f'made the handles {kind}', True)


def drag_handle(island, k, side, place):
    """Move one handle. An aligned partner turns with it. A handle that set itself is let go:
    vector becomes free, auto becomes aligned."""
    other = {'into': 'out', 'out': 'into'}[side]
    getattr(island, side)[k] = place
    island.handles[k] = {'vector': 'free', 'auto': 'aligned'}.get(island.handles[k], island.handles[k])
    away = island.at[k] - place
    if island.handles[k] == 'aligned' and np.linalg.norm(away) > 1e-12:
        reach = np.linalg.norm(getattr(island, other)[k] - island.at[k])
        getattr(island, other)[k] = island.at[k] + away / np.linalg.norm(away) * reach


def aim_handles(island):
    """Handles that set themselves. Vector: straight at the neighbouring points, a third of the way.
    Auto: smooth, along the line between the two neighbours. A line's ends have only one neighbour."""
    n = len(island.at)
    for k in range(n):
        kind = island.handles[k]
        if kind not in ('vector', 'auto'):
            continue
        at = island.at[k]
        before = island.at[k - 1] if island.closed or k > 0 else None
        after = island.at[(k + 1) % n] if island.closed or k < n - 1 else None
        if n < 2:
            before = after = None
        if kind == 'vector' or before is None or after is None:
            island.into[k] = at + (before - at) / 3 if before is not None else at
            island.out[k] = at + (after - at) / 3 if after is not None else at
            continue
        way = after - before
        way = way / max(np.linalg.norm(way), 1e-12)
        island.into[k] = at - way * np.linalg.norm(at - before) / 3
        island.out[k] = at + way * np.linalg.norm(after - at) / 3


aim_vectors = aim_handles       # its old name


def bezier(curve, t):
    p0, p1, p2, p3 = curve
    u = 1 - t
    return u ** 3 * p0 + 3 * u * u * t * p1 + 3 * u * t * t * p2 + t ** 3 * p3


def undone(matrix, point):
    return move([point], undo(matrix))[0]


def length(q):
    return math.hypot(q.x(), q.y())


def near(a, b):
    return length(QPointF(a) - QPointF(b)) <= NEAR
