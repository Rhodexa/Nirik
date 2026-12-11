"""Keep generated layers up to date while you work.

Blender says "something changed" after every edit. We note which objects
changed and rebuild them a moment later from a timer, never inside
Blender's own update (writing data there breaks things). A rebuild only
happens when a source really changed: writing the generated layer doesn't
change its sources, so this never loops.
"""
import bpy
from bpy.app.handlers import persistent

_dirty = set()


def mark_dirty(ob):
    if ob is not None:
        _dirty.add(ob.name)
        if not bpy.app.timers.is_registered(_rebuild):
            bpy.app.timers.register(_rebuild, first_interval=0.0)


def _rebuild():
    from . import generate
    frame = bpy.context.scene.frame_current if bpy.context.scene else 0
    while _dirty:
        generate.regenerate(bpy.data.objects.get(_dirty.pop()), frame)
    return None


def _has_generators(ob):
    return ob is not None and ob.type == 'GREASEPENCIL' and len(getattr(ob, 'nirik_generators', ()))


@persistent
def _on_update(scene, depsgraph):
    for update in depsgraph.updates:
        thing = getattr(update.id, 'original', update.id)
        if isinstance(thing, bpy.types.Object):
            if _has_generators(thing):
                mark_dirty(thing)
        elif isinstance(thing, bpy.types.GreasePencil):
            for ob in bpy.data.objects:
                if ob.data == thing and _has_generators(ob):
                    mark_dirty(ob)


@persistent
def _on_frame(scene, depsgraph=None):
    for ob in scene.objects:
        if _has_generators(ob):
            mark_dirty(ob)


@persistent
def _on_load(*_):
    from . import generate
    generate.forget()
    for ob in bpy.data.objects:
        if _has_generators(ob):
            mark_dirty(ob)


HANDLERS = ((bpy.app.handlers.depsgraph_update_post, _on_update),
            (bpy.app.handlers.frame_change_post, _on_frame),
            (bpy.app.handlers.load_post, _on_load))


def register():
    for lst, fn in HANDLERS:
        if fn not in lst:
            lst.append(fn)


def unregister():
    for lst, fn in HANDLERS:
        if fn in lst:
            lst.remove(fn)
    if bpy.app.timers.is_registered(_rebuild):
        bpy.app.timers.unregister(_rebuild)
