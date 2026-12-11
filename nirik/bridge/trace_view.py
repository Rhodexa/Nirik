"""See how outlines are grown, live, drawn over the viewport.

Draws what grow_island records (its trace): the pushed dots (blue), each
tip's continued edges (orange), where they crossed (green) or the target
the dots are pulled to (red), how far each dot was moved (grey), where the
outline's dots end up (white), and dots held back by the keep-outside rule
(pink). Drawn only, never written:
nothing here goes into any file or layer.

Switched on and off from the Nirik tab ("Show how it's grown"); the switch
lives in the window manager, so it is never saved either.
"""
import bpy
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Matrix, Vector

traces = {}      # (object name, target layer name) → list of traces, one per island
_handle = None

PINK = (1.0, 0.35, 0.85, 1)
BLUE, ORANGE, WHITE, GREY, GREEN, RED = ((0.47, 0.67, 0.86, 1), (1.0, 0.82, 0.47, 1), (1, 1, 1, 1),
                                         (0.55, 0.55, 0.55, 0.8), (0.31, 1.0, 0.47, 1), (1.0, 0.24, 0.24, 1))


def showing():
    wm = bpy.context.window_manager
    return bool(getattr(wm, 'nirik_show_trace', False))


def _world(ob, layer_name):
    layer = ob.data.layers.get(layer_name)
    try:
        local = Matrix(layer.matrix_local) if layer else Matrix.Identity(4)
    except Exception:
        local = Matrix.Identity(4)
    m = ob.matrix_world @ local
    return lambda pts: [tuple(m @ Vector((float(x), float(y), 0.0))) for x, y in pts]


def _draw():
    if not traces or not showing():
        return
    gpu.state.depth_test_set('NONE')
    gpu.state.blend_set('ALPHA')
    line = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
    point = gpu.shader.from_builtin('POINT_UNIFORM_COLOR')
    vp = gpu.state.viewport_get()

    def lines(coords, color, width, kind):
        if len(coords) < 2:
            return
        line.bind()
        line.uniform_float('viewportSize', (vp[2], vp[3]))
        line.uniform_float('lineWidth', width)
        line.uniform_float('color', color)
        batch_for_shader(line, kind, {'pos': coords}).draw(line)

    def dots(coords, color, size):
        if not coords:
            return
        gpu.state.point_size_set(size)
        point.bind()
        point.uniform_float('color', color)
        batch_for_shader(point, 'POINTS', {'pos': coords}).draw(point)

    for (ob_name, layer_name), found in list(traces.items()):
        ob = bpy.data.objects.get(ob_name)
        if ob is None:
            continue
        w = _world(ob, layer_name)
        for t in found:
            for old, new in t.get('moves', ()):
                pairs = []
                for a, b in zip(w(old), w(new)):
                    pairs += [a, b]
                lines(pairs, GREY, 1.0, 'LINES')
            for a, b in t.get('arcs', ()):
                lines(w(a), ORANGE, 1.5, 'LINE_STRIP')
                lines(w(b), ORANGE, 1.5, 'LINE_STRIP')
            dots(w(t.get('dots', ())), BLUE, 4)
            dots(w(t.get('final', ())), WHITE, 3)
            dots(w(t.get('held', ())), PINK, 5)
            dots(w(t.get('tips', ())), GREEN, 10)
            dots(w(t.get('targets', ())), RED, 10)
    gpu.state.blend_set('NONE')
    gpu.state.depth_test_set('LESS_EQUAL')


def _redraw():
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()


def _switched(self, context):
    from . import generate, live
    traces.clear()
    generate.forget()
    for ob in bpy.data.objects:
        if ob.type == 'GREASEPENCIL' and len(getattr(ob, 'nirik_generators', ())):
            live.mark_dirty(ob)
    _redraw()


def register():
    global _handle
    bpy.types.WindowManager.nirik_show_trace = bpy.props.BoolProperty(
        name="Show how it's grown", default=False, update=_switched,
        description='Draw the pushed dots, continued edges, tips and moves over the viewport (drawing only)')
    _handle = bpy.types.SpaceView3D.draw_handler_add(_draw, (), 'WINDOW', 'POST_VIEW')


def unregister():
    global _handle
    if _handle is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_handle, 'WINDOW')
        _handle = None
    traces.clear()
    del bpy.types.WindowManager.nirik_show_trace
