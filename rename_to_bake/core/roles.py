"""Role detection: spatial clustering and Low/High splitting.

Pure functions over :class:`ObjectSnapshot`. No ``bpy``.
"""

from __future__ import annotations

import math
import re
from typing import Dict, Iterable, List, Sequence, Tuple

import numpy as np

from .models import ObjectSnapshot


# --------------------------------------------------------------------------- #
# clustering
# --------------------------------------------------------------------------- #
def bbox_intersects(
    a_min: np.ndarray,
    a_max: np.ndarray,
    b_min: np.ndarray,
    b_max: np.ndarray,
    pad: float = 0.0,
) -> bool:
    return (
        a_min[0] - pad <= b_max[0]
        and a_max[0] + pad >= b_min[0]
        and a_min[1] - pad <= b_max[1]
        and a_max[1] + pad >= b_min[1]
        and a_min[2] - pad <= b_max[2]
        and a_max[2] + pad >= b_min[2]
    )


def cluster_snapshots(
    snapshots: Dict[str, ObjectSnapshot],
    expand_frac: float = 0.10,
    tolerance: float = 0.0,
) -> List[List[str]]:
    """Union-find clusters of objects whose expanded world bboxes intersect.

    Before roles are known either object can be the Low controlling tolerance.
    """
    names = [n for n, s in snapshots.items() if s.tcount > 0]
    parent = {n: n for n in names}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    # Sweep one axis. A box's own margin conservatively covers its contribution
    # to the pair margin. Apply the exact 3D check only to survivors.
    if not names:
        return []
    centers = np.asarray([snapshots[n].centroid() for n in names])
    axis = int(np.argmax(np.ptp(centers, axis=0)))
    intervals = []
    for name in names:
        a = snapshots[name]
        radius = max(expand_frac, tolerance) * a.diagonal
        intervals.append((a.bbox_min[axis]-radius, a.bbox_max[axis]+radius, name))
    active = []
    for start, end, a_name in sorted(intervals):
        a = snapshots[a_name]
        active = [(limit, n) for limit, n in active if limit >= start]
        for _, b_name in active:
            b = snapshots[b_name]
            pad = max(expand_frac * min(a.diagonal, b.diagonal),
                      tolerance * max(a.diagonal, b.diagonal))
            if bbox_intersects(a.bbox_min, a.bbox_max, b.bbox_min, b.bbox_max, pad):
                union(a_name, b_name)
        active.append((end, a_name))

    groups: Dict[str, List[str]] = {}
    for n in names:
        groups.setdefault(find(n), []).append(n)
    return sorted(groups.values(), key=lambda g: min(g))


def _bbox_iou(a: ObjectSnapshot, b: ObjectSnapshot) -> float:
    """3D bounding-box IoU with thin-axis padding for planar meshes."""
    eps = 1e-4 * max(a.diagonal, b.diagonal, 1e-6)
    a_min = np.asarray(a.bbox_min, dtype=np.float64) - eps
    a_max = np.asarray(a.bbox_max, dtype=np.float64) + eps
    b_min = np.asarray(b.bbox_min, dtype=np.float64) - eps
    b_max = np.asarray(b.bbox_max, dtype=np.float64) + eps
    inter = np.maximum(0.0, np.minimum(a_max, b_max) - np.maximum(a_min, b_min))
    inter_vol = float(inter[0] * inter[1] * inter[2])
    if inter_vol <= 0.0:
        return 0.0
    vol_a = float(np.prod(np.maximum(0.0, a_max - a_min)))
    vol_b = float(np.prod(np.maximum(0.0, b_max - b_min)))
    union = vol_a + vol_b - inter_vol
    return inter_vol / union if union > 0.0 else 0.0


def _low_side_pair_violations(
    snapshots: Dict[str, ObjectSnapshot],
    low_names: Sequence[str],
    ratio_threshold: float,
) -> int:
    """Count overlapping Low pairs that look like a Low+High pair left together."""
    if len(low_names) < 2:
        return 0
    violations = 0
    for i in range(len(low_names)):
        a = snapshots[low_names[i]]
        for j in range(i + 1, len(low_names)):
            b = snapshots[low_names[j]]
            lo_d = min(a.density, b.density)
            hi_d = max(a.density, b.density)
            if hi_d / max(lo_d, 1e-20) >= ratio_threshold and _bbox_iou(a, b) >= 0.40:
                violations += 1
    return violations


def _high_intersect_fraction(
    snapshots: Dict[str, ObjectSnapshot],
    low_names: Sequence[str],
    high_names: Sequence[str],
    tolerance: float = 0.0,
) -> float:
    if not high_names or not low_names:
        return 0.0
    hits = 0
    for h_name in high_names:
        hs = snapshots[h_name]
        for l_name in low_names:
            ls = snapshots[l_name]
            pad = max(0.10 * min(hs.diagonal, ls.diagonal), tolerance * ls.diagonal)
            if bbox_intersects(hs.bbox_min, hs.bbox_max, ls.bbox_min, ls.bbox_max, pad):
                hits += 1
                break
    return hits / len(high_names)


# --------------------------------------------------------------------------- #
# tie-break signals
# --------------------------------------------------------------------------- #
def _name_signal(
    snapshots: Dict[str, ObjectSnapshot],
    names: Sequence[str],
    ratio_threshold: float = 2.0,
):
    """Detect roles from explicit tokens, supporting both full and partial coverage.

    Returns ``(low_set, high_set, is_full)`` or ``None``.
    """
    low, high, other = set(), set(), set()
    for n in names:
        hay = snapshots[n].name.lower()
        is_low = re.search(r"(?:^|[_. -])(low|lp|l)(?:[_. -]?\d+)?$", hay)
        is_high = re.search(r"(?:^|[_. -])(high|hp|h)(?:[_. -]?\d+)?$", hay)
        if is_low and not is_high:
            low.add(n)
        elif is_high and not is_low:
            high.add(n)
        else:
            other.add(n)

    if low and high and not other:
        return low, high, True

    if not other or (not low and not high):
        return None

    # Partial name signal: resolve unlabeled meshes using density relative to
    # the explicitly named anchor set(s).
    step = math.sqrt(max(ratio_threshold, 1.0))
    if low and high:
        low_d = _median_density(snapshots, low)
        high_d = _median_density(snapshots, high)
        if high_d <= low_d or low_d <= 0.0:
            return None
        cut = 0.5 * (_safe_log(low_d) + _safe_log(high_d))
        for n in other:
            if _safe_log(snapshots[n].density) <= cut:
                low.add(n)
            else:
                high.add(n)
        return low, high, False

    if low and not high:
        low_d = _median_density(snapshots, low)
        if low_d <= 0.0:
            return None
        inferred_high = {n for n in other if snapshots[n].density >= low_d * step}
        inferred_low = other - inferred_high
        if inferred_high and _median_density(snapshots, inferred_high) / low_d >= ratio_threshold:
            return low | inferred_low, inferred_high, False
        return None

    if high and not low:
        high_d = _median_density(snapshots, high)
        if high_d <= 0.0:
            return None
        inferred_low = {n for n in other if snapshots[n].density * step <= high_d}
        inferred_high = other - inferred_low
        low_d = _median_density(snapshots, inferred_low)
        if inferred_low and low_d > 0.0 and high_d / low_d >= ratio_threshold:
            return inferred_low, high | inferred_high, False
        return None

    return None


def _uv_signal(snapshots: Dict[str, ObjectSnapshot], names: Sequence[str]):
    with_uv = {n for n in names if snapshots[n].has_uv}
    without = set(names) - with_uv
    if with_uv and without:
        return with_uv, without  # uv -> Low, no uv -> High
    return None


# --------------------------------------------------------------------------- #
# role split
# --------------------------------------------------------------------------- #
def paired_roles(snapshots, names, threshold):
    """Infer roles from isolated, similarly bounded partners, never force a match.

    Require a unique reciprocal partner for every member. All candidates still
    compete during surface scoring, including partners from other pairs.
    """
    if len(names) < 4 or len(names) % 2:
        return None
    boxes = np.asarray([np.concatenate((snapshots[n].bbox_min, snapshots[n].bbox_max))
                        for n in names])
    size = np.asarray([snapshots[n].diagonal for n in names])
    partner = {}
    for i, n in enumerate(names):
        diff = np.max(np.abs(boxes - boxes[i]), axis=1)
        close = np.flatnonzero(diff <= .04 * np.minimum(size, size[i]))
        if len(close) != 2:
            return None
        partner[n] = names[close[1] if close[0] == i else close[0]]
    low, high, ratios = [], [], []
    for n, other in partner.items():
        if n > other:
            continue
        a, b = sorted((n, other), key=lambda k: snapshots[k].density)
        ratio = snapshots[b].density / max(snapshots[a].density, 1e-20)
        if ratio < threshold or ratio <= 1.0:
            return None
        low.append(a)
        high.append(b)
        ratios.append(ratio)
    return low, high, "ok", min(ratios), ""


def split_cluster(
    snapshots: Dict[str, ObjectSnapshot],
    names: Sequence[str],
    ratio_threshold: float = 2.0,
    use_uv_signal: bool = False,
    use_name_signal: bool = False,
    one_to_one: bool = False,
    tolerance: float = 0.0,
) -> Tuple[List[str], List[str], str, float, str]:
    """Split one cluster into Low (lower density) and High (higher density).

    Returns ``(low_names, high_names, status, ratio, warning)`` where status is
    ``ok``, ``undetermined`` or ``unmatched``.
    """
    names = [n for n in names if snapshots[n].tcount > 0]
    if len(names) < 2:
        return [], list(names), "unmatched", 0.0, "Cluster has fewer than two objects."

    if use_name_signal:
        signal = _name_signal(snapshots, names, ratio_threshold=ratio_threshold)
        if signal:
            sl, sh, is_full = signal
            label = "Explicit role tokens" if is_full else "Partial role tokens"
            return sorted(sl), sorted(sh), "ok", 0.0, label
    if one_to_one:
        roles = paired_roles(snapshots, names, ratio_threshold)
        if roles:
            return roles
    ordered = sorted(names, key=lambda n: snapshots[n].density)
    logs = np.array([_safe_log(snapshots[n].density) for n in ordered])
    gaps = np.diff(logs)

    if len(gaps) == 0 or float(gaps.max()) <= 1e-9:
        # Every object has effectively the same density.
        return _apply_signals(
            snapshots, ordered, ratio_threshold, use_uv_signal, use_name_signal,
            reason="Density values are indistinguishable.",
        )

    # Evaluate every qualifying density cut so a single ultra-dense detail
    # (e.g. a sculpted bolt in 1:N) does not drag medium-density Highs into Low.
    best_choice = None
    for k in range(1, len(ordered)):
        low_cand = ordered[:k]
        high_cand = ordered[k:]
        low_d = _median_density(snapshots, low_cand)
        high_d = _median_density(snapshots, high_cand)
        ratio = high_d / low_d if low_d > 0 else float("inf")
        if ratio < ratio_threshold:
            continue
        violations = _low_side_pair_violations(snapshots, low_cand, ratio_threshold)
        high_cov = _high_intersect_fraction(snapshots, low_cand, high_cand, tolerance)
        rank = (-violations, round(high_cov, 4), float(gaps[k - 1]))
        if best_choice is None or rank > best_choice[0]:
            best_choice = (rank, low_cand, high_cand, ratio)

    if best_choice is not None:
        _, low, high, ratio = best_choice
        return low, high, "ok", ratio, ""

    split = int(np.argmax(gaps)) + 1
    low = ordered[:split]
    high = ordered[split:]
    low_d = _median_density(snapshots, low)
    high_d = _median_density(snapshots, high)
    ratio = high_d / low_d if low_d > 0 else float("inf")

    return _apply_signals(
        snapshots, ordered, ratio_threshold, use_uv_signal, use_name_signal,
        reason=f"Density ratio {ratio:.2f}x is below the {ratio_threshold:.1f}x threshold.",
        current=(low, high, ratio),
    )


def _apply_signals(
    snapshots,
    ordered,
    ratio_threshold,
    use_uv_signal,
    use_name_signal,
    reason,
    current=None,
):
    if current is not None:
        low, high, ratio = current
    else:
        low, high, ratio = [], list(ordered), 0.0

    if use_name_signal:
        sig = _name_signal(snapshots, ordered, ratio_threshold=ratio_threshold)
        if sig is not None:
            sl, sh, _is_full = sig
            return (
                [n for n in ordered if n in sl],
                [n for n in ordered if n in sh],
                "ok",
                ratio,
                f"{reason} Resolved by name signal.",
            )

    if use_uv_signal:
        sig = _uv_signal(snapshots, ordered)
        if sig is not None:
            sl, sh = sig
            return (
                [n for n in ordered if n in sl],
                [n for n in ordered if n in sh],
                "ok",
                ratio,
                f"{reason} Resolved by UV signal.",
            )

    if not low or not high:
        return [], list(ordered), "unmatched", ratio, reason
    return low, high, "undetermined", ratio, reason


def _safe_log(value: float) -> float:
    if not math.isfinite(value) or value <= 0:
        return -60.0
    return math.log(value)


def _median_density(snapshots, names) -> float:
    vals = [snapshots[n].density for n in names if snapshots[n].density > 0]
    return float(np.median(vals)) if vals else 0.0
