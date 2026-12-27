"""Scene scanning + geometry snapshot (bpy/mathutils only).

Snapshots are taken once per object and every ``to_mesh()`` is released in a
``finally`` block. Nothing here mutates the scene.
"""

from __future__ import annotations

import bpy
import hashlib
import numpy as np

from ..core.models import ObjectSnapshot
from ..core.naming import derive_base_name
from ..core.sampling import chunked_mesh_stats


def collection_meshes(context, s, role):
    """Visit each collection and mesh once per role, including overlapping trees."""
    primary, extra = s.source_slots(role)
    roots = [getattr(s, primary)] + [slot.collection for slot in extra]
    label = "source" if role == 'MIXED' else role.title()
    for index, root in enumerate(roots, 1):
        if root is None:
            raise ValueError(f"Choose a {label} collection in row {index} or remove the empty row.")

    visited, meshes = set(), set()
    while roots:
        col = roots.pop()
        if col in visited:
            continue
        visited.add(col)
        if s.include_children:
            roots.extend(col.children)
        for obj in col.objects:
            if obj.type == 'MESH' and obj.data is not None:
                meshes.add(obj)
    if not s.include_hidden:
        meshes = {o for o in meshes if o.visible_get(view_layer=context.view_layer)}
    return sorted(meshes, key=lambda o: o.name)


def snapshot_object(obj, depsgraph) -> ObjectSnapshot | None:
    """Snapshot one object's evaluated mesh. Returns ``None`` for empty meshes."""
    ev = obj.evaluated_get(depsgraph)
    if ev is None:
        return None
    mesh = ev.to_mesh()
    if mesh is None:
        return None

    try:
        vcount = len(mesh.vertices)
        if hasattr(mesh, "calc_loop_triangles"):
            mesh.calc_loop_triangles()
        tcount = len(mesh.loop_triangles)

        mw = np.array(ev.matrix_world, dtype=np.float64)
        linear = mw[:3, :3]
        det = float(np.linalg.det(linear))
        has_negative_scale = det < 0.0
        col_norms = np.linalg.norm(linear, axis=0)
        mean_scale = float(col_norms.mean())
        has_nonuniform_scale = bool(
            mean_scale > 1e-12
            and float(np.max(np.abs(col_norms - mean_scale))) / mean_scale > 5e-3
        )
        uv_layers = mesh.uv_layers
        uv_count = len(uv_layers)
        active_uv = uv_layers.active.name if uv_layers.active else ""
        shared_users = int(obj.data.users) if obj.data is not None else 1

        if vcount == 0 or tcount == 0:
            return ObjectSnapshot(
                name=obj.name,
                vcount=vcount,
                tcount=0,
                world_area=0.0,
                bbox_min=np.zeros(3),
                bbox_max=np.zeros(3),
                matrix_world=mw,
                diagonal=0.0,
                density=0.0,
                has_uv=uv_count > 0,
                uv_count=uv_count,
                active_uv=active_uv,
                has_negative_scale=has_negative_scale,
                has_nonuniform_scale=has_nonuniform_scale,
                shared_users=shared_users,
                base_name=derive_base_name(obj.name),
            )

        co = np.empty(vcount * 3, dtype=np.float32)  # Blender coordinates, promoted by mw
        mesh.vertices.foreach_get("co", co)
        co = co.reshape(-1, 3)

        tri = np.empty(tcount * 3, dtype=np.int32)
        mesh.loop_triangles.foreach_get("vertices", tri)
        tri = tri.reshape(-1, 3)[:, :3]

        digest = hashlib.blake2b(digest_size=16)
        digest.update(co)
        digest.update(tri)
        world_area, bbox_min, bbox_max = chunked_mesh_stats(co, tri, mw)
        diagonal = float(np.linalg.norm(bbox_max - bbox_min))
        density = float(tcount) / max(world_area, 1e-12)

        return ObjectSnapshot(
            name=obj.name,
            vcount=vcount,
            tcount=tcount,
            world_area=world_area,
            bbox_min=bbox_min,
            bbox_max=bbox_max,
            matrix_world=mw,
            diagonal=diagonal,
            density=density,
            signature=digest.hexdigest(),
            has_uv=uv_count > 0,
            uv_count=uv_count,
            active_uv=active_uv,
            has_negative_scale=has_negative_scale,
            has_nonuniform_scale=has_nonuniform_scale,
            shared_users=shared_users,
            base_name=derive_base_name(obj.name),
        )
    finally:
        ev.to_mesh_clear()


def scope_objects(context, s, frozen=None, *, mode=None):
    mode = mode or s.source_mode
    scene_objects = set(context.scene.objects)

    def collect(role):
        objects = collection_meshes(context, s, role)
        for obj in objects:
            if obj not in scene_objects:
                raise ValueError(f"{obj.name} is outside the active scene. Check the source collection.")
        return objects

    if mode == 'SELECTION':
        objs = frozen if frozen is not None else context.selected_objects
        return {o: "" for o in objs if o and o.type == 'MESH' and o in scene_objects}
    if mode == 'SPLIT':
        scope = {o: 'LOW' for o in collect('LOW')}
        for o in collect('HIGH'):
            scope[o] = 'BOTH' if o in scope else 'HIGH'
        return scope
    return {o: "" for o in collect('MIXED')}
