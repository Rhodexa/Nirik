"""Nirik, third start: generated layers for Grease Pencil (first piece).

Blender-only imports happen inside register(), so nirik.core can be
imported and tested without Blender.
"""


def register():
    from .bridge import props, live, trace_view
    from .ui import panel
    props.register()
    trace_view.register()
    panel.register()
    live.register()


def unregister():
    from .bridge import props, live, trace_view
    from .ui import panel
    live.unregister()
    panel.unregister()
    trace_view.unregister()
    props.unregister()
