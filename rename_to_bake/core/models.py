"""Data models shared by the pure core.

These types are intentionally free of ``bpy`` so the core can be unit-tested
with plain pytest + NumPy.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List

import numpy as np


@dataclass
class ObjectSnapshot:
    """Immutable-ish geometry snapshot of one mesh object."""

    name: str
    vcount: int
    tcount: int
    world_area: float
    bbox_min: np.ndarray
    bbox_max: np.ndarray
    matrix_world: np.ndarray
    diagonal: float
    density: float
    signature: str = ""
    has_uv: bool = False
    uv_count: int = 0
    active_uv: str = ""
    has_negative_scale: bool = False
    has_nonuniform_scale: bool = False
    shared_users: int = 1
    base_name: str = ""
    object_type: str = "MESH"

    def centroid(self) -> np.ndarray:
        return 0.5 * (np.asarray(self.bbox_min) + np.asarray(self.bbox_max))


@dataclass
class Cluster:
    index: int
    member_names: List[str]
    low_names: List[str] = field(default_factory=list)
    high_names: List[str] = field(default_factory=list)
    status: str = "ok"  # ok | undetermined | unmatched
    ratio: float = 0.0
    warning: str = ""


@dataclass
class Candidate:
    low: str
    high: str
    score: float = 0.0
    cov_high: float = 0.0
    cov_low: float = 0.0
    norm_align: float = 0.0
    norm_signed: float = 0.0
    dist: float = 0.0
    bbox: float = 0.0
    margin: float = 0.0
    status: str = "unmatched"  # assign | ambiguous | unmatched


@dataclass
class Assignment:
    low: str
    high: str
    score: float
    margin: float
    status: str
    candidate: Candidate
    reason: str = ""


@dataclass
class AnalysisResult:
    snapshots: dict  # name -> ObjectSnapshot
    candidates: dict = field(default_factory=dict)
    coverage: dict = field(default_factory=dict)
    excluded: dict = field(default_factory=dict)
    scope: dict = field(default_factory=dict)
    clusters: List[Cluster] = field(default_factory=list)
    assignments: List[Assignment] = field(default_factory=list)
    unmatched: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    # name -> new name, computed later by naming
    names: dict = field(default_factory=dict)
