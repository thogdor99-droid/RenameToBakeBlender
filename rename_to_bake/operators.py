"""Operators: Analyze, Apply, Restore, Review, Color Preview, Organize, Clean, UV, and FBX Export."""

from __future__ import annotations

import json
import os
import pathlib
import bpy
from .adapters import color_preview
from .adapters.organize_service import organize_pairs
from .adapters.rename_service import (
    apply_rows,
    clear_metadata,
    commit,
    has_metadata,
    last_record,
    restore_entries,
)
from .adapters.scene_scanner import scope_objects
from .core.naming import check_format, preset_for_format, role_from_name, sanitize_id
from . import review
from .core import uv_names
from .runtime.analysis import analyze_task, clear_cache
from .runtime.task_runner import TaskRunner


def _set_status(context, text):
    try:
        if context.workspace is not None:
            context.workspace.status_text_set(text)
    except Exception:  # noqa: BLE001
        pass


def settings(context):
    return context.scene.rtb_settings


def select(context, objects, frame=False):
    available = set(context.selectable_objects)
    targets = [o for o in objects if o in available]
    if not targets:
        raise ValueError("No selectable matching meshes")
    for o in context.selected_objects:
        o.select_set(False)
    for o in targets:
        o.select_set(True)
    context.view_layer.objects.active = targets[0]
    if frame and context.area and context.area.type == "VIEW_3D":
        region = next((r for r in context.area.regions if r.type == "WINDOW"), None)
        if region:
            with context.temp_override(region=region):
                bpy.ops.view3d.view_selected(use_all_regions=False)
    return f"Selected {len(targets)} · {len(objects) - len(targets)} unavailable"


def resolve_role_objects(context, s, role: str):
    """Resolve scene meshes for LOW, HIGH, PAIRED, or UNMATCHED in review or post-Apply."""
    if s.analysis_valid:
        if review.config(s) != s.config:
            raise ValueError("Settings changed. Analyze again.")
        scope = scope_objects(context, s, [i.target for i in s.items])
        if role == "PAIRED":
            return [
                i.target for i in s.items
                if i.checked and i.role in {"LOW", "HIGH"} and i.target in scope
            ]
        if role == "UNMATCHED":
            return [
                i.target for i in s.items
                if i.status == "Unmatched" and i.target in scope
            ]
        return [
            i.target for i in s.items
            if i.role == role and i.checked and i.target in scope
        ]

    scope = scope_objects(context, s)
    if s.source_mode == "SELECTION" and s.last_batch:
        batch_scope = {
            o: "" for o in context.scene.objects
            if last_record(o).get("batch") == s.last_batch
        }
        if batch_scope:
            if not scope or all(last_record(o).get("batch") == s.last_batch for o in scope):
                scope = batch_scope
            else:
                has_roles = any(
                    (last_record(o).get("role") or r or role_from_name(o.name, s)) in {"LOW", "HIGH"}
                    for o, r in scope.items()
                )
                if not has_roles:
                    scope = batch_scope
    resolved = {
        o: (last_record(o).get("role") or r or role_from_name(o.name, s))
        for o, r in scope.items()
    }
    if role == "PAIRED":
        return [o for o, r in resolved.items() if r in {"LOW", "HIGH"}]
    if role == "UNMATCHED":
        return [o for o, r in resolved.items() if not r]
    return [o for o, r in resolved.items() if r == role]


def uv_target_objects(context):
    """Return selected mesh objects eligible for UV Set Rename (honoring Lowpoly Only)."""
    selected = [o for o in context.selected_objects if o.type == "MESH"]
    uv_s = context.scene.rtb_uv_set
    if not uv_s.lowpoly_only:
        return selected

    rtb = context.scene.rtb_settings
    review_roles = {}
    if rtb.analysis_valid:
        review_roles = {i.target: i.role for i in rtb.items if i.target is not None}

    split_lows = set()
    if rtb.source_mode == "SPLIT":
        try:
            split_lows = {o for o, r in scope_objects(context, rtb).items() if r == "LOW"}
        except ValueError:
            split_lows = set()

    targets = []
    for o in selected:
        if o in review_roles:
            role = review_roles[o]
        else:
            rec_role = ""
            try:
                rec_role = last_record(o).get("role", "")
            except ValueError:
                rec_role = ""
            role = rec_role or ("LOW" if o in split_lows else "") or role_from_name(o.name, rtb)
        if role == "LOW":
            targets.append(o)
    return targets


class ObjectMode:
    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT" and not _running


class RTB_OT_source_slot(ObjectMode, bpy.types.Operator):
    bl_idname = "rtb.source_slot"
    bl_label = "Edit Source Collections"
    bl_options = {"UNDO", "INTERNAL"}

    role: bpy.props.EnumProperty(
        items=[("MIXED", "Mixed", ""), ("LOW", "Low", ""), ("HIGH", "High", "")],
        default="MIXED",
        options={"SKIP_SAVE"},
    )
    index: bpy.props.IntProperty(default=-1, min=-1, options={"SKIP_SAVE"})

    @classmethod
    def description(cls, context, properties):
        if properties.index == -1:
            return "Add a field for another existing collection"
        return "Remove this source from the list and keep its collection in the scene"

    def execute(self, context):
        s = settings(context)
        roles = ("LOW", "HIGH") if s.source_mode == "SPLIT" else (s.source_mode,)
        if self.role not in roles:
            return {"CANCELLED"}
        primary, extra = s.source_slots(self.role)
        if self.index == -1:
            extra.add()
        elif self.index > len(extra):
            return {"CANCELLED"}
        elif self.index == 0:
            setattr(s, primary, extra[0].collection if extra else None)
            if extra:
                extra.remove(0)
        else:
            extra.remove(self.index - 1)
        s.clear_results()
        return {"FINISHED"}


class RTB_OT_select_role(ObjectMode, bpy.types.Operator):
    bl_idname = "rtb.select_role"
    bl_label = "Select by Bake Role"
    bl_options = {"UNDO"}
    role: bpy.props.StringProperty()

    def execute(self, context):
        s = settings(context)
        try:
            objs = resolve_role_objects(context, s, self.role)
            self.report({"INFO"}, select(context, objs))
            return {"FINISHED"}
        except ValueError as exc:
            self.report({"WARNING"}, str(exc))
            return {"CANCELLED"}


_running = []


class _Analyze(ObjectMode):
    selection_only = False

    def start(self, context):
        s = settings(context)
        locked, frozen = [], None
        if self.unlocked:
            if not s.analysis_valid:
                raise ValueError("Analyze first")
            locked = [i.obj_name for i in s.items if i.locked]
            if s.source_mode == "SELECTION":
                frozen = [i.target for i in s.items]
            if locked:
                dg = context.evaluated_depsgraph_get()
                saved = json.loads(s.fingerprints)
                for i in s.items:
                    if i.locked and (
                        not i.target
                        or i.target.name != i.obj_name
                        or review.signature(review.snapshot_object(i.target, dg)) != saved.get(i.obj_name)
                    ):
                        raise ValueError("Locked geometry changed. Unlock or analyze all.")
        mode = "SELECTION" if self.selection_only else s.source_mode
        scope = scope_objects(context, s, frozen, mode=mode)
        if len(scope) < 2:
            if mode == "SELECTION":
                raise ValueError("Select at least two mesh objects in Object Mode.")
            raise ValueError("Choose at least two meshes")
        self._collection_scope = scope if mode != "SELECTION" else None
        self._runner = TaskRunner(analyze_task(context, s, locked, scope=scope))
        self._scene = context.scene
        self._config = review.config(s)

    def finish(self, context):
        s = settings(context)
        if self._runner.error:
            raise self._runner.error
        if self._scene != context.scene or self._config != review.config(s):
            raise ValueError("Source changed. Retry analysis.")
        if self._collection_scope is not None and scope_objects(context, s) != self._collection_scope:
            raise ValueError("Source membership changed. Retry analysis.")
        result = self._runner.result
        if self.selection_only or s.source_mode == "SELECTION":
            if len(result.snapshots) < 2:
                detail = result.warnings[0] if result.warnings else ""
                raise ValueError(f"Select at least two usable mesh objects. {detail}")
            if s.source_mode != "SELECTION":
                s.source_mode = "SELECTION"
        review.populate(s, result, self.unlocked)
        try:
            check_format(s.high_index_format)
        except ValueError:
            default_fmt = s.bl_rna.properties["high_index_format"].default
            s.high_index_format = default_fmt
            s.high_index_preset = preset_for_format(default_fmt)
            self.report({"WARNING"}, "High Index Format reset to " + s.high_index_format)
        if s.problem:
            self.report({"WARNING"}, s.problem)
        self.report({"INFO"}, s.summary)
        return {"FINISHED"}

    def execute(self, context):
        try:
            self.start(context)
            while not self._runner.step():
                pass
            return self.finish(context)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

    def invoke(self, context, event):
        try:
            self.start(context)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self._wm = context.window_manager
        self._wm.progress_begin(0, 100)
        self._timer = self._wm.event_timer_add(0.01, window=context.window)
        self._wm.modal_handler_add(self)
        _running.append(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if self not in _running:
            return {"CANCELLED"}
        if event.type == "ESC":
            self.cancel(context)
            return {"CANCELLED"}
        if event.type == "TIMER" and getattr(event, "timer", self._timer) == self._timer:
            try:
                if self._runner.step():
                    self.cleanup(context)
                    return self.finish(context)
                self._wm.progress_update(self._runner.percent)
                _set_status(context, f"Analyzing {self._runner.percent}% · Esc to cancel")
            except Exception as exc:
                self.cancel(context)
                self.report({"ERROR"}, str(exc))
                return {"CANCELLED"}
        return {"RUNNING_MODAL"}

    def cancel(self, context):
        if self in _running:
            self._runner.cancel()
            self.cleanup(context)

    def cleanup(self, context):
        _running.remove(self)
        self._wm.event_timer_remove(self._timer)
        self._wm.progress_end()
        _set_status(context, None)


class RTB_OT_analyze(_Analyze, bpy.types.Operator):
    bl_idname = "rtb.analyze"
    bl_label = "Analyze"
    unlocked: bpy.props.BoolProperty(default=False, options={"SKIP_SAVE"})


class RTB_OT_analyze_selection(_Analyze, bpy.types.Operator):
    """Start a new preview from selected meshes only, replacing previous groups and locks"""

    bl_idname = "rtb.analyze_selection"
    bl_label = "Analyze Selection"
    selection_only = True
    unlocked = False


class RTB_OT_review(ObjectMode, bpy.types.Operator):
    bl_idname = "rtb.review"
    bl_label = "Edit Bake Group"
    bl_options = {"UNDO"}
    name_key: bpy.props.StringProperty()
    action: bpy.props.StringProperty()
    target: bpy.props.StringProperty()

    @classmethod
    def description(cls, context, properties):
        return {
            "FRAME": "Select and frame the whole bake group in the 3D Viewport",
            "FRAME_ITEM": "Select and frame only this mesh in the 3D Viewport",
            "ISOLATE": "Toggle Local View (isolate) for this bake group",
            "SWAP": "Swap Low and High roles for this group",
            "CLEAR_BASE": "Clear the custom Base Name override for this group",
            "LOCK": "Lock or unlock this group during Reanalyze Unlocked",
            "TOGGLE": "Approve or unapprove all Highs in this group",
            "LOW": "Set this mesh as a Lowpoly",
            "HIGH": "Set as Highpoly or detach from its current Low",
            "MOVE": "Assign this Highpoly to the chosen Lowpoly",
        }.get(properties.action, "Edit bake group")

    def execute(self, context):
        s = settings(context)
        item = next((i for i in s.items if i.obj_name == self.name_key), None)
        if not item:
            return {"CANCELLED"}
        try:
            if self.action == "FRAME":
                objects = [
                    i.target for i in s.items
                    if i.obj_name == item.obj_name or (item.low_name and i.low_name == item.low_name)
                ]
                self.report({"INFO"}, select(context, objects, frame=True))
            elif self.action == "FRAME_ITEM":
                self.report({"INFO"}, select(context, [item.target], frame=True))
            elif self.action == "ISOLATE":
                if not context.area or context.area.type != "VIEW_3D":
                    raise ValueError("Isolate requires a 3D Viewport")
                region = next((r for r in context.area.regions if r.type == "WINDOW"), None)
                if not region:
                    raise ValueError("No 3D Viewport window region found")
                space = context.space_data
                if space and getattr(space, "local_view", None) is not None:
                    with context.temp_override(region=region):
                        bpy.ops.view3d.localview()
                    self.report({"INFO"}, "Exited Local View")
                else:
                    objects = [
                        i.target for i in s.items
                        if i.obj_name == item.obj_name
                        or (item.low_name and i.low_name == item.low_name)
                    ]
                    msg = select(context, objects, frame=False)
                    with context.temp_override(region=region):
                        bpy.ops.view3d.localview(frame_selected=True)
                    self.report({"INFO"}, f"Isolated group · {msg}")
            else:
                review.change(s, item, self.action, self.target)
            return {"FINISHED"}
        except ValueError as exc:
            self.report({"WARNING"}, str(exc))
            return {"CANCELLED"}


class RTB_OT_color_preview(ObjectMode, bpy.types.Operator):
    """Toggle non-destructive group color preview in the 3D Viewport"""

    bl_idname = "rtb.color_preview"
    bl_label = "Color Preview"
    bl_options = {"REGISTER"}

    def execute(self, context):
        s = settings(context)
        try:
            if s.color_preview_active:
                color_preview.disable(s)
                self.report({"INFO"}, "Restored original viewport colors")
            else:
                color_preview.enable(s)
                self.report({"INFO"}, "Group color preview enabled (red = unmatched, gray = skipped)")
            return {"FINISHED"}
        except ValueError as exc:
            self.report({"WARNING"}, str(exc))
            return {"CANCELLED"}


class RTB_OT_review_batch(ObjectMode, bpy.types.Operator):
    """Batch-approve, clear, expand, or collapse items in the Review list"""

    bl_idname = "rtb.review_batch"
    bl_label = "Batch Edit Review"
    bl_options = {"UNDO"}

    action: bpy.props.EnumProperty(
        items=[
            ("SELECT_ALL", "Select All", "Approve all unlocked paired items matching the current filter"),
            ("DESELECT_ALL", "Deselect All", "Unapprove all unlocked paired items matching the current filter"),
            ("EXPAND_ALL", "Expand All", "Expand all Lowpoly groups"),
            ("COLLAPSE_ALL", "Collapse All", "Collapse all Lowpoly groups"),
        ],
        default="SELECT_ALL",
        options={"SKIP_SAVE"},
    )

    @classmethod
    def description(cls, context, properties):
        return {
            "SELECT_ALL": "Approve all unlocked paired items matching the current filter",
            "DESELECT_ALL": "Unapprove all unlocked paired items matching the current filter",
            "EXPAND_ALL": "Expand all Lowpoly groups in the Review list",
            "COLLAPSE_ALL": "Collapse all Lowpoly groups in the Review list",
        }.get(properties.action, "Batch edit Review list")

    def execute(self, context):
        s = settings(context)
        if not s.analysis_valid or not s.items:
            return {"CANCELLED"}
        count = review.batch_action(s, self.action)
        labels = {
            "SELECT_ALL": f"Approved {count} High item(s)",
            "DESELECT_ALL": f"Unapproved {count} High item(s)",
            "EXPAND_ALL": f"Expanded {count} group(s)",
            "COLLAPSE_ALL": f"Collapsed {count} group(s)",
        }
        self.report({"INFO"}, labels.get(self.action, "Updated Review"))
        return {"FINISHED"}


class RTB_OT_pick_active(ObjectMode, bpy.types.Operator):
    """Jump to the active 3D Viewport object in the Review list"""

    bl_idname = "rtb.pick_active"
    bl_label = "Pick Active from Viewport"
    bl_options = {"INTERNAL"}

    def execute(self, context):
        s = settings(context)
        if not s.analysis_valid or not s.items:
            return {"CANCELLED"}
        obj = context.active_object
        if obj is None:
            self.report({"WARNING"}, "No active object in viewport")
            return {"CANCELLED"}
        idx = next((i for i, item in enumerate(s.items) if item.target == obj), None)
        if idx is None:
            self.report({"WARNING"}, f"'{obj.name}' is not in the current preview")
            return {"CANCELLED"}
        item = s.items[idx]
        hits = review.visible_group_keys(s)
        if (item.low_name or item.obj_name) not in hits:
            s.filter_mode = "ALL"
            s.filter_text = ""
        if item.role == "HIGH" and item.low_name:
            low_item = next((r for r in s.items if r.obj_name == item.low_name), None)
            if low_item is not None:
                low_item.expanded = True
        s.busy = True
        try:
            s.active_row = idx
        finally:
            s.busy = False
        return {"FINISHED"}


class RTB_OT_pair_selected(ObjectMode, bpy.types.Operator):
    """Pair the currently selected preview meshes (lowest density becomes Low)"""

    bl_idname = "rtb.pair_selected"
    bl_label = "Pair Selected"
    bl_options = {"UNDO"}

    def execute(self, context):
        s = settings(context)
        try:
            low_name, n_highs = review.pair_objects(s, context.selected_objects)
        except ValueError as exc:
            self.report({"WARNING"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, f"Paired {low_name} (Low) with {n_highs} High(s)")
        return {"FINISHED"}


_choices = []


def low_choices(self, context):
    global _choices
    _choices = [
        (i.obj_name, i.obj_name, "")
        for i in settings(context).items
        if i.role == "LOW" and not i.locked and i.obj_name != self.name_key
    ]
    return _choices


class RTB_OT_choose_low(ObjectMode, bpy.types.Operator):
    bl_idname = "rtb.choose_low"
    bl_label = "Choose Low"
    bl_property = "choice"
    name_key: bpy.props.StringProperty()
    choice: bpy.props.EnumProperty(items=low_choices)

    def invoke(self, context, event):
        if not low_choices(self, context):
            self.report({"WARNING"}, "Set an unlocked Low first")
            return {"CANCELLED"}
        context.window_manager.invoke_search_popup(self)
        return {"FINISHED"}

    def execute(self, context):
        return bpy.ops.rtb.review(action="MOVE", name_key=self.name_key, target=self.choice)


class RTB_OT_apply(ObjectMode, bpy.types.Operator):
    bl_idname = "rtb.apply"
    bl_label = "Apply Rename"
    bl_options = {"UNDO"}

    def execute(self, context):
        s = settings(context)
        try:
            review.validate(context, s)
            if s.organize_collections:
                lo_col = (s.low_collection_name or "").strip() or "Bake_Low"
                hi_col = (s.high_collection_name or "").strip() or "Bake_High"
                if lo_col.casefold() == hi_col.casefold():
                    raise ValueError("Use distinct Low and High collection names")
            before = [(i.obj_name, i.new_name) for i in s.items if i.checked]
            review.rebuild(s)
            if s.problem:
                raise ValueError(s.problem)
            rows = [i for i in s.items if i.checked]
            if not rows:
                raise ValueError("No approved groups")
            if before != [(i.obj_name, i.new_name) for i in rows]:
                raise ValueError("Names changed. Review the updated preview.")
            if s.color_preview_active or s.color_preview_backup:
                color_preview.disable(s)
            low_objs = [i.target for i in rows if i.role == "LOW"]
            high_objs = [i.target for i in rows if i.role == "HIGH"]
            count = apply_rows(rows, sync_mesh_data=s.sync_mesh_data)
            if s.source_mode == "SELECTION":
                s.last_batch = last_record(rows[0].target)["batch"]
            organized_msg = ""
            if s.organize_collections:
                moved_low, moved_high = organize_pairs(
                    context, low_objs, high_objs, s.low_collection_name, s.high_collection_name
                )
                organized_msg = f" · sorted {moved_low} Low / {moved_high} High"
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        s.clear_results()
        s.summary = f"Renamed {count} objects{organized_msg}"
        self.report({"INFO"}, s.summary)
        return {"FINISHED"}


class RTB_OT_organize_collections(ObjectMode, bpy.types.Operator):
    """Move detected or renamed Lowpoly and Highpoly objects into separate collections"""

    bl_idname = "rtb.organize_collections"
    bl_label = "Sort into Low / High Collections"
    bl_options = {"UNDO"}

    def execute(self, context):
        s = settings(context)
        try:
            low_objs = resolve_role_objects(context, s, "LOW")
            high_objs = resolve_role_objects(context, s, "HIGH")
            moved_low, moved_high = organize_pairs(
                context, low_objs, high_objs, s.low_collection_name, s.high_collection_name
            )
        except ValueError as exc:
            self.report({"WARNING"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, f"Sorted {moved_low} Low and {moved_high} High into collections")
        return {"FINISHED"}


class RTB_OT_restore(ObjectMode, bpy.types.Operator):
    bl_idname = "rtb.restore"
    bl_label = "Restore Names"
    bl_options = {"UNDO"}
    count: bpy.props.IntProperty()
    preview: bpy.props.StringProperty()

    def invoke(self, context, event):
        try:
            entries = restore_entries(context, settings(context))
            if not entries:
                raise ValueError("No history in this scope")
            self.count = len(entries)
            self.preview = json.dumps([(o.name, n) for o, n, _, _ in entries])
            return context.window_manager.invoke_props_dialog(self, width=360)
        except ValueError as exc:
            self.report({"WARNING"}, str(exc))
            return {"CANCELLED"}

    def draw(self, context):
        self.layout.label(text=f"Restore {self.count} objects?", icon="LOOP_BACK")
        for old, new in json.loads(self.preview)[:8]:
            self.layout.label(text=f"{old} → {new}")

    def execute(self, context):
        s = settings(context)
        try:
            warnings = []
            entries = restore_entries(context, s, warnings)
            if self.preview and self.preview != json.dumps([(o.name, n) for o, n, _, _ in entries]):
                raise ValueError("Restore list changed. Please review again.")
            if s.color_preview_active or s.color_preview_backup:
                color_preview.disable(s)
            count = commit(entries)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        s.clear_results()
        if warnings:
            self.report({"WARNING"}, f"{len(warnings)} history warning(s). {warnings[0]}")
        s.summary = f"Restored {count} objects"
        self.report({"INFO"}, s.summary)
        return {"FINISHED"}


class RTB_OT_clear_history(ObjectMode, bpy.types.Operator):
    """Remove Rename to Bake custom properties (history metadata) from objects"""

    bl_idname = "rtb.clear_history"
    bl_label = "Clear Bake Metadata"
    bl_options = {"UNDO"}

    scope: bpy.props.EnumProperty(
        name="Scope",
        items=[
            ("SELECTED", "Selected Objects", "Remove bake metadata from selected objects"),
            ("SOURCE", "Current Source", "Remove bake metadata from objects in the current source"),
            ("ALL", "Entire File", "Remove bake metadata from all objects in this blend file"),
        ],
        default="ALL",
    )

    def _targets(self, context):
        s = settings(context)
        if self.scope == "SELECTED":
            objs = list(context.selected_objects)
        elif self.scope == "SOURCE":
            objs = list(scope_objects(context, s))
        else:
            objs = list(bpy.data.objects)
        return [o for o in objs if has_metadata(o)]

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=340)

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "scope")
        try:
            count = len(self._targets(context))
        except ValueError as exc:
            layout.label(text=str(exc), icon="ERROR")
            return
        layout.label(text=f"{count} object(s) have bake metadata", icon="INFO")
        if count:
            layout.label(text="Restore will no longer be available for these objects.", icon="ERROR")

    def execute(self, context):
        try:
            targets = self._targets(context)
        except ValueError as exc:
            self.report({"WARNING"}, str(exc))
            return {"CANCELLED"}
        if not targets:
            self.report({"INFO"}, "No bake metadata found in this scope")
            return {"FINISHED"}
        cleaned = clear_metadata(targets)
        settings(context).last_batch = ""
        self.report({"INFO"}, f"Cleared bake metadata from {cleaned} object(s)")
        return {"FINISHED"}


class RTB_OT_clear(bpy.types.Operator):
    """Clear the analysis preview"""

    bl_idname = "rtb.clear"
    bl_label = "Clear Preview"
    bl_options = {"REGISTER"}

    def execute(self, context):
        context.scene.rtb_settings.clear_results()
        return {"FINISHED"}


def _apply_uv_changes(mesh, changes):
    layers = mesh.uv_layers
    for i in changes:  # park first so Blender never auto-suffixes a collision
        layers[i].name = f"__hl_uv_{i}"
    for i, name in changes.items():
        layers[i].name = name


class RTB_OT_rename_uv(bpy.types.Operator):
    """Rename the UV maps of selected mesh objects"""

    bl_idname = "rtb.rename_uv"
    bl_label = "Rename UV Maps"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return any(o.type == "MESH" for o in context.selected_objects)

    def execute(self, context):
        s = context.scene.rtb_uv_set
        base = uv_names.normalize_name(s.uv_name)
        if context.mode not in {"OBJECT", "EDIT_MESH"}:
            self.report({"ERROR"}, "Switch to Object Mode or Edit Mode first")
            return {"CANCELLED"}

        was_edit = context.mode == "EDIT_MESH"
        if was_edit:
            bpy.ops.object.mode_set(mode="OBJECT")  # flush edit-mesh data before renaming
        try:
            target_objs = uv_target_objects(context)
            if not target_objs:
                msg = "No selected Lowpoly meshes found" if s.lowpoly_only else "No selected mesh objects"
                self.report({"WARNING"}, msg)
                return {"CANCELLED"}

            target_set = set(target_objs)
            meshes, objects = {}, 0
            for o in target_objs:
                objects += 1
                meshes.setdefault(o.data.name_full, o.data)  # shared mesh data: once

            renamed = created = 0
            skipped = {}
            for mesh in meshes.values():
                if mesh.library is not None:
                    skipped["linked data"] = skipped.get("linked data", 0) + 1
                    continue
                if not s.allow_shared and mesh.users > 1 and any(
                    o.data == mesh and o not in target_set for o in bpy.data.objects
                ):
                    skipped["shared outside selection"] = skipped.get("shared outside selection", 0) + 1
                    continue
                layers = mesh.uv_layers
                if len(base.encode()) > 63 or (not layers and mesh.attributes.get(base)):
                    skipped["attribute or length conflict"] = skipped.get("attribute or length conflict", 0) + 1
                    continue
                if len(layers) == 0:
                    if s.create_missing:
                        created_layer = layers.new(name=base)
                        if created_layer.name != base:
                            layers.remove(created_layer)
                            skipped["UV conflict"] = skipped.get("UV conflict", 0) + 1
                            continue
                        created += 1
                    else:
                        skipped["no UV map"] = skipped.get("no UV map", 0) + 1
                    continue
                changes, reason = uv_names.plan(
                    [layer.name for layer in layers], layers.active_index, s.mode, base
                )
                if reason:
                    skipped[reason] = skipped.get(reason, 0) + 1
                    continue
                if changes:
                    old = {i: layers[i].name for i in changes}
                    if any(
                        len(n.encode()) > 63 or (mesh.attributes.get(n) and n not in old.values())
                        for n in changes.values()
                    ):
                        skipped["attribute or length conflict"] = skipped.get("attribute or length conflict", 0) + 1
                        continue
                    try:
                        _apply_uv_changes(mesh, changes)
                        if any(layers[i].name != n for i, n in changes.items()):
                            raise ValueError("UV conflict")
                    except Exception:
                        _apply_uv_changes(mesh, old)
                        skipped["UV conflict"] = skipped.get("UV conflict", 0) + 1
                        continue
                    renamed += len(changes)
        finally:
            if was_edit:
                bpy.ops.object.mode_set(mode="EDIT")

        msg = f"Renamed {renamed} UV map(s) on {len(meshes)} mesh(es) ({objects} object(s))"
        if created:
            msg += f", created {created}"
        if skipped:
            msg += "; skipped: " + ", ".join(f"{k} x{v}" for k, v in skipped.items())
        self.report({"WARNING"} if skipped else {"INFO"}, msg)
        return {"FINISHED"}


class RTB_OT_export_fbx(ObjectMode, bpy.types.Operator):
    """Export Lowpoly and/or Highpoly bake FBX files with clean Substance/Marmoset defaults"""

    bl_idname = "rtb.export_fbx"
    bl_label = "Export Bake FBX"
    bl_options = {"REGISTER"}

    target: bpy.props.EnumProperty(
        items=[
            ("BOTH", "Low + High", "Export separate Lowpoly and Highpoly FBX files"),
            ("LOW", "Low Only", "Export Lowpoly FBX only"),
            ("HIGH", "High Only", "Export Highpoly FBX only"),
        ],
        default="BOTH",
        options={"SKIP_SAVE"},
    )

    def execute(self, context):
        s = settings(context)
        exp = context.scene.rtb_export
        if not hasattr(bpy.ops.export_scene, "fbx"):
            self.report({"ERROR"}, "Blender FBX exporter is not enabled")
            return {"CANCELLED"}

        raw_dir = (exp.export_dir or "").strip() or "//"
        if raw_dir.startswith("//") and not bpy.data.filepath:
            self.report({"WARNING"}, "Save the .blend file or choose an output folder first")
            return {"CANCELLED"}
        out_dir = pathlib.Path(bpy.path.abspath(raw_dir))

        base = sanitize_id(exp.base_name)
        if not base:
            base = sanitize_id(pathlib.Path(bpy.data.filepath).stem) if bpy.data.filepath else "BakeAsset"
            base = base or "BakeAsset"

        roles = ("LOW", "HIGH") if self.target == "BOTH" else (self.target,)
        batches = []
        try:
            for role in roles:
                objs = resolve_role_objects(context, s, role)
                selectable = set(context.selectable_objects)
                valid = [o for o in objs if o in selectable]
                if valid:
                    suffix = s.low_suffix if role == "LOW" else s.high_suffix
                    batches.append((role, valid, out_dir / f"{base}{suffix}.fbx"))
        except ValueError as exc:
            self.report({"WARNING"}, str(exc))
            return {"CANCELLED"}

        if not batches:
            self.report({"WARNING"}, "No selectable Low/High meshes found to export")
            return {"CANCELLED"}

        os.makedirs(out_dir, exist_ok=True)
        prev_selected = list(context.selected_objects)
        prev_active = context.view_layer.objects.active
        exported = []
        try:
            for role, objs, filepath in batches:
                for o in context.selected_objects:
                    o.select_set(False)
                for o in objs:
                    o.select_set(True)
                context.view_layer.objects.active = objs[0]
                res = bpy.ops.export_scene.fbx(
                    filepath=str(filepath),
                    check_existing=False,
                    use_selection=True,
                    object_types={"MESH"},
                    use_mesh_modifiers=exp.apply_modifiers,
                    mesh_smooth_type=exp.smoothing,
                    use_triangles=(exp.triangulate_low if role == "LOW" else False),
                    use_tspace=True,
                    use_custom_props=False,
                    add_leaf_bones=False,
                    bake_anim=False,
                    apply_scale_options="FBX_SCALE_ALL",
                )
                if res != {"FINISHED"}:
                    raise RuntimeError(f"FBX export failed for {filepath.name}")
                exported.append(filepath.name)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        finally:
            for o in context.selected_objects:
                o.select_set(False)
            for o in prev_selected:
                try:
                    o.select_set(True)
                except ReferenceError:
                    pass
            try:
                context.view_layer.objects.active = prev_active
            except ReferenceError:
                pass

        self.report({"INFO"}, f"Exported {', '.join(exported)} to {out_dir}")
        return {"FINISHED"}


classes = (
    RTB_OT_source_slot,
    RTB_OT_select_role,
    RTB_OT_analyze,
    RTB_OT_analyze_selection,
    RTB_OT_apply,
    RTB_OT_organize_collections,
    RTB_OT_restore,
    RTB_OT_clear_history,
    RTB_OT_review,
    RTB_OT_color_preview,
    RTB_OT_review_batch,
    RTB_OT_pick_active,
    RTB_OT_pair_selected,
    RTB_OT_choose_low,
    RTB_OT_clear,
    RTB_OT_rename_uv,
    RTB_OT_export_fbx,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)


def unregister():
    clear_cache()
    for op in list(_running):
        op.cancel(bpy.context)
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
