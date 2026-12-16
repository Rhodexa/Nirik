"""Make a character ours, once: Flank's symbol object (draft 0) → draft 2.

    python3 devtools/from_flank.py FLANK_FOLDER NEW_FOLDER

Run it once per character. Afterwards NEW_FOLDER is the character: work in
it, and never convert again over it (it refuses to write into a folder
that exists).

- Drawings keep Flash's edges exactly as they are (twips, y down). Nirik
  reads them in Blender units, y up: one Flash pixel is `flash.PIXEL`.
- Everything gets an id; the Flash names become titles, unchanged. A
  drawing's file keeps its folder: drawings/IUC02_Ear/Layer 1.json.
- Every symbol gets its order, front first, written again only where it
  changes. A Flash mask piece becomes a hidden line; the pieces it clipped
  are kept inside it.
- Matrices, pivots and tweens are turned to y up and Blender units. A turn
  that went clockwise on Flash's stage still does.
- Left behind: text pieces (production notes), Flash groups, and the
  "hidden" switch (Flash's export drew hidden layers anyway).
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nirik.core.flash import PIXEL  # noqa: E402
from nirik.core.symbol import new_id, write_json  # noqa: E402

TURNS = {'clockwise': 'counter-clockwise', 'counter-clockwise': 'clockwise', 'counterclockwise': 'clockwise'}


def matrix(m):
    """A Flash matrix (pixels, y down) → Blender units, y up: the same movement, seen upside up."""
    a, b, c, d, x, y = m
    return [round(a, 6), round(-b, 6), round(-c, 6), round(d, 6), round(x * PIXEL, 9), round(-y * PIXEL, 9)]


def point(p):
    return [round(p[0] * PIXEL, 9), round(-p[1] * PIXEL, 9)]


def convert(source, target):
    source, target = Path(source), Path(target)
    if target.exists():
        raise SystemExit(f'{target} exists: a character is converted once, never over itself')
    about = json.loads((source / 'object.json').read_text())
    drawings = {path.relative_to(source / 'drawings').with_suffix('').as_posix(): json.loads(path.read_text())
                for path in sorted((source / 'drawings').rglob('*.json'))}
    symbols = {}
    for path in sorted((source / 'symbols').rglob('*.json')):
        data = json.loads(path.read_text())
        symbols[data['name']] = data
    drawing_ids = {name: new_id() for name in drawings}
    symbol_ids = {name: new_id() for name in symbols}

    for name, data in drawings.items():
        write_json(target / 'drawings' / f'{name}.json', {'id': drawing_ids[name], **data})
    for name, data in symbols.items():
        write_json(target / 'symbols' / f'{name.replace("/", " ")}.json',
                   symbol(data, symbol_ids[name], symbol_ids, drawing_ids))
    write_json(target / 'object.json', {'nirik': 2, 'root': symbol_ids[about['root']],
                                        'from': {'flash': about.get('source'), 'flank': str(source)}})
    return len(symbols), len(drawings)


def symbol(data, id, symbol_ids, drawing_ids):
    pieces = {}                         # a Flash piece's name → its id, the same in every key

    def piece_id(name):
        if name not in pieces:
            pieces[name] = new_id()
        return pieces[name]

    keys, order = [], []
    for key in data['keys']:
        shown = [p for p in key['pieces'] if 'text' not in p]
        out = []
        for p in shown:
            piece = {'id': piece_id(p['id'])}
            if 'symbol' in p:
                piece['symbol'] = symbol_ids[p['symbol']]
            else:
                piece['drawing'] = drawing_ids[p['drawing']]
            if 'matrix' in p:
                piece['matrix'] = matrix(p['matrix'])
            for field in ('start', 'loop', 'color'):
                if field in p:
                    piece[field] = p[field]
            if 'tween' in p:
                piece['tween'] = tween(p['tween'])
            out.append(piece)
        keys.append({'frame': key['frame'], 'duration': key['duration'], 'pieces': out,
                     **({'labels': key['labels']} if key.get('labels') else {})})
        front = front_first(shown, piece_id)
        if not order or order[-1]['front'] != front:
            order.append({'frame': key['frame'], 'front': front})
    return {'id': id, 'titles': {i: name for name, i in pieces.items()}, 'length': data['length'],
            'order': order, 'keys': keys}


def front_first(pieces, piece_id):
    """Flash lists back to front; a mask piece clips the pieces marked with its name."""
    masks = {}
    for p in pieces:
        if 'mask' in p:
            masks.setdefault(p['mask'], []).append(piece_id(p['id']))
    front = []
    for p in reversed(pieces):
        if 'mask' in p:
            front.append({'show': piece_id(p['id']), 'hidden': True})
        elif p.get('clip') in masks:        # an empty mask masks nothing
            front.append({'show': piece_id(p['id']), 'masks': [{'keep inside': masks[p['clip']]}]})
        else:
            front.append(piece_id(p['id']))
    return front


def tween(t):
    out = {k: v for k, v in t.items() if k not in ('to', 'pivot', 'rotate', 'morph')}
    if 'morph' in t:
        raise SystemExit('shape tweens are not carried yet')
    if 'pivot' in t:
        out['pivot'] = point(t['pivot'])
    if 'rotate' in t:
        out['rotate'] = TURNS.get(t['rotate'], t['rotate'])
    if 'to' in t:
        end = dict(t['to'])
        if 'matrix' in end:
            end['matrix'] = matrix(end['matrix'])
        if 'pivot' in end:
            end['pivot'] = point(end['pivot'])
        out['to'] = end
    return out


if __name__ == '__main__':
    print('%d symbols, %d drawings' % convert(*sys.argv[1:3]))
