"""Scene properties for Rename to Bake."""

from __future__ import annotations

import bpy
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    FloatProperty,
    IntProperty,
    PointerProperty,
    StringProperty,
)

from .core.naming import HIGH_INDEX_PRESETS, preset_for_format


def update_names(self, context):
    s = self.id_data.rtb_settings
    if s.analysis_valid and not s.busy:
        from .review import rebuild
        rebuild(s)


def _update_high_index_preset(self, context):
    if self.high_index_preset != "CUSTOM":
        fmt = HIGH_INDEX_PRESETS[self.high_index_preset]
        if self.high_index_format != fmt:
            self.high_index_format = fmt
            return
    update_names(self, context)


def _on_active_row_change(self, context):
    if not self.sync_viewport or not self.analysis_valid or self.busy:
        return
    if context is None or context.mode != "OBJECT":
        return
    if not (0 <= self.active_row < len(self.items)):
        return
    target = self.items[self.active_row].target
    if target is None:
        return
    try:
        available = set(context.selectable_objects)
    except AttributeError:
        return
    if target not in available:
        return
    for o in context.selected_objects:
        o.select_set(False)
    target.select_set(True)
    context.view_layer.objects.active = target


class RTBPreviewItem(bpy.types.PropertyGroup):
    target: PointerProperty(type=bpy.types.Object)
    role: StringProperty(default="HIGH")  # LOW | HIGH | UNKNOWN
    group: IntProperty(default=0)
    obj_name: StringProperty(default="")
    new_name: StringProperty(default="")
    custom_base: StringProperty(
        name="Base Name",
        default="",
        update=update_names,
        description="Override the base ID for this group (leave empty for automatic naming)",
    )
    score: FloatProperty(default=0.0)
    margin: FloatProperty(default=0.0)
    status: StringProperty(default="Unmatched")  # Assign | Ambiguous | Unmatched | Manual | Skipped
    checked: BoolProperty(default=False, update=update_names)
    partial: BoolProperty()
    locked: BoolProperty()
    expanded: BoolProperty(default=True)
    code: StringProperty()
    candidates: StringProperty(default="[]")
    area: FloatProperty()
    tcount: IntProperty(default=0)
    density: FloatProperty(default=0.0)
    coverage: FloatProperty(default=-1)
    measured: StringProperty()
    conflict: StringProperty()
    note: StringProperty()
    health: StringProperty(default="")
    has_negative_scale: BoolProperty(default=False)
    has_nonuniform_scale: BoolProperty(default=False)
    group_start: BoolProperty(default=False)
    low_name: StringProperty(default="")
    warning: StringProperty(default="")


class RTBSourceCollection(bpy.types.PropertyGroup):
    collection: PointerProperty(
        name="Collection", type=bpy.types.Collection,
        update=lambda self, context: self.id_data.rtb_settings.clear_results(),
    )


class RTBSceneProperties(bpy.types.PropertyGroup):
    show_warnings: BoolProperty()
    busy: BoolProperty(options={"SKIP_SAVE"})
    active_row: IntProperty(update=_on_active_row_change)
    sync_viewport: BoolProperty(
        name="Sync Viewport",
        default=True,
        description="Select the active Review item in the 3D Viewport when clicking in the list",
    )
    color_preview_active: BoolProperty(default=False)
    color_preview_backup: StringProperty(default="")
    filter_text: StringProperty(name="Search")
    filter_mode: EnumProperty(name="Show", items=[
        ("ALL", "All", ""),
        ("REVIEW", "Needs Review", ""),
        ("HEALTH", "Health Issues", "Objects with pre-bake health warnings"),
        ("OPEN", "Unmatched", ""),
        ("CONFLICT", "Conflicts", ""),
        ("READY", "Approved", ""),
    ])
    prefix: StringProperty(name="Prefix", update=update_names)
    config: StringProperty()
    problem: StringProperty()
    scope: StringProperty()
    last_batch: StringProperty(options={"SKIP_SAVE"})
    source_mode: EnumProperty(name="Source", items=[
        ("MIXED", "Collections", "Detect roles across all listed collections"),
        ("SELECTION", "Selection Only", "Freeze selection when analyzing"),
        ("SPLIT", "Low + High Collections", "Assign Low and High roles by collection"),
    ], update=lambda self, context: self.reset_source())
    high_collection: PointerProperty(
        name="High", type=bpy.types.Collection,
        update=lambda self, context: self.clear_results(),
    )
    restore_mode: EnumProperty(name="Restore", items=[
        ("LAST", "Last Apply", "Undo the last batch in the file"),
        ("SOURCE", "Source Originals", "Restore original names within the source"),
        ("ALL", "File Originals", "Restore every stored original name"),
    ])

    # ---- source ----------------------------------------------------------- #
    collection: PointerProperty(
        name="Collection",
        type=bpy.types.Collection,
        update=lambda self, context: self.clear_results(),
        description="Collection containing the High and Low meshes",
    )

    # Keep the original first fields so existing scenes keep their sources.
    extra_collections: CollectionProperty(type=RTBSourceCollection)
    extra_low_collections: CollectionProperty(type=RTBSourceCollection)
    extra_high_collections: CollectionProperty(type=RTBSourceCollection)

    def source_slots(self, role):
        if role == "HIGH":
            return "high_collection", self.extra_high_collections
        if role == "LOW":
            return "collection", self.extra_low_collections
        return "collection", self.extra_collections

    # ---- detection -------------------------------------------------------- #
    include_children: BoolProperty(
        name="Include Child Collections",
        default=True,
        description="Scan nested collections as well",
    )
    include_hidden: BoolProperty(
        name="Include Hidden",
        default=True,
        description="Include objects hidden in the viewport (evaluated geometry is still read)",
    )
    pairing_mode: EnumProperty(
        name="Pairing Mode",
        items=[
            ("1N", "1 : N", "One Low, many Highs (hard-surface parts)"),
            ("11", "1 : 1", "One Low per High (character baking)"),
        ],
        default="11",
    )
    quality: EnumProperty(
        name="Quality",
        items=[
            ("FAST", "Fast", "Fewer samples, quick preview"),
            ("BALANCED", "Balanced", "Default sampling"),
            ("ACCURATE", "Accurate", "More samples, slower"),
        ],
        default="BALANCED",
    )
    max_ray_mode: EnumProperty(
        name="Max Ray Distance",
        items=[
            ("AUTO", "Auto", "Half of the Low bbox diagonal"),
            ("PERCENT", "Percent", "Percent of the Low bbox diagonal"),
        ],
        default="AUTO",
    )
    max_ray_percent: FloatProperty(
        name="Ray Distance %",
        default=50.0,
        min=0.0,
        max=500.0,
    )
    min_confidence: FloatProperty(
        name="Min Confidence",
        default=50.0,
        min=0.0,
        max=100.0,
        description="Scores below this become unmatched",
    )
    auto_approve_all: BoolProperty(
        name="Auto-Select All Pairs",
        default=True,
        description="Automatically check all matched pairs (including Ambiguous) after Analyze",
    )

    # ---- advanced --------------------------------------------------------- #
    density_ratio_threshold: FloatProperty(
        name="Density Ratio Threshold",
        default=2.0,
        min=1.0,
        max=100.0,
        description="High/Low triangle-density ratio required to trust a split",
    )
    coarse_samples: IntProperty(
        name="Coarse Samples",
        default=0,
        min=0,
        max=2000,
        description="0 uses the Quality preset",
    )
    fine_samples: IntProperty(
        name="Fine Samples",
        default=0,
        min=0,
        max=20000,
        description="0 uses the Quality preset",
    )
    tolerance_percent: FloatProperty(
        name="Tolerance %",
        default=8.0,
        min=0.1,
        max=100.0,
        description="Nearest-distance tolerance as % of the Low bbox diagonal",
    )
    use_uv_signal: BoolProperty(
        name="Use UV Signal",
        default=False,
        description="Tie-break role detection by UV presence",
    )
    use_name_signal: BoolProperty(
        name="Use Name Signal",
        default=False,
        description="Use role tokens (full or partial) and reward matching base names",
    )
    seed: IntProperty(
        name="Seed",
        default=12345,
        min=0,
        description="Fixed seed for sampling and random numbering",
    )

    # ---- naming & post-apply ---------------------------------------------- #
    numbering_mode: EnumProperty(
        update=update_names,
        name="Numbering",
        items=[
            ("KEEP_BASE", "Keep Base Name", "Derive the ID from the Low name"),
            ("SEQUENTIAL", "Sequential", "001, 002, 003 ..."),
            ("RANDOM", "Random", "Random zero-padded ID per group"),
        ],
        default="KEEP_BASE",
    )
    low_suffix: StringProperty(update=update_names, name="Low Suffix", default="_low")
    high_suffix: StringProperty(update=update_names, name="High Suffix", default="_high")
    high_index_preset: EnumProperty(
        name="High Index",
        items=[
            ("UNDERSCORE_2", "_01, _02", "Two-digit underscore suffix (_{index:02d})"),
            ("UNDERSCORE_1", "_1, _2", "Compact underscore suffix (_{index:d})"),
            ("UNDERSCORE_3", "_001, _002", "Three-digit underscore suffix (_{index:03d})"),
            ("DOT_2", ".01, .02", "Two-digit dot suffix (.{index:02d})"),
            ("CUSTOM", "Custom", "Use a custom Python format string"),
        ],
        default="UNDERSCORE_2",
        update=_update_high_index_preset,
    )
    high_index_format: StringProperty(
        update=update_names,
        name="Format",
        default="_{index:02d}",
        description="Python format string, e.g. _{index:02d}",
    )
    id_digits: IntProperty(update=update_names, name="ID Digits", default=3, min=2, max=12)
    sync_mesh_data: BoolProperty(
        name="Sync Mesh Data Name",
        default=False,
        description="Also rename single-user mesh datablocks to match their object names",
    )
    organize_collections: BoolProperty(
        name="Sort into Low / High Collections",
        default=False,
        description="Move renamed objects into separate Low and High collections on Apply",
    )
    low_collection_name: StringProperty(
        name="Low Collection",
        default="Bake_Low",
        description="Target collection name for Lowpoly meshes",
    )
    high_collection_name: StringProperty(
        name="High Collection",
        default="Bake_High",
        description="Target collection name for Highpoly meshes",
    )

    # ---- results ---------------------------------------------------------- #
    analysis_valid: BoolProperty(default=False)
    stat_total: IntProperty(default=0)
    stat_groups: IntProperty(default=0)
    stat_matched: IntProperty(default=0)
    stat_unmatched: IntProperty(default=0)
    stat_warnings: IntProperty(default=0)
    stat_health: IntProperty(default=0)
    health_summary: StringProperty(default="")
    summary: StringProperty(default="")
    warnings_text: StringProperty(default="")
    fingerprints: StringProperty(default="")
    items: CollectionProperty(type=RTBPreviewItem)

    def reset_source(self):
        self.last_batch = ""
        self.clear_results()

    def clear_results(self):
        if self.color_preview_active or self.color_preview_backup:
            from .adapters import color_preview
            color_preview.disable(self)
        was_busy = self.busy
        self.busy = True
        try:
            self.analysis_valid = False
            self.active_row = 0
            self.config = self.scope = self.problem = ""
            self.filter_text = ""
            self.filter_mode = "ALL"
            self.stat_total = 0
            self.stat_groups = 0
            self.stat_matched = 0
            self.stat_unmatched = 0
            self.stat_warnings = 0
            self.stat_health = 0
            self.health_summary = ""
            self.summary = ""
            self.warnings_text = ""
            self.fingerprints = ""
            self.items.clear()
        finally:
            self.busy = was_busy


class RTBUVSettings(bpy.types.PropertyGroup):
    """Settings of the UV Set Rename tool."""

    uv_name: StringProperty(
        name="UV Name", default="UVMap", description="New name for the UV map(s)"
    )
    mode: EnumProperty(
        name="Rename",
        items=[
            ("ACTIVE", "Active UV Map", "Rename the active UV map of each mesh"),
            ("FIRST", "First UV Map", "Rename the first UV map of each mesh"),
            ("ALL", "All UV Maps", "Rename every UV map: name, name_2, name_3 ..."),
        ],
        default="ACTIVE",
    )
    lowpoly_only: BoolProperty(
        name="Lowpoly Only",
        default=False,
        description="Only process selected meshes identified as Lowpoly (skips Highpoly sculpts)",
    )
    allow_shared: BoolProperty(
        name="Include Shared Meshes",
        default=False,
        options={"SKIP_SAVE"},
        description="Also change UV names on mesh data used by unselected objects",
    )
    create_missing: BoolProperty(
        name="Create If Missing",
        default=False,
        description="Add a UV map with this name to meshes that have none (it is not unwrapped)",
    )


class RTBExportSettings(bpy.types.PropertyGroup):
    """Settings of the Quick Bake FBX Export helper."""

    export_dir: StringProperty(
        name="Folder",
        subtype="DIR_PATH",
        default="//",
        description="Output directory (// = folder of the current .blend file)",
    )
    base_name: StringProperty(
        name="Asset Name",
        default="",
        description="Output file prefix (empty = current .blend file name or BakeAsset)",
    )
    smoothing: EnumProperty(
        name="Smoothing",
        items=[
            ("FACE", "Face", "Face smoothing (recommended for Substance Painter / Marmoset)"),
            ("EDGE", "Edge", "Edge smoothing"),
            ("OFF", "Normals Only", "Export normals only"),
        ],
        default="FACE",
    )
    apply_modifiers: BoolProperty(
        name="Apply Modifiers",
        default=True,
        description="Apply mesh modifiers when exporting FBX",
    )
    triangulate_low: BoolProperty(
        name="Triangulate Low",
        default=False,
        description="Triangulate meshes when exporting the Lowpoly FBX",
    )


classes = (
    RTBPreviewItem,
    RTBSourceCollection,
    RTBSceneProperties,
    RTBUVSettings,
    RTBExportSettings,
)


@bpy.app.handlers.persistent
def _clear_analysis_cache(*_):
    from .runtime.analysis import clear_cache
    clear_cache()


@bpy.app.handlers.persistent
def _import_legacy_settings(*_):
    # Read old RNA settings only if no other add-on owns that property.
    if hasattr(bpy.types.Scene, "hl_auto_renamer"):
        return
    pending = [scene for scene in bpy.data.scenes if not scene.library
               and not scene.is_property_set("rtb_settings")]
    if not pending:
        return
    bpy.types.Scene.hl_auto_renamer = PointerProperty(type=RTBSceneProperties)
    try:
        for scene in pending:
            if not scene.is_property_set("hl_auto_renamer"):
                continue
            old = scene.hl_auto_renamer
            dest = scene.rtb_settings
            for key in ("collection high_collection source_mode include_children include_hidden "
                        "pairing_mode quality max_ray_mode max_ray_percent min_confidence "
                        "density_ratio_threshold coarse_samples fine_samples tolerance_percent "
                        "use_uv_signal use_name_signal seed numbering_mode prefix low_suffix "
                        "high_suffix high_index_format id_digits").split():
                if key in dest.bl_rna.properties and old.is_property_set(key):
                    try:
                        setattr(dest, key, getattr(old, key))
                    except (TypeError, ValueError, RuntimeError):
                        continue
            dest.high_index_preset = preset_for_format(dest.high_index_format)
            for key in ("extra_collections", "extra_low_collections", "extra_high_collections"):
                for slot in getattr(old, key):
                    getattr(dest, key).add().collection = slot.collection
    finally:
        del bpy.types.Scene.hl_auto_renamer


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.rtb_settings = PointerProperty(type=RTBSceneProperties)
    bpy.types.Scene.rtb_uv_set = PointerProperty(type=RTBUVSettings)
    bpy.types.Scene.rtb_export = PointerProperty(type=RTBExportSettings)
    if _import_legacy_settings not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_import_legacy_settings)
    if _clear_analysis_cache not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_clear_analysis_cache)
    bpy.app.timers.register(_import_legacy_settings, first_interval=0.1)


def unregister():
    from .adapters import color_preview
    color_preview.restore_all()
    if _import_legacy_settings in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_import_legacy_settings)
    if _clear_analysis_cache in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_clear_analysis_cache)
    if bpy.app.timers.is_registered(_import_legacy_settings):
        bpy.app.timers.unregister(_import_legacy_settings)
    del bpy.types.Scene.rtb_export
    del bpy.types.Scene.rtb_uv_set
    del bpy.types.Scene.rtb_settings
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
