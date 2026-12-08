"""Make a one-asset Blender master from a Unity FBX, for an asset that has no editable source.

    blender --background --factory-startup --python make_mirror.py -- <Unity.fbx> <new-master.blend>

The exporter writes the whole scene of such a master back (scene property `unity_mirror`). Never overwrites a file.
Blender cannot hold two nodes with the same name, so such an FBX cannot be mirrored.
"""
import os
import sys

import bpy

TRANSFORMS = {"location": "to_translation", "rotation_euler": "to_euler", "rotation_quaternion": "to_quaternion",
              "scale": "to_scale"}


def load(fbx, anim):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    options = dict(filepath=fbx, ignore_leaf_bones=False, automatic_bone_orientation=False, use_anim=anim)
    try:
        bpy.ops.import_scene.fbx(**options)
    except RuntimeError as error:
        # A known malformed export (a Geometry name without its class): infer the name in this process only.
        if "elem_name_ensure_class" not in str(error) and "elem_split_name_class" not in str(error):
            raise
        from io_scene_fbx import import_fbx
        import_fbx.elem_name_ensure_class = lambda elem, clss=...: elem.props[-2].split(bytes((0, 1)))[0].decode("utf-8", "replace")
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.import_scene.fbx(**options)
    return bpy.context.scene


def take_names(fbx):
    from io_scene_fbx import parse_fbx
    objects = next(item for item in parse_fbx.parse(fbx)[0].elems if item.id == b"Objects").elems
    if not any(item.id == b"AnimationCurveNode" for item in objects):
        return []
    return [item.props[1].split(bytes(1))[0].decode(errors="replace") for item in objects if item.id == b"AnimationStack"]


def curve_bags(action):
    return [bag for layer in action.layers for strip in layer.strips for bag in strip.channelbags]


def build(fbx, out):
    if os.path.exists(out):
        raise ValueError("Refusing to overwrite " + out)
    takes = take_names(fbx)
    pose, rest = {}, {}
    if takes:
        # The file's own default pose; an animated import leaves whatever the last take evaluated to.
        for obj in load(fbx, False).objects:
            rest[obj.name] = obj.matrix_basis.copy()
            if obj.pose:
                pose.update({(obj.name, bone.name): bone.matrix_basis.copy() for bone in obj.pose.bones})
    scene = load(fbx, True)
    # The importer connects a bone that starts at its parent's tip, and a connected bone ignores its location keys.
    for obj in [o for o in scene.objects if o.type == "ARMATURE"]:
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.mode_set(mode="EDIT")
        for bone in obj.data.edit_bones:
            bone.use_connect = False
        bpy.ops.object.mode_set(mode="OBJECT")
    for obj in scene.objects:
        if obj.animation_data:
            obj.animation_data.action = None
    # One NLA strip per take, named exactly like it: Unity's clip import settings find takes by name.
    for action in list(bpy.data.actions):
        take = max((name for name in takes if "|%s|" % name in "|%s|" % action.name), key=len, default=None)
        owner = max((o for o in scene.objects if action.name.startswith(o.name + "|")), key=lambda o: len(o.name), default=None)
        if not take or not owner:
            continue
        # NLA resets an animated channel to the property default between strips (scale 1 on a 0.01 armature), so drop
        # object-transform curves that only repeat the object's own value; the take bakes that value anyway.
        for bag in curve_bags(action):
            for curve in list(bag.fcurves):
                if curve.data_path in TRANSFORMS:
                    value = getattr(rest[owner.name], TRANSFORMS[curve.data_path])()[curve.array_index]
                    if all(abs(point.co[1] - value) < 1e-3 for point in curve.keyframe_points):
                        bag.fcurves.remove(curve)
        # An object whose curves were all constant must not add a second take of the same name.
        if not any(bag.fcurves for bag in curve_bags(action)):
            continue
        data = owner.animation_data or owner.animation_data_create()
        track = data.nla_tracks.new()
        track.name = take
        # The importer puts file time 0 on frame 1, and an exported strip starts at time 0: begin every strip there so
        # a take whose first key is later keeps its timing (Unity trims clips by absolute frame).
        first = min(1, int(action.frame_range[0]))
        strip = track.strips.new(take, first, action)
        strip.action_frame_start = first
        strip.frame_start = first
        strip.frame_end = action.frame_range[1]
        strip.name = take
        strip.extrapolation = "NOTHING"
    if takes:
        # Park before every strip so the objects show, and export, the file's default pose.
        scene.frame_set(-100)
        for obj in scene.objects:
            if obj.name in rest:
                obj.matrix_basis = rest[obj.name]
            if obj.pose:
                for bone in obj.pose.bones:
                    if (obj.name, bone.name) in pose:
                        bone.matrix_basis = pose[(obj.name, bone.name)]
    scene["unity_mirror"] = True
    os.makedirs(os.path.dirname(out), exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=out, compress=True)


if __name__ == "__main__":
    source, master = sys.argv[sys.argv.index("--") + 1:]
    build(os.path.abspath(source), os.path.abspath(master))
