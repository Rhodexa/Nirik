"""Turn a copy of mane.blend into generated layers, and render before/after.

    blender -b try/mane_live.blend --python devtools/try_mane.py -- OUTDIR

For each layer "X outline" with a layer "X": the outline becomes grown from
X, and X's points get the thickness Rhode's hand-made outline had (median).
For "X dark" with "X" (the stripes): a weight-0 copy of X.
Saves the .blend in place; writes before.png and after.png to OUTDIR.
"""
import sys
from pathlib import Path

import bpy
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
# Use Nirik as Blender loaded it if it's switched on; otherwise load it from here.
import importlib  # noqa: E402
if 'bl_ext.user_default.nirik' in sys.modules:
    PKG = 'bl_ext.user_default.nirik'
else:
    sys.path.insert(0, str(ROOT))
    PKG = 'nirik'
    importlib.import_module(PKG).register()
generate = importlib.import_module(PKG + '.bridge.generate')
grow_island = importlib.import_module(PKG + '.core.grow').grow_island

OUT = Path(sys.argv[sys.argv.index('--') + 1]) if '--' in sys.argv else ROOT / 'try'
OUT.mkdir(parents=True, exist_ok=True)
scene = bpy.context.scene


def gp_objects():
    return [o for o in scene.objects if o.type == 'GREASEPENCIL' and o.visible_get()]


def setup_camera():
    pts = []
    for ob in gp_objects():
        for layer in ob.data.layers:
            for f in layer.frames:
                for s in f.drawing.strokes:
                    pts += [ob.matrix_world @ p.position for p in s.points]
    pts = np.array([p[:2] for p in pts])
    lo, hi = pts.min(axis=0), pts.max(axis=0)
    cam_data = bpy.data.cameras.new('try cam')
    cam_data.type = 'ORTHO'
    cam_data.ortho_scale = float(max(hi - lo)) * 1.08
    cam = bpy.data.objects.new('try cam', cam_data)
    scene.collection.objects.link(cam)
    cam.location = ((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, 5)
    scene.camera = cam
    scene.render.resolution_x = 1000
    scene.render.resolution_y = int(1000 * (hi - lo)[1] / (hi - lo)[0])
    scene.render.film_transparent = False
    if scene.world is None:
        scene.world = bpy.data.worlds.new('try world')
    scene.render.film_transparent = True   # composed on white afterwards
    scene.view_settings.view_transform = 'Standard'
    for ob in scene.objects:   # only the Grease Pencil drawing
        if ob.type == 'CURVE':
            ob.hide_render = True
    for engine in ('BLENDER_EEVEE', 'BLENDER_EEVEE_NEXT'):
        try:
            scene.render.engine = engine
            break
        except TypeError:
            pass


def render(name):
    scene.render.filepath = str(OUT / name)
    bpy.ops.render.render(write_still=True)


def sample(island, per=48):
    return grow_island(island['points'], island['left'], island['right'],
                       np.zeros(len(island['points'])), samples=per)


def measured_thickness(ob, fill_layer, outline_layer):
    eye = generate.Matrix.Identity(4)
    fills = generate.read_islands(fill_layer, scene.frame_current, eye)
    lines = generate.read_islands(outline_layer, scene.frame_current, eye)
    if not fills or not lines:
        return None
    edge = np.vstack([sample(i, 96) for i in lines])
    d = []
    for isl in fills:
        for p in sample(isl):
            d.append(np.min(np.linalg.norm(edge - p, axis=1)))
    return float(np.median(d))


setup_camera()
render('before.png')

for ob in gp_objects():
    layers = ob.data.layers
    names = [l.name for l in layers]
    ob.nirik_generators.clear()
    for name in names:
        layer = layers.get(name)
        material = generate._stroke_material(ob, layer) if hasattr(generate, '_stroke_material') else None
        if name.endswith(' outline') and name[:-8] in names:
            src = layers.get(name[:-8])
            t = measured_thickness(ob, src, layer)
            for f in src.frames:
                for s in f.drawing.strokes:
                    for p in s.points:
                        p.radius = t
            weight = 1.0
            print(f'{ob.name}: {name} ← {src.name}, thickness {t:.5f} m')
        elif name.endswith(' dark') and name[:-5] in names:
            src = layers.get(name[:-5])
            weight = 0.0
            print(f'{ob.name}: {name} ← copy of {src.name}')
        else:
            continue
        f = layer.current_frame()
        mat = None
        if f and len(f.drawing.strokes):
            mat = ob.material_slots[f.drawing.strokes[0].material_index].material
        gen = ob.nirik_generators.add()
        gen.target = name
        gen.sources.add().layer = src.name
        gen.weight = weight
        gen.material = mat
    print(ob.name, 'rebuilt', generate.regenerate(ob, scene.frame_current, force=True))

render('after.png')
bpy.data.objects.remove(scene.camera)
bpy.ops.wm.save_mainfile()
print('saved', bpy.data.filepath)
