"""Rename to Bake — Blender 5.x Extension.

Registers the scene properties, operators and the N-panel. All ``bpy`` imports
are deferred into :func:`register` so the pure ``core`` package can be imported
by plain-Python tests.
"""

__all__ = ["register", "unregister"]


def register():
    import bpy  # noqa: F401

    from . import properties, preferences, operators, panel

    properties.register()
    preferences.register()  # before panel: the panel reads the preferences
    operators.register()
    panel.register()


def unregister():
    from . import properties, preferences, operators, panel

    panel.unregister()
    operators.unregister()
    preferences.unregister()
    properties.unregister()
