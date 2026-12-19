"""Bake an animation into a new action without changing the original, and export animations as FBX files."""
from contextlib import contextmanager
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import bpy


def _validate(rig, first, last):
    if rig is None or rig.type != 'ARMATURE' or rig.mode == 'EDIT' or not rig.pose.bones:
        raise ValueError("Select an armature with bones in Object or Pose mode")
    if not isinstance(first, int) or not isinstance(last, int) or first < 0 or first >= last:
        raise ValueError("Choose at least two frames starting at frame zero or later")


def _sample(actor, frame, previous, curves):
    for bone in actor.pose.bones:
        # matrix_basis is the input pose. Convert the final IK result back to
        # local channels in the rest axes of this exact armature.
        local = actor.convert_space(pose_bone=bone, matrix=bone.matrix, from_space='POSE', to_space='LOCAL')
        loc, q, scale = local.decompose()
        if not all(math.isfinite(x) for part in (loc, q, scale) for x in part):
            raise ValueError(f"Invalid transform on {bone.name} at frame {frame}")
        if bone.name in previous:
            q.make_compatible(previous[bone.name])
        previous[bone.name] = q
        for path, values in [('location', loc), ('rotation_quaternion', q), ('scale', scale)]:
            curves.setdefault(bone.path_from_id(path), []).append(tuple(values))


def write_action(rig, first, name, curves):
    """Build an unassigned action from {RNA path: [component tuple per frame]}."""
    if not name.strip() or not curves or len({len(track) for track in curves.values()}) != 1:
        raise ValueError("Provide a name and equally sized channel tracks")
    action = bpy.data.actions.new(name)
    try:
        slot = action.slots.new(id_type='OBJECT', name=rig.name)
        strip = action.layers.new('Baked').strips.new(type='KEYFRAME')
        channels = strip.channelbag(slot, ensure=True)
        for path, samples in curves.items():
            for i, values in enumerate(zip(*samples)):
                curve = channels.fcurves.new(path, index=i)
                points = curve.keyframe_points
                points.add(len(values))
                points.foreach_set("co", [v for pair in enumerate(values, first) for v in pair])
                for point in points:
                    point.interpolation = 'LINEAR'
                curve.update()
        # The source rig keeps its current action and IK. Save the new take
        # in the .blend even if the user has not assigned it to a rig yet.
        action.use_fake_user = True
        return action
    except Exception:
        bpy.data.actions.remove(action)
        raise


def bake_action(context, rig, first, last, name):
    """Sample an inclusive interval of evaluated pose bones into a new quaternion action."""
    _validate(rig, first, last)
    if not name.strip():
        raise ValueError("Name the baked action")
    scene = context.scene
    current, sub = scene.frame_current, scene.frame_subframe
    previous, curves = {}, {}
    try:
        for frame in range(first, last + 1):
            scene.frame_set(frame)
            actor = rig.evaluated_get(context.evaluated_depsgraph_get())
            _sample(actor, frame, previous, curves)
    finally:
        scene.frame_set(current, subframe=sub)
    return write_action(rig, first, name.strip(), curves)


def _parts(rig):
    """The objects that belong to the character: those the rig deforms, and those parented to it or to them."""
    parts = [o for o in bpy.data.objects if o is not rig and (o.find_armature() == rig or rig in _ancestors(o))]
    return [o for o in parts if o.type in {'MESH', 'EMPTY', 'CURVE', 'SURFACE', 'META', 'FONT'}]


def _ancestors(obj):
    while obj.parent:
        obj = obj.parent
        yield obj


@contextmanager
def _export_scene(context, rig, takes, body):
    """A throwaway scene with only what the file should hold, so the export holds nothing else.
    takes: (name, action, first, last). One take plays as the armature's action; several become NLA strips, one take each.
    body: also export the character's body and everything it carries."""
    scene = bpy.data.scenes.new('Motion Mender export')
    prior, created = [], []
    try:
        scene.render.fps = context.scene.render.fps
        scene.render.fps_base = context.scene.render.fps_base
        scene.unit_settings.scale_length = context.scene.unit_settings.scale_length
        scene.frame_start, scene.frame_end = min(t[2] for t in takes), max(t[3] for t in takes)
        for name, data in [('Armature', rig.data), ('ClipRoot', None)]:
            # Object names are shared by all scenes. Free the plain names for the export, so the file's
            # paths stay "Armature" even when the scene already has an object called that.
            old = bpy.data.objects.get((name, None))
            if old:
                prior.append((old, name))
                old.name = "MM Reserved " + name
            obj = bpy.data.objects.new(name, data)
            created.append(obj)
            scene.collection.objects.link(obj)
        actor = created[0]
        actor.matrix_world = rig.matrix_world
        if body:
            created += _copy_parts(rig, actor, scene)
        scene.view_layers[0].update()
        for bone in actor.pose.bones:
            bone.rotation_mode = 'QUATERNION'
        anim = actor.animation_data_create()
        if takes[0][0] is None:                 # one animation, as it is
            anim.action = takes[0][1]
            anim.action_slot = takes[0][1].slots[0]
        else:
            for name, action, first, last in takes:
                strip = anim.nla_tracks.new().strips.new(name, first, action)
                strip.action_frame_start, strip.action_frame_end = first, last
        with context.temp_override(scene=scene, view_layer=scene.view_layers[0]):
            scene.frame_set(takes[0][2])
            yield
    finally:
        for obj in created:
            bpy.data.objects.remove(obj, do_unlink=True)
        for obj, name in prior:
            obj.name = name
        bpy.data.scenes.remove(scene)


def _copy_parts(rig, actor, scene):
    """Copies of everything the character carries: its body and every object it moves or holds (hair, clothes, props
    on a hand bone), moved by the export's armature. Materials and textures come along with them."""
    copies = {rig: actor}
    for part in _parts(rig):
        copies[part] = part.copy()
        scene.collection.objects.link(copies[part])
    for part, copy in copies.items():
        if part is rig:
            continue
        if part.parent in copies:
            copy.parent = copies[part.parent]
        copy.matrix_world = part.matrix_world
        for modifier in copy.modifiers:
            if getattr(modifier, 'object', None) is rig:
                modifier.object = actor
        from . import skin_fix              # here: skin_fix reaches this module through the ones it needs
        keys = copy.data.shape_keys if copy.type == 'MESH' else None
        if keys and any(b.name.startswith(skin_fix.PREFIX) for b in keys.key_blocks):
            copy.data = part.data.copy()        # its skin fixes follow the export's skeleton, which plays the takes
            skin_fix.follow(copy, rig, actor)
    return [c for p, c in copies.items() if p is not rig]


def _write(context, rig, takes, filepath, body):
    target = Path(bpy.path.abspath(os.fspath(filepath))).expanduser().absolute()
    if target.suffix.lower() != '.fbx':
        raise ValueError("Choose an FBX filename")
    for name, action, first, last in takes:
        _validate(rig, first, last)
        if not action or len(action.slots) != 1 or first < action.frame_range[0] or last > action.frame_range[1]:
            raise ValueError(f"Bake {name or 'one action'} covering the entire range first")
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as temp:
        path = Path(temp) / 'clip.fbx'
        with _export_scene(context, rig, takes, body):
            status = bpy.ops.export_scene.fbx(
                filepath=str(path), use_selection=False, apply_unit_scale=True,
                apply_scale_options='FBX_SCALE_ALL', add_leaf_bones=False, bake_anim=True,
                bake_anim_use_all_actions=False, bake_anim_use_nla_strips=takes[0][0] is not None,
                bake_anim_force_startend_keying=True, bake_anim_simplify_factor=0.0,
                path_mode='COPY', embed_textures=body,
                object_types={'ARMATURE', 'EMPTY', 'MESH', 'OTHER'} if body else {'ARMATURE', 'EMPTY'})
        if status != {'FINISHED'} or not path.is_file() or not path.stat().st_size:
            raise RuntimeError("Blender did not produce an FBX")
        os.replace(path, target)     # only a complete file ever appears at the target
    return target


def export_clip(context, rig, action, first, last, filepath):
    """One animation, skeleton only: how Motion Mender keeps a character's animations in its work folder."""
    return _write(context, rig, [(None, action, first, last)], filepath, body=False)


def export_character(context, rig, takes, filepath):
    """The whole character for other programs: body, materials, textures, what it holds, and every animation.
    takes: (name, action) pairs; each becomes a take with that name."""
    whole = [(name, action, *(round(t) for t in action.frame_range)) for name, action in takes]
    return _write(context, rig, whole, filepath, body=True)
