# Rename to Bake

Rename to Bake prepares mesh assets for high-to-low baking in Blender 5.2. It detects Low/High bake pairs geometrically, surfaces pre-bake mesh health advisories, supports interactive group review with non-destructive viewport color preview, renames objects and optional single-user mesh datablocks, organizes Low/High collections, unifies UV sets, and exports clean Low/High FBX files.

## Install and open

1. Open **Edit > Preferences**. Use **Install from Disk** in the **Add-ons** or **Get Extensions** menu and select the extension ZIP.
2. Enable **Rename to Bake**. In the 3D Viewport, press **N** and open the **Rename to Bake** tab.
3. In the add-on preferences under **UI**, toggle **Show sidebar Panel** to control visibility and edit **Category** to change the sidebar tab name (including child panels). Leave **Category** empty to restore the default tab name.

This add-on uses its own operators (`rtb.*`) and scene properties (`rtb_settings`, `rtb_uv_set`, `rtb_export`). Save a backup of important scenes before bulk renaming.

## Source and analysis

Choose a source mode in **Source**:

- **Collections**: Combine one or more collections (**+ Add Collection**) and detect Low/High roles automatically across the combined set.
- **Selection Only**: Click **Analyze Selection** (or search **Analyze Selection** via **F3**) with at least two mesh objects selected in Object Mode. The selection is captured when analysis starts.
- **Low + High Collections**: Assign Low and High roles explicitly by collection (**+ Add Low Collection** / **+ Add High Collection**). Meshes present on both sides are flagged for manual review.

**Include Child Collections** and **Include Hidden** apply to all collection rows. Press **Esc** to cancel a running modal analysis while keeping the previous preview.

## Detection and matching

In **Detection**:

- **Pairing Mode**: Choose **1 : 1** (one Low per High, globally solved with Hungarian assignment for clusters up to 64 objects) or **1 : N** (multiple Highs per Low).
- **Quality** and **Max Ray Distance** control sampling density and ray casting bounds.
- **Min Confidence** sets the minimum match score required to propose a pair.
- **Auto-Select All Pairs** (enabled by default): Automatically approves (`checked`) every matched pair after analysis—including pairs marked `Ambiguous`—while keeping their warning indicators and `Needs Review` filter visibility so you can review or apply immediately.

Under the collapsible **Advanced** sub-panel:

- **Density Ratio Threshold**, **Tolerance %**, **Coarse/Fine Samples**, and **Seed** control geometry clustering and surface sampling.
- **Use UV Signal** uses UV presence to break unclear density splits.
- **Use Name Signal** supports both fully labeled and partially labeled clusters and rewards matching base names during candidate scoring.

Chunked surface area and stratified triangle sampling avoid full triangle-buffer allocations on multi-million-triangle sculpts, and the in-memory score cache clears automatically when opening a new `.blend` file.

## Review, Health Checks, and Color Preview

Open **Review** after analysis:

- **Pre-Bake Health Checks**: Automatically detects missing UV maps on Lowpoly meshes, negative or non-uniform object scales, shared mesh datablocks on Lowpoly meshes, inverted surface normals on Highpoly matches, and mismatched active UV map names across approved Lowpoly objects. Filter directly to them via **Show > Health Issues**.
- **Search & Filter**: Narrow groups by `All`, `Needs Review`, `Health Issues`, `Unmatched`, `Conflicts`, or `Approved`.
- **Batch Toolbar**:
  - **Select All** / **Deselect All**: Approve or unapprove all unlocked paired groups matching the active filter.
  - **Expand All** / **Collapse All**: Fold or unfold all Low groups.
  - **Color Preview** (palette icon): Non-destructively tints each bake group with a distinct Object Color in Solid Viewport Shading (`red` = unmatched, `gray` = skipped). Disabling it—or clearing, applying, restoring, or unregistering the add-on—restores original object colors and viewport shading automatically.
  - **Sync Viewport** (toggle): Clicking a row selects that mesh in the 3D Viewport.
  - **Pick Active** (eyedropper): Jumps directly to the active 3D Viewport object in the list.
- **Manual Grouping & Inline Renaming**:
  - Click **Pair Selected (Viewport)** to pair 2 or more selected preview meshes directly—the lowest-density mesh becomes Low and the rest become High.
  - Edit the **Base** field in the active row inspector to override the group's base name live (updating the Low and all its Highs immediately without re-analyzing).
  - Frame the individual mesh, frame the whole group, or toggle **Isolate (Local View)** on the group.
  - Use **Lock Group**, **Swap**, **Set Low** / **Set High** / **Detach**, or **Move High to Low…**.

## Naming, Organization, and Apply

In **Naming**:

- Choose **Keep Base Name** (default), **Sequential**, or **Random**, with optional **Prefix**, **Low Suffix**, and **High Suffix**.
- Pick a **High Index** preset (`_01, _02`, `_1, _2`, `_001, _002`, `.01, .02`) or choose **Custom** to enter a Python format string. A live example preview updates automatically.
- Enable **Sync Mesh Data Name** to rename single-user editable mesh datablocks to match their new object names (with rollback and restore support).
- Enable **Sort into Low / High Collections** to automatically move renamed Lowpoly and Highpoly objects into dedicated collections (`Bake_Low` / `Bake_High` by default) on **Apply**.

## Select, Organize, Restore, and Metadata Cleanup

In **Select & Restore**:

- **Select Lowpoly**, **Select Highpoly**, **Select Paired**, and **Select Unmatched** select matching meshes in the 3D Viewport both during review and after Apply.
- **Sort into Low / High Collections** runs standalone collection sorting anytime.
- **Restore…** previews affected renames before confirmation (`Last Apply`, `Source Originals`, `File Originals`).
- **Clear Bake Metadata** (trash button) removes Rename to Bake custom properties (`hl_orig_name`, `hl_orig_data`, `rtb_history`, `rtb_history_backup`) from selected objects, the current source, or the entire file before final handoff.

## UV Set Rename

Select mesh objects and choose **Active UV Map**, **First UV Map**, or **All UV Maps** (`name`, `name_2`, `name_3`, ...). Enable **Lowpoly Only** to skip Highpoly sculpts automatically, **Create If Missing** to add a UV map without unwrapping, or **Include Shared Meshes** to include mesh datablocks shared with unselected objects.

## Quick Export FBX

Open **Quick Export FBX** to export clean `<Asset><Low Suffix>.fbx` and `<Asset><High Suffix>.fbx` files (mesh-only, tangent space enabled, no leaf bones, no animation, no custom properties, configurable smoothing, modifier application, and Lowpoly triangulation) while preserving your viewport selection.

## Removal and license

Use **Uninstall** in the add-on preferences and confirm, or remove the add-on via Blender's **Get Extensions** / **Add-ons** manager. Uninstalling restores any active viewport color preview and leaves scene names in place.

New development by Baoz. Distributed under GPL-3.0-or-later. See [LICENSE](LICENSE) for copyright notices and license terms.
