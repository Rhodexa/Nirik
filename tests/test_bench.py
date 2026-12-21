"""The bench's window, driven without a screen. Skipped where Qt isn't installed."""
import copy
import os
import sys
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
pytest.importorskip('PySide6.QtWidgets')
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import QPointF, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
from bench import app as bench_app  # noqa: E402
from bench.canvas import aim_vectors, drag_handle  # noqa: E402
from nirik.core.symbol import Island  # noqa: E402
from test_symbol import folder, square  # noqa: E402,F401


@pytest.fixture
def bench(folder, monkeypatch):  # noqa: F811
    QApplication.instance() or QApplication([])
    class Forgetful:        # don't touch the real window's remembered folder
        def __init__(self, *_): pass
        def setValue(self, *_): pass
        def value(self, *_): return None
        def remove(self, *_): pass
    monkeypatch.setattr(bench_app, 'QSettings', Forgetful)
    window = bench_app.Bench()
    window.show()
    window.open(folder)
    yield window
    window.symbol = None        # so closing has nothing to ask
    window.close()


def drag(canvas, start, shift):
    start = QPointF(start)
    QTest.mousePress(canvas, Qt.LeftButton, Qt.NoModifier, start.toPoint())
    QTest.mouseMove(canvas, (start + shift).toPoint())
    QTest.mouseRelease(canvas, Qt.LeftButton, Qt.NoModifier, (start + shift).toPoint())


def test_moving_a_piece_changes_one_file_and_undo_brings_it_back(bench):
    c = bench.canvas
    drag(c, c.to_screen([8, 8]), QPointF(40, 0))
    assert c.piece == 'left' and bench.symbol.unsaved() == ['symbols/thing'] and bench.symbol.grown == 0
    bench.undo()
    assert bench.symbol.unsaved() == []


def test_only_source_curves_can_be_edited_and_saving_loses_nothing(bench):
    c = bench.canvas
    c.enter(['right'])          # turned and twice as big
    assert list(c.sources()) == [('fill', 0)]
    drag(c, c.to_screen(c.sources()['fill', 0].at[2]), QPointF(30, 0))
    points = bench.symbol.shape('part drawing', 'fill')['islands'][0]
    assert [new != old for new, old in zip(points, square(10))] == [False, False, True, False]
    bench.save()
    assert 'identical' in bench.saved and bench.symbol.unsaved() == []


@pytest.mark.parametrize('shift', [(30, 0), (0, 30), (30, 30)])
@pytest.mark.parametrize('degrees', [0, 30, 90, 180])
def test_a_drag_lands_where_the_mouse_is_however_the_piece_is_turned(bench, degrees, shift):
    c = bench.canvas
    cos, sin = np.cos(np.radians(degrees)), np.sin(np.radians(degrees))
    c.enter([])
    c.piece = 'right'
    bench.symbol.place(c._piece()[0], (2 * cos, 2 * sin, -2 * sin, 2 * cos, 50, 0))
    c.compose()
    c.enter(['right'])
    before = c.sources()['fill', 0]
    start = QPointF(c.to_screen(before.at[2]).toPoint())
    drag(c, start, QPointF(*shift))
    after = c.sources()['fill', 0]
    moved = np.array(shift) * [1, -1] / c.zoom()
    assert np.allclose(after.at - before.at, [[0, 0], [0, 0], moved, [0, 0]], atol=1e-5)
    points = bench.symbol.shape('part drawing', 'fill')['islands'][0]
    assert [new != old for new, old in zip(points, square(10))] == [False, False, True, False]


def test_the_first_thing_in_the_order_is_in_front(bench):
    c = bench.canvas
    bench.symbol.symbols['thing']['keys'][0]['pieces'][1]['matrix'] = [1, 0, 0, 1, 0, 0]    # right on top of left
    for first, second in (('left', 'right'), ('right', 'left')):
        bench.symbol.symbols['thing']['order'][0]['front'][1:] = [f'{first}.front', f'{second}.front']
        c.compose()
        assert c.piece_at(c.to_screen([8, 8])) == first


def test_masks_hide_from_clicks_too(bench):
    c = bench.canvas
    assert c.piece_at(c.to_screen([2, 2])) == 'bar'
    bench.symbol.symbols['thing']['order'][0]['front'][0]['masks'] = [{'cut away': ['left.front']}]
    c.compose()
    assert c.piece_at(c.to_screen([2, 2])) == 'left'


def test_swapping_from_the_list_changes_the_picture_and_can_be_undone(bench):
    c, other = bench.canvas, copy.deepcopy(bench.symbol.symbols['part'])
    other['id'] = 'other'
    bench.symbol.symbols['other'] = bench.symbol.paths['symbols/other'] = other
    bench.symbol._saved['symbols/other'] = copy.deepcopy(other)
    bench.symbol._titles['other'] = 'other'
    bench.before = bench.snapshot()
    c.select_piece('left')
    shows = lambda: c._piece()[0]['symbol']
    assert bench.swap_list.currentData() == 'part' and shows() == 'part'
    bench.swap(bench.swap_list.findData('other'))
    assert shows() == 'other' and bench.swap_list.currentData() == 'other' and bench.symbol.problems == []
    bench.undo()
    assert shows() == 'part' and bench.swap_list.currentData() == 'part'


def test_the_tree_follows_the_frame(bench):
    bench.arrange.buttons()[1].click()
    first = lambda: bench.tree.topLevelItem(0).child(0).text(0)
    assert first() == 'bar'
    bench.frames.setValue(3)
    assert first() == 'left one · back'


def test_going_to_a_frame_without_the_piece_we_are_in_steps_out(bench):
    bench.symbol.symbols['thing']['keys'][1]['pieces'].pop(0)
    bench.canvas.enter(['left'])
    bench.frames.setValue(2)
    assert bench.canvas.inside == []


def test_all_three_trees_fill(bench):
    for button in bench.arrange.buttons():
        button.click()
        assert bench.tree.topLevelItemCount()
    assert bench.tree.topLevelItem(0).text(0) == 'bar'                  # masks: only the bar has one
    assert bench.tree.topLevelItem(0).child(0).childCount() == 2


def test_saving_asks_when_files_changed_outside(bench, monkeypatch):
    box, answers = bench_app.QMessageBox, [bench_app.QMessageBox.Cancel, bench_app.QMessageBox.Save]
    monkeypatch.setattr(box, 'warning', lambda *_: answers.pop(0))
    c, bar = bench.canvas, bench.symbol.folder / 'drawings/bar.json'
    drag(c, c.to_screen([8, 8]), QPointF(40, 0))
    bar.write_text(bar.read_text().replace('#FFFFFF', '#FF0000'))
    assert not bench.save() and 'not saved' in bench.report.text() and bench.symbol.unsaved() == ['symbols/thing']
    assert bench.save() and bench.symbol.unsaved() == []
    assert bench.symbol.shape('bar drawing', 'rectangle')['color'] == '#FF0000'       # and we have theirs now


def test_the_pivot_is_saved_stays_put_while_turning_and_can_be_undone(bench):
    c = bench.canvas
    drag(c, c.to_screen([40, 10]), QPointF(0, 0))
    assert c.piece == 'right' and 'pivot' not in c._piece()[0]
    drag(c, c.to_screen(c._pivot()), QPointF(25, 10))
    chosen = c._pivot()
    assert bench.symbol.unsaved() == ['symbols/thing']
    for shift in (QPointF(60, 30), QPointF(-20, 45)):
        drag(c, c._turn_knob(c._piece_box()), shift)
        assert np.allclose(c._pivot(), chosen, atol=1e-4)
    bench.save()
    again = bench_app.Symbol(bench.symbol.folder)
    assert again.symbols == bench.symbol.symbols and again.unknown == []
    for _ in range(3):
        bench.undo()
    assert 'pivot' not in c._piece()[0]


def test_the_divider_can_be_dragged_even_with_a_long_text_above(bench):
    bench.resize(1300, 800)
    bench.canvas.enter(['right'])
    bench.split.setSizes([400, 900])
    QApplication.processEvents()
    assert bench.canvas.width() < 420


def test_the_tree_shows_titles_with_their_ids_and_made_shapes_beside_drawn_ones(bench):
    top = bench.tree.topLevelItem(0)
    left = top.child(0)
    assert (left.text(0), left.text(1)) == ('left one', 'left')
    assert [left.child(k).text(0) for k in range(left.childCount())] == ['fill', 'its line']


def test_closing_asks_before_throwing_changes_away(bench, monkeypatch):
    box, asked = bench_app.QMessageBox, []
    answers = [box.Cancel, box.Save]
    monkeypatch.setattr(box, 'question', lambda *_: asked.append(1) or answers.pop(0))
    c = bench.canvas
    drag(c, c.to_screen([8, 8]), QPointF(40, 0))
    assert not bench.close() and bench.symbol.unsaved()
    assert bench.close() and not bench.symbol.unsaved()
    assert bench.close() and len(asked) == 2        # nothing unsaved: no question


def test_a_folder_that_cannot_be_read_leaves_the_open_one_alone(bench, tmp_path):
    before = bench.symbol
    bench.open(tmp_path / 'nothing here')
    assert bench.symbol is before and 'Could not open' in bench.report.text()


def test_how_handles_behave():
    island = Island([[0, 0], [9, 0], [9, 9]], [[-1, 0], [8, 0], [9, 8]], [[2, 0], [10, 0], [8, 9]], [1, 1, 1],
                    ['aligned', 'vector', 'free'])
    drag_handle(island, 0, 'out', np.array([0., 3.]))
    assert np.allclose(island.into[0], [0, -1])             # turns along, keeps its length
    aim_vectors(island)
    assert np.allclose(island.into[1], [6, 0]) and np.allclose(island.out[1], [9, 3])
    drag_handle(island, 1, 'out', np.array([9., 5.]))
    assert island.handles[1] == 'free'


def test_the_tree_starts_closed_and_shows_only_what_is_selected(bench):
    top = bench.tree.topLevelItem(0)
    left = top.child(0)
    assert top.isExpanded() and not left.isExpanded()
    bench.pick(left.child(0), enter=False)          # the fill inside "left one": the piece is selected
    selected = [i.text(0) for i in bench_app.rows_of(bench.tree) if i.isSelected()]
    assert selected == ['left one'] and bench.canvas.piece == 'left'


def test_what_was_opened_stays_open_when_the_tree_is_filled_again(bench):
    bench.tree.topLevelItem(0).child(1).setExpanded(True)
    bench.symbol._titles['left'] = 'renamed'          # the rows change: filled again
    bench.fill_tree()
    top = bench.tree.topLevelItem(0)
    assert top.child(0).text(0) == 'renamed' and top.child(1).isExpanded() and not top.child(0).isExpanded()


def test_a_piece_selected_in_the_picture_is_revealed_in_the_tree(bench):
    c = bench.canvas
    c.enter(['right'])
    c.enter([])
    QTest.mouseClick(c, Qt.LeftButton, Qt.NoModifier, c.to_screen([40, 10]).toPoint())
    row = next(i for i in bench_app.rows_of(bench.tree) if i.isSelected())
    assert row.text(1) == 'right' and row.parent().isExpanded()


def click(canvas, place, modifiers=Qt.ControlModifier):
    QTest.mouseClick(canvas, Qt.LeftButton, modifiers, canvas.to_screen(place).toPoint())


def test_a_new_symbol_is_drawn_point_by_point_and_closed_with_f(bench):
    c, s = bench.canvas, bench.symbol
    bench.new_symbol()
    assert c.editing() and s.title(c.inside[-1]) == 'symbol'
    assert not s.symbols[s.enter([], 0)[1][0]['symbol']].get('recipes')        # no outline unless asked for
    for place in ([0, 0], [20, 0], [20, 20]):
        click(c, place)
    name = c.editing()[0]
    line = s.drawings[name]['shapes'][0]['lines'][0]
    assert [p['handles'] for p in line] == ['vector'] * 3       # straight: smoothing is a choice made later
    assert any(d.lines for d, _ in c.items)
    QTest.keyClick(c, Qt.Key_F)
    shape = s.drawings[name]['shapes'][0]
    assert len(shape['islands']) == 1 and 'lines' not in shape
    for _ in range(4):                                           # closing, and each point, was its own step
        bench.undo()
    assert s.drawings[name]['shapes'] == []
    bench.undo()
    assert name not in s.drawings and not s.unsaved()


def test_clicking_a_lines_first_point_closes_it(bench):
    c, s = bench.canvas, bench.symbol
    bench.new_symbol()
    for place in ([0, 0], [20, 0], [20, 20], [0, 0]):
        click(c, place)
    shape = s.drawings[c.editing()[0]]['shapes'][0]
    assert len(shape['islands']) == 1 and len(shape['islands'][0]) == 3


def test_subdividing_keeps_the_shape(bench):
    c, s = bench.canvas, bench.symbol
    c.enter(['left'])
    before = c.path(next(d for d, _ in c.items if d.path == 'left/sketch/fill'))
    curve = c.sources()['fill', 0]
    QTest.keyClick(c, Qt.Key_R, Qt.ControlModifier)
    from bench.canvas import bezier
    spot = c.to_screen(bezier((curve.at[1], curve.out[1], curve.into[2], curve.at[2]), 0.3))
    QTest.mouseMove(c, spot.toPoint())
    QTest.mouseClick(c, Qt.LeftButton, Qt.NoModifier, spot.toPoint())
    assert len(s.shape('part drawing', 'fill')['islands'][0]) == 5
    after = c.path(next(d for d, _ in c.items if d.path == 'left/sketch/fill'))
    assert abs(before.boundingRect().width() - after.boundingRect().width()) < 1e-6
    assert before.toFillPolygon().boundingRect() == after.toFillPolygon().boundingRect()


def test_tab_goes_into_the_selected_thing_and_back_out(bench):
    c = bench.canvas
    c.select_piece('left')
    QTest.keyClick(c, Qt.Key_Tab)
    assert c.editing() and c.inside == ['left']
    QTest.keyClick(c, Qt.Key_Tab)
    assert not c.editing() and c.inside == [] and c.piece == 'left'


def test_auto_handles_are_smooth_and_line_ends_have_one_neighbour():
    line = Island([[0, 0], [10, 0], [20, 10]], [[0, 0]] * 3, [[0, 0]] * 3, [1, 1, 1], ['auto'] * 3, closed=False)
    aim_vectors(line)
    way = line.out[1] - line.into[1]
    assert np.isclose(way[0] * 10 - way[1] * 20, 0)          # along the line between its neighbours
    assert np.allclose(line.into[0], [0, 0]) and np.allclose(line.out[2], [20, 10])


def test_an_inside_outline_is_added_only_when_asked(bench):
    c, s = bench.canvas, bench.symbol
    bench.new_symbol('square')
    piece = c.piece
    bench.add_outline()
    symbol = s.symbols[next(p for p in s.enter([], 0)[1] if p['id'] == piece)['symbol']]
    assert symbol['recipes'][0]['grow']['style'] == 'inside'
    assert symbol['order'][0]['front'][0] == symbol['recipes'][0]['id']        # the fill is drawn over the line colour
