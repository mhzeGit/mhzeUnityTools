"""Run with blender --background --factory-startup --python this_file -- <external-work-folder>."""
import hashlib
import json
import math
import os
from pathlib import Path
import runpy
import shutil
import struct
import sys

import bmesh
import bpy
from mathutils import Vector


def unit_scale_factor(fbx):
    """Reads GlobalSettings UnitScaleFactor from a binary FBX (1.0 = metres as authored, 100.0 = the centimetre default)."""
    data = fbx.read_bytes()
    index = data.find(b"UnitScaleFactor")
    return struct.unpack("<d", data[data.find(b"D", index + 40) + 1:][:8])[0]


def open_link(live_type, folder, master, job):
    session = folder / "session"
    shutil.rmtree(session, ignore_errors=True)
    session.mkdir()
    config = session / "request.json"
    config.write_text(json.dumps(dict(source=str(master), jobs=[job])), encoding="utf-8")
    (session / "unity.alive").touch()
    live_config = "\\\\?\\" + str(config.resolve()) if os.name == "nt" else str(config)
    link = live_type(live_config)
    link.start()
    return link, session, config


def check_rig(folder, live_type):
    """A keyed rig with a bone-attached empty: saving exports it, keeps the artist's un-keyed pose and honours the sidecar."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.object.armature_add()
    arm = bpy.context.object
    arm.name = "Armature"
    bpy.ops.object.mode_set(mode="EDIT")
    arm.data.edit_bones[0].name = "Bone"
    bpy.ops.object.mode_set(mode="OBJECT")
    bpy.ops.mesh.primitive_cube_add(size=.5, location=(0, 0, 1))
    skin = bpy.context.object
    skin.name = skin.data.name = "Skin"
    skin.parent = arm
    skin.modifiers.new("Armature", "ARMATURE").object = arm
    skin.vertex_groups.new(name="Bone").add(list(range(len(skin.data.vertices))), 1.0, "REPLACE")
    contact = bpy.data.objects.new("Contact", None)
    bpy.context.collection.objects.link(contact)
    contact.parent, contact.parent_type, contact.parent_bone = arm, "BONE", "Bone"
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="POSE")
    bone = arm.pose.bones["Bone"]
    bone.rotation_mode = "XYZ"
    bone.keyframe_insert("rotation_euler", frame=1)
    bone.rotation_euler = (0, 0, math.radians(40))
    bone.keyframe_insert("rotation_euler", frame=10)
    bpy.ops.object.mode_set(mode="OBJECT")
    bpy.context.scene.frame_set(1)

    master, target = folder / "Rig.blend", folder / "Rig.fbx"
    target.write_bytes(b"existing unity asset")
    bpy.ops.wm.save_as_mainfile(filepath=str(master))
    job = dict(source=str(master), target=str(target), assetPath="Assets/Rig.fbx", guid="rig", meshes=["Skin"])
    link, session, config = open_link(live_type, folder, master, job)
    ready = session / "ready.json"

    # Posing a bone by hand is invisible to the bridge and is never reset: no handler runs, nothing exports.
    manual = (math.radians(70), 0.0, 0.0)
    bone.rotation_euler = manual
    bpy.context.view_layer.update()
    link.tick()
    assert not ready.exists(), "Posing exported without a save"
    assert tuple(round(v, 4) for v in bone.rotation_euler) == tuple(round(v, 4) for v in manual)

    # Saving exports, and the un-keyed pose is still there afterwards even though the action is active on frame 1.
    bpy.ops.wm.save_as_mainfile(filepath=str(master))
    link.tick()
    frame = json.loads(ready.read_text())["results"][0]
    assert not frame.get("error"), frame
    assert tuple(round(v, 4) for v in bone.rotation_euler) == tuple(round(v, 4) for v in manual), "Export reset the un-keyed pose"
    assert arm.animation_data.action is not None and bpy.context.scene.frame_current == 1
    default_output = Path(frame["output"])
    assert unit_scale_factor(default_output) == 100.0
    ready.unlink()

    # The bone-attached empty is exported, and a sidecar can ask for metre units.
    (folder / "Rig.assetsources.json").write_text(json.dumps({"rig.fbx": {"fbx": {"apply_unit_scale": False}}}), encoding="utf-8")
    link.save_requested = True
    link.tick()
    frame = json.loads(ready.read_text())["results"][0]
    assert not frame.get("error"), frame
    assert unit_scale_factor(Path(frame["output"])) == 1.0, "The sidecar export options were ignored"
    exported = Path(frame["output"]).read_bytes()
    assert b"Contact" in exported, "The bone-attached empty was not exported"
    assert tuple(round(v, 4) for v in bone.rotation_euler) == tuple(round(v, 4) for v in manual)
    ready.unlink()
    config.unlink()
    assert link.tick() is None and not session.exists()
    assert link.saved not in bpy.app.handlers.save_post


def check_pack(folder, export):
    """A pack member (renamed, moved apart, atlas UVs and material) exports as its original Unity asset."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_cube_add(location=(1, 2, 3))
    cube = bpy.context.object
    cube.name = cube.data.name = "Crate"
    cube.data.materials.append(bpy.data.materials.new("Wood"))
    target, output = folder / "Crate.fbx", folder / "Crate-from-pack.fbx"
    job = dict(source=str(folder / "Pack.blend"), assetPath="Assets/Crate.fbx", target=str(target), meshes=["Crate"])
    bpy.ops.mesh.primitive_cube_add(size=3, location=(1, 2, 3))
    hull = bpy.context.object
    hull.name = hull.data.name = "UCX_Crate_00"
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.export_scene.fbx(filepath=str(target))
    bpy.data.objects.remove(hull)
    bpy.context.view_layer.update()
    cube["source_asset"], cube["source_object"], cube["source_mesh"] = job["assetPath"], "Crate", "Crate"
    cube["export_matrix"] = [value for row in cube.matrix_world for value in row]
    cube["layout_offset"] = [10, 0, 0]
    cube["source_material_names"] = json.dumps(["Wood.001"])
    cube.data.attributes.new("source_material_index", "INT", "FACE")
    cube.location.x += 10
    cube.name = "a00_p000"
    cube.data.materials[0] = bpy.data.materials.new("Pack_Atlas")
    cube.data.uv_layers.new(name="AtlasUV")
    bpy.context.view_layer.update()
    export(dict(job, output=str(output)))
    assert (cube.name, cube.location.x, len(bpy.data.objects)) == ("a00_p000", 11, 1), "The pack was left changed"

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.fbx(filepath=str(output))
    assert sorted(o.name for o in bpy.context.scene.objects) == ["Crate", "UCX_Crate_00"], "The collision hull was lost"
    result = bpy.context.scene.objects["Crate"]
    assert result.name == "Crate" and (result.matrix_world.translation - Vector((1, 2, 3))).length < 1e-4, result
    assert [material.name for material in result.data.materials] == ["Wood"], "Material names must match the Unity file"
    assert "AtlasUV" not in result.data.uv_layers


def check_mirror(folder, export):
    """A mirror master writes its whole FBX back: parented and added objects, take names, no setup in the master."""
    make = runpy.run_path(str(Path(__file__).with_name("make_mirror.py")))["build"]
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_cube_add(location=(1, 0, 0))
    body = bpy.context.object
    body.name = body.data.name = "Body"
    bpy.ops.mesh.primitive_cube_add(size=.2, location=(1, 0, 2))
    lid = bpy.context.object
    lid.name = lid.data.name = "Lid"
    lid.parent = body
    lid.keyframe_insert("location", frame=1)
    lid.location.z += 1
    lid.keyframe_insert("location", frame=10)
    target, master, output = folder / "Box.fbx", folder / "Box-mirror.blend", folder / "Box-from-mirror.fbx"
    master.unlink(missing_ok=True)
    bpy.ops.export_scene.fbx(filepath=str(target), bake_anim_use_all_actions=False, bake_anim_use_nla_strips=False)
    make(str(target), str(master))
    bpy.ops.wm.open_mainfile(filepath=str(master))
    export(dict(source=str(master), assetPath="Assets/Box.fbx", target=str(target), output=str(output), meshes=["Body", "Lid"]))
    take_names = runpy.run_path(str(Path(__file__).with_name("make_mirror.py")))["take_names"]
    assert take_names(str(output)) == take_names(str(target)), (take_names(str(output)), take_names(str(target)))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.fbx(filepath=str(output), use_anim=False)
    objects = bpy.context.scene.objects
    assert sorted(o.name for o in objects) == ["Body", "Lid"] and objects["Lid"].parent == objects["Body"]


def check_recipe(folder, export):
    """A master holding more than one file: the sidecar says what to publish, and the saved master stays as it was."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    for name, x in (("Kit_Door", 3), ("Kit_Wall", 6)):
        bpy.ops.mesh.primitive_cube_add(location=(x, 0, 0))
        bpy.context.object.name = bpy.context.object.data.name = name
    master, output = folder / "Kit.blend", folder / "Door.fbx"
    bpy.ops.wm.save_as_mainfile(filepath=str(master))
    saved = hashlib.sha256(master.read_bytes()).hexdigest()
    recipe = {"door.fbx": {"objects": ["Kit_Door"], "rename": {"Kit_Door": "Door"}, "origin": True}}
    master.with_suffix(".assetsources.json").write_text(json.dumps(recipe), encoding="utf-8")
    export(dict(source=str(master), assetPath="Assets/Door.fbx", target=str(output), output=str(output), meshes=["Door"]))
    assert bpy.data.objects["Kit_Door"].location.x == 3 and hashlib.sha256(master.read_bytes()).hexdigest() == saved
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.fbx(filepath=str(output))
    result, = bpy.context.scene.objects
    assert result.name == "Door" and result.matrix_world.translation.length < 1e-4, result


def check_names(folder, export):
    """An object name beats another object's datablock name; a mesh in an excluded collection still exports."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    hidden = bpy.data.collections.new("Hidden")
    bpy.context.scene.collection.children.link(hidden)
    for name, data, collection in (("Cube.001", "A", hidden), ("Other", "Cube.001", bpy.context.scene.collection)):
        collection.objects.link(bpy.data.objects.new(name, bpy.data.meshes.new(data)))
    bpy.data.objects["Cube.001"].data.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    bpy.context.view_layer.layer_collection.children["Hidden"].exclude = True
    output = folder / "Named.fbx"
    export(dict(assetPath="Assets/Named.fbx", target=str(output), output=str(output), meshes=["Cube.001"]))
    assert "Cube.001" not in bpy.context.view_layer.objects and not bpy.context.scene.collection.objects.get("Cube.001")
    assert b"Other" not in output.read_bytes()
    master = folder / "Refused.blend"
    master.with_suffix(".assetsources.json").write_text(json.dumps({"refused.fbx": {"refuse": "two nodes share a name"}}), encoding="utf-8")
    refused = folder / "Refused.fbx"
    refused.unlink(missing_ok=True)
    try:
        export(dict(source=str(master), assetPath="Assets/Refused.fbx", target=str(refused), output=str(refused), meshes=["Cube.001"]))
        raise AssertionError("A refused target was exported")
    except ValueError:
        pass
    assert not refused.exists()


def main(folder):
    folder.mkdir(parents=True, exist_ok=True)
    exporter = Path(__file__).parents[1] / "Exporters~"
    export = runpy.run_path(str(exporter / "blender_export.py"))["export"]
    live_type = runpy.run_path(str(exporter / "blender_live.py"))["LiveLink"]
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.object
    cube.name = cube.data.name = "LiveCube"
    for vertex in cube.data.vertices:
        vertex.co.y *= 2
        vertex.co.z *= 3
    master, target = folder / "LiveCube.blend", folder / "LiveCube.fbx"
    bpy.ops.wm.save_as_mainfile(filepath=str(master))
    master_hash = hashlib.sha256(master.read_bytes()).hexdigest()
    job = dict(source=str(master), target=str(target), assetPath="Assets/LiveCube.fbx", guid="cube", meshes=["LiveCube"])
    export(dict(job, output=str(target)))
    baseline = target.read_bytes()
    link, session, config = open_link(live_type, folder, master, job)
    ready = session / "ready.json"
    link.tick()
    assert not ready.exists(), "Opening must not publish unchanged files"

    # Editing never touches the bridge: it listens to saves only, so no handler can slow down editing or posing.
    for handlers in (bpy.app.handlers.depsgraph_update_post, bpy.app.handlers.undo_post, bpy.app.handlers.redo_post):
        assert not any(getattr(callback, "__self__", None) is link for callback in handlers), "The bridge listens to edits"
    cube.location.x = 2
    bpy.context.view_layer.update()
    link.tick()
    assert not ready.exists(), "An edit exported without a save"

    # A save exports the edit and stages it: Blender never replaces Unity's file itself.
    bpy.ops.wm.save_as_mainfile(filepath=str(master))
    master_hash = hashlib.sha256(master.read_bytes()).hexdigest()
    assert link.save_requested, "A successful save did not reach the bridge"
    link.tick()
    frame = json.loads(ready.read_text())["results"][0]
    assert not frame.get("error"), frame
    assert Path(frame["output"]).read_bytes() != baseline
    assert target.read_bytes() == baseline, "Blender must stage exports, not replace Unity files itself"
    assert frame["forceImport"], "A save must force a Unity import"
    ready.unlink()
    assert not link.save_requested, "The exporter generated a feedback loop"

    # Edit-mode geometry saved in edit mode exports without leaving edit mode or losing selection.
    bpy.ops.object.mode_set(mode="EDIT")
    mesh = bmesh.from_edit_mesh(cube.data)
    mesh.verts.ensure_lookup_table()
    mesh.verts[0].co.x -= 1
    bmesh.update_edit_mesh(cube.data)
    bpy.ops.wm.save_as_mainfile(filepath=str(master))
    link.tick()
    frame = json.loads(ready.read_text())["results"][0]
    assert not frame.get("error"), frame
    assert cube.mode == "EDIT" and cube.select_get() and bpy.context.view_layer.objects.active == cube
    assert not link.save_requested, "Restoring edit mode generated a feedback loop"
    ready.unlink()

    # A renamed single mesh is still the confirmed source, with the old Unity mesh identity.
    cube.name, cube.data.name = "RenamedObject", "RenamedMesh"
    cube.location.y += 1
    bpy.ops.wm.save_as_mainfile(filepath=str(master))
    link.tick()
    frame = json.loads(ready.read_text())["results"][0]
    assert not frame.get("error"), frame
    assert (cube.name, cube.data.name) == ("RenamedObject", "RenamedMesh")
    renamed_target = folder / "RenamedCube.fbx"
    shutil.copyfile(frame["output"], renamed_target)
    ready.unlink()

    # Every actual save must export all linked meshes, including two unchanged saves.
    for _ in range(2):
        bpy.ops.wm.save_as_mainfile(filepath=str(master))
        master_hash = hashlib.sha256(master.read_bytes()).hexdigest()
        assert link.save_requested, "A successful save did not reach the bridge"
        link.tick()
        frame = json.loads(ready.read_text())["results"][0]
        assert not frame.get("error"), frame
        assert frame["forceImport"], "Unchanged saves must force a Unity import"
        assert cube.mode == "EDIT" and cube.select_get()
        assert (cube.name, cube.data.name) == ("RenamedObject", "RenamedMesh")
        assert hashlib.sha256(master.read_bytes()).hexdigest() == master_hash
        ready.unlink()

    # Failed mapping must leave the target/master intact and restore editing state.
    other = bpy.data.objects.new("OtherObject", cube.data.copy())
    bpy.context.collection.objects.link(other)
    bad = dict(job, meshes=["UnknownMesh"], output=str(folder / "should-not-exist.fbx"))
    try:
        export(bad)
        raise AssertionError("An unknown mesh was exported")
    except ValueError:
        pass
    assert cube.mode == "EDIT" and cube.select_get()
    assert not Path(bad["output"]).exists()
    assert hashlib.sha256(master.read_bytes()).hexdigest() == master_hash, "Live editing saved the master"
    config.unlink()
    assert link.tick() is None and not session.exists()
    assert link.saved not in bpy.app.handlers.save_post
    bpy.ops.object.mode_set(mode="OBJECT")
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete()
    bpy.ops.import_scene.fbx(filepath=str(renamed_target))
    imported = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
    assert len(imported) == 1 and imported[0].data.name == "LiveCube", "Renames changed Unity's mesh identity"

    check_rig(folder, live_type)
    check_pack(folder, export)
    check_mirror(folder, export)
    check_recipe(folder, export)
    check_names(folder, export)
    print("ASSET_SOURCES_BLENDER_TESTS_PASSED")


if __name__ == "__main__":
    main(Path(sys.argv[sys.argv.index("--") + 1]))
