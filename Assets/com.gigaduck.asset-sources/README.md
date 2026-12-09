# Asset Sources

Link a Unity asset to its external Blender, Graphmat, Painter or other editable masters once. Then right-click it and choose **Asset Sources > Open Blender Source**, **Open Graphmat Source**, **Open Painter Source**, or **Open Source...** for any other application. Multiple masters for one application produce a source chooser. **Show Source in Explorer** reveals the linked file. Opening Blender connects its editor to Unity: every Blender save updates the linked meshes at once, with nothing running while you edit or pose. Other source types export after saving. Unity files keep their GUIDs and importer settings.

This is a standalone editor-only package with no dependencies, runtime components, project-specific paths, import hooks or background source scans. It never changes a master file and never creates or deletes Unity assets. Supports Unity 2022.3 and newer; verified in Unity 6.

## Install

In **Window > Package Manager > + > Install package from Git URL**, enter:

```text
https://github.com/mhzeGit/mhzeUnityTools.git?path=/Assets/com.gigaduck.asset-sources
```

For a reproducible installation append `#<full commit SHA>`. The manifest dependency name is `com.gigaduck.asset-sources`.

## First setup

1. Open **Tools > Gigaduck > Asset Sources > Libraries** (the Libraries tab).
2. Save a library definition, such as `project-art`, then **Locate Library on This PC** and select your external resource folder. An optional environment variable overrides that location.
3. Select an FBX or another imported asset. Right-click **Asset Sources > Setup or Relink Sources...**.
4. In Sources, choose the library and browse to the editable master. The application is inferred from the extension. Give the connection a stable source ID, such as `model`, `textures` or `animation-walk`, then **Save Source Link**.
5. Add other sources with different IDs. Reusing an ID deliberately replaces that connection. Other connections remain untouched.
6. Right-click the Unity asset to open its sources. Use **Relink** if an individual master moves, or **Unlink** to remove just the connection. A link whose file is missing is disabled in the context menu and marked **missing** in the chooser; it is never opened or revealed.

## Live link

### Project row buttons

Selected linked assets show application icons at the **far right of their Project list rows**, with a folder icon furthest right. Unselected rows show no source or folder buttons; selecting several assets shows buttons on each selected row. Click an icon to open that application's source and enable live sync. Multiple sources for the same application show a chooser. Hover for the application and linked file paths. Missing/unavailable sources are disabled; the folder button reveals a source without enabling sync.

Blender, Graphmat and Affinity use bundled application artwork. Applications without bundled artwork use a native source-file icon, with their application name in the tooltip. Icons are rendered at 16 pixels without text badges or permanent button backgrounds. Unlinked assets and folders have no buttons. Buttons appear in list/tree rows with room for the filename, rather than thumbnail grid tiles. Only selected visible rows are inspected and cached for two seconds; no resource-library scan runs while scrolling.

Opening a source through the package (window button, context menu or `AssetSources.Open`) starts a live link for that master. **Blender FBX/OBJ/GLB targets update on every save (Ctrl+S)**, and only then. The bridge installs no depsgraph, undo or redo handler, so transforms, posing, sculpting and Edit Mode cost nothing while you work, and nothing is exported until you save. The window reports **Blender connected (updates on save)** after the handshake.

**Every Blender save forces a fresh export and Unity import of all enabled linked meshes**, even without scene changes. Exporter/importer time still applies, especially for large or animated assets.

**Un-keyed poses are safe.** Exporting changes the timeline frame, which makes Blender re-evaluate every action and overwrite bones you posed but did not key. The exporter records object, pose-bone and shape-key values and the assigned action before it runs and puts them back afterwards, so a manual pose is never reset by a save. An FBX carries only keyed animation, so an un-keyed pose stays in the `.blend`; key it into an action to ship it to Unity.

**Per-master export options.** A sidecar next to the master, `<master name>.assetsources.json`, overrides the FBX exporter for its Unity targets. Keys are the target file name (any case) or `"*"`; `"fbx"` holds `bpy.ops.export_scene.fbx` keyword arguments. For example a rig whose prefab expects metre units:

An entry can instead hold `"refuse": "<reason>"`: that target is never overwritten from this master, and saving reports the reason.

```json
{ "PlayerArm2.fbx": { "fbx": { "apply_unit_scale": false, "bake_anim_use_all_actions": true } } }
```

`apply_unit_scale: false` also drops the default `FBX_SCALE_UNITS` option, which would otherwise force centimetre units. Empty objects parented to an exported armature (for example a bone-attached contact or socket marker) are exported with it so Unity can find them by name. **Open Blender Source** in the context menu and **Open + Live Link** in the window explicitly enable the selected connection before opening. The generic **Open Source...** menu and `AssetSources.Open` continue to respect navigation-only links. Automation can call `AssetSources.OpenWithLiveLink(assetPath, sourceId)` for the explicit enable-and-connect action.

**Export recipes.** When a master holds more than one Unity file (a kit, a rig with many clips), the same entry says what to publish. A recipe export uses Blender's FBX defaults plus `"fbx"`, and runs in a background Blender on the saved master, so the open session is never changed.

| Key | Publishes |
| --- | --- |
| `"objects": [...]` | only these objects (default: every object of an exported type) |
| `"mesh": "<datablock>"` | that mesh datablock, as a new object at the origin |
| `"rename": {"old": "new"}` | an object and its mesh under the Unity node name |
| `"origin": true` | the root objects at the world origin, unrotated, scale kept |
| `"empties": [...]` | these extra empties (a clip file's anchor node) |
| `"actions": [...]` | only these actions, the first one assigned to the rig; `[]` is the rest pose |
| `"nla": true` | one NLA strip per action, so each take is named after its action |
| `"own_meshes": [...]` | those objects with their own mesh, named after the object |
| `"sort_faces": [materials]` | faces in this material order, which is Unity's submesh order |
| `"no_materials": true` | meshes without material slots |

```json
{ "Door.fbx": { "objects": ["Kit_Door"], "rename": { "Kit_Door": "Door" }, "origin": true } }
```

The package launches Blender with its bundled Python bridge; no add-on installation or network listener is needed. Reopen the source through the package once after upgrading: a Blender instance opened before this version has no bridge. An already connected source reuses its session. The bridge never saves the `.blend` and restores selection, active object, visibility, timeline frame, un-keyed poses and Edit Mode after exporting. Changing to another Blender file disconnects that session. **Stop Live Links** disconnects without closing Blender; reopen through the package to reconnect. Unity script reloads preserve the connection.

Saving a master in Blender, Graphmat, Painter or Photoshop still queues a background export for other supported targets. Blender embedded-image targets currently use this save-based path. A disconnected Blender mesh link also retains the save-based fallback. The source picker stays responsive: the Unity editor does not wait for native background exporters.

- Links are explicit. Only assets already connected to that exact master with live sync enabled are updated; one master can update several assets. Disabling or unlinking an asset prevents publication even if an export was already running.
- A link that exists for navigation is reported as navigation only. That includes a Graphmat project linked to a material or prefab whose texture is a shared atlas: link the exported texture (or run the atlas pipeline) to update Unity from that master.
- The editor file is replaced atomically and its `.meta` is untouched, so GUID, references and importer settings survive.
- If an exporter fails or its output is ambiguous, the current Unity asset is left as it is and the status line shows the reason.
- Links stay armed across script reloads in the same editor session. **Tools > Gigaduck > Asset Sources > Stop Live Links** stops them.
- A link can be set to **Live sync off** in the Asset Sources window. Opening and revealing still work, but saving the master does not run an exporter. Use this for shared masters (such as a kit `.blend`) when the Unity asset is generated by a separate pipeline.
- Opening logs the resolved source path, the executable that was chosen and the launch result. A missing source, a missing executable or an OS launch failure is logged as an error with the path.
- Opening the source again is cheap; it only re-checks which Unity assets link to that master.

Automatic export supports:

For a confirmed link with exactly one mesh in both the Blender scene and Unity target, object/mesh renames do not interrupt syncing. Exports retain the Unity mesh name and restore the source's names afterward. Multi-mesh masters still require unambiguous matching names; the package never guesses a subset of a kit.

| Master | Unity target | Notes |
| --- | --- | --- |
| Blender `.blend` | `.fbx`, `.obj`, `.glb` | Exports the confirmed mesh names, using `-Z` forward / `Y` up axes. Static FBX exports bake the axis conversion into geometry and store units in FBX metadata so direct mesh references stay upright at metre scale. Rigged/animated FBX exports retain their hierarchy conversion because Blender's experimental transform baking does not support them reliably. A master holding more than that file needs an export recipe (above). |
| Blender source pack | `.fbx` | One master holding many assets: each object carries the custom properties `source_asset` (Unity asset path), `source_object` (FBX node name), `source_mesh`, `export_matrix` and `layout_offset` (its original and laid-out placement), plus optionally `source_material_names` with a `source_material_index` face attribute. Only that asset's objects are exported, under their original names and placement, without the `AtlasUV` layer, using the material names, axes and units of the FBX being replaced. A new part must be joined into a tagged object. Collision hulls (`UCX_`) the pack never stored are carried over from the FBX being replaced. Refused when the pack lacks any other node the FBX has (for example lights), or for rigged meshes. |
| Blender mirror master | `.fbx` | One master per asset, for an FBX with no editable source: `blender --background --factory-startup --python "<package>/Tools~/make_mirror.py" -- <Unity.fbx> <new.blend>`, then link it. The whole scene is exported (added objects included) with the replaced file's axes and units; each NLA strip is one take, named after the strip. An animation master whose rig has no matching mesh updates an animation-only FBX. |
| Blender `.blend` | image | Exports the embedded image whose name matches the Unity asset. |
| Graphmat `.gmat` | `.png` | Exports the channel implied by the texture name; refuses packed or ambiguous names. Automatic normal export requires an OpenGL normal convention. |
| Painter `.spp` | `.png` | Requires the master to be the open project with a single texture set, and Painter launched with remote scripting (the package adds the switch). |
| Photoshop `.psd`/`.psb` | image | Windows only, through Photoshop automation; exports a private copy of the open document. |
| Designer `.sbs` | `.sbsar`, `.png` | Uses Substance Automation Toolkit's `sbscooker` and `sbsrender`. |
| Audacity `.aup3` / `.aup4` | `.wav`, `.ogg`, `.mp3`, `.flac`, `.aif` | Renders the saved project with the bundled `Exporters~/audacity_project.py`, including Audacity 4 saves with thumbnails (Python 3 and ffmpeg on PATH, or `FFMPEG`). A lossy target keeps the codec and bitrate of the file it replaces; a WAV keeps its PCM format. Projects with real-time effects need Audacity itself, see below. |
| Image or other same-extension pair | same extension | Copies the saved file directly. |

**Audacity regions.** To publish several clips from one Audacity project, add uniquely named range labels in Audacity and put a `<master>.assetsources.json` recipe beside the project. The key is the linked Unity filename and `region` is the exact label name:

```json
{
  "Step01.wav": { "region": "Rubber Take 01" },
  "Step02.wav": { "region": "Rubber Take 02" }
}
```

Link each output to the same master. Moving a label edge and saving refreshes its corresponding output with its existing Unity GUID. With a recipe present, unmapped files, missing or duplicate labels and invalid ranges are reported without replacing the affected asset. This mode reads the saved project and supports the same offline edits as whole-project rendering. Clips requiring Audacity's real-time effects must be exported separately. `render ... --region LABEL` explicitly selects a region for a first export.

**Audacity.** Open the source with **Open Audacity Source**; every Audacity save then rewrites the linked audio. Audacity only applies real-time effects when it exports, so for a project that has them the exporter asks a running Audacity to export through its script pipe: enable **Edit > Preferences > Modules > mod-script-pipe**, restart Audacity and keep the project open (the exporter checks that the open project has the same track names). Otherwise it reports the reason and leaves the Unity asset unchanged. Clip stretching, pitch shifting and envelopes are not rendered (the asset stays unchanged); 24-bit integer projects are not read. The CLI: `python Exporters~/audacity_project.py create|verify|render|inspect ...` creates a project from an audio file (never overwriting one), proves it holds the same samples, and renders it.

Affinity has no scripting API, so a `.afphoto`/`.afdesign` master cannot be exported automatically. Link the editor's exported image instead; it syncs on save. The same applies to any pair without an exporter: the package reports it and changes nothing.

Temporary export work goes to `Work/asset-sources-live/` beside the master, matching the resource-library convention. Published frames are removed after publication; the private connection folder is removed when Blender observes disconnection. A Unity heartbeat lets Blender stop after the editor exits or crashes. Each project, master and editor session has its own folder.

The window follows selection. You can also drag a Unity asset into its asset field. For a selected scene object, the commands can resolve its first skinned mesh or mesh filter. For a prefab selected in the Project window, links belong to that prefab itself; links are not inferred from its children.

## Moving between PCs

On the new PC, open Libraries and locate each library once. All asset links continue to work when paths **inside** the resource folder stay the same. The resource root can have a different drive, username or parent directory.

Applications normally use the operating system's file associations. In **Applications**, optionally locate the desired executable on each PC. Overrides are per application ID and project; they never travel in shared configuration. The launcher passes the source filename as a single quoted argument without a command shell. The chosen application must support opening a file this way. Other launch protocols require an application-specific integration; arbitrary command templates are not executed.

## Storage

```text
ProjectSettings/AssetSources/Libraries.json         # versioned library definitions
ProjectSettings/AssetSources/Links/<asset-guid>.json # one versioned record per Unity asset
UserSettings/AssetSources.local.json                # ignored local roots and executables
```

Keep `ProjectSettings/AssetSources/` in version control. Ignore `UserSettings/` (standard Unity .gitignore does this). No source information is written into Unity `.meta` files. The Unity GUID comes from the asset's existing metadata: keep that `.meta` when replacing or moving an export. One source can serve any number of Unity assets, and each Unity asset can have multiple sources.

Example `Libraries.json`:

```json
{
  "schemaVersion": 1,
  "libraries": [
    { "id": "project-art", "displayName": "Project Art", "environmentVariable": "MY_GAME_ART_ROOT" }
  ]
}
```

Example `Links/<guid>.json`:

```json
{
  "schemaVersion": 1,
  "unityGuid": "1234567890abcdef1234567890abcdef",
  "sources": [
    { "id": "model", "libraryId": "project-art", "relativePath": "Props/Chair/Source/chair.blend", "applicationId": "blender", "label": "Chair master" },
    { "id": "textures", "libraryId": "project-art", "relativePath": "Props/Chair/Source/chair.gmat", "applicationId": "graphmat", "label": "Chair textures" }
  ]
}
```

Use forward slashes and paths relative to the selected library. IDs accept letters, numbers, dots, hyphens and underscores. Library/source IDs are case-sensitive. Source IDs are unique within one asset. Library roots must be outside the Unity project. Missing sources, malformed JSON, unsupported schemas and paths escaping a library are rejected with diagnostics. A missing file never silently rebinds to a similarly named file.

Records are cached as JSON by modification time. Normal open actions read only the selected record and settings, then check the linked file; they never scan the library. **Reload Links** clears caches after external edits. **Validate All Links** explicitly scans registered records and checks source existence plus Unity asset GUID existence. Per-record writes replace the previous file atomically. Simultaneous writes to the same record are last-writer-wins: coordinate edits to the same asset between agents.

## Agent and exporter API (Unity editor / MCP execute_code)

Namespace: `Gigaduck.AssetSources`. Assembly: `Gigaduck.AssetSources.Editor`. The package has no dependency on an MCP implementation. Call these public APIs from any editor automation capable of executing C#:

```csharp
var registry = Gigaduck.AssetSources.AssetSources.Registry;
registry.DefineLibrary("project-art", "Project Art", "MY_GAME_ART_ROOT");
registry.SetLibraryRoot("project-art", @"D:\Resources\MyGame"); // local only

Gigaduck.AssetSources.AssetSources.Link(
    "Assets/Models/Chair.fbx", "project-art",
    "Props/Chair/Source/chair.blend",
    applicationId: "blender", sourceId: "model", label: "Chair master");
// Add noSync: true for a navigation-only link:
Gigaduck.AssetSources.AssetSources.Link(
    "Assets/Models/Chair.fbx", "project-art",
    "Props/Chair/Source/chair.blend",
    applicationId: "blender", sourceId: "model", label: "Chair master", noSync: true);

var record = Gigaduck.AssetSources.AssetSources.Get("Assets/Models/Chair.fbx");
var errors = Gigaduck.AssetSources.AssetSources.ValidateAll(); // empty means valid
// Explicit user action can open the source:
Gigaduck.AssetSources.AssetSources.Open("Assets/Models/Chair.fbx", "model");

// Resolve an editor executable without launching it:
string graphmat = Gigaduck.AssetSources.AssetSources.ApplicationExecutable("graphmat");

// A project pipeline can react to an armed master's save on the editor thread:
Gigaduck.AssetSources.SourceLiveLink.SourceSaved += (source, path) => { /* source.applicationId, path */ };

// ...and report its own state in the Asset Sources window:
Gigaduck.AssetSources.SourceLiveLink.StatusProvider += source => null; // return a message for sources your pipeline handles
```

`SourceSaved` fires after a linked master's file timestamp changes and before the package's own export runs. A handler must do its slow work off the editor thread and return; exceptions are logged and do not stop the live link.

`Registry.RelativePath(libraryId, absoluteSourcePath)` converts a known external path safely. `Registry.GetRecord(guid)` and `Registry.Link(guid, SourceLink)` support GUID-based workflows. `Registry.Resolve(link)` returns the absolute path or throws an actionable exception. `AssetSources.Unlink(assetPath, sourceId)` removes just one connection. A fresh `SourceRegistry(projectRoot)` can inspect another project's settings. Reads return independent data objects; save changes through the API.

Agent workflow: identify the exact imported Unity asset and the confirmed editable master, inspect existing links, link using a stable source ID, validate, and include the changed `ProjectSettings/AssetSources` files in the project's change record. Never choose a master solely from a filename resemblance, an inferred resource-index association, or the highest version suffix. Do not launch authoring applications just to register a link.

## Agent CLI (no running Unity required)

`Tools~/asset_sources.py` uses only Python 3 standard-library modules. Locate the package through Unity's `PackageInfo.FindForAssembly(typeof(Gigaduck.AssetSources.AssetSources).Assembly).resolvedPath`, or inspect its installed `Library/PackageCache/com.gigaduck.asset-sources@*/` directory. Unity's virtual `Packages/` asset paths are not necessarily physical filesystem directories.

```text
python "<package>/Tools~/asset_sources.py" --project "<Unity project>" library --id project-art --name "Project Art" --root "D:/Resources/MyGame"
python "<package>/Tools~/asset_sources.py" --project "<Unity project>" link --asset "Assets/Models/Chair.fbx" --library project-art --source "Props/Chair/Source/chair.blend" --app blender --id model
python "<package>/Tools~/asset_sources.py" --project "<Unity project>" inspect --asset "Assets/Models/Chair.fbx"
python "<package>/Tools~/asset_sources.py" --project "<Unity project>" validate
```

Commands: `library`, `root`, `application`, `link`, `unlink`, `inspect`, `validate`; each supports `--help`. Output is JSON `{ "ok": true, "data": ... }` or `{ "ok": false, "error": ... }`; failures exit 1. `validate` returns its errors list and exits 1 if nonempty. `inspect` reports missing sources per entry without launching an application. `link` accepts an asset path or GUID, infers the application when `--app` is omitted, validates that the source exists, and upserts only the specified source ID. A GUID supplied directly is accepted for offline automation; use Unity's `ValidateAll()` to verify that such GUIDs still resolve to assets. Asset paths require an existing file and its `.meta`.

Exporters should call `Link` after writing the final export and after Unity assigns its GUID. Source associations stay explicit: the package watches only masters opened through it, and only for the duration of the editor session.

## Tests

The package includes Edit Mode tests for relocation, multiple/shared sources, path validation, invalid JSON, schema mismatch, missing files, environment overrides, channel mapping, atomic publication and failed exports. In a consuming project, add `com.gigaduck.asset-sources` to the manifest's `testables` array to expose the package tests. Run assembly `Gigaduck.AssetSources.Editor.Tests`. This is unnecessary for normal use.

CLI tests:

```text
python -B -m unittest discover -s "<package>/Tools~" -p test_asset_sources.py -v
```

Blender integration checks (use an external scratch folder, never a production master):

```text
blender --background --factory-startup --python-exit-code 1 --python "<package>/Tools~/test_blender_live.py" -- "<external-work-folder>"
```

Set `ASSET_SOURCES_BLENDER_TEST_ROOT` to that external folder when running the Edit Mode tests to include the native asymmetric FBX import check. It verifies both the imported root transform and the mesh data used directly by prefabs.
