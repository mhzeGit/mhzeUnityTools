# Changelog

## 1.11.1

- Link and render Audacity 4 projects (`.aup4`) as well as `.aup3` masters.

## 1.11.0

- Export named Audacity regions into separate linked assets and detect saves written to the open project's SQLite WAL.

## 1.10.0

- Export recipes: a sidecar can publish one file out of a master that holds more (a kit, a rig with many clips): `objects`, `mesh`, `rename`, `origin`, `empties`, `actions`, `nla`, `own_meshes`, `sort_faces`, `no_materials`. A recipe runs in a background Blender on the saved master, so the open session is never changed.
- Source packs keep the collision hulls (`UCX_`) of the file being replaced, and a repeated material slot name is one slot.

## 1.9.1

- Mirror masters keep animation exactly: no key simplification (a pose held for a whole take was lost), bones are not connected (a connected bone ignored its location keys), strips start at file time 0, and a repeated material no longer adds a submesh.

## 1.9.0

- Mirror masters: `Tools~/make_mirror.py` makes a Blender master from a Unity FBX that has no editable source; the exporter writes that whole scene back with the FBX's axes and units, one take per NLA strip.
- A sidecar entry `"<target>.fbx": { "refuse": "<reason>" }` stops a master from ever overwriting a file it cannot reproduce.
- A master holding a single rig and no matching mesh can update an animation-only FBX.
- Fix "Ambiguous Blender mesh" when another object's datablock carried the wanted name (the object name now wins), and "cannot be selected because it is not in View Layer" for meshes in excluded collections.

## 1.8.0

- Fix live sync from source packs (one `.blend` holding many Unity assets), which failed with "mesh names do not uniquely identify this master's objects". Objects tagged `source_asset` export as their original FBX: names, placement, hierarchy, UVs and material slot names restored, axes and units taken from the file being replaced. The export is refused, with the node names, when the pack cannot rebuild every node of that file.

## 1.7.1

- Show the Audacity application icon on linked `.aup3` Project rows, like Blender and Graphmat (bundled 32-pixel RGBA icon, covered by the artwork tests).

## 1.7.0

- Add Audacity: `.aup3` projects link as application `audacity` (**Open Audacity Source** enables live sync) and export to `.wav`, `.ogg`, `.mp3`, `.flac` and `.aif` Unity audio after every Audacity save, with no manual export.
- Add `Exporters~/audacity_project.py` (standard library plus ffmpeg): `create` builds a project holding the exact decoded samples of an audio file, `verify` proves a project equals an audio file bit for bit, `render` is the exporter. Projects with real-time effects are rendered by a running Audacity through mod-script-pipe, because only Audacity applies them.

## 1.6.0

- Blender live link now exports on save only. The depsgraph, undo and redo handlers are gone, so editing and posing no longer pay for a scene scan, and no export runs 0.35 s after each edit (the cause of the Blender lag).
- Never reset an un-keyed pose: the exporter snapshots object, pose-bone and shape-key values and the assigned action, and restores them after its frame change re-evaluates the animation. Previously every export snapped manually posed bones back to the active action.
- Export empties parented to an exported armature (bone-attached markers) with the rig.
- Add per-master FBX overrides in `<master>.assetsources.json`; `apply_unit_scale: false` now also drops the forced `FBX_SCALE_UNITS` option.
- Idle cost: the bridge re-reads its request file only when it changes.
- Native Blender checks cover save-only export, un-keyed pose preservation, bone-attached empties and sidecar options.

## 1.5.4

- Show source and folder shortcuts only on selected Project rows, including multiple selected assets. On Unity 6, selecting a subasset does not show shortcuts on its unselected parent row.
- Skip source-record reads for unselected rows.

## 1.5.3

- Import the application PNGs as full-color, uncompressed RGBA textures. Incomplete importer metadata previously triggered Unity's legacy alpha-only migration and displayed black silhouettes.
- Verify the imported RGBA format for every bundled icon in regression tests.

## 1.5.2

- Replace text badges with actual Blender, Graphmat and Affinity application icons, and a native source-file icon for applications without bundled artwork.
- Draw icon-only shortcuts at 16 pixels with a hover highlight, preserving right alignment, tooltips and live-sync actions.
- Verify that row contents contain images and no initials, bundled artwork loads in the source project and package, and the image fits its button.

## 1.5.1

- Reuse the folder icon content while repainting Project rows.
- Verify every application badge, the native folder icon and the shared source-choice action that enables only the clicked link before launching, without controlling desktop applications.

## 1.5.0

- Add compact application badges at the far right of linked assets in Project list rows. Clicking a badge opens the source and enables its live sync; multiple sources for an application show a chooser.
- Add a folder button at the rightmost edge to reveal linked sources without changing sync settings.
- Cache visible-row source availability, disable unavailable sources, and keep unlinked assets and thumbnail grid tiles clear.

## 1.4.4

- Keep automatic Blender exports working when a confirmed single-mesh master has a different object or mesh name from the linked Unity mesh.
- Use the same mapping for live edits and save exports, preserving the Unity mesh name and restoring the Blender master names after export.
- Continue rejecting ambiguous multi-mesh mappings; cover renamed edits, repeated saves and exported mesh identity in native Blender checks.

## 1.4.3

- Make Open Blender Source and Open + Live Link explicitly enable the selected connection before launching, without enabling other disabled targets.
- Export every linked mesh on each Blender save, including unchanged saves, and force Unity to import the result even when its bytes match.
- Bake static FBX axis conversion into mesh data and store unit scaling in FBX metadata, avoiding the -90-degree root correction and 100x object scale when meshes are used directly by prefabs.
- Isolate the revised bridge protocol from older running Blender connections.
- Cover unchanged saves, forced-import messages, explicit connection enabling and asymmetric FBX orientation/scale in regression checks.

## 1.4.2

- Use Windows extended filesystem paths for live handshake files and staged exports in deeply nested external resource libraries.
- Add a regression check writing handshake files beyond Windows' legacy 260-character limit.

## 1.4.1

- Publish the initial Blender handshake before its asynchronous target scan completes, preventing a startup race on fast launches.
- Allow a disconnected source to reopen and give stopped connections a fresh session token.

## 1.4.0

- Connect Blender when opening a source and update linked FBX/OBJ/GLB meshes from unsaved edits, after a short editing pause.
- Preserve Blender selection, visibility, active object, frame and edit mode during export; never save the master.
- Keep the connection across Unity script reloads, reuse an already connected Blender session and stop it with Stop Live Links.
- Respect per-target Live sync off both when finding shared-master outputs and immediately before publication.
- Retain atomic publication, GUID/importer preservation, conflict checks and save-based export for other source types.
- Add Blender integration checks for transforms, edit-mode geometry, feedback loops, failed mappings and source preservation.

## 1.3.0

- Add navigation-only source links for shared masters that must not auto-export into a generated asset.
- Add a per-source Live sync toggle in the Asset Sources window.
- Log the resolved source path, chosen executable and launch result when opening a source, and report missing executables or OS launch failures as errors.

## 1.2.2

- Disable Open and Show actions for links whose source file is missing, and mark missing entries in the source chooser.

## 1.2.1

- Add a status provider so project pipelines can report their own sync state in the Asset Sources window.

## 1.2.0

- Add a public `SourceSaved` event so project pipelines can react when an armed master changes.
- Add `ApplicationExecutable` to resolve an application without launching it.

## 1.1.1

- Report navigation-only links immediately instead of claiming they will update on save.

## 1.1.0

- Add live links: opening a source arms it, and saving it exports and updates every linked Unity asset in the background.
- Support Blender mesh/embedded-image export, Graphmat single-channel PNG export, Painter remote export, Photoshop image export, Designer `.sbsar`/PNG export and same-extension copies.
- Keep Unity GUIDs and importer settings by replacing the imported file atomically, and leave the current asset untouched when an export fails or is ambiguous.
- Keep the source open fast by finding linked assets and exporting off the editor thread.
- Add Edit Mode tests for channel mapping, material ambiguity, shared masters, atomic publication and failure handling.

## 1.0.0

- Add portable per-asset source records and per-machine library/application locations.
- Add explicit setup/relink window and context actions for Blender, Graphmat, Painter and other sources.
- Add public editor automation API, JSON CLI and isolated Unity/Python tests.
