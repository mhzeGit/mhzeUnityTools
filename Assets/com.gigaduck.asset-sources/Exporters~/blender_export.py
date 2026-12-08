"""Export a confirmed Unity mesh set or embedded image from a saved Blender master."""
import json
import os
import statistics
import subprocess
import sys
import tempfile
import bmesh
import bpy
from mathutils import Matrix, Vector

# Optional per-master export overrides live next to the master as <name>.assetsources.json:
#   { "*": { "fbx": { "apply_unit_scale": false } }, "PlayerArm2.fbx": { "fbx": { ... } } }
# Keys are Unity target file names (case-insensitive) or "*"; "fbx" holds bpy.ops.export_scene.fbx keyword arguments.
# A master holding more than that file (a kit, a rig with many clips) also says what to publish; see _export_recipe.
OPTIONS_SUFFIX = ".assetsources.json"
_RESERVED_FBX = {"filepath", "use_selection", "check_existing"}
_RECIPE_KEYS = ("objects", "mesh", "rename", "origin", "empties", "actions", "nla", "own_meshes", "sort_faces", "no_materials")
_TRANSFORM_PROPS = ("rotation_mode", "location", "rotation_euler", "rotation_quaternion", "rotation_axis_angle", "scale")


def _snapshot(target):
    values = {}
    for name in _TRANSFORM_PROPS:
        value = getattr(target, name)
        values[name] = value if isinstance(value, str) else tuple(value)
    return values


def _apply(target, values):
    for name in _TRANSFORM_PROPS:
        setattr(target, name, values[name])


def capture_pose_state():
    """Everything an animation re-evaluation (a frame change) would overwrite: object and pose-bone transforms, shape
    keys and the assigned action. Exporting changes the frame, so a manual, un-keyed pose must be put back afterwards."""
    state = []
    for obj in bpy.data.objects:
        entry = dict(obj=obj, transform=_snapshot(obj), bones=[], keys=[], action=None)
        if obj.pose:
            entry["bones"] = [(bone, _snapshot(bone)) for bone in obj.pose.bones]
        shape_keys = getattr(obj.data, "shape_keys", None) if obj.data else None
        if shape_keys:
            entry["keys"] = [(block, block.value) for block in shape_keys.key_blocks]
        animation = obj.animation_data
        if animation:
            entry["action"] = (animation.action, getattr(animation, "action_slot", None))
        state.append(entry)
    return state


def restore_pose_state(state):
    for entry in state:
        obj = entry["obj"]
        animation = obj.animation_data
        if animation and entry["action"] is not None and animation.action != entry["action"][0]:
            animation.action = entry["action"][0]
            if entry["action"][1] is not None and hasattr(animation, "action_slot"):
                animation.action_slot = entry["action"][1]
        _apply(obj, entry["transform"])
        for bone, values in entry["bones"]:
            _apply(bone, values)
        for block, value in entry["keys"]:
            block.value = value


def _sidecar(job):
    """The merged sidecar entry ("*" then the target's own) of a job. A "refuse" entry (the reason) marks a target this
    master must never overwrite, because it cannot reproduce it."""
    if "settings" in job:
        return job["settings"]
    path = os.path.splitext(job["source"])[0] + OPTIONS_SUFFIX if job.get("source") else ""
    if not path or not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8-sig") as stream:
        data = json.load(stream)
    merged = {}
    target = os.path.basename(job["target"]).casefold()
    for key, section in sorted(data.items(), key=lambda item: item[0] != "*"):
        if key == "*" or key.casefold() == target:
            if section.get("refuse"):
                raise ValueError("Not exported: " + section["refuse"])
            merged.update({name: value for name, value in section.items() if name != "fbx"})
            merged["fbx"] = dict(merged.get("fbx", {}), **section.get("fbx", {}))
    return merged


def export_options(job):
    """The FBX keyword overrides a master's sidecar file declares for this job's Unity target."""
    options = {name: value for name, value in _sidecar(job).get("fbx", {}).items() if name not in _RESERVED_FBX}
    if "object_types" in options:
        options["object_types"] = set(options["object_types"])
    return options


def _export_recipe(job, recipe):
    """Publish exactly what the sidecar names, with Blender's own FBX defaults plus its "fbx" arguments. This edits the
    loaded file, so it only ever runs in a throwaway background copy (_isolate).
    "actions": publish only these actions (the first one is assigned to the rig); [] publishes the rest pose
    "empties": create these empties (a clip file's anchor node)
    "mesh": publish this mesh datablock at the origin, as a new object of the same name
    "objects": publish these objects (default: every object of an exported type)
    "rename": {object: published name}
    "origin": move the published root objects to the world origin, unrotated
    "nla": give each action its own NLA strip, so a take is named after the action alone
    "own_meshes": give these objects their own mesh, named after the object (Unity's mesh sub-asset)
    "sort_faces": material names; faces are ordered like this list, which is the order of Unity's submeshes
    "no_materials": publish the meshes without material slots (the Unity file has none)"""
    scene = bpy.context.scene
    options = export_options(job)
    actions = recipe.get("actions")
    if actions == []:  # a model without clips: publish the rest pose, whatever the master is posed or animating
        for rig in [obj for obj in scene.objects if obj.type == "ARMATURE"]:
            rig.animation_data_clear()
            for bone in rig.pose.bones:
                bone.matrix_basis.identity()
    elif actions:
        missing = sorted(set(actions) - {action.name for action in bpy.data.actions})
        if missing:
            raise ValueError("The master no longer has these actions: " + ", ".join(missing))
        for action in list(bpy.data.actions):
            if action.name not in actions:
                bpy.data.actions.remove(action)
        action = bpy.data.actions[actions[0]]
        for rig in [obj for obj in scene.objects if obj.type == "ARMATURE"]:
            animation = rig.animation_data or rig.animation_data_create()
            animation.action = action
            if getattr(animation, "action_slot", None) is None and len(action.slots):
                animation.action_slot = action.slots[0]
        scene.frame_start, scene.frame_end = 0, int(action.frame_range[1])
        if recipe.get("nla"):
            for rig in [obj for obj in scene.objects if obj.type == "ARMATURE"]:
                rig.animation_data.action = None
                for name in actions:
                    start = int(bpy.data.actions[name].frame_range[0])
                    strip = rig.animation_data.nla_tracks.new().strips.new(name, start, bpy.data.actions[name])
                    strip.name = name
    for name in recipe.get("empties", []):
        if name not in scene.objects:
            scene.collection.objects.link(bpy.data.objects.new(name, None))
    if recipe.get("mesh"):
        mesh = bpy.data.meshes.get(recipe["mesh"])
        if mesh is None:
            raise ValueError("The master no longer has the mesh " + recipe["mesh"])
        for index, obj in enumerate(bpy.data.objects):
            if obj.name == recipe["mesh"]:
                obj.name = "__other_" + str(index)
        chosen = [bpy.data.objects.new(recipe["mesh"], mesh)]
        scene.collection.objects.link(chosen[0])
    elif recipe.get("objects"):
        missing = sorted(name for name in recipe["objects"] if name not in scene.objects)
        if missing:
            raise ValueError("The master no longer has these objects: " + ", ".join(missing))
        chosen = [scene.objects[name] for name in recipe["objects"]]
    else:
        types = options.get("object_types", {"MESH", "ARMATURE", "EMPTY"})
        chosen = [obj for obj in scene.objects if obj.type in types]
    bpy.context.view_layer.update()
    for obj in chosen:
        if obj.name not in bpy.context.view_layer.objects:
            scene.collection.objects.link(obj)
    if recipe.get("origin"):
        for obj in [obj for obj in chosen if obj.parent not in chosen]:
            scale = obj.matrix_world.to_scale()
            obj.parent = None
            obj.matrix_world = Matrix.LocRotScale(None, None, scale)
    for old, new in recipe.get("rename", {}).items():
        obj = scene.objects[old]
        for index, other in enumerate(list(bpy.data.objects) + list(bpy.data.meshes)):
            if other.name == new and other not in (obj, obj.data):
                other.name = "__other_" + str(index)
        obj.name = new
        if obj.type == "MESH":
            obj.data.name = new
    for name in recipe.get("own_meshes", []):
        obj = scene.objects[name]
        obj.data = obj.data.copy()
        for index, other in enumerate(bpy.data.meshes):
            if other.name == name and other != obj.data:
                other.name = "__other_" + str(index)
        obj.data.name = name
    if recipe.get("sort_faces"):
        order = recipe["sort_faces"]
        for obj in [obj for obj in chosen if obj.type == "MESH"]:
            mesh = bmesh.new()
            mesh.from_mesh(obj.data)
            names = [material.name if material else "" for material in obj.data.materials]
            mesh.faces.sort(key=lambda face: order.index(names[face.material_index]) if names[face.material_index] in order else len(order))
            mesh.faces.index_update()
            mesh.to_mesh(obj.data)
            mesh.free()
    if recipe.get("no_materials"):
        for obj in [obj for obj in chosen if obj.type == "MESH"]:
            obj.data.materials.clear()
    bpy.context.view_layer.update()
    bpy.ops.object.select_all(action="DESELECT")
    for obj in chosen:
        obj.hide_viewport = False
        obj.hide_select = False
        obj.hide_set(False)
        obj.select_set(True)
    bpy.context.view_layer.objects.active = chosen[0]
    bpy.ops.export_scene.fbx(filepath=job["output"], use_selection=True, **options)


def _isolate(job):
    """Run a recipe export in a background Blender on the saved master, leaving the artist's session untouched."""
    handle, config = tempfile.mkstemp(suffix=".json")
    os.close(handle)
    try:
        with open(config, "w", encoding="utf-8") as stream:
            json.dump(dict(job, isolated=True), stream)
        if os.path.exists(job["output"]):
            os.remove(job["output"])
        run = subprocess.run([bpy.app.binary_path, "--background", "--factory-startup", job["source"],
                              "--python-exit-code", "1", "--python", __file__, "--", config],
                             capture_output=True, text=True, errors="replace", timeout=600)
        if run.returncode or not os.path.exists(job["output"]):
            lines = [line for line in (run.stderr + run.stdout).splitlines() if "Error" in line and "script failed" not in line]
            raise ValueError(lines[-1] if lines else "The background export failed")
    finally:
        os.remove(config)


def pack_members(job, scene=None):
    """Objects of a source pack (many Unity assets in one master) that carry this job's asset in `source_asset`."""
    return [obj for obj in (scene or bpy.context.scene).objects
            if obj.type == "MESH" and job.get("assetPath") and obj.get("source_asset") == job["assetPath"]]


def _pack_centre():
    """The whole-layout shift a pack applied after each member's `layout_offset`; the median survives moved members."""
    shifts = [Matrix([obj["export_matrix"][i:i + 4] for i in range(0, 16, 4)]).translation
              + Vector(obj["layout_offset"]) - obj.matrix_world.translation
              for obj in bpy.data.objects if "export_matrix" in obj and "layout_offset" in obj]
    return Vector(tuple(statistics.median(shift[axis] for shift in shifts) for axis in range(3)))


def _fbx_target(path):
    """Axis/unit options and per-node material names of the Unity file being replaced. Writing other axes would rotate
    or rescale it, and a pack's recorded material names carry Blender's .001 suffixes, which break Unity remaps."""
    from io_scene_fbx import parse_fbx
    settings, names, materials = {}, {}, {}
    elements = {item.id: item for item in parse_fbx.parse(path)[0].elems}
    for block in elements[b"GlobalSettings"].elems:
        if block.id in (b"Properties70", b"Properties"):
            settings = {entry.props[0].decode(errors="replace"): entry.props[4]
                        for entry in block.elems if len(entry.props) > 4}
    for item in elements[b"Objects"].elems:
        if item.id in (b"Model", b"Material"):
            names[item.props[0]] = (item.id, item.props[1].split(b"\x00")[0].decode(errors="replace"))
            if item.id == b"Model":
                materials[names[item.props[0]][1]] = []
    for link in elements[b"Connections"].elems:
        child, parent = names.get(link.props[1]), names.get(link.props[2])
        if child and parent and child[0] == b"Material" and parent[0] == b"Model":
            materials[parent[1]].append(child[1])
    axes = {0: "X", 1: "Y", 2: "Z"}
    up = axes.get(settings.get("UpAxis", 1), "Y")
    front = axes.get(settings.get("FrontAxis", 2), "Z")
    centimetres = abs(float(settings.get("UnitScaleFactor", 100.0)) - 100.0) < 1e-3
    # Blender's axis_forward is the opposite of the FrontAxisSign it writes.
    options = dict(axis_up=("-" if settings.get("UpAxisSign", 1) < 0 else "") + up,
                   axis_forward=("-" if settings.get("FrontAxisSign", 1) > 0 else "") + front,
                   apply_unit_scale=centimetres,
                   apply_scale_options="FBX_SCALE_ALL" if centimetres else "FBX_SCALE_NONE")
    return options, materials


def _pack_world(obj, centre):
    """The object's matrix with the pack layout undone, keeping whatever the artist changed since."""
    if "layout_offset" not in obj:
        return Matrix.Translation(centre) @ obj.matrix_world
    shift = Vector(obj["layout_offset"]) - centre
    world = Matrix.Translation(-shift) @ obj.matrix_world
    original = Matrix([obj["export_matrix"][i:i + 4] for i in range(0, 16, 4)]).translation
    # Some parented members were laid out with the shift applied twice (once through the parent).
    if obj.parent and (world.translation - original - shift).length < 1e-3:
        world = Matrix.Translation(-shift) @ world
    return world


def _export_pack(job, members):
    """Write one asset out of a pack: copies get their original names, placement, UVs and material slots back.
    The pack's own objects are only renamed for the duration (export() restores the names)."""
    if os.path.splitext(job["output"])[1].lower() != ".fbx":
        raise ValueError("Source packs export FBX targets only")
    if any(obj.find_armature() for obj in members):
        raise ValueError("A rigged mesh in a source pack needs its own animation master")
    missing = {name for name in job["meshes"] if not name.startswith("UCX_")} - {obj.get("source_mesh") for obj in members}
    if missing:
        raise ValueError("The source pack no longer holds every mesh of this asset: " + ", ".join(sorted(missing)))
    sources = list(members)
    for obj in members:
        parent = obj.parent
        while parent and parent not in sources:
            sources.append(parent)
            parent = parent.parent
    sources.sort(key=lambda obj: len(_ancestors(obj)))
    centre = _pack_centre()
    worlds = {obj: _pack_world(obj, centre) for obj in sources}
    convention, target_materials = _fbx_target(job["target"])
    names = {obj: (obj.get("source_object", obj.name), obj.get("source_mesh")) for obj in sources}
    kept = [names[obj][0] for obj in sources]
    if len(kept) != len(set(kept)):
        raise ValueError("Two pack objects claim the same Unity node (a separated mesh?); join them before saving")
    dropped = set(target_materials) - set(kept)
    # Packs never stored collision hulls: they are carried over unchanged from the file being replaced.
    hulls = sorted(name for name in dropped if name.startswith("UCX_"))
    dropped -= set(hulls)
    if dropped:
        raise ValueError("Not exported, the source pack lacks these nodes of the Unity file: " + ", ".join(sorted(dropped)))
    wanted = {name for pair in names.values() for name in pair if name}
    for index, block in enumerate(list(bpy.data.objects) + list(bpy.data.meshes)):
        if block.name in wanted:
            block.name = "__pack_" + str(index)

    copies, materials, renamed, carried = {}, [], [], []
    try:
        carried = _carry_over(job["target"], hulls)
        for obj in sources:
            copy = obj.copy()
            if obj.type == "MESH":
                copy.data = obj.data.copy()
                copy.data.name = names[obj][1] or names[obj][0]
                atlas = copy.data.uv_layers.get("AtlasUV")
                if atlas:
                    copy.data.uv_layers.remove(atlas)
                index = copy.data.attributes.get("source_material_index")
                if index:
                    slots = target_materials.get(names[obj][0])
                    if slots is None:
                        slots = json.loads(obj.get("source_material_names", "[]"))
                    indices = [value.value for value in index.data]
                    # Unity merges faces of one material into one submesh, so a repeated slot name is one slot.
                    unique = list(dict.fromkeys(slots))
                    indices = [unique.index(slots[value]) if value < len(slots) else value for value in indices]
                    slots = unique
                    copy.data.materials.clear()
                    for slot in range(max(len(slots), max(indices, default=0) + 1) if slots else 0):
                        name = slots[slot] if slot < len(slots) else "Material_" + str(slot)
                        existing = bpy.data.materials.get(name)
                        if existing not in materials:
                            if existing:
                                renamed.append((existing, name))
                                existing.name = "__pack_material"
                            existing = bpy.data.materials.new(name)
                            materials.append(existing)
                        copy.data.materials.append(existing)
                    copy.data.polygons.foreach_set("material_index", indices)
            bpy.context.scene.collection.objects.link(copy)
            copy.name = names[obj][0]
            copy.parent = copies.get(obj.parent)
            copy.matrix_parent_inverse.identity()
            copy.matrix_world = worlds[obj]
            bpy.context.view_layer.update()
            copies[obj] = copy
        bpy.ops.object.select_all(action="DESELECT")
        for hull, parent in carried:
            world = hull.matrix_world.copy()
            hull.parent = next((copy for copy in copies.values() if copy.name == parent), None)
            hull.matrix_parent_inverse.identity()
            hull.matrix_world = world
        for copy in list(copies.values()) + [hull for hull, _ in carried]:
            copy.hide_set(False)
            copy.select_set(True)
        options = dict(object_types={"MESH", "EMPTY"}, mesh_smooth_type="EDGE", add_leaf_bones=False,
                       path_mode="STRIP", bake_space_transform=False, bake_anim=False, **convention)
        options.update(export_options(job))
        bpy.ops.export_scene.fbx(filepath=job["output"], use_selection=True, **options)
    finally:
        for copy in list(copies.values()) + [hull for hull, _ in carried]:
            data = copy.data
            bpy.data.objects.remove(copy)
            if data and not data.users:
                bpy.data.meshes.remove(data)
        for material in materials:
            bpy.data.materials.remove(material)
        for material, name in renamed:
            material.name = name


def _carry_over(path, names):
    """Import the named nodes of an existing FBX into the scene; returns (object, parent name) pairs."""
    if not names:
        return []
    before = set(bpy.data.objects)
    bpy.ops.import_scene.fbx(filepath=path, use_anim=False)
    added = [obj for obj in bpy.data.objects if obj not in before]
    wanted = [(obj, obj.parent.name if obj.parent else None, obj.matrix_world.copy()) for obj in added if obj.name in names]
    for obj, _, world in wanted:
        obj.parent = None
        obj.matrix_world = world
    for obj in added:
        if all(obj != kept for kept, _, _ in wanted):
            bpy.data.objects.remove(obj)
    return [(obj, parent) for obj, parent, _ in wanted]


def _ancestors(obj):
    return [] if not obj.parent else [obj.parent] + _ancestors(obj.parent)


def _export_mirror(job):
    """A master that holds exactly one Unity FBX (scene property `unity_mirror`): write the whole scene back with that
    file's axes and units, so anything added to the scene is published too. Each NLA strip is one take, by its name."""
    objects = list(bpy.context.view_layer.objects)
    bpy.ops.object.select_all(action="DESELECT")
    for obj in objects:
        obj.hide_viewport = False
        obj.hide_select = False
        obj.hide_set(False)
        obj.select_set(True)
    convention, _ = _fbx_target(job["target"])
    animated = any(obj.animation_data for obj in objects)
    options = dict(object_types={"MESH", "ARMATURE", "EMPTY", "LIGHT", "CAMERA"}, add_leaf_bones=False,
                   mesh_smooth_type="EDGE", path_mode="STRIP", bake_space_transform=False, bake_anim=animated,
                   bake_anim_use_nla_strips=True, bake_anim_use_all_actions=False, **convention)
    # Simplifying drops a pose held for a whole take (a sitting hip height snaps back to the default).
    options["bake_anim_simplify_factor"] = 0.0
    options.update(export_options(job))
    bpy.ops.export_scene.fbx(filepath=job["output"], use_selection=True, **options)


def mesh_objects(job, scene=None):
    objects = [obj for obj in (scene or bpy.context.scene).objects if obj.type == "MESH"]
    names = set(job["meshes"])
    # A confirmed one-mesh source/target pair remains unambiguous after a rename.
    if len(names) == 1 and len(objects) == 1:
        return objects
    # Unity names a mesh after its FBX node, so an object name wins over another object's datablock name.
    matches = {name: [obj for obj in objects if obj.name == name] or [obj for obj in objects if obj.data.name == name]
               for name in names}
    missing = sorted(name for name, found in matches.items() if not found)
    if not names or missing:
        raise ValueError("Linked export mesh names do not uniquely identify this master's objects: " + ", ".join(missing))
    for name, found in matches.items():
        if len(found) != 1:
            raise ValueError("Ambiguous Blender mesh: " + name)
    return list(dict.fromkeys(found[0] for found in matches.values()))


def export(job):
    active = bpy.context.view_layer.objects.active
    mode = active.mode if active else "OBJECT"
    state = [(obj, obj.name, obj.select_get(), obj.hide_get(), obj.hide_viewport, obj.hide_select)
             for obj in bpy.context.view_layer.objects]
    frame = bpy.context.scene.frame_current
    subframe = bpy.context.scene.frame_subframe
    mesh_names = [(mesh, mesh.name) for mesh in bpy.data.meshes]
    pose_state = capture_pose_state()
    # A mesh in an excluded collection cannot be selected; show it to the view layer for this export only.
    excluded = [obj for obj in bpy.context.scene.objects if obj.name not in bpy.context.view_layer.objects]
    for obj in excluded:
        bpy.context.scene.collection.objects.link(obj)
    try:
        _export(job)
    finally:
        for obj in excluded:
            bpy.context.scene.collection.objects.unlink(obj)
        for mesh, name in mesh_names:
            mesh.name = name
        if bpy.context.object and bpy.context.object.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        for obj, name, selected, hidden, viewport, locked in state:
            obj.name = name
            obj.hide_viewport = viewport
            obj.hide_select = locked
            obj.hide_set(hidden)
            obj.select_set(selected)
        bpy.context.view_layer.objects.active = active
        bpy.context.scene.frame_set(frame, subframe=subframe)
        # The frame change re-evaluated every action; put back what the artist had posed but not keyed.
        restore_pose_state(pose_state)
        bpy.context.view_layer.update()
        if active and mode != "OBJECT":
            bpy.ops.object.mode_set(mode=mode)


def _export(job):
    output = job["output"]
    extension = os.path.splitext(output)[1].lower()
    if extension in {".png", ".tga", ".jpg", ".jpeg", ".tif", ".tiff", ".exr"}:
        name = os.path.basename(job["target"]).casefold()
        images = [image for image in bpy.data.images if image.name.casefold() == name
                  or os.path.basename(bpy.path.abspath(image.filepath)).casefold() == name]
        if len(images) != 1:
            raise ValueError("Expected one embedded image matching " + name + "; found " + str(len(images)))
        image = images[0].copy()
        try:
            image.filepath_raw = output
            image.file_format = {".png": "PNG", ".tga": "TARGA", ".jpg": "JPEG", ".jpeg": "JPEG",
                                 ".tif": "TIFF", ".tiff": "TIFF", ".exr": "OPEN_EXR"}[extension]
            image.save()
        finally:
            bpy.data.images.remove(image)
        return

    settings = _sidecar(job)  # raises for a refused target before anything is selected or written
    if extension == ".fbx" and any(key in settings for key in _RECIPE_KEYS):
        _isolate(job)
        return
    if bpy.context.object and bpy.context.object.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    if extension == ".fbx" and bpy.context.scene.get("unity_mirror"):
        _export_mirror(job)
        return
    members = pack_members(job)
    if members:
        _export_pack(job, members)
        return
    names = set(job["meshes"])
    # An animation-only FBX has no mesh to identify it by: publish the master's single rig.
    rigs = [] if names else [obj for obj in bpy.context.view_layer.objects if obj.type == "ARMATURE"]
    meshes = rigs if len(rigs) == 1 else mesh_objects(job)
    bpy.ops.object.select_all(action="DESELECT")
    for obj in meshes:
        obj.hide_viewport = False
        obj.hide_select = False
        obj.hide_set(False)
        obj.select_set(True)
        for modifier in obj.modifiers:
            if modifier.type == "ARMATURE" and modifier.object:
                modifier.object.hide_set(False)
                modifier.object.select_set(True)
        parent = obj.parent
        while parent:
            parent.hide_set(False)
            parent.select_set(True)
            parent = parent.parent
    # Empties parented to an exported rig (a bone-attached contact or socket marker) travel with it; Unity finds them by name.
    for armature in [obj for obj in bpy.context.selected_objects if obj.type == "ARMATURE"]:
        for child in armature.children_recursive:
            if child.type == "EMPTY":
                child.hide_viewport = False
                child.hide_select = False
                child.hide_set(False)
                child.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    if len(names) == 1 and len(meshes) == 1:
        # Retain Unity's mesh subasset identity without renaming the editable master.
        name = next(iter(names))
        meshes[0].name = name
        if bpy.data.meshes.get(name) is None:
            meshes[0].data.name = name
        if meshes[0].name != name:  # Unity names the mesh after the node, so the object name is what must match.
            raise ValueError("Unity mesh name is already used by another Blender object")
    if extension == ".fbx":
        animated = any(obj.type == "ARMATURE" or obj.animation_data for obj in bpy.context.selected_objects)
        options = dict(object_types={"MESH", "ARMATURE", "EMPTY"}, add_leaf_bones=False, axis_forward="-Z", axis_up="Y",
                       path_mode="STRIP", bake_space_transform=not animated, apply_scale_options="FBX_SCALE_UNITS", bake_anim=animated)
        overrides = export_options(job)
        # "Apply Unit" scaling wins over apply_unit_scale=False, so asking for metre units must drop it too.
        if overrides.get("apply_unit_scale") is False:
            options["apply_scale_options"] = "FBX_SCALE_NONE"
        options.update(overrides)
        bpy.ops.export_scene.fbx(filepath=output, use_selection=True, **options)
    elif extension == ".obj":
        bpy.ops.wm.obj_export(filepath=output, export_selected_objects=True, export_materials=False)
    elif extension in {".glb", ".gltf"}:
        if extension == ".gltf":
            raise ValueError("Multi-file glTF needs an explicit export recipe; use a linked GLB instead.")
        bpy.ops.export_scene.gltf(filepath=output, export_format="GLB", use_selection=True)
    else:
        raise ValueError("Unsupported Blender output: " + extension)


if __name__ == "__main__":
    with open(sys.argv[sys.argv.index("--") + 1], encoding="utf-8-sig") as config:
        data = json.load(config)
    if "jobs" in data:
        for job in data["jobs"]:
            try:
                if os.path.splitext(job["source"])[1].lower() == os.path.splitext(job["target"])[1].lower():
                    import shutil
                    shutil.copyfile(job["source"], job["output"])
                else:
                    export(job)
            except Exception as error:
                with open(job["output"] + ".error", "w", encoding="utf-8-sig") as diagnostic:
                    diagnostic.write(str(error))
    elif data.get("isolated"):
        _export_recipe(data, _sidecar(data))
    else:
        export(data)
