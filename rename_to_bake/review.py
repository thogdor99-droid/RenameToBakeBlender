"""Persistent preview, manual grouping, health checks, batch actions, and validation."""

from __future__ import annotations

import json
import bpy
import numpy as np
from .adapters import color_preview
from .adapters.rename_service import validate_map
from .adapters.scene_scanner import snapshot_object
from .core.naming import allocate, naming_error

CONFIG = (
    "source_mode include_children include_hidden pairing_mode quality max_ray_mode "
    "max_ray_percent min_confidence density_ratio_threshold coarse_samples fine_samples "
    "tolerance_percent use_uv_signal use_name_signal seed"
).split()


def config(s):
    return json.dumps([getattr(s, key) for key in CONFIG])


def signature(snap):
    """Geometry fingerprint used to verify locked groups during Reanalyze Unlocked.

    Excludes UV presence so UV map edits do not invalidate locked geometry.
    """
    return [snap.signature, snap.vcount, snap.tcount, snap.matrix_world.tolist()]


def visible_group_keys(s):
    """Return the set of group keys matching the current Search and Show filters."""
    query = s.filter_text.casefold()
    mode = s.filter_mode
    hits = set()
    for i in s.items:
        match = (
            mode == "ALL"
            or (mode == "REVIEW" and (i.status == "Ambiguous" or bool(i.warning) or bool(i.conflict)))
            or (mode == "HEALTH" and bool(i.health))
            or (mode == "OPEN" and i.status == "Unmatched")
            or (mode == "CONFLICT" and bool(i.conflict))
            or (mode == "READY" and bool(i.checked))
        )
        if match and query in (i.obj_name + " " + i.new_name).casefold():
            hits.add(i.low_name or i.obj_name)
    return hits


def validate(context, s):
    """Verify that every approved target still exists and is editable before Apply.

    Unchecked objects and UV edits do not invalidate the rename preview.
    """
    if not s.analysis_valid or config(s) != s.config:
        raise ValueError("Settings changed. Analyze again.")
    rows = [i for i in s.items if i.checked]
    if not rows:
        raise ValueError("No approved groups")
    scene_objects = set(context.scene.objects)
    for i in rows:
        obj = i.target
        if not obj or obj.name != i.obj_name or bpy.data.objects.get(i.obj_name) != obj:
            raise ValueError(f"{i.obj_name} changed. Analyze again.")
        if obj not in scene_objects:
            raise ValueError(f"{i.obj_name} left the scene")
        if obj.library or obj.override_library or not obj.is_editable:
            raise ValueError(f"Cannot edit {i.obj_name}")


def populate(s, result, preserve=False):
    was_color = s.color_preview_active
    old = {}
    if preserve:
        for i in s.items:
            if i.locked:
                if not i.target or i.obj_name not in result.snapshots or i.target.name != i.obj_name:
                    raise ValueError("Locked object missing. Unlock or run a fresh analysis.")
                old[i.obj_name] = {
                    k: getattr(i, k)
                    for k in (
                        "role", "low_name", "locked", "checked", "code", "custom_base",
                        "status", "score", "margin", "coverage", "measured", "candidates",
                        "expanded", "note",
                    )
                }
    s.clear_results()
    s.busy = True
    try:
        s.scope = json.dumps(result.scope)
        s.config = config(s)
        s.fingerprints = json.dumps({n: signature(v) for n, v in result.snapshots.items()})
        s.warnings_text = "\n".join(result.warnings)
        s.stat_warnings = len(result.warnings)
        s.stat_total = len(result.snapshots)
        by_high = {a.high: a for a in result.assignments}
        lows = set(result.coverage)
        highs = set(by_high)
        for c in result.clusters:
            if c.status == "ok":
                lows.update(c.low_names)
                highs.update(c.high_names)
        for n, snap in result.snapshots.items():
            i = s.items.add()
            i.obj_name = n
            i.target = bpy.data.objects.get(n)
            i.area = snap.world_area
            i.tcount = snap.tcount
            i.density = snap.density
            i.has_negative_scale = snap.has_negative_scale
            i.has_nonuniform_scale = snap.has_nonuniform_scale
            if n in old:
                for k, v in old[n].items():
                    setattr(i, k, v)
                continue
            i.role = (
                "LOW" if n in lows else "HIGH" if n in highs else
                result.scope[n] if result.scope[n] in {"LOW", "HIGH"} else "UNKNOWN"
            )
            i.candidates = json.dumps(
                [(c.low, round(float(c.score), 2)) for c in result.candidates.get(n, [])]
            )
            if i.role == "LOW":
                i.low_name = n
                i.coverage = result.coverage.get(n, -1)
                i.measured = json.dumps(sorted(a.high for a in result.assignments if a.low == n))
            if result.scope[n] == "BOTH":
                i.note = "In both collections. Set a role."
            elif i.role == "UNKNOWN":
                i.note = "Set a role to start pairing."
            elif i.role == "HIGH" and n not in by_high:
                i.note = "No available Low above threshold."
            if n in by_high:
                a = by_high[n]
                i.low_name = a.low
                i.score, i.margin = a.score, a.margin
                i.status = "Assign" if a.status == "assign" else "Ambiguous"
                if a.reason:
                    i.note = a.reason
                i.checked = True if s.auto_approve_all else (a.status == "assign")
        s.analysis_valid = bool(s.items)
    finally:
        s.busy = False
    rebuild(s, reorder=True)
    if was_color and s.analysis_valid:
        color_preview.enable(s)


def groups(s):
    result = {i.obj_name: [] for i in s.items if i.role == "LOW"}
    for i in s.items:
        if i.role == "HIGH" and i.low_name in result:
            result[i.low_name].append(i)
    return result


def _item_health(item) -> str:
    """Compute live pre-bake health advisories for one paired mesh object."""
    obj = item.target
    if obj is None or obj.type != "MESH" or obj.data is None:
        return ""
    if not item.low_name or item.status == "Unmatched":
        return ""

    issues = []
    linear = np.asarray(obj.matrix_world, dtype=np.float64)[:3, :3]
    det = float(np.linalg.det(linear))
    if det < 0.0:
        issues.append("Negative scale")
    else:
        norms = np.linalg.norm(linear, axis=0)
        mean_s = float(norms.mean())
        if mean_s > 1e-12 and float(np.max(np.abs(norms - mean_s))) / mean_s > 5e-3:
            issues.append("Non-uniform scale")

    if item.role == "LOW":
        if len(obj.data.uv_layers) == 0:
            issues.append("No UV map")
        if obj.data.users > 1:
            issues.append(f"Shared mesh ({obj.data.users} users)")
    elif item.role == "HIGH":
        if item.note.startswith("Inverted normals"):
            issues.append("Inverted normals")
    return " · ".join(issues)


def rebuild(s, reorder=False):
    if s.busy:
        return
    s.busy = True
    try:
        _rebuild(s, reorder)
    except (ValueError, KeyError, OverflowError) as exc:
        s.problem = str(exc)
    finally:
        s.busy = False


def _rebuild(s, reorder):
    group = groups(s)
    if reorder and s.items:
        focus = s.items[min(s.active_row, len(s.items) - 1)].obj_name
        key = lambda i: (i.low_name or i.obj_name, i.role != "LOW", -i.area, i.obj_name)
        order = [i.obj_name for i in sorted(s.items, key=key)]
        current = [i.obj_name for i in s.items]
        for index, n in enumerate(order):
            j = current.index(n, index)
            if j != index:
                s.items.move(j, index)
                current.insert(index, current.pop(j))
        s.active_row = order.index(focus)
        group = groups(s)
    rows = {i.obj_name: i for i in s.items}
    s.problem = naming_error(s)
    proposed, pinned, overrides, selected = {}, {}, {}, set()
    for i in s.items:
        i.conflict = i.warning = i.new_name = i.health = ""
        if not i.low_name:
            i.checked = False
            i.status = "Unmatched"
    for gid, (n, children) in enumerate(group.items()):
        low = rows[n]
        low.group = gid
        for i in children:
            i.group = gid
        approved = [i for i in children if i.checked]
        low.partial = 0 < len(approved) < len(children)
        low.checked = bool(approved)
        low.status = (
            "Unmatched" if not children else
            "Ambiguous" if any(i.status == "Ambiguous" for i in children) else
            "Assign" if approved else "Skipped"
        )
        low.score = min((i.score for i in approved), default=0.0)
        if not children:
            continue
        if s.pairing_mode == "11" and len(children) > 1:
            s.problem = "Only one High per Low in 1:1"
        if approved:
            selected.update([n] + [i.obj_name for i in approved])
        if low.locked and low.code:
            pinned[n] = low.code
        if low.custom_base.strip():
            overrides[n] = low.custom_base
        proposed[n] = [(i.obj_name, i.area) for i in approved or children]
        if low.measured != json.dumps(sorted(i.obj_name for i in approved)):
            if low.measured:
                low.warning = "Coverage changed · review group"
        elif 0 <= low.coverage < 0.5:
            low.warning = f"Low coverage {low.coverage:.0%}"

    # Evaluate live pre-bake health advisories across paired meshes.
    low_uv_names = set()
    health_count = 0
    for i in s.items:
        i.health = _item_health(i)
        if i.health:
            health_count += 1
        if i.role == "LOW" and i.checked and i.target and i.target.type == "MESH" and i.target.data:
            active_uv = i.target.data.uv_layers.active
            if active_uv is not None:
                low_uv_names.add(active_uv.name)
    s.stat_health = health_count
    if len(low_uv_names) > 1:
        sample = ", ".join(sorted(low_uv_names)[:3])
        s.health_summary = f"Mismatched Low UV names ({sample})"
    else:
        s.health_summary = ""

    s.stat_groups = len(proposed)
    s.stat_matched = sum(i.checked and i.role == "HIGH" for i in s.items)
    s.stat_unmatched = sum(i.status == "Unmatched" for i in s.items)
    s.summary = f"{len(proposed)} groups · {s.stat_unmatched} unmatched"

    if s.color_preview_active:
        color_preview.apply_colors(s)

    if s.problem:
        return
    occupied = {o.name for o in bpy.data.objects} - selected
    mapping, ids = allocate(proposed, s, occupied, pinned, overrides=overrides)
    for n, code in ids.items():
        rows[n].code = code
    for n, name in mapping.items():
        rows[n].new_name = name
    check = {n: mapping[n] for n in selected}
    try:
        validate_map(check)
    except ValueError as exc:
        s.problem = str(exc)
        for n, name in check.items():
            if name in occupied or len(name.encode()) > 255 or list(check.values()).count(name) > 1:
                rows[n].conflict = s.problem


def batch_action(s, action: str) -> int:
    """Apply a batch selection or fold action to the Review list."""
    if not s.analysis_valid or not s.items:
        return 0
    changed = 0
    if action in {"EXPAND_ALL", "COLLAPSE_ALL"}:
        state = action == "EXPAND_ALL"
        for i in s.items:
            if i.role == "LOW" and i.expanded != state:
                i.expanded = state
                changed += 1
        return changed

    hits = visible_group_keys(s)
    state = action == "SELECT_ALL"
    group = groups(s)
    s.busy = True
    try:
        for low_name, children in group.items():
            if low_name not in hits or not children:
                continue
            for child in children:
                if not child.locked and child.checked != state:
                    child.checked = state
                    changed += 1
    finally:
        s.busy = False
    rebuild(s, reorder=False)
    return changed


def pair_objects(s, targets) -> tuple[str, int]:
    """Manually pair 2+ selected preview meshes: lowest density becomes Low."""
    if not s.analysis_valid or not s.items:
        raise ValueError("Analyze first")
    by_obj = {i.target: i for i in s.items if i.target is not None}
    matched = []
    seen = set()
    for obj in targets:
        item = by_obj.get(obj)
        if item is not None and item.obj_name not in seen:
            seen.add(item.obj_name)
            matched.append(item)
    if len(matched) < 2:
        raise ValueError("Select at least two meshes from the current preview")
    if s.pairing_mode == "11" and len(matched) > 2:
        raise ValueError("1:1 mode pairs 2 meshes at a time. Switch to 1:N for multiple Highs.")

    rows = {i.obj_name: i for i in s.items}
    group = groups(s)
    for item in matched:
        if item.locked:
            raise ValueError(f"Unlock '{item.obj_name}' first")
        if item.low_name and item.low_name in rows and rows[item.low_name].locked:
            raise ValueError(f"Unlock group '{item.low_name}' first")

    new_low = min(
        matched,
        key=lambda i: (i.density if i.density > 0 else float("inf"), i.tcount, i.obj_name),
    )
    low_obj_name = new_low.obj_name
    highs = [i for i in matched if i.obj_name != low_obj_name]
    selected_names = {i.obj_name for i in matched}

    s.busy = True
    try:
        for item in matched:
            if item.role == "LOW":
                for child in group.get(item.obj_name, ()):
                    if child.obj_name not in selected_names:
                        child.low_name = ""
                        child.status = "Unmatched"
                        child.checked = False
                        child.score = child.margin = 0.0
                        child.note = ""
        new_low.role = "LOW"
        new_low.low_name = low_obj_name
        new_low.status = "Manual"
        new_low.checked = True
        new_low.expanded = True
        new_low.score = new_low.margin = 0.0
        new_low.coverage = -1.0
        new_low.measured = ""
        new_low.note = ""
        for h in highs:
            h.role = "HIGH"
            h.low_name = low_obj_name
            h.status = "Manual"
            h.checked = True
            h.score = h.margin = 0.0
            h.coverage = -1.0
            h.measured = ""
            h.note = ""
    finally:
        s.busy = False
    rebuild(s, reorder=True)
    s.busy = True
    try:
        for idx, item in enumerate(s.items):
            if item.obj_name == low_obj_name:
                s.active_row = idx
                break
    finally:
        s.busy = False
    return low_obj_name, len(highs)


def change(s, item, action, target):
    rows = {i.obj_name: i for i in s.items}
    if item.locked and action != "LOCK":
        raise ValueError("Unlock this group first")
    group = groups(s)
    if action in {"LOCK", "TOGGLE"}:
        low = rows.get(item.low_name)
        if not low or not group[low.obj_name]:
            raise ValueError("Choose a paired group")
        children = group[low.obj_name]
        state = not low.locked if action == "LOCK" else not all(i.checked for i in children)
        if action == "LOCK" and state and not all(i.checked for i in children):
            raise ValueError("Approve or remove each High before locking")
        s.busy = True
        try:
            for i in [low] + children:
                setattr(i, "locked" if action == "LOCK" else "checked", state)
        finally:
            s.busy = False
    elif action == "CLEAR_BASE":
        low = rows.get(item.low_name or item.obj_name)
        if not low or low.locked:
            raise ValueError("Unlock this group first")
        s.busy = True
        try:
            low.custom_base = ""
        finally:
            s.busy = False
    elif action == "SWAP":
        low = rows.get(item.low_name)
        if not low or not group.get(low.obj_name):
            raise ValueError("Choose a paired group to swap")
        if low.locked:
            raise ValueError("Unlock this group first")
        children = group[low.obj_name]
        if item.role == "HIGH":
            new_low = item
        elif len(children) == 1:
            new_low = children[0]
        else:
            raise ValueError("Select the High row you want to promote to Low")
        others = [c for c in children if c.obj_name != new_low.obj_name]
        carried_base = low.custom_base
        s.busy = True
        try:
            new_low.role = "LOW"
            new_low.low_name = new_low.obj_name
            new_low.custom_base = carried_base
            new_low.status = "Manual"
            new_low.checked = True
            new_low.expanded = True
            new_low.score = new_low.margin = 0.0
            new_low.coverage = -1.0
            new_low.measured = ""
            new_low.note = ""

            low.role = "HIGH"
            low.low_name = new_low.obj_name
            low.custom_base = ""
            low.status = "Manual"
            low.checked = True
            low.score = low.margin = 0.0
            low.coverage = -1.0
            low.measured = ""
            low.note = ""

            for other in others:
                other.low_name = new_low.obj_name
        finally:
            s.busy = False
    else:
        if item.role == "LOW" and group[item.obj_name]:
            raise ValueError("Detach its Highs first")
        if action == "MOVE":
            low = rows.get(target)
            if not low or low.role != "LOW" or low.locked or low.obj_name == item.obj_name:
                raise ValueError("Choose another unlocked Low")
            if s.pairing_mode == "11" and any(i.obj_name != item.obj_name for i in group[target]):
                raise ValueError("Low already paired. Detach its High or use 1:N")
        s.busy = True
        try:
            item.role = "LOW" if action == "LOW" else "HIGH"
            item.low_name = item.obj_name if action == "LOW" else target if action == "MOVE" else ""
            item.status = "Manual" if action == "MOVE" else "Unmatched"
            item.checked = action == "MOVE"
            item.score = item.margin = 0.0
            item.coverage = -1.0
            item.measured = ""
            item.note = ""
        finally:
            s.busy = False
    rebuild(s, reorder=True)
