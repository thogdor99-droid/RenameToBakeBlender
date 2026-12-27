"""Scoring metrics and confidence classification (pure NumPy).

The adapters produce raw per-sample arrays (distances, normal dots, ray hits).
Everything in this module is deterministic arithmetic.
"""

from __future__ import annotations

import itertools
from typing import Tuple

import numpy as np

# Hard gates
COARSE_COVERAGE_GATE = 0.20

# Confidence constants
CONF_HIGH_SCORE = 80.0
CONF_HIGH_MARGIN = 10.0
CONF_MEDIUM_SCORE = 60.0
CONF_1N_RIVAL_MARGIN = 15.0
NAME_MATCH_BONUS = 8.0


def coverage_fraction(distances, tol: float) -> float:
    distances = np.asarray(distances, dtype=np.float64)
    if distances.size == 0 or tol <= 0:
        return 0.0
    return float(np.count_nonzero(distances <= tol) / distances.size)


def normal_alignment(dots) -> float:
    """Mean positive alignment in ``[0, 1]``."""
    dots = np.asarray(dots, dtype=np.float64)
    if dots.size == 0:
        return 0.0
    return float(np.clip(dots, 0.0, 1.0).mean())


def signed_normal_alignment(dots) -> float:
    """Mean signed dot product in ``[-1, 1]`` for detecting inverted normals."""
    dots = np.asarray(dots, dtype=np.float64)
    if dots.size == 0:
        return 0.0
    return float(dots.mean())


def distance_score(distances, tol: float) -> float:
    """Convert median nearest distance to a ``[0, 1]`` score (closer is better)."""
    distances = np.asarray(distances, dtype=np.float64)
    if distances.size == 0 or tol <= 0:
        return 0.0
    med = float(np.median(distances))
    return float(max(0.0, 1.0 - med / tol))


def bbox_containment_score(
    high_min,
    high_max,
    low_min,
    low_max,
    expand_frac: float = 0.10,
) -> float:
    """Fraction of the High bbox's 8 corners inside the expanded Low bbox."""
    high_min = np.asarray(high_min, dtype=np.float64)
    high_max = np.asarray(high_max, dtype=np.float64)
    low_min = np.asarray(low_min, dtype=np.float64)
    low_max = np.asarray(low_max, dtype=np.float64)

    diag = float(np.linalg.norm(low_max - low_min))
    pad = expand_frac * diag
    lo = low_min - pad
    hi = low_max + pad

    corners = np.array(list(itertools.product(*zip(high_min, high_max))), dtype=np.float64)
    inside = np.all((corners >= lo) & (corners <= hi), axis=1)
    return float(inside.mean()) if inside.size else 0.0


def score_pair(
    *,
    cov_high: float,
    cov_low: float,
    norm_align: float,
    dist: float,
    bbox: float,
    mode: str,
) -> float:
    if mode == "1N":
        return (
            50.0 * cov_high
            + 20.0 * norm_align
            + 20.0 * dist
            + 10.0 * bbox
        )
    return (
        35.0 * cov_high
        + 30.0 * cov_low
        + 15.0 * norm_align
        + 15.0 * dist
        + 5.0 * bbox
    )


def classify(
    score: float,
    margin: float,
    min_confidence: float = CONF_MEDIUM_SCORE,
) -> str:
    """Return ``assign``, ``ambiguous`` or ``unmatched``.

    ``min_confidence`` is the user-facing floor. When it is lowered below the
    default Medium boundary, scores above the floor but below High become
    ``ambiguous`` instead of ``unmatched``.
    """
    if score < min_confidence:
        return "unmatched"
    if score >= CONF_HIGH_SCORE and margin >= CONF_HIGH_MARGIN:
        return "assign"
    if score >= min(CONF_MEDIUM_SCORE, min_confidence):
        return "ambiguous"
    return "unmatched"


def passes_coarse_gate(cov_high: float) -> bool:
    return cov_high >= COARSE_COVERAGE_GATE


def apply_name_bonus(
    score: float,
    low_base: str,
    high_base: str,
    min_confidence: float,
    bonus: float = NAME_MATCH_BONUS,
) -> float:
    """Reward exact non-generic base-name matches that already have geometric support."""
    lb = (low_base or "").strip().casefold()
    hb = (high_base or "").strip().casefold()
    if not lb or lb == "object" or lb != hb:
        return score
    if score < min_confidence * 0.7:
        return score
    return min(100.0, score + bonus)


def combine_ray_hits(plus_hits, minus_hits) -> float:
    """Coverage from two ray directions; union of covered samples."""
    plus = np.asarray(plus_hits, dtype=bool)
    minus = np.asarray(minus_hits, dtype=bool)
    if plus.size == 0:
        return 0.0
    return float(np.count_nonzero(plus | minus) / plus.size)
