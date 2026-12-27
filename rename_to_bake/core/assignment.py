"""Candidate assignment: 1:N greedy and 1:1 greedy / Hungarian (no SciPy)."""

from __future__ import annotations

from collections import defaultdict
from typing import Dict, Iterable, List, Sequence, Tuple

import numpy as np

from .models import Assignment, Candidate
from .scoring import CONF_1N_RIVAL_MARGIN, classify

_BIG = 1.0e6


def assign_1n(
    by_high: Dict[str, List[Candidate]],
    min_confidence: float = 60.0,
) -> Tuple[List[Assignment], List[str]]:
    """Each High picks its best Low; many Highs may share a Low."""
    assignments: List[Assignment] = []
    unmatched: List[str] = []

    for high in sorted(by_high):
        cands = sorted(by_high[high], key=lambda c: (-c.score, c.low))
        if not cands:
            unmatched.append(high)
            continue
        best = cands[0]
        second = cands[1] if len(cands) > 1 else None
        best.margin = best.score - (second.score if second is not None else 0.0)
        best.status = classify(best.score, best.margin, min_confidence)
        if best.status == "unmatched":
            unmatched.append(high)
            continue
        # Flag a High as shared/ambiguous only when the runner-up is both
        # plausible and close enough to genuinely compete with the winner.
        if (
            second is not None
            and second.score >= min_confidence
            and best.margin < CONF_1N_RIVAL_MARGIN
        ):
            best.status = "ambiguous"
        assignments.append(
            Assignment(best.low, high, best.score, best.margin, best.status, best)
        )
    return assignments, unmatched


def assign_1_1(
    by_high: Dict[str, List[Candidate]],
    min_confidence: float = 60.0,
    hungarian_max: int = 64,
) -> Tuple[List[Assignment], List[str]]:
    """One Low per High via global greedy, or Hungarian on small clusters."""
    highs = sorted(by_high)
    lows = sorted({c.low for cands in by_high.values() for c in cands})
    if not highs or not lows:
        return [], list(highs)

    score = np.full((len(highs), len(lows)), -_BIG, dtype=np.float64)
    low_index = {name: i for i, name in enumerate(lows)}
    competitors = defaultdict(list)
    for hi, high in enumerate(highs):
        for c in by_high[high]:
            competitors[c.low].append((hi, c.score))
            if c.score >= min_confidence:
                score[hi, low_index[c.low]] = c.score

    pairs: List[Tuple[int, int]] = []
    if len(highs) <= hungarian_max and len(lows) <= hungarian_max:
        cost = -score
        cost[score <= -_BIG / 2] = _BIG
        rows = _hungarian(cost)
        for hi, li in enumerate(rows):
            if 0 <= li < len(lows) and score[hi, li] > -_BIG / 2:
                pairs.append((hi, li))
    else:
        flat = []
        for hi in range(len(highs)):
            for li in range(len(lows)):
                if score[hi, li] > -_BIG / 2:
                    flat.append((score[hi, li], hi, li))
        flat.sort(key=lambda t: (-t[0], highs[t[1]], lows[t[2]]))
        used_h, used_l = set(), set()
        for _s, hi, li in flat:
            if hi in used_h or li in used_l:
                continue
            used_h.add(hi)
            used_l.add(li)
            pairs.append((hi, li))

    assignments: List[Assignment] = []
    unmatched_highs: List[str] = []
    assigned_high = {hi for hi, _ in pairs}

    for hi, high in enumerate(highs):
        if hi not in assigned_high:
            unmatched_highs.append(high)

    for hi, li in pairs:
        low = lows[li]
        cands = sorted(by_high[highs[hi]], key=lambda c: (-c.score, c.low))
        best_score = score[hi, li]
        second_best = 0.0
        for c in cands:
            if c.low != low:
                second_best = c.score
                break
        # Competition for the Low matters just as much as alternative Lows.
        rival = max((value for j, value in competitors[low] if j != hi), default=0.)
        margin = best_score - max(second_best, rival)
        status = classify(best_score, margin, min_confidence)
        candidate = next((c for c in cands if c.low == low), None)
        if candidate is None or status == "unmatched":
            unmatched_highs.append(highs[hi])
            continue
        candidate.margin = margin
        candidate.status = status
        assignments.append(
            Assignment(low, highs[hi], best_score, margin, status, candidate)
        )

    return assignments, sorted(set(unmatched_highs))


def group_by_low(assignments: Sequence[Assignment]) -> Dict[str, List[Assignment]]:
    groups: Dict[str, List[Assignment]] = defaultdict(list)
    for a in assignments:
        groups[a.low].append(a)
    for low in groups:
        groups[low].sort(key=lambda a: a.high)
    return dict(groups)


def _hungarian(cost: np.ndarray) -> List[int]:
    """Minimisation assignment for a rectangular matrix.

    Returns a list ``row -> column`` of length ``n_rows`` (``-1`` when the row
    could not be assigned within the matrix).
    """
    cost = np.asarray(cost, dtype=np.float64)
    if cost.size == 0:
        return []
    n_rows, n_cols = cost.shape
    n = max(n_rows, n_cols)
    c = np.full((n, n), _BIG, dtype=np.float64)
    c[:n_rows, :n_cols] = cost

    u = [0.0] * (n + 1)
    v = [0.0] * (n + 1)
    p = [0] * (n + 1)
    way = [0] * (n + 1)

    for i in range(1, n + 1):
        p[0] = i
        j0 = 0
        minv = [float("inf")] * (n + 1)
        used = [False] * (n + 1)
        while True:
            used[j0] = True
            i0 = p[j0]
            delta = float("inf")
            j1 = 0
            for j in range(1, n + 1):
                if used[j]:
                    continue
                cur = c[i0 - 1, j - 1] - u[i0] - v[j]
                if cur < minv[j]:
                    minv[j] = cur
                    way[j] = j0
                if minv[j] < delta:
                    delta = minv[j]
                    j1 = j
            for j in range(0, n + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break

    result = [-1] * n_rows
    for j in range(1, n + 1):
        if p[j] != 0:
            row = p[j] - 1
            col = j - 1
            if row < n_rows and col < n_cols:
                result[row] = col
    return result
