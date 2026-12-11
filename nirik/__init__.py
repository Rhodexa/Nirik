"""Nirik, third start: generated layers for Grease Pencil (first piece).

Blender-only imports happen inside register(), so nirik.core can be
imported and tested without Blender.
"""


def register():
    from .bridge import props, live
    from .ui import panel
    props.register()
    panel.register()
    live.register()


def unregister():
    from .bridge import props, live
    from .ui import panel
    live.unregister()
    panel.unregister()
    props.unregister()
