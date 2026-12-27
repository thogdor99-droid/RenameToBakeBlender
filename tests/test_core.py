"""Pure-Python + NumPy unit tests for rename_to_bake.core."""

from __future__ import annotations

import pathlib
import sys
import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from rename_to_bake.core.assignment import assign_1_1, assign_1n
from rename_to_bake.core.models import Candidate, ObjectSnapshot
from rename_to_bake.core.naming import (
    HIGH_INDEX_PRESETS,
    allocate,
    preset_for_format,
    sample_preview_names,
)
from rename_to_bake.core.roles import split_cluster
from rename_to_bake.core.sampling import (
    chunked_mesh_stats,
    sample_mesh_triangles,
    sample_triangles,
    triangle_world_data,
)
from rename_to_bake.core.scoring import apply_name_bonus, signed_normal_alignment


def _snap(name, bmin, bmax, tcount, area=None, has_uv=False, base_name=""):
    bmin = np.asarray(bmin, dtype=np.float64)
    bmax = np.asarray(bmax, dtype=np.float64)
    diag = float(np.linalg.norm(bmax - bmin))
    if area is None:
        ext = np.maximum(bmax - bmin, 1e-3)
        area = float(2.0 * (ext[0] * ext[1] + ext[1] * ext[2] + ext[2] * ext[0]))
    return ObjectSnapshot(
        name=name,
        vcount=tcount,
        tcount=tcount,
        world_area=area,
        bbox_min=bmin,
        bbox_max=bmax,
        matrix_world=np.eye(4),
        diagonal=diag,
        density=float(tcount) / max(area, 1e-12),
        has_uv=has_uv,
        base_name=base_name,
    )


def test_assign_1n_rival_margin():
    # Winner 95 vs runner-up 51 (margin 44 >= 15) must stay 'assign', NOT 'ambiguous'.
    by_high = {
        "Bolt_H": [
            Candidate(low="Body_L", high="Bolt_H", score=95.0),
            Candidate(low="Side_L", high="Bolt_H", score=51.0),
        ]
    }
    assignments, unmatched = assign_1n(by_high, min_confidence=50.0)
    assert not unmatched
    assert len(assignments) == 1
    assert assignments[0].status == "assign", f"Expected assign, got {assignments[0].status}"

    # Winner 88 vs runner-up 78 (margin 10 < 15) must be 'ambiguous'.
    by_high_close = {
        "Bolt_H": [
            Candidate(low="Body_L", high="Bolt_H", score=88.0),
            Candidate(low="Side_L", high="Bolt_H", score=78.0),
        ]
    }
    assignments2, _ = assign_1n(by_high_close, min_confidence=50.0)
    assert assignments2[0].status == "ambiguous"


def test_assign_1_1_hungarian_large():
    # 25x25 case where greedy fails on a chain, Hungarian solves optimally.
    n = 25
    by_high = {}
    for i in range(n):
        h = f"H_{i:02d}"
        cands = [Candidate(low=f"L_{i:02d}", high=h, score=85.0)]
        if i + 1 < n:
            # Tempt greedy with slightly higher score on the next Low for H_0..H_23,
            # while H_24 ONLY fits L_24 with 85.0, forcing an optimal diagonal assignment
            # if diagonal sum beats shifted sum.
            cands.append(Candidate(low=f"L_{i + 1:02d}", high=h, score=86.0))
        by_high[h] = cands
    # Add a huge penalty for leaving H_0 or L_0 unmatched -> diagonal total = 25*85 = 2125
    # Greedy takes (H_0->L_1, H_1->L_2, ..., H_23->L_24) = 24*86 = 2064, leaving H_24 unmatched!
    assignments, unmatched = assign_1_1(by_high, min_confidence=50.0)
    assert not unmatched, f"Hungarian failed to match all 25 pairs: unmatched={unmatched}"
    assert len(assignments) == n
    assert all(a.low == f"L_{a.high.split('_')[1]}" for a in assignments)


def test_split_cluster_multitier_1n():
    # Low body (density 10), High body (density 500, same bbox), tiny sculpted High bolt (density 50000).
    snaps = {
        "Body_L": _snap("Body_L", [0, 0, 0], [2, 2, 2], tcount=240, area=24.0),       # d=10
        "Body_H": _snap("Body_H", [0, 0, 0], [2, 2, 2], tcount=12000, area=24.0),     # d=500
        "Bolt_H": _snap("Bolt_H", [0.9, 0.9, 1.9], [1.1, 1.1, 2.05], tcount=5000, area=0.1),  # d=50000
    }
    low, high, status, ratio, _warn = split_cluster(
        snaps, list(snaps), ratio_threshold=2.0, one_to_one=False, tolerance=0.08
    )
    assert status == "ok"
    assert low == ["Body_L"], f"Expected ['Body_L'], got {low}"
    assert set(high) == {"Body_H", "Bolt_H"}, f"Got {high}"


def test_partial_name_signal():
    # Case 1: Lows + one High labeled, one extra High unlabeled ("Cylinder.004").
    snaps = {
        "Armor_low": _snap("Armor_low", [0, 0, 0], [2, 2, 2], tcount=200, area=24.0),
        "Armor_high": _snap("Armor_high", [0, 0, 0], [2, 2, 2], tcount=20000, area=24.0),
        "Cylinder.004": _snap("Cylinder.004", [0.5, 0.5, 1.9], [0.7, 0.7, 2.0], tcount=4000, area=0.2),
    }
    low, high, status, _, warn = split_cluster(snaps, list(snaps), use_name_signal=True)
    assert status == "ok"
    assert low == ["Armor_low"]
    assert set(high) == {"Armor_high", "Cylinder.004"}
    assert "Partial" in warn

    # Case 2: Only Lows labeled, all Highs are raw ZBrush exports.
    snaps2 = {
        "Helmet_low": _snap("Helmet_low", [0, 0, 0], [1, 1, 1], tcount=100, area=6.0),
        "SubTool_01": _snap("SubTool_01", [0, 0, 0], [1, 1, 1], tcount=10000, area=6.0),
        "SubTool_02": _snap("SubTool_02", [0.2, 0.2, 0.9], [0.4, 0.4, 1.05], tcount=3000, area=0.2),
    }
    low2, high2, status2, _, _ = split_cluster(snaps2, list(snaps2), use_name_signal=True)
    assert status2 == "ok"
    assert low2 == ["Helmet_low"]
    assert set(high2) == {"SubTool_01", "SubTool_02"}


def test_name_bonus():
    assert apply_name_bonus(75.0, "Door_L", "door_l", 50.0) == 83.0
    assert apply_name_bonus(96.0, "Door_L", "Door_L", 50.0) == 100.0
    # Generic base name or too-low score must NOT be boosted.
    assert apply_name_bonus(75.0, "object", "object", 50.0) == 75.0
    assert apply_name_bonus(20.0, "Door_L", "Door_L", 50.0) == 20.0


def test_chunked_stats_and_sampling_equivalence():
    rng = np.random.default_rng(7)
    verts = rng.normal(size=(80, 3)).astype(np.float32)
    tris = rng.integers(0, 80, size=(120, 3), dtype=np.int32)

    matrices = [
        np.eye(4),
        np.diag([2.5, 2.5, 2.5, 1.0]),
        np.diag([-2.0, 2.0, 2.0, 1.0]),  # reflection
        np.array([
            [1.5, 0.4, -0.2, 3.0],
            [0.0, 0.7, 0.3, -1.0],
            [0.2, -0.5, 2.2, 5.0],
            [0.0, 0.0, 0.0, 1.0],
        ]),  # shear + non-uniform
    ]
    for mw in matrices:
        w_tris, w_norms, w_areas = triangle_world_data(verts, tris, mw)
        ref_area = float(w_areas.sum())
        w_verts = verts.astype(np.float64) @ mw[:3, :3].T + mw[:3, 3]
        ref_min, ref_max = w_verts.min(axis=0), w_verts.max(axis=0)

        area, bmin, bmax = chunked_mesh_stats(verts, tris, mw, chunk_size=17)
        assert np.isclose(area, ref_area, rtol=1e-6), f"area mismatch: {area} vs {ref_area}"
        assert np.allclose(bmin, ref_min, atol=1e-6)
        assert np.allclose(bmax, ref_max, atol=1e-6)

        pts_ref, nrm_ref, idx_ref = sample_triangles(w_tris, 64, 12345, normals=w_norms, areas=w_areas)
        pts_chk, nrm_chk, idx_chk = sample_mesh_triangles(verts, tris, mw, 64, 12345, chunk_size=17)
        assert np.array_equal(idx_ref, idx_chk)
        assert np.allclose(pts_ref, pts_chk, atol=1e-6)
        assert np.allclose(nrm_ref, nrm_chk, atol=1e-6)


def test_naming_presets_and_preview():
    for key, fmt in HIGH_INDEX_PRESETS.items():
        assert preset_for_format(fmt) == key
    assert preset_for_format("_part{index:04d}") == "CUSTOM"

    class Dummy:
        prefix = "Prop_"
        numbering_mode = "KEEP_BASE"
        id_digits = 3
        seed = 12345
        low_suffix = "_low"
        high_suffix = "_high"
        high_index_format = "_{index:02d}"

    lo, hi1, hi2 = sample_preview_names(Dummy())
    assert (lo, hi1, hi2) == ("Prop_Asset_low", "Prop_Asset_high", "Prop_Asset_high_01")


def test_signed_normal_and_allocate_overrides():
    assert signed_normal_alignment([-0.9, -0.7]) < -0.7
    assert signed_normal_alignment([0.9, 0.7]) > 0.7

    class DummyNaming:
        prefix = "Wp_"
        numbering_mode = "SEQUENTIAL"
        id_digits = 3
        seed = 12345
        low_suffix = "_low"
        high_suffix = "_high"
        high_index_format = "_{index:02d}"

    groups = {
        "Cube.001": [("SculptA", 10.0), ("SculptB", 2.0)],
        "Cube.002": [("SculptC", 5.0)],
        "Cube.003": [("SculptD", 4.0)],
    }
    mapping, _ids = allocate(
        groups,
        DummyNaming(),
        occupied=set(),
        pinned={},
        overrides={"Cube.001": "Handle", "Cube.002": "Handle"},
    )
    assert mapping["Cube.001"] == "Wp_Handle_low"
    assert mapping["SculptA"] == "Wp_Handle_high_01"
    assert mapping["SculptB"] == "Wp_Handle_high_02"
    assert mapping["Cube.002"] == "Wp_Handle_2_low"
    assert mapping["Cube.003"] == "Wp_001_low"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(f"PASS: {name}")
    print("ALL CORE TESTS PASSED")
