"""Generated layers in Blender: read the sources, grow them, write the target.

The only code that reads or writes Grease Pencil data. A generator lives on
the object (`Object.nirik_generators`, see props.py) and says: fill the
*target* layer with the islands of the *source* layers, grown by each
point's thickness × *weight* (weight 0: an exact copy, Bézier kept), or by
one *own width* for every point, in the generator's *material*. With
*inside* on it shrinks by the same amount instead: the source is then the
silhouette and the target the fill drawn on top of it.

The target layer's strokes are rewritten every time a source changes: it
is generated, so it is never edited by hand.
"""
import hashlib

import bpy
import numpy as np
from mathutils import Matrix, Vector

from ..core.grow import grow_island

_last_signature = {}   # (object, generator index, frame) → what it was built from


def _matrix(layer):
    try:
        return Matrix(layer.matrix_local)
    except Exception:
        return Matrix.Identity(4)


def _handle(h):
    return getattr(h, 'position', h)


def read_islands(layer, frame, to_target):
    """Closed strokes of a layer at a frame, in the target layer's space.

    Returns a list of dicts: points, left, right (n×2) and radius (n,), plus
    the handle types, so an exact copy can keep them.
    """
    found = layer.get_frame_at(frame)
    if found is None:
        return []
    m = to_target @ _matrix(layer)
    islands = []
    for stroke in found.drawing.strokes:
        if not stroke.cyclic or len(stroke.points) < 2:
            continue   # only closed shapes grow
        bezier = stroke.curve_type == 'BEZIER' if isinstance(stroke.curve_type, str) else stroke.curve_type == 2
        pts, left, right, radius = [], [], [], []
        for p in stroke.points:
            pos = Vector(p.position)
            pts.append((m @ pos)[:2])
            if bezier:
                left.append((m @ Vector(_handle(p.handle_left)))[:2])
                right.append((m @ Vector(_handle(p.handle_right)))[:2])
            else:
                left.append((m @ pos)[:2])
                right.append((m @ pos)[:2])
            radius.append(p.radius)
        islands.append({'points': np.array(pts), 'left': np.array(left), 'right': np.array(right),
                        'radius': np.array(radius), 'material': stroke.material_index})
    return islands


def _material_index(ob, material):
    if material is None:
        return 0
    for i, slot in enumerate(ob.material_slots):
        if slot.material == material:
            return i
    ob.data.materials.append(material)
    return len(ob.material_slots) - 1


def _signature(gen, islands):
    h = hashlib.md5()
    h.update(repr((gen.weight, gen.own_width, gen.width, gen.inside,
                   gen.material.name if gen.material else None)).encode())
    for isl in islands:
        for key in ('points', 'left', 'right', 'radius'):
            h.update(np.round(isl[key], 7).tobytes())
    return h.hexdigest()


def _target_drawing(layer, frame):
    found = layer.get_frame_at(frame)
    if found is None:
        found = layer.frames.new(frame)
    return found.drawing


def _write(ob, drawing, shapes, bezier, material_index):
    """Replace every stroke of a drawing with closed shapes (lists of points)."""
    if len(drawing.strokes):
        drawing.remove_strokes(indices=list(range(len(drawing.strokes))))
    if not shapes:
        return
    drawing.add_strokes(sizes=[len(s['points']) for s in shapes])
    drawing.set_types(type='BEZIER' if bezier else 'POLY', indices=list(range(len(shapes))))
    for number, (stroke, shape) in enumerate(zip(drawing.strokes, shapes), start=1):
        stroke.cyclic = True
        stroke.material_index = material_index
        # Blender 5.2: a stroke is filled when it has a fill id; its line is
        # switched off per stroke. Each island gets its own id, so overlapping
        # islands each fill whole instead of cutting holes in each other.
        stroke.fill_id = number
        stroke.hide_stroke = True
        stroke.fill_opacity = 1.0
        for k, p in enumerate(stroke.points):
            x, y = shape['points'][k]
            p.position = (x, y, 0.0)
            p.radius = 0.0005
            if bezier:
                lx, ly = shape['left'][k]
                rx, ry = shape['right'][k]
                p.handle_left.position = (lx, ly, 0.0)
                p.handle_right.position = (rx, ry, 0.0)
    drawing.tag_positions_changed()


def regenerate(ob, frame, force=False):
    """Rebuild every generated layer of an object whose sources changed. Returns how many were rebuilt."""
    if ob is None or ob.type != 'GREASEPENCIL':
        return 0
    layers = ob.data.layers
    # Sources are read from Blender's evaluated copy (what the viewport draws),
    # never from the data being edited: reading the edited strokes while a tool
    # like Alt+S (radius) is dragging lost the tool's change and crashed Blender.
    try:
        evaluated = ob.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.layers
    except Exception:
        evaluated = layers
    rebuilt = 0
    for index, gen in enumerate(ob.nirik_generators):
        target = layers.get(gen.target)
        if not gen.enabled or target is None:
            continue
        to_target = _matrix(target).inverted()
        islands = []
        for src in gen.sources:
            layer = evaluated.get(src.layer)
            if layer is not None and src.layer != gen.target:
                islands += read_islands(layer, frame, to_target)
        key = (ob.name, index, frame)
        sig = _signature(gen, islands)
        if not force and _last_signature.get(key) == sig:
            continue
        copy = gen.weight == 0 and not gen.own_width
        from . import trace_view
        seen = [] if trace_view.showing() else None
        if copy:
            shapes = islands
        else:
            shapes = []
            for isl in islands:
                widths = np.full(len(isl['radius']), gen.width) if gen.own_width else isl['radius'] * gen.weight
                if gen.inside:
                    widths = -widths
                t = {} if seen is not None else None
                grown = grow_island(isl['points'], isl['left'], isl['right'], widths, trace=t)
                if len(grown):      # a shape shrunk away to nothing draws nothing
                    shapes.append({'points': grown})
                if t is not None:
                    seen.append(t)
        if seen is not None:
            trace_view.traces[(ob.name, gen.target)] = seen
            trace_view._redraw()
        # generated layers are read-only: locked, they can't be selected or grabbed
        # in the viewport, and the lock icon marks them in the layer list
        target.lock = True
        _write(ob, _target_drawing(target, frame), shapes, copy, _material_index(ob, gen.material))
        _last_signature[key] = sig
        rebuilt += 1
    if rebuilt:
        ob.data.update_tag()
    return rebuilt


def forget(ob_name=None):
    """Drop remembered signatures, so the next regenerate rebuilds."""
    for key in [k for k in _last_signature if ob_name is None or k[0] == ob_name]:
        del _last_signature[key]
