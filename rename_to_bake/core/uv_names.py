"""Pure UV naming logic (no bpy)."""

DEFAULT_NAME = "UVMap"
MAX_LEN = 63
MODES = ("ACTIVE", "FIRST", "ALL")


def normalize_name(text):
    return ((text or "").strip() or DEFAULT_NAME)


def numbered(base, index):
    """Name for the UV map at `index` in ALL mode: base, base_2, base_3, ..."""
    return base if index == 0 else f"{base}_{index + 1}"


def plan(names, active_index, mode, base):
    """Return ({uv_index: new_name}, skip_reason_or_None) for one mesh.

    ACTIVE: rename the active UV map; FIRST: rename the first one;
    ALL: rename every UV map (base, base_2, base_3 ...).
    A single-map rename is skipped if another UV map already uses `base`.
    """
    n = len(names)
    if n == 0:
        return {}, "no UV map"
    if mode == "ALL":
        new = {i: numbered(base, i) for i in range(n)}
    else:
        idx = 0 if mode == "FIRST" else min(max(active_index, 0), n - 1)
        if base in {names[i] for i in range(n) if i != idx}:
            return {}, f"'{base}' is already used by another UV map"
        new = {idx: base}
    return {i: nm for i, nm in new.items() if names[i] != nm}, None
