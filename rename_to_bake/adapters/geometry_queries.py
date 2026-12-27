"""BVH / ray / nearest queries in world space (bpy + mathutils).

Uniform, orientation-preserving transforms use Blender's local BVH.
Nonuniform scale, shear and reflection use a world-space BVH. Batch the
transforms while yielding between bounded query blocks.
"""

from __future__ import annotations

import math
import zlib
from typing import Dict, Generator, List, Tuple

import bpy
import numpy as np
from mathutils.bvhtree import BVHTree

from ..core.models import Candidate, ObjectSnapshot
from ..core.sampling import sample_mesh_triangles
from ..core.scoring import (
    bbox_containment_score,
    combine_ray_hits,
    coverage_fraction,
    distance_score,
    normal_alignment,
    passes_coarse_gate,
    score_pair,
    signed_normal_alignment,
)


def _seed_for(name: str, seed: int) -> int:
    return (int(seed) ^ zlib.crc32(name.encode("utf-8"))) & 0xFFFFFFFF


class QueryCache:
    """Per-cluster cache of BVHs and world-space samples."""

    def __init__(self, depsgraph):
        self.depsgraph = depsgraph
        self.world = set()
        self._bvh: Dict[str, BVHTree] = {}
        self._samples: Dict[Tuple[str, int, int], Tuple[np.ndarray, np.ndarray]] = {}

    def get_bvh(self, name: str) -> BVHTree | None:
        if name in self._bvh:
            return self._bvh[name]
        obj = bpy.data.objects.get(name)
        if obj is None:
            return None
        bvh = self._build_bvh(obj)
        self._bvh[name] = bvh
        return bvh

    def _build_bvh(self, obj) -> BVHTree | None:
        """Use a local BVH for similarity transforms with positive determinant.

        Otherwise transform the evaluated mesh first to preserve distances
        and winding. Fall back to mesh arrays if FromObject is unavailable.
        """
        matrix = obj.evaluated_get(self.depsgraph).matrix_world
        linear = np.array(matrix)[:3, :3]
        gram = linear.T @ linear
        world = np.linalg.det(linear) < 0 or not np.allclose(gram, np.eye(3)*gram[0,0], rtol=0., atol=gram[0,0]*5e-7)
        if not world:
            try:
                return BVHTree.FromObject(obj, self.depsgraph)
            except (TypeError, RuntimeError):
                pass

        ev = obj.evaluated_get(self.depsgraph)
        mesh = ev.to_mesh()
        try:
            vcount = len(mesh.vertices)
            if hasattr(mesh, "calc_loop_triangles"):
                mesh.calc_loop_triangles()
            tcount = len(mesh.loop_triangles)
            if vcount == 0 or tcount == 0:
                return None
            co = np.empty(vcount * 3, dtype=np.float32)
            mesh.vertices.foreach_get("co", co)
            tri = np.empty(tcount * 3, dtype=np.int32)
            mesh.loop_triangles.foreach_get("vertices", tri)
            if world:
                self.world.add(obj.name)
                co = co.reshape(-1, 3) @ linear.T + np.array(matrix)[:3, 3]
            return BVHTree.FromPolygons(
                co.reshape(-1, 3).tolist(),
                tri.reshape(-1, 3).tolist(),
                all_triangles=True,
            )
        finally:
            ev.to_mesh_clear()

    def get_samples(self, name: str, count: int, seed: int):
        key = (name, count, seed)
        if key in self._samples:
            return self._samples[key]
        obj = bpy.data.objects.get(name)
        if obj is None:
            return np.zeros((0, 3)), np.zeros((0, 3))

        ev = obj.evaluated_get(self.depsgraph)
        mesh = ev.to_mesh()
        try:
            vcount = len(mesh.vertices)
            if hasattr(mesh, "calc_loop_triangles"):
                mesh.calc_loop_triangles()
            tcount = len(mesh.loop_triangles)
            if vcount == 0 or tcount == 0:
                return np.zeros((0, 3)), np.zeros((0, 3))

            co = np.empty(vcount * 3, dtype=np.float32)  # Blender coordinates, promoted by mw
            mesh.vertices.foreach_get("co", co)
            co = co.reshape(-1, 3)
            tri = np.empty(tcount * 3, dtype=np.int32)
            mesh.loop_triangles.foreach_get("vertices", tri)
            tri = tri.reshape(-1, 3)[:, :3]

            mw = np.array(ev.matrix_world, dtype=np.float64)
            points, point_normals, _idx = sample_mesh_triangles(
                co, tri, mw, int(count), seed
            )
            self._samples[key] = (points, point_normals)
            return points, point_normals
        finally:
            ev.to_mesh_clear()

    def free_cluster(self):
        for bvh in self._bvh.values():
            try:
                bvh.free()
            except Exception:  # noqa: BLE001
                pass
        self._bvh.clear()
        self._samples.clear()
        self.world.clear()


def _local_queries(obj, cache, points, normals):
    """Transform a complete batch. Local BVHs are restricted to similarities."""
    if obj.name in cache.world:
        return points, normals, 1.0
    mw = np.asarray(obj.evaluated_get(cache.depsgraph).matrix_world, dtype=np.float64)
    linear = mw[:3, :3]
    scale = float(np.linalg.norm(linear[:, 0]))
    # Remove translation before the inverse transform to avoid cancellation.
    rot = linear / scale
    local = ((points - mw[:3, 3]) @ rot) / scale
    return local, normals @ rot, scale


def nearest_iter(cache, target_name, points, normals, tol, block=256):
    """Return distances in world units and aligned normal dots."""
    bvh = cache.get_bvh(target_name)
    obj = bpy.data.objects.get(target_name)
    n = 0 if points is None else len(points)
    if bvh is None or obj is None or not n:
        return np.zeros(0), np.zeros(0)
    local, dirs, scale = _local_queries(obj, cache, points, normals)
    nearest = bvh.find_nearest
    dists = np.empty(n, dtype=np.float64)
    dots = np.empty(n, dtype=np.float64)
    block = max(1, int(block))
    for start in range(0, n, block):
        end = min(n, start + block)
        queries = zip(local[start:end].tolist(), dirs[start:end].tolist())
        for i, (p, normal) in enumerate(queries, start):
            _, face_normal, _, distance = nearest(p)
            dists[i] = distance if distance is not None else math.inf
            dots[i] = face_normal.dot(normal) if face_normal is not None else 0.0
        yield end / n
    return dists * scale, dots


def ray_iter(cache, target_name, origins, normals, max_dist, block=256, *, union_only=False):
    """Test two directions. Coverage callers only need one hit per sample."""
    bvh = cache.get_bvh(target_name)
    obj = bpy.data.objects.get(target_name)
    n = 0 if origins is None else len(origins)
    if bvh is None or obj is None or not n:
        return np.zeros(0, dtype=bool), np.zeros(0, dtype=bool)
    local, dirs, scale = _local_queries(obj, cache, origins, normals)
    limit = max_dist / scale
    # Round out the float32 BVH bound and check the exact requested limit below.
    bound = max(1e-12, limit * 1.000001)
    cast = bvh.ray_cast
    plus = np.zeros(n, dtype=bool)
    minus = np.zeros(n, dtype=bool)
    block = max(1, int(block))
    for start in range(0, n, block):
        end = min(n, start + block)
        queries = zip(local[start:end].tolist(), dirs[start:end].tolist())
        for i, (p, direction) in enumerate(queries, start):
            dist = cast(p, direction, bound)[3]
            if dist is not None and dist <= limit:
                plus[i] = True
                if union_only:
                    continue
            x, y, z = direction
            dist = cast(p, (-x, -y, -z), bound)[3]
            if dist is not None and dist <= limit:
                minus[i] = True
        yield end / n
    return plus, minus


def score_candidate_iter(
    cache: QueryCache,
    low: str,
    high: str,
    snapshots: Dict[str, ObjectSnapshot],
    *,
    mode: str,
    tol_frac: float,
    coarse_samples: int,
    fine_samples: int,
    seed: int,
    max_ray_dist: float,
    block: int = 150,
) -> Generator[float, None, Candidate | None]:
    """Score one (Low, High) pair. Yields progress, returns Candidate or None."""
    low_snap = snapshots.get(low)
    high_snap = snapshots.get(high)
    if low_snap is None or high_snap is None:
        return None

    tol = max(tol_frac * low_snap.diagonal, 1e-6)
    high_seed = _seed_for(high, seed)
    low_seed = _seed_for(low, seed)

    high_pts, high_normals = cache.get_samples(high, fine_samples, high_seed)
    if len(high_pts) == 0:
        return None

    # Coarse gate on a deterministic subset of the fine samples.
    step = max(1, len(high_pts) // max(1, coarse_samples))
    coarse_pts = high_pts[::step]
    coarse_normals = high_normals[::step]

    stats = yield from nearest_iter(
        cache, low, coarse_pts, coarse_normals, tol, block=block
    )
    coarse_dists, _coarse_dots = stats
    cov_coarse = coverage_fraction(coarse_dists, tol)
    if not passes_coarse_gate(cov_coarse):
        return None

    # Fine pass: High samples -> nearest on Low.
    # Reuse all coarse queries and query only the remaining points.
    keep = np.ones(len(high_pts), dtype=bool)
    keep[::step] = False
    dists = np.empty(len(keep))
    dots = np.empty_like(dists)
    dists[~keep], dots[~keep] = coarse_dists, _coarse_dots
    if keep.any():
        dists[keep], dots[keep] = yield from nearest_iter(
            cache, low, high_pts[keep], high_normals[keep], tol, block=block)
    cov_high = coverage_fraction(dists, tol)
    align = normal_alignment(dots)
    signed_align = signed_normal_alignment(dots)
    dist = distance_score(dists, tol)
    bbox = bbox_containment_score(
        high_snap.bbox_min,
        high_snap.bbox_max,
        low_snap.bbox_min,
        low_snap.bbox_max,
    )

    cov_low = 0.0
    if mode == "11":
        low_pts, low_normals = cache.get_samples(low, fine_samples, low_seed)
        if len(low_pts):
            plus, minus = yield from ray_iter(
                cache, high, low_pts, low_normals, max_ray_dist, block=block, union_only=True
            )
            cov_low = combine_ray_hits(plus, minus)

    score = score_pair(
        cov_high=cov_high,
        cov_low=cov_low,
        norm_align=align,
        dist=dist,
        bbox=bbox,
        mode="1:1" if mode == "11" else "1N",
    )
    return Candidate(
        low=low,
        high=high,
        score=score,
        cov_high=cov_high,
        cov_low=cov_low,
        norm_align=align,
        norm_signed=signed_align,
        dist=dist,
        bbox=bbox,
    )


def low_union_coverage_iter(
    cache: QueryCache,
    low: str,
    highs: List[str],
    snapshots: Dict[str, ObjectSnapshot],
    *,
    fine_samples: int,
    seed: int,
    max_ray_dist: float,
    block: int = 150,
) -> Generator[float, None, float]:
    """Combined coverage of all assigned Highs over the Low (warning only)."""
    low_snap = snapshots.get(low)
    if low_snap is None or not highs:
        return 0.0
    low_pts, low_normals = cache.get_samples(low, fine_samples, _seed_for(low, seed))
    if len(low_pts) == 0:
        return 0.0

    covered = np.zeros(len(low_pts), dtype=bool)
    for high in highs:
        pending = ~covered
        if not pending.any():
            break
        plus, minus = yield from ray_iter(
            cache, high, low_pts[pending], low_normals[pending], max_ray_dist,
            block=block, union_only=True
        )
        covered[pending] |= np.asarray(plus, dtype=bool) | np.asarray(minus, dtype=bool)
    return float(np.count_nonzero(covered) / len(covered))
