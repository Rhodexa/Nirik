"""A small made-up symbol: two square parts with outlines, and a bar masked by them."""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nirik.core.symbol import ChangedOnDisk, Island, Symbol, combine, move, new_id, undo, write_json  # noqa: E402


def square(size, thickness=1):
    return [{'at': p, 'in': p, 'out': p, 'thickness': thickness}
            for p in ([0, 0], [size, 0], [size, size], [0, size])]


@pytest.fixture
def folder(tmp_path):
    # real ids mean nothing; readable ones keep the tests readable
    part = {'id': 'part', 'titles': {'outline': 'its line'}, 'length': 1,
            'recipes': [{'id': 'outline', 'color': '#000000', 'from': ['sketch'], 'grow': {'weight': 1, 'style': 'outline'}}],
            'order': [{'frame': 0, 'front': ['sketch'], 'back': ['outline']}],
            'keys': [{'frame': 0, 'duration': 1, 'pieces': [{'id': 'sketch', 'drawing': 'part drawing'}]}]}
    pieces = lambda x: [{'id': 'left', 'symbol': 'part'},
                        {'id': 'right', 'symbol': 'part', 'matrix': [0, 2, -2, 0, x, 0]},
                        {'id': 'bar', 'drawing': 'bar drawing'}]
    fronts, backs = ['left.front', 'right.front'], ['left.back', 'right.back']
    write_json(tmp_path / 'object.json', {'root': 'thing'})
    write_json(tmp_path / 'symbols/part.json', part)
    write_json(tmp_path / 'symbols/thing.json', {
        'id': 'thing', 'titles': {'left': 'left one'}, 'length': 4,
        'order': [{'frame': 0, 'front': [{'show': 'bar', 'masks': [{'keep inside': fronts}]}, *fronts], 'back': backs},
                  {'frame': 3, 'front': [*backs, *fronts, 'bar']}],
        'keys': [{'frame': 0, 'duration': 2, 'pieces': pieces(50)}, {'frame': 2, 'duration': 2, 'pieces': pieces(90)}]})
    write_json(tmp_path / 'drawings/part.json', {'id': 'part drawing', 'shapes': [
        {'id': 'fill', 'color': '#112233', 'islands': [square(10)]}]})
    write_json(tmp_path / 'drawings/bar.json', {'id': 'bar drawing', 'shapes': [
        {'id': 'rectangle', 'color': '#FFFFFF', 'islands': [square(5)]}]})
    return tmp_path


def shown(s, frame=0):
    return [f'{d.pieces[0] if d.pieces else ""}/{d.shape}' for d in s.compose(frame)]


ALL = ['bar/rectangle', 'left/fill', 'right/fill', 'left/outline', 'right/outline']


def test_the_parent_orders_the_sides_of_its_pieces(folder):
    s = Symbol(folder)
    assert shown(s) == ALL and s.problems == [] and s.unknown == []
    (mode, shapes), = s.compose(0)[0].masks
    assert mode == 'keep inside' and [d.path for d in shapes] == ['left/sketch/fill', 'right/sketch/fill']


def test_a_symbol_shown_whole_brings_its_own_order_and_masks(folder):
    write_json(folder / 'symbols/scene.json', {'id': 'scene', 'order': [{'frame': 0, 'front': ['one', 'two']}], 'keys': [
        {'frame': 0, 'pieces': [{'id': 'one', 'symbol': 'thing'}, {'id': 'two', 'symbol': 'thing', 'matrix': [1, 0, 0, 1, 5, 0]}]}]})
    write_json(folder / 'object.json', {'root': 'scene'})
    s = Symbol(folder)
    items = s.compose(0)
    assert s.problems == [] and [d.path.split('/', 1)[0] for d in items] == ['one'] * 5 + ['two'] * 5
    assert [d.shape for d in items[:5]] == [x.split('/')[1] for x in ALL]
    # each placement is masked by its own pieces, not by the other's
    assert all(d.pieces[0] == 'two' for d in items[5].masks[0][1])
    assert s.grown == 1         # four placements of one part


def test_a_swapped_piece_keeps_its_places(folder):
    write_json(folder / 'symbols/other.json', {
        'id': 'other', 'recipes': [{'id': 'other line', 'color': '#000000', 'from': ['other sketch'], 'grow': {'width': 1}}],
        'order': [{'frame': 0, 'front': ['other sketch'], 'back': ['other line']}],
        'keys': [{'frame': 0, 'pieces': [{'id': 'other sketch', 'drawing': 'other drawing'}]}]})
    write_json(folder / 'drawings/other.json', {'id': 'other drawing', 'shapes': [{'id': 'other fill', 'color': '#445566', 'islands': [square(7)]}]})
    s = Symbol(folder)
    assert s.swaps([], 'left') == ('part', ['other', 'part'])
    s.swap([], 'left', 'other')
    for frame in (0, 2):        # in every key
        assert shown(s, frame) == ['bar/rectangle', 'left/other fill', 'right/fill', 'left/other line', 'right/outline']
    assert s.problems == [] and [d.shape for d in s.compose(0)[0].masks[0][1]] == ['other fill', 'fill']


def test_a_drawing_can_grow_without_breaking_any_link(folder):
    s = Symbol(folder)
    s.symbols['part']['keys'][0]['pieces'].append({'id': 'extra', 'drawing': 'bar drawing'})
    s.symbols['part']['order'][0]['front'].insert(0, 'extra')
    assert shown(s) == ['bar/rectangle', 'left/rectangle', 'left/fill', 'right/rectangle', 'right/fill', 'left/outline', 'right/outline']
    assert s.problems == []


def test_what_an_order_forgot_is_still_drawn_and_reported(folder):
    s = Symbol(folder)
    order = s.symbols['thing']['order'][0]
    order['back'] = ['right.back']
    assert shown(s) == ['bar/rectangle', 'left/fill', 'left/outline', 'right/fill', 'right/outline']
    assert s.problems == ['"thing" doesn\'t say where "left one · back" goes: drawn next to its other side']
    order['front'] = ['right.front', 'bar']
    assert shown(s) == ['left/fill', 'left/outline', 'right/fill', 'bar/rectangle', 'right/outline']
    s.symbols['part']['order'][0]['back'] = []
    assert 'left/outline' in shown(s) and any('behind everything' in p for p in s.problems)
    order['front'] = ['bar', {'show': 'left', 'hidden': True}, 'right']         # on purpose is not forgotten
    s.symbols['part']['order'][0]['back'] = ['outline']
    order['back'] = []
    assert shown(s) == ['bar/rectangle', 'right/fill', 'right/outline'] and s.problems == []


def test_a_symbol_without_an_order_shows_everything(folder):
    s = Symbol(folder)
    del s.symbols['part']['order'], s.symbols['thing']['order']
    assert shown(s) == ['left/fill', 'left/outline', 'right/fill', 'right/outline', 'bar/rectangle'] and s.problems == []


def test_something_listed_twice_is_drawn_once(folder):
    s = Symbol(folder)
    s.symbols['thing']['order'][0]['back'].append('left')
    assert shown(s) == ALL and any('twice' in p for p in s.problems)


def test_a_symbol_inside_itself_is_reported_not_followed(folder):
    s = Symbol(folder)
    s.symbols['part']['keys'][0]['pieces'] = [{'id': 'sketch', 'symbol': 'part'}]
    assert shown(s)[0] == 'bar/rectangle' and any('inside itself' in p for p in s.problems)
    s = Symbol(folder)
    s.symbols['part']['keys'][0]['pieces'].append({'id': 'deep', 'symbol': 'other'})
    s.symbols['other'] = {'id': 'other', 'keys': [{'frame': 0, 'pieces': []}]}
    assert 'part' not in s.swaps(['left'], 'deep')[1]           # it would end up inside itself


@pytest.mark.parametrize('piece, frames', [({}, [0, 1, 0, 1]), ({'loop': 'play once'}, [0, 1, 1, 1]),
                                           ({'loop': 'single frame', 'start': 1}, [1, 1, 1, 1]), ({'start': 1}, [1, 0, 1, 0])])
def test_a_symbol_inside_plays_its_own_frames(folder, piece, frames):
    s = Symbol(folder)
    part, thing = s.symbols['part'], s.symbols['thing']
    part['length'] = 2
    part['keys'].append({'frame': 1, 'pieces': [{'id': 'sketch', 'drawing': 'part drawing', 'matrix': [1, 0, 0, 1, 100, 0]}]})
    thing['keys'] = thing['keys'][:1]
    thing['keys'][0]['pieces'][0].update(piece)
    seen = [next(d for d in s.compose(f) if d.path == 'left/sketch/fill').matrix[4] for f in range(4)]
    assert seen == [100 * f for f in frames]
    assert [s.enter(['left', 'sketch'], f)[2][4] for f in range(4)] == seen


def test_a_placed_part_turns_scales_and_its_line_scales_too(folder):
    outline = Symbol(folder).compose(0)[4].polygons[0]
    # 10 wide + 1 each side = 12, twice as big, a quarter turn, moved by 50
    assert np.allclose(outline.min(axis=0), [50 - 22, -2]) and np.allclose(outline.max(axis=0), [50 + 2, 22])


def test_keys_move_parts_and_change_draw_order(folder):
    s = Symbol(folder)
    assert s.compose(2)[2].islands[0].at[0][0] == 90 and shown(s, 2) == ALL
    assert shown(s, 3) == ['left/outline', 'right/outline', 'left/fill', 'right/fill', 'bar/rectangle'] and s.problems == []


def test_broken_links_are_reported_by_title_and_the_rest_still_draws(folder):
    s = Symbol(folder)
    del s.drawings['part drawing']
    s.symbols['thing']['order'][0]['front'][0]['masks'] = [{'cut away': ['nothing']}]
    s.symbols['thing']['order'][0]['front'].append('left.frnot')
    assert shown(s)[0] == 'bar/rectangle'
    assert '"sketch" shows a drawing that is gone' in s.problems
    assert 'in "thing", "bar" is masked by "nothing", which is gone' in s.problems
    assert any('"left.frnot"' in p or 'left one' in p for p in s.problems)


def test_a_piece_that_comes_and_goes_is_not_a_problem(folder):
    s = Symbol(folder)
    s.symbols['thing']['keys'][1]['pieces'].pop(0)      # the left one is gone from frame 2
    assert shown(s, 2) == ['bar/rectangle', 'right/fill', 'right/outline'] and s.problems == []
    assert s.reach(['left'], 0) == ['left'] and s.reach(['left'], 2) == []


def test_titles_and_file_names_can_change_without_breaking_anything(folder):
    (folder / 'symbols/part.json').rename(folder / 'symbols/something else.json')
    (folder / 'drawings/part.json').rename(folder / 'drawings/a drawing.json')
    (folder / 'symbols/thing.json').rename(folder / 'symbols/the top.json')
    s = Symbol(folder)
    s.symbols['thing']['titles']['left'] = 'renamed'
    assert shown(s) == ALL and s.problems == [] and s.title('thing') == 'the top'


def test_one_recipe_can_use_several_pieces(folder):
    s = Symbol(folder)
    s.symbols['thing']['recipes'] = [{'id': 'around all', 'color': '#000000', 'from': ['left.front', 'bar'],
                                      'grow': {'weight': 1, 'style': 'outline'}}]
    s.symbols['thing']['order'][0]['back'].append('around all')
    made = s.compose(0)[-1]
    assert s.problems == [] and made.made and [len(p) > 3 for p in made.polygons] == [True, True]


def test_a_recipe_made_from_a_recipe_is_refused_not_followed(folder):
    s = Symbol(folder)
    s.symbols['part']['recipes'][0]['from'] = ['outline']       # from itself
    s.compose(0)
    assert any('only drawn shapes' in p for p in s.problems)


def test_a_repeated_id_is_reported(folder):
    copied = folder / 'drawings/bar copy.json'
    copied.write_text((folder / 'drawings/bar.json').read_text())
    s = Symbol(folder)
    s.compose(0)
    assert any('bar' in p and 'same id' in p for p in s.problems)
    copied.write_text(copied.read_text().replace('bar drawing', 'another drawing'))      # its shape's id is still a copy
    assert any('used twice' in p for p in Symbol(folder).problems)


def test_ids_do_not_meet():
    assert len({new_id() for _ in range(100_000)}) == 100_000


def test_saving_writes_only_what_changed(folder):
    s = Symbol(folder)
    assert s.save() == []
    moved = square(5)
    moved[2] = {'at': [7, 7], 'in': [7, 7], 'out': [7, 7], 'thickness': 2}
    assert s.set_islands('bar drawing', 'rectangle', [Island.from_json(moved)])
    assert s.save() == ['drawings/bar']
    assert Symbol(folder).shape('bar drawing', 'rectangle')['islands'] == [moved]


def test_saving_stops_when_someone_else_changed_a_file(folder):
    s = Symbol(folder)
    bar, part = folder / 'drawings/bar.json', folder / 'drawings/part.json'
    s.set_islands('part drawing', 'fill', [Island.from_json(square(8))])
    bar.write_text(bar.read_text().replace('#FFFFFF', '#FF0000'))
    assert s.unsaved() == ['drawings/part'] and s.changed_on_disk() == ['drawings/bar']
    before = part.read_text()
    with pytest.raises(ChangedOnDisk):
        s.save()
    assert part.read_text() == before
    assert s.save(anyway=True) == ['drawings/part'] and '#FF0000' in bar.read_text()     # theirs is still there
    (folder / 'drawings/new.json').write_text('{}')
    assert 'drawings/new' in s.changed_on_disk()


def test_undoing_a_matrix():
    m = combine((0, 2, -2, 0, 5, 1), (1, 0, 0, 3, 4, 4))
    assert np.allclose(move(move([[3, 8]], m), undo(m)), [[3, 8]])
    assert np.allclose(move([[3, 8]], m), move(move([[3, 8]], (1, 0, 0, 3, 4, 4)), (0, 2, -2, 0, 5, 1)))


def test_outlines_are_grown_again_only_when_their_shape_changes(folder):
    s = Symbol(folder)
    s.compose(0)
    assert (s.grown, s.reused) == (1, 0)        # two placements of one drawing: grown once
    s.place(s.enter([])[1][0], (1, 0, 0, 1, 3, 3))
    s.compose(0)
    assert (s.grown, s.reused) == (0, 1) and s.unsaved() == ['symbols/thing']


def test_entering_a_piece(folder):
    s = Symbol(folder)
    assert [p['id'] for p in s.enter([])[1]] == ['left', 'right', 'bar']
    kind, name, matrix = s.enter(['right'])
    assert (kind, name) == ('drawing', 'part drawing') and tuple(matrix) == (0, 2, -2, 0, 50, 0)
    assert s.enter(['bar'])[:2] == ('drawing', 'bar drawing')


def test_fields_nobody_reads_are_reported(folder):
    s = Symbol(folder)
    s.symbols['thing']['keys'][0]['pieces'][0]['blur'] = 2
    s.symbols['thing']['order'][0]['front'][0]['blend'] = 'glow'
    s.save()
    assert Symbol(folder).unknown == ['symbols/thing/bar: "blend"', 'symbols/thing/left one: "blur"']
