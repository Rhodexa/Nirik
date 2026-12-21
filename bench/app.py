"""The window: the picture, the tree, and what the data did.

    python -m bench [FOLDER]
"""
import copy
import json
import sys
import time
from pathlib import Path

from PySide6.QtCore import QRectF, QSettings, Qt
from PySide6.QtGui import QAction, QColor, QCursor, QIcon, QImage, QKeySequence, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QColorDialog, QComboBox, QFileDialog, QFrame, QHBoxLayout, QHeaderView,
                               QInputDialog, QLabel, QMainWindow, QMenu,
                               QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSlider, QSplitter, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

import numpy as np

from nirik.core.symbol import SIDES, ChangedOnDisk, Island, Symbol, move, scale_of, split
from nirik.core.symbol import undo as undo_matrix

from .canvas import Canvas

ASSETS = Path(__file__).resolve().parents[1] / 'assets'
PIECES, SHAPES = Qt.UserRole, Qt.UserRole + 1   # on a tree row: the piece ids it stands for, and the shapes it draws
MASKS, MASKED = QColor(227, 178, 60, 90), QColor(227, 178, 60, 45)


class Bench(QMainWindow):
    def __init__(self):
        super().__init__()
        self.symbol, self.history, self.before = None, [], None
        self.shown_rows = None                  # what the tree is filled with
        self.saved = ''                         # the last save, for the report
        self.canvas = Canvas()
        self.canvas.selected.connect(self.show_selection)
        self.canvas.entered.connect(self.show_place)
        self.canvas.edited.connect(self.on_edit)
        self.canvas.reference_moved.connect(self.keep_reference)
        self.canvas.told.connect(lambda text: self.tell(text, []))

        self.place = QLabel()
        self.place.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)    # a long text must not hold the divider
        self.frames = QSlider(Qt.Horizontal)
        self.frames.valueChanged.connect(self.go_to_frame)
        self.frame_label = QLabel()
        bottom = QHBoxLayout()
        bottom.addWidget(self.frame_label)
        bottom.addWidget(self.frames)

        # drawing: shown while a drawing's curves are open
        self.shape_list = QComboBox()
        self.shape_list.activated.connect(self.choose_shape)
        self.color_button = QPushButton()
        self.color_button.clicked.connect(self.choose_color)
        self.drawing_bar = QWidget()
        drawing = QHBoxLayout(self.drawing_bar)
        drawing.setContentsMargins(0, 0, 0, 0)
        drawing.addWidget(QLabel('new curves go into'))
        drawing.addWidget(self.shape_list, 1)
        drawing.addWidget(self.color_button)

        # a picture to draw over
        self.reference_button = QPushButton('Reference…')
        self.reference_button.clicked.connect(self.choose_reference)
        self.see_through = QSlider(Qt.Horizontal)
        self.see_through.setRange(5, 100)
        self.see_through.setValue(45)
        self.see_through.setMaximumWidth(120)
        self.see_through.setMinimumWidth(40)
        self.see_through.setToolTip('How much the reference shows')
        self.see_through.valueChanged.connect(self.change_reference)
        self.in_front = QCheckBox('in front')
        self.in_front.setChecked(True)
        self.in_front.toggled.connect(self.change_reference)
        self.moving = QCheckBox('move it')
        self.moving.setToolTip('Drag to move the reference, the wheel sizes it')
        self.moving.toggled.connect(self.change_reference)
        self.forget = QPushButton('✕')
        self.forget.setToolTip('Take the reference picture away')
        self.forget.clicked.connect(self.remove_reference)
        references = QHBoxLayout()
        references.addWidget(self.reference_button)
        for widget in (self.see_through, self.in_front, self.moving, self.forget):
            references.addWidget(widget)
        references.addStretch(1)

        left = QWidget()
        column = QVBoxLayout(left)
        column.addWidget(self.place)
        column.addWidget(self.canvas, 1)
        column.addWidget(self.drawing_bar)
        column.addLayout(references)
        column.addLayout(bottom)

        self.arrange = QButtonGroup(self)
        buttons = QHBoxLayout()
        for name in ('Belongs to', 'Draw order', 'Masks'):
            button = QPushButton(name, checkable=True)
            self.arrange.addButton(button)
            buttons.addWidget(button)
        self.arrange.buttons()[0].setChecked(True)
        self.arrange.buttonClicked.connect(self.fill_tree)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setColumnCount(2)             # the title, and the id in grey
        # the title takes the room; sizing it to the rows shown would squeeze the ones opened later
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.tree.itemClicked.connect(lambda item, _: self.pick(item, enter=False))
        self.tree.itemDoubleClicked.connect(lambda item, _: self.pick(item, enter=True))
        self.tree.setExpandsOnDoubleClick(False)
        self.swap_label, self.swap_list = QLabel(), QComboBox()
        self.swap_list.activated.connect(self.swap)
        swapping = QHBoxLayout()
        swapping.addWidget(self.swap_label)
        swapping.addWidget(self.swap_list, 1)
        self.report = QLabel()
        self.report.setWordWrap(True)
        self.report.setAlignment(Qt.AlignTop)
        self.report.setTextInteractionFlags(Qt.TextSelectableByMouse)
        right = QWidget()
        column = QVBoxLayout(right)
        column.addLayout(buttons)
        # the report sits under the tree, small: drag the divider to read more, or down to hide it
        reading = QScrollArea()
        reading.setWidget(self.report)
        reading.setWidgetResizable(True)
        reading.setFrameShape(QFrame.NoFrame)
        self.report.setContentsMargins(0, 4, 0, 0)
        stack = QSplitter(Qt.Vertical)
        stack.addWidget(self.tree)
        stack.addWidget(reading)
        stack.setCollapsible(0, False)
        stack.setSizes([650, 110])
        column.addWidget(stack, 1)
        column.addLayout(swapping)

        split = QSplitter()
        split.addWidget(left)
        split.addWidget(right)
        split.setStretchFactor(0, 1)
        split.setChildrenCollapsible(False)
        self.split = split
        split.setSizes([900, 380])
        self.setCentralWidget(split)
        for text, keys, action in (('Open folder…', QKeySequence.Open, self.ask_folder), ('Save', QKeySequence.Save, self.save),
                                   ('Undo', QKeySequence.Undo, self.undo), ('Read the files again', QKeySequence.Refresh, self.reload)):
            item = QAction(text, self, shortcut=keys, triggered=action)
            self.menuBar().addAction(item)
        self.add_menu = self.menuBar().addMenu('Add')
        self.add_menu.aboutToShow.connect(self.fill_add_menu)
        shift_a = QAction('Add', self, shortcut=QKeySequence('Shift+A'), triggered=self.pop_add_menu)
        self.addAction(shift_a)
        layer = self.menuBar().addMenu('Layer')
        for text, keys, action in (('Bring forward', 'PgUp', lambda: self.restack(-1)),
                                   ('Send backward', 'PgDown', lambda: self.restack(1)),
                                   ('Rename', 'F2', self.rename)):
            layer.addAction(QAction(text, self, shortcut=QKeySequence(keys), triggered=action))
        self.resize(1320, 820)

    # ---- files

    def ask_folder(self):
        folder = QFileDialog.getExistingDirectory(self, 'Open a symbol', str(Path(QSettings('Nirik', 'bench').value('last') or ASSETS / 'eye').parent))
        if folder and self.may_leave():
            self.open(folder)

    def may_leave(self):
        """Ask before unsaved changes are thrown away. Returns whether to go on."""
        unsaved = self.symbol.unsaved() if self.symbol else []
        if not unsaved:
            return True
        box = QMessageBox
        answer = box.question(self, 'Not saved yet', 'These files have changes that are not saved:\n\n' + '\n'.join(unsaved),
                              box.Save | box.Discard | box.Cancel, box.Save)
        if answer == box.Save:
            return self.save()
        return answer == box.Discard

    def closeEvent(self, event):
        event.setAccepted(self.may_leave())

    def open(self, folder):
        start = time.perf_counter()
        try:
            symbol = Symbol(folder)
            symbol.compose(0)
        except (OSError, ValueError, KeyError) as error:
            self.report.setText(f'<b>Could not open {Path(folder).name}</b><br>{error!r}')
            return
        self.symbol, self.shown_rows = symbol, None
        read = time.perf_counter() - start
        QSettings('Nirik', 'bench').setValue('last', str(folder))
        self.history, self.before, self.saved = [], self.snapshot(), ''
        length = self.symbol.symbols[self.symbol.root].get('length', 1)
        self.frames.setVisible(length > 1)
        self.frame_label.setVisible(length > 1)
        self.canvas.frame = 0
        self.frames.blockSignals(True)
        self.frames.setRange(0, length - 1)
        self.frames.setValue(0)
        self.frames.blockSignals(False)
        self.canvas.show_symbol(self.symbol)
        self.load_reference()
        self.frame_label.setText('frame 0')
        self.fill_tree()
        self.show_place([])
        self.tell(f'opened {len(self.symbol.symbols)} symbols and {len(self.symbol.drawings)} drawings', [('read and checked', read)])

    def reload(self):
        if self.symbol and self.may_leave():
            self.open(self.symbol.folder)

    def save(self):
        """Returns whether everything is safely on disk."""
        if not self.symbol:
            return True
        theirs = []
        try:
            names = self.symbol.save()
        except ChangedOnDisk as changed:
            theirs = changed.names
            if not self.ask_whose(theirs):
                self.saved = f'<span style="color:#ff6b6b">not saved: changed outside this window: {", ".join(theirs)}</span>'
                self.tell('stopped before saving', [])
                return False
            names = self.symbol.save(anyway=True)
        if theirs:      # the files edited only by them are still old in here
            self.open(self.symbol.folder)
        # read it back: is what's on disk really what we have here?
        same = Symbol(self.symbol.folder).files() == self.symbol.files()
        self.saved = (f'saved {", ".join(names)}' if names else 'nothing to save') + \
            (' · read back, identical' if same else ' · <b style="color:#ff6b6b">READ BACK DIFFERENT</b>')
        self.tell('saved', [])
        return same

    def ask_whose(self, theirs):
        """Files were changed outside. Returns whether to write over the ones edited in here as well."""
        mine = self.symbol.unsaved()
        both = [name for name in theirs if name in mine]
        text = 'Changed outside this window since it read them:\n\n' + '\n'.join(theirs)
        text += ('\n\nYou edited these too, so saving would erase the outside change:\n\n' + '\n'.join(both)) if both \
            else '\n\nYou didn\'t edit any of these, so saving keeps both.'
        box = QMessageBox
        return box.warning(self, 'Files changed outside', text, box.Save | box.Cancel, box.Cancel) == box.Save

    def snapshot(self):
        return copy.deepcopy(self.symbol.files())

    def undo(self):
        if not self.history:
            return
        files = self.history.pop()
        self.symbol.restore(files)
        self.before = self.snapshot()
        self.canvas.points, self.canvas.new = set(), []
        self.canvas.compose()
        self.fill_tree()
        self.show_drawing_bar()
        self.tell('undid the last change', [])

    # ---- editing

    def on_edit(self, what, finished):
        if what:
            start = time.perf_counter()
            self.canvas.compose()
            worked = time.perf_counter() - start
            start = time.perf_counter()
            self.canvas.repaint()
            self.tell(what, [('outlines and placing', worked), ('painting', time.perf_counter() - start)])
        if finished:
            now = self.snapshot()
            if now != self.before:
                self.history.append(self.before)
                self.before = now
            self.show_drawing_bar()

    # ---- making

    def fill_add_menu(self):
        """What can be added here: shapes into the drawing being edited, or new symbols around it."""
        menu, c = self.add_menu, self.canvas
        menu.clear()
        if not self.symbol or self.symbol.read_only:
            menu.addAction('Nothing: this puppet is read only').setEnabled(False)
            return
        if c.editing():
            menu.addAction('Circle', lambda: self.add_shape('circle'))
            menu.addAction('Square', lambda: self.add_shape('square'))
        else:
            menu.addAction('Symbol (to draw in)', self.new_symbol)
            menu.addAction('Symbol with a circle', lambda: self.new_symbol('circle'))
            menu.addAction('Symbol with a square', lambda: self.new_symbol('square'))
            outline = menu.addAction('Outline, inside its edge', self.add_outline)
            outline.setEnabled(bool(c.piece))
        menu.addSeparator()
        menu.addAction('Reference picture…', self.choose_reference)

    def pop_add_menu(self):
        self.spot = self.canvas.to_picture(self.canvas.mapFromGlobal(QCursor.pos()))
        self.fill_add_menu()
        self.add_menu.exec(QCursor.pos())
        self.spot = None

    def _spot(self):
        """Where new things go: where Shift+A was pressed, or the middle of the window."""
        c = self.canvas
        return getattr(self, 'spot', None) if getattr(self, 'spot', None) is not None else c.to_picture(c.rect().center())

    def new_symbol(self, shape=None):
        c = self.canvas
        spot = self._spot()
        try:
            piece = self.symbol.new_symbol(c.inside, c.frame)
        except ValueError as error:
            self.tell(str(error), [])
            return
        title = self.symbol.title(piece)
        c.compose()
        c.enter(c.inside + [piece])
        if shape:
            self.add_shape(shape, spot, quiet=True)
            c.leave()
            self.on_edit(f'made {title}, with a {shape}: Tab edits its points', True)
        else:
            self.on_edit(f'made {title}: Ctrl+click to put points down, F closes a line into a shape, Tab when done', True)
        self.fill_tree()
        c.setFocus()

    def add_shape(self, kind, spot=None, quiet=False):
        """A circle or a square, closed, where Shift+A was pressed, into the shape new curves go into."""
        c = self.canvas
        name, matrix = c.editing()
        spot = self._spot() if spot is None else spot
        seen = c.view.inverted()[0].mapRect(QRectF(c.rect()))
        size = 0.08 * min(seen.width(), seen.height()) / scale_of(matrix)
        middle = move([spot], undo_matrix(matrix))[0]
        corners = np.array([(1, 0), (0, 1), (-1, 0), (0, -1)] if kind == 'circle' else [(1, 1), (-1, 1), (-1, -1), (1, -1)], float)
        at = middle + corners * size
        width = c._thickness() / scale_of(matrix)
        if kind == 'circle':        # handles a little over half the radius long make a true circle
            way = np.array([(0, 1), (-1, 0), (0, -1), (1, 0)], float) * size * 0.5523
            curve = Island(at, at - way, at + way, [width] * 4, ['aligned'] * 4)
        else:
            curve = Island(at, at, at, [width] * 4, ['vector'] * 4)
        c.target = self.symbol.add_curve(name, c.target, curve, c.pen_color)
        if not quiet:
            self.on_edit(f'added a {kind} to {self.symbol.title(name)}', True)

    def add_outline(self):
        c = self.canvas
        if not c.piece or c.editing() or self.symbol.read_only or self.symbol.add_outline(c.inside, c.piece, c.frame) is None:
            self.tell('only a symbol with one drawing can have an outline added this way', [])
            return
        self.on_edit(f'gave {self.symbol.title(c.piece)} an outline inside its edge (its drawing is now the line colour)', True)
        self.fill_tree()

    def rename(self):
        c = self.canvas
        if not c.piece or self.symbol.read_only:
            self.tell('select something to rename it', [])
            return
        title, ok = QInputDialog.getText(self, 'Rename', 'Call it:', text=self.symbol.title(c.piece))
        if ok and title.strip():
            self.symbol.rename(c.inside, c.piece, c.frame, title.strip())
            self.on_edit(f'renamed it {title.strip()}', True)
            self.fill_tree()

    def restack(self, step):
        c = self.canvas
        if not c.piece or self.symbol.read_only:
            self.tell('select a piece to move it forward or back', [])
            return
        side = self.symbol.restack(c.inside, c.piece, c.frame, step)
        if side is None:
            self.tell(f'{self.symbol.title(c.piece)} can\'t go further', [])
            return
        where = self.symbol.title(([self.symbol.root] + c.inside)[-1])
        self.on_edit(f'{"brought" if step < 0 else "sent"} {self.symbol.title(c.piece)} {"forward" if step < 0 else "back"}: '
                     f'now in the {side} of {where}', True)
        self.fill_tree()

    def show_drawing_bar(self):
        """The bar for drawing, while a drawing's curves are open: what new curves go into, and its colour."""
        c = self.canvas
        editing = bool(self.symbol and c.editing())
        self.drawing_bar.setVisible(editing)
        if not editing:
            return
        name = c.editing()[0]
        shapes = self.symbol.drawings[name]['shapes']
        if c.target and not self.symbol.shape(name, c.target):
            c.target = None
        if c.target is None and shapes:
            c.target = shapes[0]['id']
        self.shape_list.clear()
        for shape in shapes:
            self.shape_list.addItem(self.symbol.title(shape['id']) if shape['id'] in self.symbol._titles else f'shape {shape["color"]}', shape['id'])
        self.shape_list.addItem('a new shape', None)
        self.shape_list.setCurrentIndex(self.shape_list.findData(c.target))
        color = self.symbol.shape(name, c.target)['color'] if c.target else c.pen_color
        self.color_button.setText(color)
        self.color_button.setStyleSheet(f'background: {color}; color: {"black" if QColor(color).lightness() > 128 else "white"}')

    def choose_shape(self, index):
        self.canvas.target = self.shape_list.itemData(index)
        self.show_drawing_bar()
        self.canvas.setFocus()

    def choose_color(self):
        c = self.canvas
        name = c.editing()[0]
        now = self.symbol.shape(name, c.target)['color'] if c.target else c.pen_color
        color = QColorDialog.getColor(QColor(now), self, 'Colour')
        if not color.isValid():
            return
        hex = color.name().upper()
        if c.target:
            self.symbol.set_color(name, c.target, hex)
            self.on_edit(f'coloured {self.symbol.title(name)} {hex}', True)
        else:
            c.pen_color = hex
            self.show_drawing_bar()
        c.setFocus()

    # ---- the reference picture

    def choose_reference(self):
        path, _ = QFileDialog.getOpenFileName(self, 'A picture to draw over', str(self.symbol.folder.parent),
                                              'Pictures (*.png *.jpg *.jpeg *.webp *.bmp)')
        if not path:
            return
        image = QImage(path)
        if image.isNull():
            self.tell(f'could not read {path}', [])
            return
        c = self.canvas
        seen = c.view.inverted()[0].mapRect(QRectF(c.rect()))       # as tall as most of the window
        height = 0.8 * seen.height()
        width = height * image.width() / image.height()
        middle = seen.center()
        c.reference = {'path': path, 'image': image, 'rect': QRectF(middle.x() - width / 2, middle.y() - height / 2, width, height),
                       'opacity': self.see_through.value() / 100, 'front': self.in_front.isChecked(), 'moving': True}
        self.moving.setChecked(True)
        self.keep_reference()
        c.update()

    def change_reference(self, *_):
        r = self.canvas.reference
        if r:
            r['opacity'], r['front'], r['moving'] = self.see_through.value() / 100, self.in_front.isChecked(), self.moving.isChecked()
            self.keep_reference()
            self.canvas.update()

    def remove_reference(self):
        self.canvas.reference = None
        QSettings('Nirik', 'bench').remove(self._reference_key())
        self.canvas.update()

    def _reference_key(self):
        return 'reference ' + str(self.symbol.folder.resolve()).replace('/', '|')

    def keep_reference(self):
        """Remembered for this folder, so it is still there next time."""
        r = self.canvas.reference
        if r and self.symbol:
            rect = r['rect']
            QSettings('Nirik', 'bench').setValue(self._reference_key(), json.dumps(
                {'path': r['path'], 'rect': [rect.x(), rect.y(), rect.width(), rect.height()], 'opacity': r['opacity'], 'front': r['front']}))

    def load_reference(self):
        self.canvas.reference = None
        kept = QSettings('Nirik', 'bench').value(self._reference_key())
        if not kept:
            return
        kept = json.loads(kept)
        image = QImage(kept['path'])
        if image.isNull():
            return
        self.canvas.reference = {'path': kept['path'], 'image': image, 'rect': QRectF(*kept['rect']),
                                 'opacity': kept['opacity'], 'front': kept['front'], 'moving': False}
        for widget, value in ((self.see_through, round(kept['opacity'] * 100)), (self.in_front, kept['front']), (self.moving, False)):
            widget.blockSignals(True)
            widget.setValue(value) if widget is self.see_through else widget.setChecked(value)
            widget.blockSignals(False)

    def swap(self, index):
        """Show the chosen symbol in the selected piece's place."""
        c, other = self.canvas, self.swap_list.itemData(index)
        now, _ = self.symbol.swaps(c.inside, c.piece, c.frame)
        if other == now:
            return
        self.symbol.swap(c.inside, c.piece, other, c.frame)
        self.on_edit(f'swapped {self.symbol.title(c.piece)}: now shows {self.symbol.title(other)}', True)
        self.fill_tree()

    def go_to_frame(self, frame):
        self.canvas.frame = frame
        self.canvas.compose()
        self.fill_tree()
        self.show_place(self.canvas.inside)
        self.frame_label.setText(f'frame {frame}')
        self.tell(f'went to frame {frame}', [])

    def tell(self, what, costs):
        """The report: what just happened, what it cost, and whether anything is being lost."""
        s = self.symbol
        dots = sum(len(p) for d, _ in self.canvas.items for p in d.polygons)
        lines = [f'<b>{what}</b>']
        lines += [f'{name}: {seconds * 1000:.1f} ms' for name, seconds in costs]
        lines += [f'outlines: {s.grown} grown, {s.reused} reused · {dots} dots', '']
        unsaved = s.unsaved()
        if s.read_only:
            lines.append('converted from Flash: shown as it is, nothing here can be changed or saved yet')
        else:
            lines.append(f'<span style="color:#e3b23c">not saved yet: {", ".join(unsaved)}</span>' if unsaved else 'files and window agree')
        if self.saved:
            lines.append(self.saved)
        lines += [f'<span style="color:#ff6b6b">{p}</span>' for p in dict.fromkeys(s.problems)]
        lines += [f'<span style="color:#ff6b6b">in the file but not understood: {u}</span>' for u in s.unknown]
        self.report.setText('<br>'.join(lines))
        self.setWindowTitle(f'{s.title(s.root)}{" *" if unsaved else ""} · Nirik bench')

    # ---- the tree

    def fill_tree(self, *_):
        """Fill the tree in the chosen arrangement, unless it already shows exactly that."""
        if not self.symbol:
            return
        rows = {'Belongs to': self._belongs, 'Draw order': self._order, 'Masks': self._masks}[
            self.arrange.checkedButton().text()]()
        if rows != self.shown_rows:
            # what was open stays open; at first only the top rows are
            first = self.shown_rows is None
            opened = {key(item) for item in rows_of(self.tree) if item.isExpanded()}
            self.shown_rows = rows
            self.tree.clear()
            add_rows(self.tree, rows)
            for item in rows_of(self.tree):
                item.setExpanded(item.parent() is None if first else key(item) in opened)
        self.show_selection(self.canvas.inside + ([self.canvas.piece] if self.canvas.piece else []))

    # Each arrangement is a list of rows: (title, id, icon, piece ids or None, shapes drawn, rows inside)

    def _belongs(self):
        s = self.symbol

        def shapes(drawing, inside):
            if drawing not in s.drawings:
                return []           # gone: the report says so
            return [(s.title(x['id']), x['id'], 'drawn', inside, [], []) for x in s.drawings[drawing]['shapes']]

        def inner(symbol, frame, inside):
            found, contents = [], s.contents(symbol, frame)
            if inside and len(contents) == 1 and contents[0][1] is None:      # a symbol showing one drawing: its shapes
                return shapes(contents[0][0]['drawing'], inside) + recipes(symbol, inside)
            for piece, its_frame in contents:
                here = inside + [piece['id']]
                if its_frame is not None:
                    rows = inner(piece['symbol'], its_frame, here)
                else:
                    rows = shapes(piece['drawing'], here)
                found.append((s.title(piece['id']), piece['id'], 'symbol', here, [], rows))
            return found + recipes(symbol, inside)

        def recipes(symbol, inside):
            return [(s.title(r['id']), r['id'], 'made', inside, [], []) for r in s.symbols[symbol].get('recipes', [])]
        return [(s.title(s.root), s.root, 'symbol', [], [], inner(s.root, self.canvas.frame, []))]

    def _order(self):
        """Front first, like the file. A symbol's two sides open into its own order."""
        def lines(part, sides):
            return [line(entry) for side in sides for entry in part.entries[side]]

        def line(entry):
            part, shapes = entry.part, [d.path for d in entry.items]
            sides = (entry.side,) if entry.side else SIDES
            kind = entry.side or ('symbol' if any(part.entries.values()) else 'made' if part.shapes[0].made else 'drawn')
            if entry.masks:
                kind = 'masked ' + kind
            link = part.id + (f'.{entry.side}' if entry.side else '')
            title = self.symbol.title(link) + (' (hidden)' if entry.hidden else '')
            return title, link, kind, part.pieces, shapes, lines(part, sides)
        top = self.symbol.top
        return [(side, '', side, None, [], lines(top, (side,))) for side in SIDES if top.entries[side]]

    def _masks(self):
        found = []

        def look(part):
            for side in SIDES:
                for entry in part.entries[side]:
                    if entry.masks:
                        steps = [(mode, '', 'keep' if mode == 'keep inside' else 'cut', None, [],
                                  [(self.symbol.title(link), link, split_kind(link), None, [d.path for d in shapes], [])
                                   for link, shapes in sources]) for mode, sources in entry.masks]
                        link = entry.part.id + (f'.{entry.side}' if entry.side else '')
                        found.append((self.symbol.title(link), link, 'masked ' + split_kind(link), entry.part.pieces,
                                      [d.path for d in entry.items], steps))
                    look(entry.part)
        look(self.symbol.top)
        return list({str(row): row for row in found}.values())     # a symbol split in two is looked at twice

    def pick(self, item, enter):
        pieces = item.data(0, PIECES)
        if pieces is None:
            return
        if enter or not pieces:
            self.canvas.enter(pieces)
        else:
            self.canvas.inside = pieces[:-1]
            self.canvas.points = set()
            self.canvas.select_piece(pieces[-1])
            self.show_place(self.canvas.inside)
        self.canvas.setFocus()

    def show_selection(self, pieces):
        """Light up every row of the selected piece, and the rows that mask it or that it masks."""
        items = [d for d, _ in self.canvas.items]
        mine = {d.path for d in items if pieces and d.pieces[:len(pieces)] == pieces}
        masks = {m.path for d in items if d.path in mine for _, shapes in d.masks for m in shapes}
        masked = {d.path for d in items if any(m.path in mine for _, shapes in d.masks for m in shapes)}
        shown = None
        for item in rows_of(self.tree):
            own, shapes = item.data(0, PIECES), set(item.data(0, SHAPES) or ())
            # only the row that stands for the piece itself, not everything inside it
            chosen = bool(pieces) and own == pieces and split(item.text(1))[0] == pieces[-1]
            item.setSelected(chosen)
            if chosen:
                shown = shown or item
                parent = item.parent()
                while parent:
                    parent.setExpanded(True)
                    parent = parent.parent()
            item.setBackground(0, MASKS if shapes and shapes <= masks else MASKED if shapes and shapes <= masked else Qt.transparent)
        if shown:
            self.tree.scrollToItem(shown)
        self.show_swaps()

    def show_swaps(self):
        """What the selected piece shows, and what it could show instead."""
        c = self.canvas
        now, others = self.symbol.swaps(c.inside, c.piece, c.frame) if c.piece else (None, [])
        self.swap_list.clear()
        for other in sorted(others, key=self.symbol.title):
            self.swap_list.addItem(self.symbol.title(other), other)
        self.swap_list.setCurrentIndex(self.swap_list.findData(now))
        self.swap_list.setEnabled(len(others) > 1 and not self.symbol.read_only)
        self.swap_label.setText(f'{self.symbol.title(c.piece)} shows' if c.piece else 'select a piece to swap it')

    def show_place(self, inside):
        kind = self.symbol.enter(inside, self.canvas.frame)[0]
        self.place.setText(' › '.join(map(self.symbol.title, [self.symbol.root, *inside])) + (
            '   —   click a piece to find it in the tree, double-click to enter it, Esc to leave' if self.symbol.read_only
            else '   —   editing points: Ctrl+click adds, F closes a line, Ctrl+R subdivides, X deletes, V handles, '
                 'A all, green knob is thickness, Tab done' if kind == 'drawing'
            else '   —   drag to move, Tab edits the selected one, Shift+A adds, PgUp/PgDn forward or back, F2 renames'))
        self.show_drawing_bar()
        self.show_selection(inside + ([self.canvas.piece] if self.canvas.piece else []))


def add_rows(parent, rows):
    for title, id, kind, pieces, shapes, inside in rows:
        item = QTreeWidgetItem(parent, [title, id])
        item.setIcon(0, icon(kind))
        item.setForeground(1, QColor('#8f909a'))
        item.setData(0, PIECES, pieces)
        item.setData(0, SHAPES, shapes)
        add_rows(item, inside)


def split_kind(link):
    return split(link)[1] or 'symbol'


def rows(item):
    for k in range(item.childCount()):
        yield item.child(k)
        yield from rows(item.child(k))


def rows_of(tree):
    return rows(tree.invisibleRootItem())


def key(item):
    """Which row this is, by the ids on the way to it: the same after the tree is filled again."""
    ids = []
    while item:
        ids.append(item.text(1))
        item = item.parent()
    return tuple(ids)


def icon(kind):
    """Solid: drawn. Dashed: made by Nirik. Hollow: symbol, with the upper left filled for its front
    and the lower right for its back. A gold ring: masked."""
    picture = QPixmap(32, 32)
    picture.fill(Qt.transparent)
    p = QPainter(picture)
    p.setRenderHint(QPainter.Antialiasing)
    light, grey, gold = QColor('#d9d9de'), QColor('#8f909a'), QColor('#e3b23c')
    masked, kind = kind.startswith('masked '), kind.removeprefix('masked ')
    if kind == 'drawn':
        p.setPen(Qt.NoPen), p.setBrush(light), p.drawRoundedRect(6, 6, 20, 20, 5, 5)
    elif kind == 'made':
        p.setPen(QPen(light, 3, Qt.DashLine)), p.drawRoundedRect(7, 7, 18, 18, 5, 5)
    elif kind == 'symbol':
        p.setPen(QPen(grey, 3)), p.drawRect(7, 7, 18, 18)
    elif kind in SIDES:     # two overlapping sheets, the one meant is light
        for side, at in (('back', 12), ('front', 4)):
            p.setPen(QPen(QColor('#232428'), 2)), p.setBrush(light if side == kind else QColor('#5b5c66')), p.drawRect(at, at, 16, 16)
    else:       # a mask step: filled inside, or a hole
        p.setPen(QPen(gold, 3))
        p.setBrush(gold if kind == 'keep' else Qt.NoBrush)
        p.drawEllipse(7, 7, 18, 18)
    if masked:
        p.setBrush(Qt.NoBrush), p.setPen(QPen(gold, 3)), p.drawEllipse(2, 2, 28, 28)
    p.end()
    return QIcon(picture)


def dark():
    colors = QPalette(QColor('#2b2c31'), QColor('#232428'))
    colors.setColor(QPalette.Base, QColor('#232428'))
    colors.setColor(QPalette.Highlight, QColor('#3b4757'))      # quiet: a selection, not an alarm
    colors.setColor(QPalette.HighlightedText, QColor('#f0f0f3'))
    return colors


def main():
    app = QApplication(sys.argv[:1])
    app.setStyle('Fusion')
    app.setPalette(dark())
    bench = Bench()
    bench.show()
    folder = Path(sys.argv[1] if len(sys.argv) > 1 else QSettings('Nirik', 'bench').value('last') or ASSETS / 'eye')
    bench.open(folder if folder.is_dir() else ASSETS / 'eye')
    sys.exit(app.exec())
