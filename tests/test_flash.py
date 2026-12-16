"""A symbol converted from Flash (draft 0): read as it is, never written."""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nirik.core.symbol import Symbol, write_json  # noqa: E402


def square(size, at=0):
    """A square edge string in twips, the fill on its right."""
    a, b = at * 20, (at + size) * 20
    return f'!{a} {a}|{b} {a}|{b} {b}|{a} {b}|{a} {a}'


@pytest.fixture
def flash(tmp_path):
    write_json(tmp_path / 'object.json', {'flank': 0, 'root': '~Top'})
    write_json(tmp_path / 'symbols/~Top.json', {'name': '~Top', 'length': 3, 'keys': [{'frame': 0, 'duration': 3, 'pieces': [
        {'id': 'window', 'drawing': 'Top/square', 'mask': 'm1'},
        {'id': 'red', 'drawing': 'Top/square', 'clip': 'm1', 'matrix': [1, 0, 0, 1, 5, 0], 'color': {'tint': '#FF0000', 'amount': 1}},
        {'id': 'ring', 'drawing': 'Top/ring', 'matrix': [1, 0, 0, 1, 0, 0],
         'tween': {'frame': 0, 'length': 2, 'to': {'matrix': [1, 0, 0, 1, 10, 0]}}},
        {'id': 'note', 'text': {'kind': 'static', 'runs': []}}]}]})
    write_json(tmp_path / 'drawings/Top/square.json', {'fills': {'1': {'color': '#0000FF'}}, 'strokes': {},
                                                       'edges': [[0, 1, 0, square(10)]]})
    write_json(tmp_path / 'drawings/Top/ring.json', {
        'fills': {'1': {'color': '#00FF00', 'alpha': 0.5}}, 'strokes': {'1': {'color': '#000000', 'weight': 2}},
        'edges': [[0, 1, 1, square(10)], [1, 0, 0, square(4, at=3)]]})
    return tmp_path


def test_flash_is_read_front_first_with_its_masks_and_colours(flash):
    s = Symbol(flash)
    drawn = s.compose(0)
    assert s.read_only and s.problems == []
    assert [(d.pieces[0], d.shape) for d in drawn] == [('ring', 'line 1'), ('ring', 'fill 1'), ('red', 'fill 1')]
    line, ring, red = drawn
    assert (ring.color, ring.alpha, line.line) == ('#00FF00', 0.5, 2)
    assert red.color == '#FF0000' and [d.pieces for d in red.masks[0][1]] == [['window']]
    assert ring.matrix[3] == -1                 # y down in Flash, up here


def test_edges_become_islands_holes_included(flash):
    ring = Symbol(flash).compose(0)[1]
    assert ring.edges and len(ring.local) == 2
    assert sorted(map(len, (i.at for i in ring.local))) == [4, 4]
    assert np.allclose(ring.local[0].at.max(axis=0), [10, 10])          # twips → pixels


def test_a_classic_tween_moves_between_keys(flash):
    s = Symbol(flash)
    assert [s.compose(f)[0].matrix[4] for f in (0, 1, 2)] == [0, 5, 10]


def test_nothing_is_ever_written(flash):
    s = Symbol(flash)
    before = {p: p.read_text() for p in flash.rglob('*.json')}
    assert s.unsaved() == [] and s.changed_on_disk() == [] and s.save() == []
    assert {p: p.read_text() for p in flash.rglob('*.json')} == before


def test_a_hole_stays_a_hole_on_screen(flash):
    pytest.importorskip('PySide6.QtGui')
    from PySide6.QtCore import QPointF
    from bench.canvas import shape_path
    ring = Symbol(flash).compose(0)[1]
    path = shape_path(ring, {})
    assert path.contains(QPointF(1, -1)) and not path.contains(QPointF(5, -5))
