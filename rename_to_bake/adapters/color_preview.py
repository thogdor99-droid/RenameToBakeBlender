"""Non-destructive 3D Viewport object-color preview for bake groups."""

from __future__ import annotations

import colorsys
import json
from typing import Dict

import bpy

UNMATCHED_COLOR = (0.95, 0.16, 0.16, 1.0)
SKIPPED_COLOR = (0.40, 0.42, 0.46, 1.0)

# Maps SpaceView3D.as_pointer() -> original shading.color_type
_shading_backup: Dict[int, str] = {}


def _group_color(gid: int):
    # Map golden-angle hues into [0.09, 0.90] so group colors never blend into
    # the crimson Unmatched warning hue near 0.0 / 1.0.
    frac = (int(gid) * 0.61803398875) % 1.0
    hue = 0.09 + frac * 0.81
    r, g, b = colorsys.hsv_to_rgb(hue, 0.72, 0.90)
    return (r, g, b, 1.0)


def _iter_view3d_spaces():
    wm = getattr(bpy.context, "window_manager", None)
    if wm is None:
        return
    for win in wm.windows:
        screen = getattr(win, "screen", None)
        if screen is None:
            continue
        for area in screen.areas:
            if area.type == "VIEW_3D":
                space = area.spaces.active
                if space is not None and getattr(space, "shading", None) is not None:
                    yield area, space


def _set_viewport_object_color():
    for area, space in _iter_view3d_spaces():
        ptr = space.as_pointer()
        if ptr not in _shading_backup:
            _shading_backup[ptr] = space.shading.color_type
        space.shading.color_type = "OBJECT"
        area.tag_redraw()


def _restore_viewport_shading():
    if not _shading_backup:
        return
    for area, space in _iter_view3d_spaces():
        ptr = space.as_pointer()
        orig = _shading_backup.pop(ptr, None)
        if orig is not None:
            try:
                space.shading.color_type = orig
            except (TypeError, ValueError, RuntimeError):
                pass
            area.tag_redraw()
    _shading_backup.clear()


def _load_backup(s) -> dict:
    try:
        data = json.loads(s.color_preview_backup) if s.color_preview_backup else {}
        return data if isinstance(data, dict) else {}
    except (TypeError, ValueError):
        return {}


def apply_colors(s):
    """Paint all preview items according to their current group & approval state."""
    if not s.color_preview_active:
        return
    backup = _load_backup(s)
    changed_backup = False
    for item in s.items:
        obj = item.target
        if obj is None or obj.library is not None:
            continue
        if obj.name not in backup:
            backup[obj.name] = [float(c) for c in obj.color]
            changed_backup = True
        if not item.low_name or item.status == "Unmatched":
            obj.color = UNMATCHED_COLOR
        elif not item.checked:
            obj.color = SKIPPED_COLOR
        else:
            obj.color = _group_color(item.group)
    if changed_backup:
        s.color_preview_backup = json.dumps(backup, separators=(",", ":"))


def enable(s):
    """Activate group color preview and back up original object colors & shading."""
    if not s.analysis_valid or not s.items:
        raise ValueError("Analyze first to preview group colors")
    backup = _load_backup(s)
    for item in s.items:
        obj = item.target
        if obj is None or obj.library is not None:
            continue
        if obj.name not in backup:
            backup[obj.name] = [float(c) for c in obj.color]
    s.color_preview_backup = json.dumps(backup, separators=(",", ":"))
    s.color_preview_active = True
    _set_viewport_object_color()
    apply_colors(s)


def disable(s):
    """Restore backed-up object colors and viewport shading cleanly."""
    backup = _load_backup(s)
    for name, rgba in backup.items():
        obj = bpy.data.objects.get(name)
        if obj is not None and obj.library is None and isinstance(rgba, list) and len(rgba) == 4:
            obj.color = tuple(float(c) for c in rgba)
    s.color_preview_backup = ""
    s.color_preview_active = False
    _restore_viewport_shading()


def restore_all():
    """Restore color preview across all scenes (called on unregister / file unload)."""
    try:
        scenes = list(bpy.data.scenes)
    except AttributeError:
        scenes = []
    for scene in scenes:
        s = getattr(scene, "rtb_settings", None)
        if s is not None and (s.color_preview_active or s.color_preview_backup):
            disable(s)
    _restore_viewport_shading()
