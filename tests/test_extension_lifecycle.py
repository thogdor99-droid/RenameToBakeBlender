"""Same-session extension ZIP install -> use -> uninstall -> reinstall test in Blender 5.2."""

from __future__ import annotations

import pathlib
import sys
import bpy

ZIP_PATH = pathlib.Path(sys.argv[sys.argv.index("--") + 1]).resolve()
PKG_ID = "rename_to_bake"
REPO_MODULE = "user_default"
FULL_MODULE = f"bl_ext.{REPO_MODULE}.{PKG_ID}"


def _clear_scene_objects():
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    for mesh in list(bpy.data.meshes):
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)


def _exercise_addon(tag: str):
    _clear_scene_objects()
    bpy.ops.mesh.primitive_cube_add(size=2.0, location=(0, 0, 0))
    low = bpy.context.active_object
    low.name = f"{tag}_Low"
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=4, radius=1.0, location=(0, 0, 0))
    high = bpy.context.active_object
    high.name = f"{tag}_High"
    low.select_set(True)
    high.select_set(True)
    bpy.context.view_layer.objects.active = low

    assert bpy.ops.rtb.analyze_selection() == {"FINISHED"}
    s = bpy.context.scene.rtb_settings
    assert s.analysis_valid is True
    assert s.stat_matched == 1, f"Expected auto-approved match, got {s.stat_matched}"

    assert bpy.ops.rtb.review_batch(action="DESELECT_ALL") == {"FINISHED"}
    assert s.stat_matched == 0
    assert bpy.ops.rtb.review_batch(action="SELECT_ALL") == {"FINISHED"}
    assert s.stat_matched == 1
    assert bpy.ops.rtb.apply() == {"FINISHED"}
    assert low.name == f"{tag}_low"
    assert high.name == f"{tag}_high"


def _check_single_registration():
    load_names = [h.__name__ for h in bpy.app.handlers.load_post]
    assert load_names.count("_import_legacy_settings") == 1, f"Duplicate handler: {load_names}"
    assert load_names.count("_clear_analysis_cache") == 1, f"Duplicate handler: {load_names}"
    for panel_id in (
        "RTB_PT_source",
        "RTB_PT_detection",
        "RTB_PT_advanced",
        "RTB_PT_naming",
        "RTB_PT_preview",
        "RTB_PT_results",
        "RTB_PT_uv_set",
        "RTB_PT_export",
    ):
        assert hasattr(bpy.types, panel_id), f"Missing panel {panel_id}"


def main():
    assert ZIP_PATH.is_file(), f"Missing ZIP: {ZIP_PATH}"

    # 1. Install and enable extension ZIP.
    res = bpy.ops.extensions.package_install_files(
        repo=REPO_MODULE,
        filepath=str(ZIP_PATH),
        enable_on_install=True,
    )
    assert res == {"FINISHED"}, f"Install failed: {res}"
    assert FULL_MODULE in bpy.context.preferences.addons, "Addon not enabled after install"
    _check_single_registration()

    # Check Preferences UI properties & category rename including child panel.
    prefs = bpy.context.preferences.addons[FULL_MODULE].preferences
    assert prefs.show_panel is True
    assert prefs.panel_category == "Rename to Bake"
    prefs.panel_category = "BakeTools"
    assert bpy.types.RTB_PT_detection.bl_category == "BakeTools"
    assert bpy.types.RTB_PT_advanced.bl_category == "BakeTools"
    prefs.show_panel = False
    assert not hasattr(bpy.types, "RTB_PT_detection")
    assert not hasattr(bpy.types, "RTB_PT_advanced")
    prefs.show_panel = True
    prefs.panel_category = ""
    assert bpy.types.RTB_PT_detection.bl_category == "Rename to Bake"
    assert bpy.types.RTB_PT_advanced.bl_category == "Rename to Bake"

    # 2. Exercise the tool, and leave Color Preview active right before uninstall
    #    to verify unregister() restores object colors automatically.
    _exercise_addon("FirstRun")
    low_obj = bpy.data.objects["FirstRun_low"]
    orig_rgba = (0.25, 0.5, 0.75, 1.0)
    low_obj.color = orig_rgba
    low_obj.select_set(True)
    bpy.data.objects["FirstRun_high"].select_set(True)
    assert bpy.ops.rtb.analyze_selection() == {"FINISHED"}
    assert bpy.ops.rtb.color_preview() == {"FINISHED"}
    assert tuple(round(c, 2) for c in low_obj.color) != orig_rgba

    # 3. Trigger the add-on's own uninstall operator and execute the scheduled removal.
    mod = sys.modules[FULL_MODULE]
    assert bpy.ops.rtb.uninstall() == {"FINISHED"}
    if bpy.app.timers.is_registered(mod.preferences._finish_uninstall):
        bpy.app.timers.unregister(mod.preferences._finish_uninstall)
    mod.preferences._finish_uninstall()

    assert tuple(round(c, 2) for c in low_obj.color) == orig_rgba, "Uninstall failed to restore color preview"
    assert FULL_MODULE not in bpy.context.preferences.addons, "Addon still enabled after uninstall"
    assert not hasattr(bpy.types.Scene, "rtb_settings"), "Scene property leaked after uninstall"
    assert not hasattr(bpy.types.Scene, "rtb_export"), "Export property leaked after uninstall"
    assert not hasattr(bpy.types, "RTB_PT_source"), "Panel leaked after uninstall"
    assert not hasattr(bpy.types, "RTB_PT_advanced"), "Child panel leaked after uninstall"
    assert not hasattr(bpy.types, "RTB_PT_export"), "Export panel leaked after uninstall"
    load_names = [h.__name__ for h in bpy.app.handlers.load_post]
    assert "_import_legacy_settings" not in load_names
    assert "_clear_analysis_cache" not in load_names

    # 4. Reinstall the exact same ZIP in the SAME running Blender process.
    res2 = bpy.ops.extensions.package_install_files(
        repo=REPO_MODULE,
        filepath=str(ZIP_PATH),
        enable_on_install=True,
    )
    assert res2 == {"FINISHED"}, f"Reinstall failed: {res2}"
    assert FULL_MODULE in bpy.context.preferences.addons, "Addon not enabled after reinstall"
    _check_single_registration()

    # 5. Exercise the tool again after same-session reinstall.
    _exercise_addon("SecondRun")
    print("SAME-SESSION EXTENSION INSTALL/UNINSTALL/REINSTALL PASSED")


if __name__ == "__main__":
    main()
