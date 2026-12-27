"""Generator-based analysis pipeline (modal-friendly).

The generator yields ``{"progress": 0..1, "message": str}`` events. It returns a
:class:`~rename_to_bake.core.models.AnalysisResult`. Analysis never mutates the
scene.
"""

from __future__ import annotations

from typing import Dict, Generator, List

from collections import OrderedDict
from dataclasses import replace
import bpy
import numpy as np

from ..adapters.geometry_queries import (
    QueryCache,
    low_union_coverage_iter,
    score_candidate_iter,
)
from ..adapters.scene_scanner import scope_objects, snapshot_object
from ..core.assignment import assign_1_1, assign_1n, group_by_low
from ..core.models import AnalysisResult, Cluster
from ..core.roles import bbox_intersects, cluster_snapshots, split_cluster
from ..core.scoring import apply_name_bonus

QUALITY_PRESETS = {
    "FAST": {"coarse": 60, "fine": 600},
    "BALANCED": {"coarse": 100, "fine": 1200},
    "ACCURATE": {"coarse": 150, "fine": 2000},
}

LOW_COVERAGE_WARN = 0.50


# Never keep live Blender references. Role detection and the assignment solver
# run on every analysis, including when an earlier geometric score can be reused.
_recent = OrderedDict()


def clear_cache(*_):
    _recent.clear()


def _cached(key, compute, label):
    if key in _recent:
        _recent.move_to_end(key)
        yield {"progress": 1.0, "message": "Reuse " + label}
        value = _recent[key]
    else:
        value = yield from compute
        _recent[key] = value
        if len(_recent) > 4096:
            _recent.popitem(last=False)
    # The assignment solver annotates its candidates in place.
    return replace(value) if hasattr(value, "score") else value


def _mapped(gen, base: float, span: float, message: str):
    while True:
        try:
            frac = next(gen)
        except StopIteration as exc:
            return exc.value
        yield {
            "progress": base + span * float(frac),
            "message": message,
        }


def _max_ray_distance(low_snap, mode: str, percent: float) -> float:
    diag = max(low_snap.diagonal, 1e-6)
    if mode == "PERCENT":
        return diag * max(0.0, percent) / 100.0
    return diag * 0.5  # AUTO


def analyze_task(context, settings, locked=(), frozen=None, *, scope=None) -> Generator[dict, None, AnalysisResult]:
    result = AnalysisResult(snapshots={})

    if scope is None:
        scope = scope_objects(context, settings, frozen)
    # Only Low + High Collections assigns explicit roles in the source.
    split = any(scope.values())
    result.scope = {o.name: role for o, role in scope.items()}
    if len(scope) != len(result.scope):
        raise ValueError("Duplicate object names in linked libraries")
    objects = sorted(scope, key=lambda o: o.name)
    if not objects:
        result.warnings.append("No MESH objects found in the selected collection.")
        return result

    depsgraph = context.evaluated_depsgraph_get()
    total = len(objects)

    # ---- 1. snapshot ------------------------------------------------------ #
    for i, obj in enumerate(objects):
        if (obj.library or not obj.is_editable or obj.override_library or
                bpy.data.objects.get(obj.name) != obj):
            result.warnings.append(f"Skipped read-only or ambiguous object: {obj.name}")
            result.excluded[obj.name] = "Read-only"
            continue
        try:
            snap = snapshot_object(obj, depsgraph)
        except Exception as exc:  # noqa: BLE001
            result.warnings.append(f"Skipped '{obj.name}': {exc}")
            snap = None
        if snap is None or snap.tcount == 0:
            result.warnings.append(f"Skipped '{obj.name}': no triangles after evaluation.")
        elif snap.world_area <= 1e-20 or not np.isfinite(snap.world_area) or np.linalg.det(snap.matrix_world[:3,:3]) == 0:
            result.warnings.append(f"Skipped {obj.name}: zero area or singular scale")
        else:
            result.snapshots[obj.name] = snap
        yield {
            "progress": 0.15 * (i + 1) / total,
            "message": f"Snapshot {i + 1}/{total}: {obj.name}",
        }

    if len(result.snapshots) < 2:
        result.warnings.append("Need at least two non-empty mesh objects to analyze.")
        return result

    preset = QUALITY_PRESETS.get(settings.quality, QUALITY_PRESETS["BALANCED"])
    fine_samples = int(settings.fine_samples if settings.fine_samples > 0 else preset["fine"])
    coarse_samples = int(
        settings.coarse_samples if settings.coarse_samples > 0 else preset["coarse"]
    )
    tol_frac = max(1e-4, settings.tolerance_percent / 100.0)
    mode = settings.pairing_mode  # "1N" | "11"

    # ---- 2. clusters + roles --------------------------------------------- #
    active = {n: snap for n, snap in result.snapshots.items()
              if n not in locked and result.scope[n] != "BOTH"}
    for name in result.snapshots:
        if name not in locked and result.scope[name] == "BOTH":
            result.unmatched.append(name)
            result.warnings.append(f"{name} occurs in both sources. Set its role manually.")
    # For details on a large Low, the tolerance belongs to its surface, not
    # the tiny High. Preserve the tighter grouping for 1:1 role detection.
    clusters = cluster_snapshots(active, tolerance=tol_frac if mode == "1N" else 0.)
    stamps = {n: (n, obj.signature, obj.vcount, obj.tcount, obj.matrix_world.tobytes())
              for n, obj in active.items()}
    sampling = (mode, tol_frac, coarse_samples, fine_samples, settings.seed,
                settings.max_ray_mode, settings.max_ray_percent)
    n_clusters = max(1, len(clusters))

    for ci, members in enumerate(clusters):
        cluster = Cluster(index=ci, member_names=list(members))
        base = 0.15 + 0.70 * ci / n_clusters
        span = 0.70 / n_clusters

        low, high, status, ratio, warning = split_cluster(
            result.snapshots,
            members,
            ratio_threshold=settings.density_ratio_threshold,
            use_uv_signal=settings.use_uv_signal,
            use_name_signal=settings.use_name_signal,
            one_to_one=mode == "11" and not split,
            tolerance=tol_frac if mode == "1N" else 0.0,
        )
        if split:
            low = [n for n in members if result.scope[n] == "LOW"]
            high = [n for n in members if result.scope[n] == "HIGH"]
            status = "ok" if low and high else "unmatched"
            warning = "" if status == "ok" else "Missing opposite role in this region"
        cluster.low_names = list(low)
        cluster.high_names = list(high)
        cluster.status = status
        cluster.ratio = ratio
        cluster.warning = warning

        if status != "ok":
            result.clusters.append(cluster)
            result.unmatched.extend(members)
            if warning:
                result.warnings.append(f"Cluster {ci + 1}: {warning}")
            yield {
                "progress": base + span,
                "message": f"Cluster {ci + 1}: {status}",
            }
            continue

        result.clusters.append(cluster)
        yield {
            "progress": base,
            "message": f"Cluster {ci + 1}: {len(low)} Low / {len(high)} High",
        }

        cache = QueryCache(depsgraph)
        try:
            # Bbox-prefiltered candidate pairs.
            pairs = []
            for h in high:
                hs = result.snapshots[h]
                for l in low:
                    ls = result.snapshots[l]
                    pad = 0.10 * min(hs.diagonal, ls.diagonal)
                    if mode == "1N":
                        pad = max(pad, tol_frac * ls.diagonal)
                    if bbox_intersects(
                        hs.bbox_min, hs.bbox_max, ls.bbox_min, ls.bbox_max, pad
                    ):
                        pairs.append((l, h))

            if not pairs:
                cluster.status = "unmatched"
                cluster.warning = "No Low/High bbox overlap inside the cluster."
                result.unmatched.extend(members)
                result.warnings.append(f"Cluster {ci + 1}: {cluster.warning}")
                yield {"progress": base + span, "message": cluster.warning}
                continue

            by_high: Dict[str, List] = {name: [] for name in high}
            pair_span = 0.85 * span / len(pairs)
            for pi, (low_name, high_name) in enumerate(pairs):
                pbase = base + 0.85 * span * pi / len(pairs)
                low_snap = result.snapshots[low_name]
                key = ("pair", sampling, stamps[low_name], stamps[high_name])
                cand = yield from _cached(key, _mapped(
                    score_candidate_iter(
                        cache,
                        low_name,
                        high_name,
                        result.snapshots,
                        mode=mode,
                        tol_frac=tol_frac,
                        coarse_samples=coarse_samples,
                        fine_samples=fine_samples,
                        seed=settings.seed,
                        max_ray_dist=_max_ray_distance(
                            low_snap, settings.max_ray_mode, settings.max_ray_percent
                        ),
                    ),
                    pbase,
                    pair_span,
                    f"Score {high_name} ↔ {low_name}",
                ), high_name)
                if cand is not None:
                    by_high[high_name].append(cand)

            if settings.use_name_signal:
                low_bases = {}
                for l_name in low:
                    b = result.snapshots[l_name].base_name.casefold()
                    low_bases[b] = low_bases.get(b, 0) + 1
                for high_name, options in by_high.items():
                    h_base = result.snapshots[high_name].base_name
                    for cand in options:
                        l_base = result.snapshots[cand.low].base_name
                        if low_bases.get(l_base.casefold(), 0) == 1:
                            cand.score = apply_name_bonus(
                                cand.score,
                                l_base,
                                h_base,
                                settings.min_confidence,
                            )

            for name, options in by_high.items():
                result.candidates[name] = sorted(options, key=lambda c: (-c.score, c.low))[:3]
            if mode == "11":
                assignments, unmatched_highs = assign_1_1(
                    by_high, min_confidence=settings.min_confidence
                )
            else:
                assignments, unmatched_highs = assign_1n(
                    by_high, min_confidence=settings.min_confidence
                )

            for a in assignments:
                c = a.candidate
                if c.norm_signed < -0.30:
                    a.reason = "Inverted normals detected (flip normals)."
                elif c.norm_align < .50:
                    a.reason = "Check surface normals."
                elif mode == "11" and min(c.cov_high, c.cov_low) < .75:
                    a.reason = "Partial surface overlap. Check alignment."
                if a.reason:
                    a.status = "ambiguous"
                    result.warnings.append(f"{a.high}: {a.reason}")
            if settings.use_name_signal and not split:
                for a in assignments:
                    ls, hs = active[a.low], active[a.high]
                    if warning in {"Explicit role tokens", "Partial role tokens"} and (
                            ls.density > hs.density * settings.density_ratio_threshold or
                            (ls.base_name.casefold() != hs.base_name.casefold() and
                             any(active[n].base_name.casefold() == hs.base_name.casefold() for n in low))):
                        a.status = "ambiguous"
                        a.reason = "Names and geometry disagree."
                        result.warnings.append(f"{a.high}: names and geometry disagree. Check roles.")
            result.assignments.extend(assignments)
            result.unmatched.extend(unmatched_highs)
            for h in unmatched_highs:
                result.warnings.append(f"No confident Low found for High '{h}'.")

            groups = group_by_low(assignments)

            # ---- 3. low coverage validation (warn only) ------------------- #
            assigned_lows = set(groups)
            for l in low:
                if l not in assigned_lows:
                    result.unmatched.append(l)
                    result.warnings.append(f"Low '{l}' has no assigned High.")

            for li, (low_name, group) in enumerate(sorted(groups.items())):
                high_names = [a.high for a in group]
                if mode == "11":
                    cov = group[0].candidate.cov_low
                else:
                    key = ("coverage", sampling, stamps[low_name],
                           tuple(stamps[n] for n in sorted(high_names)))
                    cov = yield from _cached(key, _mapped(
                        low_union_coverage_iter(
                            cache,
                            low_name,
                            high_names,
                            result.snapshots,
                            fine_samples=min(fine_samples, 600),
                            seed=settings.seed,
                            max_ray_dist=_max_ray_distance(
                                result.snapshots[low_name],
                                settings.max_ray_mode,
                                settings.max_ray_percent,
                            ),
                        ),
                        base + 0.85 * span + 0.15 * span * (li / max(1, len(groups))),
                        0.15 * span / max(1, len(groups)),
                        f"Validate {low_name}",
                    ), low_name)
                result.coverage[low_name] = cov
                if cov < LOW_COVERAGE_WARN:
                    result.warnings.append(
                        f"Low '{low_name}' is covered by only {cov * 100:.0f}% "
                        "of its assigned Highs."
                    )
        finally:
            cache.free_cluster()

    yield {"progress": 1.0, "message": "Analysis complete"}
    return result
