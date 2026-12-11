"""The Nirik tab in the 3D view's sidebar (N): generated layers of the active Grease Pencil object."""
import bpy
from bpy.props import BoolProperty, FloatProperty, IntProperty

from ..bridge import generate, live


def _gp(context):
    ob = context.active_object
    return ob if ob is not None and ob.type == 'GREASEPENCIL' else None


def _new_layer_next_to(gp, source, name, below):
    """A new layer right below (or above) the source layer."""
    layer = gp.layers.new(name, set_active=False)
    names = lambda: [l.name for l in gp.layers]
    want = names().index(source.name) + (0 if below else 1)
    for _ in range(len(gp.layers)):
        here = names().index(layer.name)
        if here == want or (below and here == names().index(source.name) - 1):
            break
        gp.layers.move(layer, 'DOWN' if here > want else 'UP')
    return layer


def _stroke_material(ob, layer):
    f = layer.current_frame()
    if f and len(f.drawing.strokes):
        i = f.drawing.strokes[0].material_index
        if i < len(ob.material_slots):
            return ob.material_slots[i].material
    return None


def _darkest_material(ob):
    best, best_lum = None, 9
    for slot in ob.material_slots:
        m = slot.material
        if m and m.grease_pencil:
            r, g, b, _ = m.grease_pencil.fill_color
            lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
            if lum < best_lum:
                best, best_lum = m, lum
    return best


class NIRIK_OT_grow_layer(bpy.types.Operator):
    """Make a generated layer under the active layer: its shapes grown by their points' thickness (an outline)"""
    bl_idname = 'nirik.grow_layer'
    bl_label = 'Grow active layer'
    bl_options = {'REGISTER', 'UNDO'}
    weight: FloatProperty(default=1.0)
    inside: BoolProperty(default=False)

    @classmethod
    def poll(cls, context):
        ob = _gp(context)
        return ob is not None and ob.data.layers.active is not None

    def execute(self, context):
        ob = _gp(context)
        src = ob.data.layers.active
        copy = self.weight == 0
        # outline: grown, drawn under the source. inside: the source is the silhouette,
        # the generated fill is shrunk and drawn on top (pick its colour in the panel)
        name = src.name + (' copy' if copy else ' fill' if self.inside else ' outline')
        layer = _new_layer_next_to(ob.data, src, name, below=not (copy or self.inside))
        gen = ob.nirik_generators.add()
        gen.target = layer.name
        gen.sources.add().layer = src.name
        gen.weight = self.weight
        gen.inside = self.inside
        gen.material = _stroke_material(ob, src) if copy or self.inside else _darkest_material(ob)
        generate.regenerate(ob, context.scene.frame_current, force=True)
        return {'FINISHED'}


class NIRIK_OT_generator_edit(bpy.types.Operator):
    """Add or remove a source, or remove a generator (its layer stays, as ordinary drawing)"""
    bl_idname = 'nirik.generator_edit'
    bl_label = 'Edit generator'
    bl_options = {'REGISTER', 'UNDO'}
    action: bpy.props.EnumProperty(items=[('ADD_SOURCE', 'Add source', ''), ('REMOVE_SOURCE', 'Remove source', ''),
                                          ('REMOVE', 'Remove generator', '')])
    index: IntProperty()
    source: IntProperty()

    def execute(self, context):
        ob = _gp(context)
        gens = ob.nirik_generators
        if self.action == 'ADD_SOURCE':
            active = ob.data.layers.active
            gens[self.index].sources.add().layer = active.name if active else ''
        elif self.action == 'REMOVE_SOURCE':
            gens[self.index].sources.remove(self.source)
        else:
            gens.remove(self.index)
        generate.forget(ob.name)
        live.mark_dirty(ob)
        return {'FINISHED'}


class NIRIK_OT_set_thickness(bpy.types.Operator):
    """Set the thickness of the active layer's points: the selected ones, or all if none are selected"""
    bl_idname = 'nirik.set_thickness'
    bl_label = 'Set thickness'
    bl_options = {'REGISTER', 'UNDO'}
    thickness: FloatProperty(name='Thickness', default=0.003, min=0.0, subtype='DISTANCE', precision=4)

    @classmethod
    def poll(cls, context):
        ob = _gp(context)
        return ob is not None and ob.data.layers.active is not None

    def execute(self, context):
        ob = _gp(context)
        f = ob.data.layers.active.current_frame()
        if f is None:
            return {'CANCELLED'}
        points = [p for s in f.drawing.strokes for p in s.points]
        chosen = [p for p in points if p.select] or points
        for p in chosen:
            p.radius = self.thickness
        f.drawing.tag_positions_changed()
        live.mark_dirty(ob)
        return {'FINISHED'}

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)


class NIRIK_OT_regenerate(bpy.types.Operator):
    """Rebuild every generated layer of the active object now"""
    bl_idname = 'nirik.regenerate'
    bl_label = 'Rebuild now'

    def execute(self, context):
        ob = _gp(context)
        n = generate.regenerate(ob, context.scene.frame_current, force=True)
        self.report({'INFO'}, f'Rebuilt {n} layer(s)')
        return {'FINISHED'}


class NIRIK_PT_generated(bpy.types.Panel):
    bl_label = 'Generated layers'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Nirik'

    @classmethod
    def poll(cls, context):
        return _gp(context) is not None

    def draw(self, context):
        ob = _gp(context)
        gp = ob.data
        col = self.layout.column(align=True)
        row = col.row(align=True)
        row.operator('nirik.grow_layer', text='Outline', icon='MOD_SKIN').weight = 1.0
        row.operator('nirik.grow_layer', text='Inside', icon='FULLSCREEN_EXIT').inside = True
        row.operator('nirik.grow_layer', text='Copy', icon='DUPLICATE').weight = 0.0
        col.operator('nirik.set_thickness', icon='MOD_THICKNESS')
        for i, gen in enumerate(ob.nirik_generators):
            box = self.layout.box()
            head = box.row(align=True)
            head.prop(gen, 'enabled', text='')
            head.prop_search(gen, 'target', gp, 'layers', text='')
            rm = head.operator('nirik.generator_edit', text='', icon='X', emboss=False)
            rm.action, rm.index = 'REMOVE', i
            for k, src in enumerate(gen.sources):
                r = box.row(align=True)
                r.label(text='from' if k == 0 else '', icon='FORWARD' if k == 0 else 'BLANK1')
                r.prop_search(src, 'layer', gp, 'layers', text='')
                op = r.operator('nirik.generator_edit', text='', icon='REMOVE', emboss=False)
                op.action, op.index, op.source = 'REMOVE_SOURCE', i, k
            add = box.operator('nirik.generator_edit', text='Add active layer as source', icon='ADD', emboss=False)
            add.action, add.index = 'ADD_SOURCE', i
            r = box.row(align=True)
            r.prop(gen, 'own_width', text='', icon='LOCKED' if gen.own_width else 'UNLOCKED')
            if gen.own_width:
                r.prop(gen, 'width')
            else:
                r.prop(gen, 'weight', text='Weight (0 = copy)')
            r.prop(gen, 'inside', text='', icon='FULLSCREEN_EXIT' if gen.inside else 'FULLSCREEN_ENTER')
            box.prop_search(gen, 'material', gp, 'materials', text='')
        if len(ob.nirik_generators):
            self.layout.operator('nirik.regenerate', icon='FILE_REFRESH')
            self.layout.prop(context.window_manager, 'nirik_show_trace', icon='HIDE_OFF')


CLASSES = (NIRIK_OT_grow_layer, NIRIK_OT_generator_edit, NIRIK_OT_set_thickness, NIRIK_OT_regenerate,
           NIRIK_PT_generated)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
