"""Atomic two-phase rename and restore (bpy only)."""

from __future__ import annotations

import uuid
import json
import time

import bpy

KEYS = ("hl_orig_name", "hl_orig_data", "rtb_history", "rtb_history_backup")
HISTORY_KEYS = ("rtb_history", "rtb_history_backup")


def _can_rename_mesh_data(obj) -> bool:
    data = getattr(obj, "data", None)
    return bool(
        obj.type == "MESH"
        and data is not None
        and data.users == 1
        and data.library is None
        and data.override_library is None
        and data.is_editable
    )


def _decode(raw):
    try:
        records = json.loads(raw)
    except (TypeError, ValueError, RecursionError):
        return None
    if not isinstance(records, list) or not records:
        return None
    for rec in records:
        if not isinstance(rec, dict) or rec.get("role") not in ("LOW", "HIGH"):
            return None
        if not all(isinstance(rec.get(k), str) and rec[k] for k in ("batch", "before", "after", "group")):
            return None
        if not rec["batch"].isascii() or not rec["batch"].isdigit() or len(rec["batch"]) > 32:
            return None
        if "size" in rec and (type(rec["size"]) is not int or rec["size"] < 2):
            return None
        if "original" in rec and (not isinstance(rec["original"], str) or not rec["original"]):
            return None
        for opt_key in ("data_before", "data_orig"):
            if opt_key in rec and (not isinstance(rec[opt_key], str) or not rec[opt_key]):
                return None
    return records


def history(obj, warnings=None):
    if not any(k in obj for k in HISTORY_KEYS):
        return []
    primary = _decode(obj.get("rtb_history"))
    backup = _decode(obj.get("rtb_history_backup"))
    if primary and backup and primary != backup:
        raise ValueError(f"{obj.name}: conflicting history copies. Check originals.")
    if primary or backup:
        if not primary and warnings is not None:
            warnings.append(f"{obj.name}: using backup history")
        return primary or backup
    raise ValueError(f"{obj.name}: invalid rtb_history. Check Source Originals.")


def _props(original, records, orig_data=None):
    raw = json.dumps(records, separators=(",", ":"))
    props = dict(hl_orig_name=original, rtb_history=raw, rtb_history_backup=raw)
    if orig_data:
        props["hl_orig_data"] = orig_data
    return props


def last_record(obj):
    data = history(obj)
    return data[-1] if data and data[-1]["after"] == obj.name else {}


def validate_map(mapping):
    from ..core.naming import find_conflicts
    conflicts = find_conflicts(mapping, (o.name for o in bpy.data.objects))
    for old, new in mapping.items():
        obj = bpy.data.objects.get(old)
        if not obj or obj.library or obj.override_library or not obj.is_editable:
            conflicts.append(f"Cannot edit {old}")
        if not new.strip() or len(new.encode()) > 255 or any(ord(c)<32 for c in new):
            conflicts.append(f"Invalid or too long: {old}")
    if conflicts:
        raise ValueError(conflicts[0])


def _write(objects, names):
    for obj in objects:
        obj.name = "__rtb_" + uuid.uuid4().hex
    for obj, name in zip(objects, names):
        obj.name = name
        if obj.name != name:
            raise ValueError(f"Blender changed the requested name: {name}")


def _write_mesh_data(data_targets):
    if not data_targets:
        return
    for mesh, _ in data_targets:
        mesh.name = "__rtb_d_" + uuid.uuid4().hex
    for mesh, name in data_targets:
        mesh.name = name


def _set_props(obj, props):
    for k in KEYS:
        if k in props:
            obj[k] = props[k]
        elif k in obj:
            del obj[k]


def commit(entries):
    if not entries:
        raise ValueError("No objects to rename")
    normalized = [
        (e[0], e[1], e[2], e[3] if len(e) > 3 else None)
        for e in entries
    ]
    objects, names, properties, data_names = zip(*normalized)
    before = [o.name for o in objects]
    if any(bpy.data.objects.get(o.name) != o for o in objects) or len(set(before)) != len(before):
        raise ValueError("Ambiguous source names")
    validate_map(dict(zip(before, names)))
    saved = [{k: o[k] for k in KEYS if k in o} for o in objects]
    data_targets = [
        (o.data, dname)
        for o, dname in zip(objects, data_names)
        if dname and _can_rename_mesh_data(o)
    ]
    saved_data = [(mesh, mesh.name) for mesh, _ in data_targets]
    try:
        _write(objects, names)
        _write_mesh_data(data_targets)
        for obj, props in zip(objects, properties):
            _set_props(obj, props)
    except Exception:
        _write(objects, before)
        _write_mesh_data(saved_data)
        for obj, props in zip(objects, saved):
            _set_props(obj, props)
        raise
    return len(objects)


def apply_rows(rows, *, sync_mesh_data: bool = False):
    batch = str(time.time_ns())
    entries = []
    for row in rows:
        obj = row.target
        records = history(obj)
        original = obj.get("hl_orig_name") or (records[0]["before"] if records else obj.name)
        if not isinstance(original, str):
            raise ValueError(f"{obj.name}: invalid hl_orig_name")
        orig_data = obj.get("hl_orig_data")
        if orig_data is not None and not isinstance(orig_data, str):
            orig_data = None
        record = dict(
            batch=batch,
            before=obj.name,
            after=row.new_name,
            role=row.role,
            group=row.low_name,
            size=len(rows),
            original=original,
        )
        new_data_name = None
        if sync_mesh_data and _can_rename_mesh_data(obj):
            if not orig_data:
                orig_data = obj.data.name
            record["data_before"] = obj.data.name
            record["data_orig"] = orig_data
            new_data_name = row.new_name
        records.append(record)
        entries.append((obj, row.new_name, _props(original, records, orig_data), new_data_name))
    return commit(entries)


def restore_entries(context, s, warnings=None):
    from .scene_scanner import scope_objects
    if s.restore_mode == "SOURCE":
        objects = scope_objects(context, s)
    else:
        objects = bpy.data.objects
    entries = []
    if s.restore_mode == "LAST":
        rows = []
        for obj in objects:
            try:
                records = history(obj, warnings)
            except ValueError:
                # A stray broken property alone cannot identify a rename batch.
                if "hl_orig_name" in obj or "rtb_history_backup" in obj:
                    raise
                if warnings is not None:
                    warnings.append(f"{obj.name}: ignored invalid orphan rtb_history")
                continue
            if records:
                rows.append((obj, records))
        latest = max((int(r[-1]["batch"]) for _, r in rows), default=None)
        members = [(o, r) for o, r in rows if int(r[-1]["batch"]) == latest]
        for obj, records in members:
            if obj.name != records[-1]["after"]:
                raise ValueError(f"{obj.name} changed since Apply. Review source originals.")
        if any(r[-1].get("size", len(members)) != len(members) for _, r in members):
            raise ValueError("Incomplete rename batch. Check missing objects or use Source Originals.")
        # Older batches lack a count. Still require both roles in every group.
        groups = {}
        for obj, records in members:
            rec = records[-1]
            groups.setdefault(rec["group"], set()).add(rec["role"])
        if any(roles != {"LOW", "HIGH"} for roles in groups.values()):
            raise ValueError("Incomplete rename group. Check Source Originals.")
        for obj, records in members:
            last = records.pop()
            name = last["before"]
            original = obj.get("hl_orig_name") or last.get("original") or (
                records[0]["before"] if records else name)
            data_before = last.get("data_before")
            orig_data = obj.get("hl_orig_data") or last.get("data_orig")
            if records:
                props = _props(original, records, orig_data)
            else:
                props = {}
                if original != name:
                    props["hl_orig_name"] = original
                if orig_data and data_before and orig_data != data_before:
                    props["hl_orig_data"] = orig_data
            entries.append((obj, name, props, data_before))
    else:
        for obj in objects:
            if obj.get("hl_orig_name"):
                orig_data = obj.get("hl_orig_data")
                entries.append((
                    obj,
                    obj["hl_orig_name"],
                    {},
                    orig_data if isinstance(orig_data, str) and orig_data else None,
                ))
    return entries


def has_metadata(obj) -> bool:
    return any(k in obj for k in KEYS)


def clear_metadata(objects) -> int:
    """Remove all Rename to Bake custom properties from editable objects."""
    cleaned = 0
    for obj in objects:
        if obj is None or obj.library is not None or obj.override_library is not None or not obj.is_editable:
            continue
        removed = False
        for key in KEYS:
            if key in obj:
                del obj[key]
                removed = True
        if removed:
            cleaned += 1
    return cleaned
