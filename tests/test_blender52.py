"""Comprehensive Blender 5.2 functional, UI, icon, and edge-case tests."""

from __future__ import annotations

import pathlib
import re
import sys
import tempfile
import bmesh
import bpy

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import rename_to_bake as rtb
from rename_to_bake import panel, preferences


def _reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def _add_cube(name, loc=(0, 0, 0), size=2.0):
    bpy.ops.mesh.primitive_cube_add(size=size, location=loc)
    obj = bpy.context.active_object
    obj.name = name
    obj.data.name = f"{name}_Mesh"
    return obj


def _add_ico(name, loc=(0, 0, 0), radius=1.0, subdiv=4):
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=subdiv, radius=radius, location=loc)
    obj = bpy.context.active_object
    obj.name = name
    obj.data.name = f"{name}_Mesh"
    return obj


def _select_only(objs):
    bpy.ops.object.select_all(action="DESELECT")
    for o in objs:
        o.select_set(True)
    if objs:
        bpy.context.view_layer.objects.active = objs[0]


def test_icons_and_no_ui_footer_or_version():
    valid_icons = {
        item.identifier
        for item in bpy.types.UILayout.bl_rna.functions["label"].parameters["icon"].enum_items
    }
    for rel in ("panel.py", "preferences.py"):
        src = (ROOT / "rename_to_bake" / rel).read_text(encoding="utf-8")
        # Check icon="XXX" / icon='XXX'
        for m in re.finditer(r'icon\s*=\s*["\']([A-Z0-9_]+)["\']', src):
            ic = m.group(1)
            assert ic in valid_icons, f"Invalid Blender 5.2 icon '{ic}' in {rel}"
        for m in re.finditer(r'edit\([^,]+,[^,]+,[^,]+,\s*[^,]+,\s*["\']([A-Z0-9_]+)["\']', src):
            ic = m.group(1)
            assert ic in valid_icons, f"Invalid Blender 5.2 icon '{ic}' in {rel}"
        # Confirm no version number appears in UI code.
        assert "2.5.0" not in src and "2.4.0" not in src and "2.3.2" not in src, (
            f"Version leaked into UI file {rel}"
        )


def test_auto_approve_ambiguous_and_preserve_viewport_selection():
    _reset_scene()
    low = _add_cube("ArmorChest", loc=(0, 0, 0), size=2.0)
    high = _add_ico("ArmorChest_sculpt", loc=(0, 0, 0), radius=1.0, subdiv=4)
    extra = _add_cube("UnmatchedProp", loc=(15, 0, 0), size=1.0)
    _select_only([low, high, extra])

    s = bpy.context.scene.rtb_settings
    assert s.auto_approve_all is True
    assert s.numbering_mode == "KEEP_BASE"

    res = bpy.ops.rtb.analyze_selection()
    assert res == {"FINISHED"}
    # Viewport selection must NOT have been wiped or mutated by Analyze.
    assert set(bpy.context.selected_objects) == {low, high, extra}

    items = {i.obj_name: i for i in s.items}
    assert items["ArmorChest_sculpt"].status == "Ambiguous"
    assert items["ArmorChest_sculpt"].checked is True, "Auto-Select All must approve Ambiguous pair"
    assert items["ArmorChest"].checked is True
    assert items["UnmatchedProp"].status == "Unmatched"
    assert items["UnmatchedProp"].checked is False

    # Needs Review filter MUST still find auto-approved Ambiguous groups.
    s.filter_mode = "REVIEW"
    from rename_to_bake.review import visible_group_keys
    assert "ArmorChest" in visible_group_keys(s)
    s.filter_mode = "ALL"

    # Now test with auto_approve_all=False.
    s.auto_approve_all = False
    res2 = bpy.ops.rtb.analyze_selection()
    assert res2 == {"FINISHED"}
    items2 = {i.obj_name: i for i in s.items}
    assert items2["ArmorChest_sculpt"].checked is False


def test_batch_select_deselect_expand_collapse_and_locks():
    _reset_scene()
    a_l, a_h = _add_cube("Alpha", loc=(0, 0, 0)), _add_ico("Alpha_sc", loc=(0, 0, 0))
    b_l, b_h = _add_cube("Beta", loc=(6, 0, 0)), _add_ico("Beta_sc", loc=(6, 0, 0))
    _select_only([a_l, a_h, b_l, b_h])

    s = bpy.context.scene.rtb_settings
    s.auto_approve_all = True
    assert bpy.ops.rtb.analyze_selection() == {"FINISHED"}
    assert s.stat_matched == 2

    # Lock Alpha, then Deselect All -> Alpha stays checked, Beta unchecked.
    assert bpy.ops.rtb.review(name_key="Alpha", action="LOCK") == {"FINISHED"}
    assert bpy.ops.rtb.review_batch(action="DESELECT_ALL") == {"FINISHED"}
    items = {i.obj_name: i for i in s.items}
    assert items["Alpha_sc"].checked is True
    assert items["Beta_sc"].checked is False

    # Filter to Beta only and Select All -> Beta gets approved.
    s.filter_text = "Beta"
    assert bpy.ops.rtb.review_batch(action="SELECT_ALL") == {"FINISHED"}
    items = {i.obj_name: i for i in s.items}
    assert items["Beta_sc"].checked is True

    # Collapse All / Expand All.
    s.filter_text = ""
    assert bpy.ops.rtb.review_batch(action="COLLAPSE_ALL") == {"FINISHED"}
    assert all(not i.expanded for i in s.items if i.role == "LOW")
    assert bpy.ops.rtb.review_batch(action="EXPAND_ALL") == {"FINISHED"}
    assert all(i.expanded for i in s.items if i.role == "LOW")


def test_sync_viewport_pick_pair_swap_and_select_roles():
    _reset_scene()
    a_l, a_h = _add_cube("PartA", loc=(0, 0, 0)), _add_ico("PartA_hi", loc=(0, 0, 0))
    u1 = _add_cube("LooseLow", loc=(10, 0, 0), size=2.0)
    u2 = _add_ico("LooseHigh", loc=(20, 0, 0), radius=1.0, subdiv=3)
    _select_only([a_l, a_h, u1, u2])

    s = bpy.context.scene.rtb_settings
    s.auto_approve_all = True
    s.sync_viewport = True
    assert bpy.ops.rtb.analyze_selection() == {"FINISHED"}

    # Select Paired & Select Unmatched during review.
    assert bpy.ops.rtb.select_role(role="PAIRED") == {"FINISHED"}
    assert set(bpy.context.selected_objects) == {a_l, a_h}
    assert bpy.ops.rtb.select_role(role="UNMATCHED") == {"FINISHED"}
    assert set(bpy.context.selected_objects) == {u1, u2}

    # Changing active_row syncs viewport selection.
    idx_ah = next(idx for idx, i in enumerate(s.items) if i.obj_name == "PartA_hi")
    s.active_row = idx_ah
    assert set(bpy.context.selected_objects) == {a_h}
    assert bpy.context.active_object == a_h

    # Pick active jumps back to u2 even when filtered out.
    s.filter_mode = "READY"
    _select_only([u2])
    assert bpy.ops.rtb.pick_active() == {"FINISHED"}
    assert s.items[s.active_row].obj_name == "LooseHigh"
    assert s.filter_mode == "ALL"

    # Pair Selected on Viewport (u1 has lower density -> becomes LOW, u2 -> HIGH).
    _select_only([u1, u2])
    assert bpy.ops.rtb.pair_selected() == {"FINISHED"}
    items = {i.obj_name: i for i in s.items}
    assert items["LooseLow"].role == "LOW"
    assert items["LooseHigh"].role == "HIGH"
    assert items["LooseHigh"].low_name == "LooseLow"
    assert items["LooseHigh"].checked is True
    assert s.items[s.active_row].obj_name == "LooseLow", "active_row must track new Low after reorder"

    # Swap Low <-> High.
    assert bpy.ops.rtb.review(name_key="LooseLow", action="SWAP") == {"FINISHED"}
    items = {i.obj_name: i for i in s.items}
    assert items["LooseHigh"].role == "LOW"
    assert items["LooseLow"].role == "HIGH"
    assert items["LooseLow"].low_name == "LooseHigh"


def test_1n_multitier_and_reanalyze_unlocked_after_uv_edit():
    _reset_scene()
    body_l = _add_cube("Chassis", loc=(0, 0, 0), size=2.0)
    body_h = _add_ico("Chassis_sculpt", loc=(0, 0, 0), radius=1.0, subdiv=3)
    bolt_h = _add_ico("TinyBolt", loc=(0, 0, 1.0), radius=0.12, subdiv=4)
    # Remove UVs on body_l so we can verify UV edits don't break locked geometry.
    while body_l.data.uv_layers:
        body_l.data.uv_layers.remove(body_l.data.uv_layers[0])
    _select_only([body_l, body_h, bolt_h])

    s = bpy.context.scene.rtb_settings
    s.pairing_mode = "1N"
    s.auto_approve_all = True
    assert bpy.ops.rtb.analyze_selection() == {"FINISHED"}
    items = {i.obj_name: i for i in s.items}
    assert items["Chassis"].role == "LOW"
    assert items["Chassis_sculpt"].role == "HIGH"
    assert items["TinyBolt"].role == "HIGH"
    assert items["Chassis_sculpt"].checked is True
    assert items["TinyBolt"].checked is True

    # Lock group, create a UV map on Chassis, then run Reanalyze Unlocked -> must succeed.
    assert bpy.ops.rtb.review(name_key="Chassis", action="LOCK") == {"FINISHED"}
    _select_only([body_l])
    uvs = bpy.context.scene.rtb_uv_set
    uvs.uv_name = "UVMap"
    uvs.create_missing = True
    assert bpy.ops.rtb.rename_uv() == {"FINISHED"}
    assert bpy.ops.rtb.analyze(unlocked=True) == {"FINISHED"}
    items2 = {i.obj_name: i for i in s.items}
    assert items2["Chassis"].locked is True

    # Verify load_post clears the in-memory analysis cache.
    from rename_to_bake.runtime import analysis
    assert len(analysis._recent) > 0
    bpy.ops.wm.read_homefile(use_empty=True)
    assert len(analysis._recent) == 0


def test_relaxed_validate_uv_rename_sync_data_and_restore():
    _reset_scene()
    low = _add_cube("Shield", loc=(0, 0, 0))
    high = _add_ico("ShieldSculpt", loc=(0, 0, 0))
    # Remove UVs on low so UV rename with create_missing flips has_uv False -> True.
    while low.data.uv_layers:
        low.data.uv_layers.remove(low.data.uv_layers[0])
    other = _add_cube("Bystander", loc=(12, 0, 0))
    _select_only([low, high, other])

    s = bpy.context.scene.rtb_settings
    s.auto_approve_all = True
    s.sync_mesh_data = True
    s.high_index_preset = "DOT_2"
    assert s.high_index_format == ".{index:02d}"
    s.high_index_preset = "UNDERSCORE_2"
    assert s.high_index_format == "_{index:02d}"

    assert bpy.ops.rtb.analyze_selection() == {"FINISHED"}

    # Create UV map on low + nudge bystander -> Apply MUST STILL SUCCEED!
    _select_only([low])
    uvs = bpy.context.scene.rtb_uv_set
    uvs.uv_name = "BakeUV"
    uvs.create_missing = True
    uvs.allow_shared = True
    assert bpy.ops.rtb.rename_uv() == {"FINISHED"}
    assert [u.name for u in low.data.uv_layers] == ["BakeUV"]
    # allow_shared must NOT silently reset to False.
    assert uvs.allow_shared is True

    other.location.x += 5.0
    assert bpy.ops.rtb.apply() == {"FINISHED"}

    assert low.name == "Shield_low"
    assert high.name == "Shield_high"
    assert low.data.name == "Shield_low"
    assert high.data.name == "Shield_high"

    # Post-Apply Select Paired and Select Unmatched.
    _select_only([low, high, other])
    assert bpy.ops.rtb.select_role(role="PAIRED") == {"FINISHED"}
    assert set(bpy.context.selected_objects) == {low, high}

    # Restore LAST must restore BOTH object names and mesh data names.
    s.restore_mode = "LAST"
    assert bpy.ops.rtb.restore() == {"FINISHED"}
    assert low.name == "Shield"
    assert high.name == "ShieldSculpt"
    assert low.data.name == "Shield_Mesh"
    assert high.data.name == "ShieldSculpt_Mesh"


def test_custom_base_name_and_swap():
    _reset_scene()
    low = _add_cube("Cube.042", loc=(0, 0, 0))
    high = _add_ico("Sphere.042", loc=(0, 0, 0))
    _select_only([low, high])

    s = bpy.context.scene.rtb_settings
    s.auto_approve_all = True
    assert bpy.ops.rtb.analyze_selection() == {"FINISHED"}
    low_item = next(i for i in s.items if i.obj_name == "Cube.042")
    low_item.custom_base = "GripHandle"
    items = {i.obj_name: i for i in s.items}
    assert items["Cube.042"].new_name == "GripHandle_low"
    assert items["Sphere.042"].new_name == "GripHandle_high"

    # Swap carries custom_base to the new Low; Clear resets it.
    assert bpy.ops.rtb.review(name_key="Cube.042", action="SWAP") == {"FINISHED"}
    items = {i.obj_name: i for i in s.items}
    assert items["Sphere.042"].custom_base == "GripHandle"
    assert items["Sphere.042"].new_name == "GripHandle_low"
    assert bpy.ops.rtb.review(name_key="Sphere.042", action="SWAP") == {"FINISHED"}
    assert bpy.ops.rtb.review(name_key="Cube.042", action="CLEAR_BASE") == {"FINISHED"}
    items = {i.obj_name: i for i in s.items}
    assert items["Cube.042"].custom_base == ""
    items["Cube.042"].custom_base = "FinalGrip"
    assert bpy.ops.rtb.apply() == {"FINISHED"}
    assert low.name == "FinalGrip_low"
    assert high.name == "FinalGrip_high"


def test_prebake_health_checks_and_filter():
    _reset_scene()
    # Group 1: Low without UV, negative scale, shared mesh data; normal High.
    low1 = _add_cube("BadLow", loc=(0, 0, 0), size=2.0)
    while low1.data.uv_layers:
        low1.data.uv_layers.remove(low1.data.uv_layers[0])
    low1.scale = (-1.0, 1.0, 1.0)
    extra_user = bpy.data.objects.new("SharedCopy", low1.data)
    bpy.context.scene.collection.objects.link(extra_user)
    extra_user.location = (30, 0, 0)
    high1 = _add_ico("NormalHigh", loc=(0, 0, 0), radius=1.0, subdiv=4)

    # Group 2: Positive-scale Low paired with explicitly reversed-face High.
    low2 = _add_cube("FlipLow", loc=(6, 0, 0), size=2.0)
    low2.data.uv_layers[0].name = "UVChannel_1"
    high2 = _add_ico("FlippedHigh", loc=(6, 0, 0), radius=1.0, subdiv=4)
    bm = bmesh.new()
    bm.from_mesh(high2.data)
    bmesh.ops.reverse_faces(bm, faces=bm.faces)
    bm.to_mesh(high2.data)
    bm.free()

    # Group 3 & 4: Two healthy pairs with mismatched active UV names.
    low3 = _add_cube("GoodLowA", loc=(12, 0, 0), size=2.0)
    low3.data.uv_layers[0].name = "UVChannel_1"
    high3 = _add_ico("GoodHighA", loc=(12, 0, 0), radius=1.0, subdiv=4)

    low4 = _add_cube("GoodLowB", loc=(18, 0, 0), size=2.0)
    low4.data.uv_layers[0].name = "UVMap"
    high4 = _add_ico("GoodHighB", loc=(18, 0, 0), radius=1.0, subdiv=4)

    _select_only([low1, high1, low2, high2, low3, high3, low4, high4])
    s = bpy.context.scene.rtb_settings
    s.auto_approve_all = True
    assert bpy.ops.rtb.analyze_selection() == {"FINISHED"}

    items = {i.obj_name: i for i in s.items}
    assert "No UV map" in items["BadLow"].health
    assert "Negative scale" in items["BadLow"].health
    assert "Shared mesh" in items["BadLow"].health
    assert "Inverted normals" in items["FlippedHigh"].note
    assert "Inverted normals" in items["FlippedHigh"].health
    assert "Mismatched Low UV names" in s.health_summary

    s.filter_mode = "HEALTH"
    from rename_to_bake.review import visible_group_keys
    hits = visible_group_keys(s)
    assert "BadLow" in hits
    assert "FlipLow" in hits
    assert "GoodLowA" not in hits


def test_color_preview_organize_clear_metadata_uv_lowonly_and_fbx():
    _reset_scene()
    low = _add_cube("Crate", loc=(0, 0, 0), size=2.0)
    high = _add_ico("CrateHigh", loc=(0, 0, 0), radius=1.0, subdiv=4)
    while high.data.uv_layers:
        high.data.uv_layers.remove(high.data.uv_layers[0])
    unmatched = _add_cube("Loose", loc=(15, 0, 0), size=1.0)

    orig_low_col = (0.2, 0.4, 0.6, 1.0)
    orig_hi_col = (0.7, 0.5, 0.3, 1.0)
    orig_un_col = (0.1, 0.8, 0.2, 1.0)
    low.color = orig_low_col
    high.color = orig_hi_col
    unmatched.color = orig_un_col

    _select_only([low, high, unmatched])
    s = bpy.context.scene.rtb_settings
    s.auto_approve_all = True
    assert bpy.ops.rtb.analyze_selection() == {"FINISHED"}

    # Enable Color Preview -> Low & High share group color, Unmatched is crimson.
    assert bpy.ops.rtb.color_preview() == {"FINISHED"}
    assert s.color_preview_active is True
    assert tuple(round(c, 3) for c in low.color) == tuple(round(c, 3) for c in high.color)
    assert tuple(round(c, 2) for c in unmatched.color) == (0.95, 0.16, 0.16, 1.0)

    # Toggle OFF restores exact original colors.
    assert bpy.ops.rtb.color_preview() == {"FINISHED"}
    assert s.color_preview_active is False
    assert tuple(round(c, 3) for c in low.color) == orig_low_col
    assert tuple(round(c, 3) for c in high.color) == orig_hi_col
    assert tuple(round(c, 3) for c in unmatched.color) == orig_un_col

    # UV Set Rename with Lowpoly Only touches ONLY low (skips high without creating UV).
    _select_only([low, high])
    uvs = bpy.context.scene.rtb_uv_set
    uvs.uv_name = "BakeUV"
    uvs.lowpoly_only = True
    uvs.create_missing = True
    assert bpy.ops.rtb.rename_uv() == {"FINISHED"}
    assert [u.name for u in low.data.uv_layers] == ["BakeUV"]
    assert len(high.data.uv_layers) == 0

    # Turn Color Preview ON, enable Sort into Collections, then Apply -> colors restored + sorted.
    assert bpy.ops.rtb.color_preview() == {"FINISHED"}
    s.organize_collections = True
    s.low_collection_name = "My_Low"
    s.high_collection_name = "My_High"
    assert bpy.ops.rtb.apply() == {"FINISHED"}
    assert s.color_preview_active is False
    assert tuple(round(c, 3) for c in low.color) == orig_low_col
    assert tuple(round(c, 3) for c in high.color) == orig_hi_col
    assert [c.name for c in low.users_collection] == ["My_Low"]
    assert [c.name for c in high.users_collection] == ["My_High"]

    # Quick Export FBX (BOTH) exports Low + High and preserves viewport selection.
    _select_only([unmatched])
    with tempfile.TemporaryDirectory() as tmpdir:
        exp = bpy.context.scene.rtb_export
        exp.export_dir = tmpdir
        exp.base_name = "GameCrate"
        exp.triangulate_low = True
        assert bpy.ops.rtb.export_fbx(target="BOTH") == {"FINISHED"}
        lo_fbx = pathlib.Path(tmpdir) / "GameCrate_low.fbx"
        hi_fbx = pathlib.Path(tmpdir) / "GameCrate_high.fbx"
        assert lo_fbx.is_file() and lo_fbx.stat().st_size > 100
        assert hi_fbx.is_file() and hi_fbx.stat().st_size > 100
    assert set(bpy.context.selected_objects) == {unmatched}

    # Clear Bake Metadata strips all custom properties cleanly.
    assert "hl_orig_name" in low and "rtb_history" in low
    assert bpy.ops.rtb.clear_history(scope="ALL") == {"FINISHED"}
    assert "hl_orig_name" not in low and "rtb_history" not in low
    assert "hl_orig_name" not in high and "rtb_history" not in high


def test_panel_visibility_and_category_including_child():
    # Confirm parent + child + export panels exist and update category & visibility.
    assert panel._registered is True
    assert panel.RTB_PT_advanced.bl_parent_id == "RTB_PT_detection"
    assert panel.RTB_PT_detection.bl_category == "Rename to Bake"
    assert panel.RTB_PT_advanced.bl_category == "Rename to Bake"
    assert panel.RTB_PT_export.bl_category == "Rename to Bake"

    # Simulate category rename through refresh_panels.
    orig_prefs = panel._prefs

    class FakePrefs:
        show_panel = True
        panel_category = "CustomBakeTab"

    panel._prefs = lambda: FakePrefs()
    try:
        panel.refresh_panels()
        assert panel.RTB_PT_detection.bl_category == "CustomBakeTab"
        assert panel.RTB_PT_advanced.bl_category == "CustomBakeTab"
        assert panel.RTB_PT_export.bl_category == "CustomBakeTab"

        FakePrefs.show_panel = False
        panel.refresh_panels()
        assert panel._registered is False
        assert not hasattr(bpy.types, "RTB_PT_detection")
        assert not hasattr(bpy.types, "RTB_PT_advanced")
        assert not hasattr(bpy.types, "RTB_PT_export")

        FakePrefs.show_panel = True
        FakePrefs.panel_category = ""
        panel.refresh_panels()
        assert panel._registered is True
        assert panel.RTB_PT_detection.bl_category == "Rename to Bake"
        assert panel.RTB_PT_advanced.bl_category == "Rename to Bake"
        assert panel.RTB_PT_export.bl_category == "Rename to Bake"
    finally:
        panel._prefs = orig_prefs
        panel.refresh_panels()


def main():
    rtb.register()
    try:
        for name, fn in list(globals().items()):
            if name.startswith("test_") and callable(fn):
                fn()
                print(f"PASS: {name}")
    finally:
        rtb.unregister()
        # Verify clean unregister: no lingering scene props, handlers, or panels.
        assert not hasattr(bpy.types.Scene, "rtb_settings")
        assert not hasattr(bpy.types.Scene, "rtb_uv_set")
        assert not hasattr(bpy.types.Scene, "rtb_export")
        assert not hasattr(bpy.types, "RTB_PT_source")
        assert not hasattr(bpy.types, "RTB_PT_advanced")
        assert not hasattr(bpy.types, "RTB_PT_export")
        assert all(
            h.__name__ not in {"_import_legacy_settings", "_clear_analysis_cache"}
            for h in bpy.app.handlers.load_post
        )
    print("ALL BLENDER 5.2 FUNCTIONAL TESTS PASSED")


if __name__ == "__main__":
    main()
