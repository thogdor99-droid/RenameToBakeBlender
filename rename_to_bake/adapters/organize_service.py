"""Organize Lowpoly and Highpoly objects into dedicated scene collections."""

from __future__ import annotations

import bpy


def _scene_collections(root):
    cols = [root]
    stack = list(root.children)
    seen = {root}
    while stack:
        col = stack.pop()
        if col in seen:
            continue
        seen.add(col)
        cols.append(col)
        stack.extend(col.children)
    return cols


def ensure_collection(scene, name: str):
    col = bpy.data.collections.get(name)
    if col is None:
        col = bpy.data.collections.new(name)
    existing = set(_scene_collections(scene.collection))
    if col not in existing:
        scene.collection.children.link(col)
    return col


def _move_objects(scene, objects, target_col):
    all_cols = _scene_collections(scene.collection)
    moved = 0
    for obj in objects:
        if obj is None or obj.library is not None or obj.override_library is not None:
            continue
        if obj.name not in target_col.objects:
            target_col.objects.link(obj)
        for col in all_cols:
            if col != target_col and obj.name in col.objects:
                col.objects.unlink(obj)
        moved += 1
    return moved


def organize_pairs(context, low_objs, high_objs, low_name: str, high_name: str):
    """Move ``low_objs`` and ``high_objs`` into separate collections in the active scene."""
    low_label = (low_name or "").strip() or "Bake_Low"
    high_label = (high_name or "").strip() or "Bake_High"
    if low_label.casefold() == high_label.casefold():
        raise ValueError("Use distinct Low and High collection names")
    if not low_objs and not high_objs:
        raise ValueError("No Low or High objects found to organize")

    scene = context.scene
    moved_low = 0
    moved_high = 0
    if low_objs:
        low_col = ensure_collection(scene, low_label)
        moved_low = _move_objects(scene, low_objs, low_col)
    if high_objs:
        high_col = ensure_collection(scene, high_label)
        moved_high = _move_objects(scene, high_objs, high_col)
    return moved_low, moved_high
