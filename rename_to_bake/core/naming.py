"""Naming: ID generation, suffix formatting, conflict detection (pure)."""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Dict, Iterable, List, Sequence, Tuple

import numpy as np

_BLENDER_SUFFIX = re.compile(r"\.\d{3,}$")
_ROLE_SUFFIX = re.compile(
    r"(?i)([_\-\.\s]+(low|high|lp|hp|lo|hi)[_\-\.\s]*\d*)$"
)

HIGH_INDEX_PRESETS = {
    "UNDERSCORE_2": "_{index:02d}",
    "UNDERSCORE_1": "_{index:d}",
    "UNDERSCORE_3": "_{index:03d}",
    "DOT_2": ".{index:02d}",
}


def preset_for_format(fmt: str) -> str:
    for key, pattern in HIGH_INDEX_PRESETS.items():
        if fmt == pattern:
            return key
    return "CUSTOM"


def sample_preview_names(s) -> Tuple[str, str, str]:
    """Return example ``(low_name, high_single, high_multi)`` for the Naming UI."""
    prefix = s.prefix or ""
    width = max(2, int(s.id_digits))
    if s.numbering_mode == "KEEP_BASE":
        gid = prefix + "Asset"
    elif s.numbering_mode == "SEQUENTIAL":
        gid = prefix + "1".zfill(width)
    else:
        rng = np.random.default_rng(int(s.seed) & 0xFFFFFFFF)
        gid = prefix + str(int(rng.integers(0, 10**width))).zfill(width)
    low_name = f"{gid}{s.low_suffix}"
    high_single = f"{gid}{s.high_suffix}"
    high_multi = f"{gid}{s.high_suffix}{s.high_index_format.format(index=1)}"
    return low_name, high_single, high_multi


def derive_base_name(name: str) -> str:
    """Strip Blender's ``.001`` counter and trailing low/high tokens."""
    text = _BLENDER_SUFFIX.sub("", name)
    text = _ROLE_SUFFIX.sub("", text)
    return text.strip(" _-.") or "object"


def sanitize_id(text: str) -> str:
    text = re.sub(r"[^\w.\-]+", "_", text)
    return text.strip("_-. ")


def build_names(
    group_id: str,
    highs_by_area: Sequence[Tuple[str, float]],
    low_suffix: str = "_low",
    high_suffix: str = "_high",
    high_index_format: str = "_{index:02d}",
) -> Tuple[str, Dict[str, str]]:
    """Return ``(low_new_name, {high_original: high_new_name})``.

    ``highs_by_area`` is ``[(name, world_area), ...]``; it is sorted here by
    area descending, ties by original name.
    """
    low_name = f"{group_id}{low_suffix}"
    ordered = sorted(highs_by_area, key=lambda t: (-float(t[1]), t[0]))

    if len(ordered) == 0:
        return low_name, {}
    if len(ordered) == 1:
        return low_name, {ordered[0][0]: f"{group_id}{high_suffix}"}

    fmt = high_index_format
    if "{index" not in fmt:
        fmt = "_{index:02d}"
    mapping = {}
    for i, (name, _area) in enumerate(ordered, start=1):
        mapping[name] = f"{group_id}{high_suffix}{fmt.format(index=i)}"
    return low_name, mapping


def find_conflicts(
    name_map: Dict[str, str],
    all_object_names: Iterable[str],
) -> List[str]:
    """Return conflicts that must cancel the whole apply."""
    renaming = set(name_map)
    all_names = set(all_object_names)
    conflicts: List[str] = []

    seen: Dict[str, List[str]] = defaultdict(list)
    for original, new in name_map.items():
        seen[new].append(original)
    for new, originals in seen.items():
        if len(originals) > 1:
            conflicts.append(
                f"'{new}' is produced by {len(originals)} objects: "
                + ", ".join(sorted(originals))
            )

    for new in seen:
        if new in all_names and new not in renaming:
            conflicts.append(f"'{new}' already belongs to another object.")
    return sorted(set(conflicts))

def check_format(fmt):
    if (not re.fullmatch(r"[^{}]*\{index(?::0?[1-9]?[0-9]?d)?\}[^{}]*", fmt)
            or len(fmt.encode()) > 128):
        raise ValueError("Invalid High Index Format in Naming. Use _{index:02d}")
    try:
        fmt.format(index=1)
    except (ValueError, KeyError):
        raise ValueError("Invalid High index format")


def naming_error(s):
    if not s.low_suffix.strip() or not s.high_suffix.strip():
        return "Both suffixes are required"
    if s.low_suffix.casefold() == s.high_suffix.casefold():
        return "Use distinct Low and High suffixes"
    try:
        check_format(s.high_index_format)
    except ValueError as exc:
        return str(exc)
    return ""


def role_from_name(name, s):
    if naming_error(s):
        return ""
    left, right = re.split(r"\{index[^}]*\}", s.high_index_format)
    index = re.escape(left) + r"[0-9]+" + re.escape(right)
    # Prefer a literal suffix over an inferred index. When both literal
    # suffixes match, the longer one is more specific.
    folded = name.casefold()
    low, high = s.low_suffix.casefold(), s.high_suffix.casefold()
    if folded.endswith(low) and (not folded.endswith(high) or len(low) > len(high)):
        return "LOW"
    if folded.endswith(high) or re.search(re.escape(s.high_suffix) + index + "$", name, re.I):
        return "HIGH"
    return ""


def allocate(groups, s, occupied, pinned, overrides=None):
    """Reserve every spelling of a group together, including unchecked groups."""
    result = {}
    ids = {}
    used = set(occupied)
    overrides = overrides or {}
    rng = np.random.default_rng(s.seed)
    width = max(s.id_digits, len(str(len(groups))))
    count = 0
    for low in sorted(groups, key=lambda n: (n not in pinned, n)):
        override = sanitize_id(overrides.get(low, ""))
        base = override or sanitize_id(derive_base_name(low)) or "object"
        for attempt in range(len(used) + 34):
            if low in pinned:
                gid = pinned[low]
            elif override or s.numbering_mode == "KEEP_BASE":
                gid = s.prefix + base + (f"_{attempt+1}" if attempt else "")
            else:
                count += 1
                if s.numbering_mode == "RANDOM" and attempt < 32:
                    number = int(rng.integers(0, 10**width))
                else:
                    number = count
                gid = s.prefix + str(number).zfill(width)
            low_new, high_names = build_names(gid, groups[low], s.low_suffix,
                                               s.high_suffix, s.high_index_format)
            targets = {low: low_new, **high_names}
            if low in pinned or not used.intersection(targets.values()):
                break
        else:
            raise ValueError("Cannot reserve unique IDs. Increase ID digits.")
        ids[low] = gid
        result.update(targets)
        used.update(targets.values())
    return result, ids
