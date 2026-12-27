"""Area-weighted stratified sampling on triangles (pure NumPy).

All inputs are world-space triangle arrays with shape ``(T, 3, 3)``:
``tris[i] = [a, b, c]`` for triangle ``i``. The sampler is deterministic for a
given ``seed`` so Analyze is reproducible.
"""

from __future__ import annotations

from typing import Tuple

import numpy as np


def triangle_world_data(verts, tris, matrix_world) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Build world-space triangles, normals and areas from local data.

    Parameters
    ----------
    verts : (V, 3) array
        Local vertex coordinates.
    tris : (T, 3) int array
        Triangle vertex indices.
    matrix_world : (4, 4) array
        Object world matrix.

    Returns
    -------
    world_tris : (T, 3, 3) float64
    normals : (T, 3) float64  (unit)
    areas : (T,) float64
    """
    verts = np.asarray(verts, dtype=np.float64)
    tris = np.asarray(tris, dtype=np.int64)
    mw = np.asarray(matrix_world, dtype=np.float64)
    if verts.size == 0 or tris.size == 0:
        return (
            np.zeros((0, 3, 3), dtype=np.float64),
            np.zeros((0, 3), dtype=np.float64),
            np.zeros((0,), dtype=np.float64),
        )

    world_verts = verts @ mw[:3, :3].T + mw[:3, 3]
    world_tris = world_verts[tris]  # (T, 3, 3)

    edge1 = world_tris[:, 1] - world_tris[:, 0]
    edge2 = world_tris[:, 2] - world_tris[:, 0]
    cross = np.cross(edge1, edge2)
    areas = 0.5 * np.linalg.norm(cross, axis=1)

    normals = np.zeros_like(cross)
    valid = areas > 1e-20
    normals[valid] = cross[valid] / (2.0 * areas[valid, None])
    return world_tris, normals, areas


def sample_triangles(
    world_tris: np.ndarray,
    n_samples: int,
    seed: int,
    *,
    normals: np.ndarray | None = None,
    areas=None,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Stratified area-weighted samples over ``world_tris``.

    Returns ``(points, point_normals, tri_indices)``.

    Stratification: the cumulative area in ``[0, 1)`` is divided into
    ``n_samples`` equal strata and one uniform sample is drawn per stratum,
    then mapped back to a triangle. This gives good spatial coverage with far
    fewer samples than pure random sampling.
    """
    if n_samples <= 0 or len(world_tris) == 0:
        return (
            np.zeros((0, 3), dtype=np.float64),
            np.zeros((0, 3), dtype=np.float64),
            np.zeros((0,), dtype=np.int64),
        )

    world_tris = np.asarray(world_tris, dtype=np.float64)
    if normals is None or areas is None:
        edge1 = world_tris[:, 1] - world_tris[:, 0]
        edge2 = world_tris[:, 2] - world_tris[:, 0]
        cross = np.cross(edge1, edge2)
        areas = 0.5 * np.linalg.norm(cross, axis=1)
    total = float(areas.sum())
    if total <= 1e-20:
        return (
            np.zeros((0, 3), dtype=np.float64),
            np.zeros((0, 3), dtype=np.float64),
            np.zeros((0,), dtype=np.int64),
        )

    if normals is None:
        normals = np.zeros_like(cross)
        valid = areas > 1e-20
        normals[valid] = cross[valid] / (2.0 * areas[valid, None])

    rng = np.random.default_rng(int(seed) & 0xFFFFFFFF)

    cdf = np.cumsum(areas)
    cdf /= cdf[-1]

    strata = np.linspace(0.0, 1.0, n_samples + 1)
    u = strata[:-1] + rng.random(n_samples) * (strata[1:] - strata[:-1])
    tri_idx = np.searchsorted(cdf, u, side="right")
    tri_idx = np.clip(tri_idx, 0, len(cdf) - 1)

    # Uniform barycentric coordinates on the sampled triangle.
    r1 = rng.random(n_samples)
    r2 = rng.random(n_samples)
    sqrt_r1 = np.sqrt(r1)
    w0 = 1.0 - sqrt_r1
    w1 = sqrt_r1 * (1.0 - r2)
    w2 = sqrt_r1 * r2

    tri = world_tris[tri_idx]
    points = tri[:, 0] * w0[:, None] + tri[:, 1] * w1[:, None] + tri[:, 2] * w2[:, None]
    point_normals = normals[tri_idx]
    return points, point_normals, tri_idx


def _is_similarity(linear: np.ndarray) -> Tuple[bool, float]:
    """Return ``(is_similarity, uniform_scale)`` for a 3x3 linear matrix."""
    gram = linear.T @ linear
    s2 = float(gram[0, 0])
    if s2 <= 0.0:
        return False, 0.0
    ok = bool(np.allclose(gram, np.eye(3) * s2, rtol=0.0, atol=s2 * 5e-7))
    return ok, s2


def chunked_mesh_stats(
    verts: np.ndarray,
    tris: np.ndarray,
    matrix_world: np.ndarray,
    chunk_size: int = 200_000,
) -> Tuple[float, np.ndarray, np.ndarray]:
    """Compute ``(world_area, bbox_min, bbox_max)`` with bounded peak RAM."""
    mw = np.asarray(matrix_world, dtype=np.float64)
    linear = mw[:3, :3]
    linear_t = linear.T
    trans = mw[:3, 3]

    n_verts = len(verts)
    if n_verts == 0:
        return 0.0, np.zeros(3, dtype=np.float64), np.zeros(3, dtype=np.float64)

    bbox_min = np.full(3, np.inf, dtype=np.float64)
    bbox_max = np.full(3, -np.inf, dtype=np.float64)
    for start in range(0, n_verts, chunk_size):
        chunk = np.asarray(verts[start : start + chunk_size], dtype=np.float64)
        world_chunk = chunk @ linear_t + trans
        bbox_min = np.minimum(bbox_min, world_chunk.min(axis=0))
        bbox_max = np.maximum(bbox_max, world_chunk.max(axis=0))

    n_tris = len(tris)
    if n_tris == 0:
        return 0.0, bbox_min, bbox_max

    is_sim, scale2 = _is_similarity(linear)
    area_sum = 0.0
    for start in range(0, n_tris, chunk_size):
        t = tris[start : start + chunk_size]
        v0 = np.asarray(verts[t[:, 0]], dtype=np.float64)
        v1 = np.asarray(verts[t[:, 1]], dtype=np.float64)
        v2 = np.asarray(verts[t[:, 2]], dtype=np.float64)
        e1 = v1 - v0
        e2 = v2 - v0
        if not is_sim:
            e1 = e1 @ linear_t
            e2 = e2 @ linear_t
        area_sum += float(np.linalg.norm(np.cross(e1, e2), axis=1).sum())

    world_area = 0.5 * (scale2 * area_sum if is_sim else area_sum)
    return world_area, bbox_min, bbox_max


def sample_mesh_triangles(
    verts: np.ndarray,
    tris: np.ndarray,
    matrix_world: np.ndarray,
    n_samples: int,
    seed: int,
    chunk_size: int = 200_000,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Chunked stratified area-weighted sampling directly from local buffers.

    Avoids allocating a full ``(T, 3, 3)`` world-space triangle array for
    multi-million-triangle sculpts while preserving exact stratified sampling.
    """
    n_tris = len(tris)
    if n_samples <= 0 or len(verts) == 0 or n_tris == 0:
        return (
            np.zeros((0, 3), dtype=np.float64),
            np.zeros((0, 3), dtype=np.float64),
            np.zeros((0,), dtype=np.int64),
        )

    mw = np.asarray(matrix_world, dtype=np.float64)
    linear = mw[:3, :3]
    linear_t = linear.T
    trans = mw[:3, 3]
    is_sim, scale2 = _is_similarity(linear)

    areas = np.empty(n_tris, dtype=np.float64)
    for start in range(0, n_tris, chunk_size):
        end = min(n_tris, start + chunk_size)
        t = tris[start:end]
        v0 = np.asarray(verts[t[:, 0]], dtype=np.float64)
        v1 = np.asarray(verts[t[:, 1]], dtype=np.float64)
        v2 = np.asarray(verts[t[:, 2]], dtype=np.float64)
        e1 = v1 - v0
        e2 = v2 - v0
        if not is_sim:
            e1 = e1 @ linear_t
            e2 = e2 @ linear_t
        areas[start:end] = np.linalg.norm(np.cross(e1, e2), axis=1)

    if is_sim:
        areas *= 0.5 * scale2
    else:
        areas *= 0.5

    total = float(areas.sum())
    if total <= 1e-20:
        return (
            np.zeros((0, 3), dtype=np.float64),
            np.zeros((0, 3), dtype=np.float64),
            np.zeros((0,), dtype=np.int64),
        )

    np.cumsum(areas, out=areas)
    areas /= areas[-1]

    rng = np.random.default_rng(int(seed) & 0xFFFFFFFF)
    strata = np.linspace(0.0, 1.0, n_samples + 1)
    u = strata[:-1] + rng.random(n_samples) * (strata[1:] - strata[:-1])
    tri_idx = np.searchsorted(areas, u, side="right")
    tri_idx = np.clip(tri_idx, 0, n_tris - 1)

    r1 = rng.random(n_samples)
    r2 = rng.random(n_samples)
    sqrt_r1 = np.sqrt(r1)
    w0 = 1.0 - sqrt_r1
    w1 = sqrt_r1 * (1.0 - r2)
    w2 = sqrt_r1 * r2

    chosen = tris[tri_idx]
    v0 = np.asarray(verts[chosen[:, 0]], dtype=np.float64) @ linear_t + trans
    v1 = np.asarray(verts[chosen[:, 1]], dtype=np.float64) @ linear_t + trans
    v2 = np.asarray(verts[chosen[:, 2]], dtype=np.float64) @ linear_t + trans

    cross = np.cross(v1 - v0, v2 - v0)
    norms = np.linalg.norm(cross, axis=1)
    point_normals = np.zeros_like(cross)
    valid = norms > 2e-20
    point_normals[valid] = cross[valid] / norms[valid, None]

    points = v0 * w0[:, None] + v1 * w1[:, None] + v2 * w2[:, None]
    return points, point_normals, tri_idx
