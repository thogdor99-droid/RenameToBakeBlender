"""N-panel UI for Rename to Bake."""

from __future__ import annotations

import json
import bpy
from .operators import uv_target_objects
from .review import config, visible_group_keys
from .core.naming import naming_error, sample_preview_names

CATEGORY = "Rename to Bake"  # default sidebar tab = add-on name


class _RTBPanel:
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = CATEGORY


def draw_sources(layout, s, role):
    primary, extra = s.source_slots(role)
    label = "" if role == "MIXED" else role.title() + " "
    if label:
        layout.label(text=label + "Collections")
    fields = [(s, primary)] + [(item, "collection") for item in extra]
    for index, (owner, prop) in enumerate(fields):
        row = layout.row(align=True)
        row.alert = bool(extra) and not getattr(owner, prop)
        row.prop(owner, prop, text="")
        if extra:
            op = row.operator("rtb.source_slot", text="", icon="REMOVE")
            op.role, op.index = role, index
    op = layout.operator("rtb.source_slot", text=f"Add {label}Collection", icon="ADD")
    op.role, op.index = role, -1


class RTB_PT_source(_RTBPanel, bpy.types.Panel):
    bl_label = "Source"
    bl_idname = "RTB_PT_source"
    bl_order = 0

    def draw(self, context):
        layout = self.layout
        s = context.scene.rtb_settings
        col = layout.column(align=True)
        col.prop(s, "source_mode", text="")
        if s.source_mode != "SELECTION":
            if s.source_mode == "SPLIT":
                draw_sources(col, s, "LOW")
                draw_sources(col, s, "HIGH")
            else:
                draw_sources(col, s, "MIXED")
            col.prop(s, "include_children")
            col.prop(s, "include_hidden")
        else:
            col.label(text=f"{sum(o.type == 'MESH' for o in context.selected_objects)} meshes selected")
            if s.analysis_valid:
                col.label(text=f"{len(s.items)} meshes in preview", icon="PINNED")
        actions = layout.column(align=True)
        actions.scale_y = 1.2
        if s.source_mode != "SELECTION":
            actions.operator("rtb.analyze", icon="VIEWZOOM", text="Analyze All").unlocked = False
        row = actions.row(align=True)
        row.operator("rtb.analyze_selection", icon="RESTRICT_SELECT_OFF")
        row.operator("rtb.clear", icon="X", text="")
        if s.analysis_valid:
            layout.operator("rtb.analyze", text="Reanalyze Unlocked", icon="FILE_REFRESH").unlocked = True


class RTB_PT_detection(_RTBPanel, bpy.types.Panel):
    bl_label = "Detection"
    bl_idname = "RTB_PT_detection"
    bl_order = 1

    def draw(self, context):
        layout = self.layout
        s = context.scene.rtb_settings
        col = layout.column(align=True)
        col.prop(s, "pairing_mode", expand=True)
        col.prop(s, "quality")
        row = col.row(align=True)
        row.prop(s, "max_ray_mode", text="")
        if s.max_ray_mode == "PERCENT":
            row.prop(s, "max_ray_percent", text="")
        col.prop(s, "min_confidence", slider=True)
        col.prop(s, "auto_approve_all")


class RTB_PT_advanced(_RTBPanel, bpy.types.Panel):
    bl_label = "Advanced"
    bl_idname = "RTB_PT_advanced"
    bl_parent_id = "RTB_PT_detection"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        s = context.scene.rtb_settings
        col = layout.column(align=True)
        col.prop(s, "density_ratio_threshold")
        col.prop(s, "tolerance_percent")
        row = col.row(align=True)
        row.prop(s, "coarse_samples")
        row.prop(s, "fine_samples")
        col.prop(s, "use_uv_signal")
        col.prop(s, "use_name_signal")
        col.prop(s, "seed")


class RTB_PT_naming(_RTBPanel, bpy.types.Panel):
    bl_label = "Naming"
    bl_idname = "RTB_PT_naming"
    bl_order = 2

    def draw(self, context):
        layout = self.layout
        s = context.scene.rtb_settings
        col = layout.column(align=True)
        col.prop(s, "numbering_mode")
        col.prop(s, "prefix")
        row = col.row(align=True)
        row.prop(s, "low_suffix")
        row.prop(s, "high_suffix")
        col.prop(s, "high_index_preset")
        if s.high_index_preset == "CUSTOM":
            col.prop(s, "high_index_format")
        if s.numbering_mode != "KEEP_BASE":
            col.prop(s, "id_digits")
        col.prop(s, "sync_mesh_data")
        col.prop(s, "organize_collections")
        if s.organize_collections:
            row = col.row(align=True)
            row.prop(s, "low_collection_name", text="")
            row.prop(s, "high_collection_name", text="")
        err = naming_error(s)
        if err:
            layout.label(text=err, icon="ERROR")
        else:
            low_ex, high_ex, high_multi = sample_preview_names(s)
            sample = f"{low_ex} · {high_multi}" if s.pairing_mode == "1N" else f"{low_ex} · {high_ex}"
            row = layout.row()
            row.enabled = False
            row.label(text=sample, icon="SORTALPHA")


def edit(layout, item, action, text="", icon="NONE", target=""):
    op = layout.operator("rtb.review", text=text, icon=icon)
    op.name_key = item.obj_name
    op.action = action
    op.target = target


class RTB_UL_preview(bpy.types.UIList):
    def filter_items(self, context, data, propname):
        rows = getattr(data, propname)
        folded = {i.obj_name for i in rows if i.role == "LOW" and not i.expanded}
        hits = visible_group_keys(data)
        return [
            self.bitflag_filter_item
            if (i.low_name or i.obj_name) in hits
            and (i.role == "LOW" or i.low_name not in folded)
            else 0
            for i in rows
        ], []

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        if item.role == "LOW":
            row.prop(
                item,
                "expanded",
                text="",
                emboss=False,
                icon="TRIA_DOWN" if item.expanded else "TRIA_RIGHT",
            )
            if item.status != "Unmatched":
                box = row.row(align=True)
                box.enabled = not item.locked
                edit(
                    box,
                    item,
                    "TOGGLE",
                    icon="REMOVE" if item.checked and item.partial else
                    "CHECKBOX_HLT" if item.checked else "CHECKBOX_DEHLT",
                )
        elif item.low_name:
            row.separator(factor=1.5)
            box = row.row(align=True)
            box.enabled = not item.locked
            box.prop(item, "checked", text="")
        cell = row.row(align=True)
        cell.alert = bool(
            item.conflict or item.warning or (item.status == "Ambiguous" and not item.checked)
        )
        ic = "QUESTION" if item.role == "UNKNOWN" else "MESH_CUBE" if item.role == "LOW" else "MESH_ICOSPHERE"
        cell.label(text=item.obj_name, icon=ic)
        if item.new_name:
            row.label(text=item.new_name)
        if item.locked:
            row.label(text="", icon="LOCKED")
        elif item.status == "Ambiguous" or item.conflict or item.warning:
            row.label(text="", icon="ERROR")
        elif item.health:
            row.label(text="", icon="INFO")


class RTB_PT_preview(_RTBPanel, bpy.types.Panel):
    bl_label = "Review"
    bl_idname = "RTB_PT_preview"
    bl_order = 3

    def draw(self, context):
        layout = self.layout
        s = context.scene.rtb_settings
        if s.summary:
            layout.label(text=s.summary, icon="INFO")
        if not s.analysis_valid or not s.items:
            if s.warnings_text:
                for line in s.warnings_text.splitlines()[:5]:
                    layout.label(text=line, icon="ERROR")
            return
        stale = config(s) != s.config
        if stale:
            layout.label(text="Settings changed · Analyze again", icon="ERROR")

        if s.stat_health or s.health_summary:
            parts = []
            if s.stat_health:
                parts.append(f"{s.stat_health} health issue(s)")
            if s.health_summary:
                parts.append(s.health_summary)
            layout.label(text=" · ".join(parts), icon="INFO")

        row = layout.row(align=True)
        row.prop(s, "filter_text", text="", icon="VIEWZOOM")
        row.prop(s, "filter_mode", text="")

        bar = layout.row(align=True)
        bar.operator("rtb.review_batch", text="Select All", icon="CHECKBOX_HLT").action = "SELECT_ALL"
        bar.operator("rtb.review_batch", text="Deselect All", icon="CHECKBOX_DEHLT").action = "DESELECT_ALL"
        bar.operator("rtb.review_batch", text="", icon="TRIA_DOWN").action = "EXPAND_ALL"
        bar.operator("rtb.review_batch", text="", icon="TRIA_RIGHT").action = "COLLAPSE_ALL"
        bar.operator(
            "rtb.color_preview",
            text="",
            icon="COLOR",
            depress=s.color_preview_active,
        )
        bar.prop(s, "sync_viewport", text="", icon="RESTRICT_SELECT_OFF", toggle=True)
        bar.operator("rtb.pick_active", text="", icon="EYEDROPPER")

        layout.template_list("RTB_UL_preview", "", s, "items", s, "active_row", rows=6)

        layout.operator("rtb.pair_selected", text="Pair Selected (Viewport)", icon="LINKED")

        if 0 <= s.active_row < len(s.items):
            i = s.items[s.active_row]
            box = layout.box()
            row = box.row(align=True)
            row.label(text=f"{i.role} · {i.obj_name}")
            edit(row, i, "FRAME_ITEM", icon="VIEWZOOM")
            edit(row, i, "FRAME", icon="ZOOM_SELECTED")
            space = getattr(context, "space_data", None)
            iso_icon = "HIDE_OFF" if (space and getattr(space, "local_view", None)) else "SOLO_ON"
            edit(row, i, "ISOLATE", icon=iso_icon)
            if i.new_name:
                box.label(text=i.new_name, icon="FORWARD")
            if i.low_name and i.status != "Unmatched":
                low_item = (
                    i if i.role == "LOW"
                    else next((r for r in s.items if r.obj_name == i.low_name), None)
                )
                if low_item is not None:
                    brow = box.row(align=True)
                    brow.enabled = not low_item.locked
                    brow.prop(low_item, "custom_base", text="Base")
                    if low_item.custom_base:
                        edit(brow, low_item, "CLEAR_BASE", text="", icon="X")
            if i.role == "HIGH" and i.low_name:
                box.label(text=f"Low · {i.low_name}")
            if i.role == "HIGH" and i.status in {"Assign", "Ambiguous"}:
                box.label(text=f"{i.status} · {i.score:.1f} pts · gap {i.margin:.1f}")
                if i.status == "Ambiguous":
                    box.label(text=i.note or "Review competing matches or low score", icon="QUESTION")
            else:
                box.label(text=i.status)
            if i.coverage >= 0 and not i.warning:
                box.label(text=f"Low coverage {i.coverage:.1%}")
            if i.warning:
                box.label(text=i.warning, icon="ERROR")
            if i.health:
                box.label(text=f"Health · {i.health}", icon="INFO")
            if i.note and i.status == "Unmatched":
                box.label(text=i.note, icon="INFO")
            if i.low_name and i.status != "Unmatched":
                row = box.row(align=True)
                edit(
                    row,
                    i,
                    "LOCK",
                    "Unlock Group" if i.locked else "Lock Group",
                    "LOCKED" if i.locked else "UNLOCKED",
                )
                if not i.locked:
                    edit(row, i, "SWAP", "Swap", "ARROW_LEFTRIGHT")
            if not i.locked:
                row = box.row(align=True)
                edit(row, i, "LOW", "Set Low")
                edit(row, i, "HIGH", "Detach" if i.low_name and i.role == "HIGH" else "Set High")
                if i.role != "LOW":
                    box.operator("rtb.choose_low", text="Move High to Low…", icon="VIEWZOOM").name_key = i.obj_name
                    for n, score in json.loads(i.candidates):
                        if n != i.low_name:
                            edit(box, i, "MOVE", f"{n} · {score:.1f}", "FORWARD", n)
        if s.problem:
            layout.label(text=s.problem, icon="ERROR")
        row = layout.row()
        row.enabled = bool(s.stat_matched and not s.problem and not stale)
        row.scale_y = 1.35
        count = sum(i.checked and i.role == "LOW" for i in s.items)
        row.operator("rtb.apply", text=f"Apply · {count} Low + {s.stat_matched} High", icon="CHECKMARK")
        if s.warnings_text:
            layout.prop(s, "show_warnings", text=f"Analysis notes ({s.stat_warnings})", icon="INFO", toggle=True)
            if s.show_warnings:
                for line in s.warnings_text.splitlines():
                    layout.label(text=line)


class RTB_PT_results(_RTBPanel, bpy.types.Panel):
    bl_label = "Select & Restore"
    bl_idname = "RTB_PT_results"
    bl_order = 4

    def draw(self, context):
        s = context.scene.rtb_settings
        col = self.layout.column(align=True)
        row = col.row(align=True)
        row.operator("rtb.select_role", text="Select Lowpoly").role = "LOW"
        row.operator("rtb.select_role", text="Select Highpoly").role = "HIGH"
        row = col.row(align=True)
        row.operator("rtb.select_role", text="Select Paired").role = "PAIRED"
        row.operator("rtb.select_role", text="Select Unmatched").role = "UNMATCHED"
        col.separator(factor=0.4)
        col.operator("rtb.organize_collections", icon="OUTLINER_COLLECTION")
        self.layout.separator(factor=0.4)
        row = self.layout.row(align=True)
        row.prop(s, "restore_mode", text="")
        row.operator("rtb.restore", text="Restore…", icon="LOOP_BACK")
        row.operator("rtb.clear_history", text="", icon="TRASH")


class RTB_PT_uv_set(_RTBPanel, bpy.types.Panel):
    bl_label = "UV Set Rename"
    bl_idname = "RTB_PT_uv_set"
    bl_order = 5
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        s = context.scene.rtb_uv_set
        targets = uv_target_objects(context)
        n = len(targets)

        col = layout.column(align=True)
        col.prop(s, "uv_name")
        col.prop(s, "mode", text="")
        col.prop(s, "lowpoly_only")
        col.prop(s, "create_missing")
        linked = {o.data for o in targets if o.data.users > 1}
        if linked:
            target_set = set(targets)
            count = sum(o not in target_set and o.data in linked for o in bpy.data.objects)
            if count:
                col.label(text=f"Shared with {count} unselected", icon="ERROR")
                col.prop(s, "allow_shared")

        col = layout.column()
        col.scale_y = 1.3
        col.operator("rtb.rename_uv", icon="UV", text=f"Rename UV Maps ({n})")

        obj = context.active_object
        if obj is not None and obj.type == "MESH":
            box = layout.box()
            box.label(text=f"{obj.name}: UV maps", icon="GROUP_UVS")
            layers = obj.data.uv_layers
            if not layers:
                box.label(text="(none)")
            for i, layer in enumerate(layers):
                box.label(
                    text=layer.name,
                    icon="RADIOBUT_ON" if i == layers.active_index else "RADIOBUT_OFF",
                )


class RTB_PT_export(_RTBPanel, bpy.types.Panel):
    bl_label = "Quick Export FBX"
    bl_idname = "RTB_PT_export"
    bl_order = 6
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        exp = context.scene.rtb_export
        col = layout.column(align=True)
        col.prop(exp, "export_dir")
        col.prop(exp, "base_name")
        col.prop(exp, "smoothing")
        col.prop(exp, "apply_modifiers")
        col.prop(exp, "triangulate_low")

        actions = layout.column(align=True)
        actions.scale_y = 1.25
        actions.operator("rtb.export_fbx", text="Export Low + High FBX", icon="EXPORT").target = "BOTH"
        row = actions.row(align=True)
        row.operator("rtb.export_fbx", text="Low Only").target = "LOW"
        row.operator("rtb.export_fbx", text="High Only").target = "HIGH"


classes = (
    RTB_UL_preview,
    RTB_PT_source,
    RTB_PT_detection,
    RTB_PT_advanced,
    RTB_PT_naming,
    RTB_PT_preview,
    RTB_PT_results,
    RTB_PT_uv_set,
    RTB_PT_export,
)


_registered = False
_active = False


def _prefs():
    try:
        return bpy.context.preferences.addons[__package__].preferences
    except (KeyError, AttributeError):
        return None


def refresh_panels(*_):
    """(Re)register the sidebar panels from the add-on preferences."""
    global _registered
    if not _active:
        return None
    prefs = _prefs()
    show = bool(prefs.show_panel) if prefs else True
    category = (prefs.panel_category.strip() if prefs else "") or CATEGORY
    if _registered:
        for cls in reversed(classes):
            try:
                bpy.utils.unregister_class(cls)
            except RuntimeError:
                pass
        _registered = False
    if show:
        _RTBPanel.bl_category = category
        for cls in classes:
            if issubclass(cls, bpy.types.Panel):
                cls.bl_category = category
            bpy.utils.register_class(cls)
        _registered = True
    try:
        for win in bpy.context.window_manager.windows:
            for area in win.screen.areas:
                area.tag_redraw()
    except AttributeError:
        pass
    return None


def register():
    global _active
    _active = True
    refresh_panels()
    # preferences may not be readable yet while the add-on is being enabled
    bpy.app.timers.register(refresh_panels, first_interval=0.2)


def unregister():
    global _active, _registered
    _active = False
    if bpy.app.timers.is_registered(refresh_panels):
        bpy.app.timers.unregister(refresh_panels)
    if _registered:
        for cls in reversed(classes):
            try:
                bpy.utils.unregister_class(cls)
            except RuntimeError:
                pass
        _registered = False
