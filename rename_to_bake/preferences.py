"""Add-on preferences: Edit > Preferences > Add-ons > Rename to Bake."""

import bpy
from bpy.props import BoolProperty, StringProperty

from . import panel


def _update_panel(self, context):
    panel.refresh_panels()


def _finish_uninstall():
    # Unregistering the currently executing operator crashes Blender's report handler.
    parts = __package__.split(".")
    if len(parts) == 3 and parts[0] == "bl_ext":
        for index, repo in enumerate(bpy.context.preferences.extensions.repos):
            if repo.module == parts[1]:
                bpy.ops.extensions.package_uninstall(
                    "EXEC_DEFAULT", repo_index=index, pkg_id=parts[2]
                )
                return None
    else:
        try:
            bpy.ops.preferences.addon_remove("EXEC_DEFAULT", module=__package__)
        except Exception:  # noqa: BLE001
            pass
    return None


class RTB_OT_uninstall(bpy.types.Operator):
    bl_idname = "rtb.uninstall"
    bl_label = "Uninstall Rename to Bake"

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(
            self,
            event,
            title="Uninstall Rename to Bake?",
            confirm_text="Uninstall",
        )

    def execute(self, context):
        parts = __package__.split(".")
        if len(parts) == 3 and parts[0] == "bl_ext":
            for repo in context.preferences.extensions.repos:
                if repo.module == parts[1]:
                    if not bpy.app.timers.is_registered(_finish_uninstall):
                        bpy.app.timers.register(_finish_uninstall, first_interval=0.1)
                    return {"FINISHED"}
            self.report({"WARNING"}, "No installed extension repository found")
            return {"CANCELLED"}
        if not bpy.app.timers.is_registered(_finish_uninstall):
            bpy.app.timers.register(_finish_uninstall, first_interval=0.1)
        return {"FINISHED"}


class RTB_Preferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    show_panel: BoolProperty(
        name="Show sidebar Panel",
        description="Show the Rename to Bake panels in the 3D Viewport sidebar (N)",
        default=True,
        update=_update_panel,
    )
    panel_category: StringProperty(
        name="Category",
        description="Sidebar tab name (empty = add-on name)",
        default=panel.CATEGORY,
        update=_update_panel,
    )

    def draw(self, context):
        layout = self.layout
        layout.label(text="UI")
        layout.prop(self, "show_panel")
        row = layout.row()
        row.enabled = self.show_panel
        row.prop(self, "panel_category")
        layout.operator("rtb.uninstall", text="Uninstall", icon="TRASH")


def register():
    bpy.utils.register_class(RTB_OT_uninstall)
    bpy.utils.register_class(RTB_Preferences)


def unregister():
    if bpy.app.timers.is_registered(_finish_uninstall):
        bpy.app.timers.unregister(_finish_uninstall)
    bpy.utils.unregister_class(RTB_Preferences)
    bpy.utils.unregister_class(RTB_OT_uninstall)
