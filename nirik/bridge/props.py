"""What a generator remembers, stored on the Grease Pencil object (saved in the .blend, undoable)."""
import bpy
from bpy.props import BoolProperty, CollectionProperty, FloatProperty, PointerProperty, StringProperty

from . import live


def _changed(self, context):
    live.mark_dirty(self.id_data)


class NIRIK_Source(bpy.types.PropertyGroup):
    layer: StringProperty(name='Source', description='Layer whose shapes are grown', update=_changed)


class NIRIK_Generator(bpy.types.PropertyGroup):
    target: StringProperty(name='Layer', description='The generated layer: rewritten automatically, never edit it by hand',
                           update=_changed)
    sources: CollectionProperty(type=NIRIK_Source)
    enabled: BoolProperty(name='On', default=True, update=_changed)
    weight: FloatProperty(name='Weight', default=1.0, min=0.0, soft_max=4.0, step=10,
                          description="Grow by each point's thickness times this. 0: an exact copy",
                          update=_changed)
    own_width: BoolProperty(name='Own width', default=False,
                            description="Ignore the points' thickness and grow by one width everywhere",
                            update=_changed)
    width: FloatProperty(name='Width', default=0.003, min=0.0, soft_max=0.05, step=0.01, precision=4,
                         subtype='DISTANCE', update=_changed)
    inside: BoolProperty(name='Inside', default=False,
                         description="Shrink inward instead of growing outward: draw the silhouette "
                                     "with the outline colour and this layer becomes the fill, on top. "
                                     "Tips stay exactly as drawn",
                         update=_changed)
    material: PointerProperty(name='Color', type=bpy.types.Material,
                              description='Material the generated shapes are drawn with', update=_changed)


CLASSES = (NIRIK_Source, NIRIK_Generator)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    bpy.types.Object.nirik_generators = CollectionProperty(type=NIRIK_Generator)


def unregister():
    del bpy.types.Object.nirik_generators
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
