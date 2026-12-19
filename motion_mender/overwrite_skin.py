"""Overwrite for skin fixes when an animation's file holds no body, as game engines often keep it: the body in a model
file, each animation in a skeleton-only file of its own.

A skin fix is shape keys on the body's mesh, keyed on and off by the animation (see skin_fix.py). So:
1. The model file gets the shape keys. They are worked out there, on the model's own body, playing the animation read
   pose by pose from its file, exactly as the Mender window plays it.
2. The animation's file gets a copy of that body, moved by its own skeleton, and the keyed values of its shape keys
   on its own frames. A game engine reads a take's blend-shape values from the mesh they move, and plays them on the
   model's mesh of the same name.
"""
import json
from pathlib import Path

import bpy

from . import check_mesh, fixes, importer, library, paths, skin_fix


def smooths_skin(character, clip):
    file = paths.fix_file(character, clip)
    return file.is_file() and 'smooth_skin' in file.read_text()


def has_body(path):
    importer._load(Path(path))
    return any(o.type == 'MESH' for o in bpy.context.view_layer.objects)


def into_model(model, clips, character):
    """Make the skin fixes of clips ({animation: its file}) on the model file's body and save it. Returns
    {animation: (the smooth_skin calls, {shape key: [(frame in the Mender window, value)]})}."""
    model = Path(model)
    if model.suffix.lower() not in ('.fbx', '.glb', '.gltf'):
        raise ValueError(f'{model.name} holds the body, but Overwrite can put skin fixes only into an FBX or glTF '
                         'model. Export saves the body and its animations with the fix.')
    if not has_body(model):
        raise ValueError(f'{model.name} has no body to put the skin fix on. Export saves the body with the fix.')
    rig = _biggest_rig()
    names = {new: old for old, new in importer.mender_names(rig).items()}
    made, taken = {}, check_mesh.game_bones(rig)       # worked out as the game skins; saved as the file had it
    render = bpy.context.scene.render
    rate = render.fps, render.fps_base
    render.fps, render.fps_base = library.FPS, 1        # timed as the Mender window plays it, where the fix was made
    try:
        for clip, file in clips.items():
            action = library.import_action(bpy.context, rig, Path(file))
            first, last, steps = action['mm_file_frames']
            smooths = fixes.apply_fix(rig, action, character, clip, names).smooths
            skin_fix.build(bpy.context, rig, action, clip, smooths,
                           lambda m: first + (m - 1) * (last - first) / steps)
            made[clip] = (smooths, _keyed(action))
            bpy.data.actions.remove(action)
    finally:
        render.fps, render.fps_base = rate
    check_mesh.put_back(taken)
    for obj in check_mesh.meshes(rig):
        skin_fix.unfollow(obj)                  # the model keeps the shape keys at rest: its takes don't play them
    for name in [k for k in rig.keys() if k.startswith(skin_fix.PREFIX)]:
        del rig[name]
    rig.animation_data_clear()
    from .overwrite import _save
    _save(model, rig)
    return made


def attach_body(model, rig, clips):
    """Give this file's body the model's skin-fix shape keys of clips. A file with a copy of the body of the same
    name gets them on that copy; a file with no body gets a copy of the model's body, moved by rig: same names, same
    place on the skeleton, without materials (the game draws the model's own body)."""
    imported = _borrow_body(model, rig)
    mine = {o.name: o for o in check_mesh.meshes(rig) if o not in imported}
    for obj in imported:
        same = mine.get(obj.name.rsplit('.', 1)[0] if obj.name[-4:-3] == '.' else obj.name)
        if not same:
            continue                            # no copy of this part here: the imported one stays
        if len(same.data.vertices) != len(obj.data.vertices):
            raise ValueError(f'The body in this file is not the same as the one in {Path(model).name}')
        for clip in clips:
            skin_fix.remove_keys(same, skin_fix.key_name(clip, ''))
        _copy_keys(obj, same, [skin_fix.key_name(c, '') for c in clips])
        bpy.data.objects.remove(obj, do_unlink=True)


def _copy_keys(source, target, prefixes):
    import numpy as np
    count = len(source.data.vertices)
    if not target.data.shape_keys:
        target.shape_key_add(name='Basis', from_mix=False)
    for block in source.data.shape_keys.key_blocks if source.data.shape_keys else ():
        if block.name.startswith(tuple(prefixes)):
            co = np.empty(count * 3)
            block.data.foreach_get('co', co)
            target.shape_key_add(name=block.name, from_mix=False).data.foreach_set('co', co)


def _borrow_body(model, rig):
    """The model file's body, moved by rig. Returns its meshes."""
    model = Path(model)
    objects, actions = set(bpy.data.objects), set(bpy.data.actions)
    scene = bpy.context.scene
    timing = scene.render.fps, scene.render.fps_base, scene.frame_start, scene.frame_end
    if model.suffix.lower() == '.fbx':
        bpy.ops.import_scene.fbx(filepath=str(model), automatic_bone_orientation=False)
    else:
        bpy.ops.import_scene.gltf(filepath=str(model))
    # Reading a file takes on its frame rate and frames: this file keeps its own.
    scene.render.fps, scene.render.fps_base, scene.frame_start, scene.frame_end = timing
    new = [o for o in bpy.data.objects if o not in objects]
    theirs = max((o for o in new if o.type == 'ARMATURE'), key=lambda o: len(o.data.bones), default=None)
    body = [o for o in new if o.type == 'MESH' and theirs and o.find_armature() == theirs]
    if not body:
        raise ValueError(f'{model.name} has no body to copy')
    if set(theirs.data.bones.keys()) != set(rig.data.bones.keys()):
        raise ValueError(f"{model.name}'s skeleton has other bones than the animation's file")
    for obj in body:
        place = theirs.matrix_world.inverted() @ obj.matrix_world
        obj.parent, obj.matrix_parent_inverse = rig, obj.matrix_parent_inverse.Identity(4)
        obj.matrix_world = rig.matrix_world @ place
        for modifier in obj.modifiers:
            if modifier.type == 'ARMATURE':
                modifier.object = rig
        obj.data.materials.clear()
    for obj in new:
        if obj not in body:
            bpy.data.objects.remove(obj, do_unlink=True)
    for action in set(bpy.data.actions) - actions:
        bpy.data.actions.remove(action)
    return body


def key_in(rig, bag, clip, keyed, on_file):
    """The body's shape keys follow values on rig, keyed in its animation (bag) on the file's own frames."""
    for curve in [c for c in bag.fcurves if c.data_path.startswith(f'["{skin_fix.key_name(clip, "")}')]:
        bag.fcurves.remove(curve)
    for obj in check_mesh.meshes(rig):
        skin_fix.unfollow(obj, skin_fix.key_name(clip, ''))
        key = obj.data.shape_keys
        for block in [b for b in (key.key_blocks if key else ()) if b.name in keyed]:
            skin_fix.drive(block, rig)
    for name, points in keyed.items():
        rig[name] = 0.
        curve = bag.fcurves.new(f'["{name}"]', group_name='Skin fixes')
        for frame, value in points:
            curve.keyframe_points.insert(round(on_file(frame), 4), value, options={'FAST'}).interpolation = 'LINEAR'
        curve.update()


def as_fix_file(smooths):
    """A fix file with only these skin fixes: what the Mender window shows after Overwrite, as it reads only the
    file's bones."""
    lines = ['def fix(anim):',
             '    # Skin fixes Overwrite saved into the file. The Mender window reads only the bones of the file, so',
             '    # it plays them from here.']
    for s in smooths:
        mesh = f', mesh={s.mesh!r}' if s.mesh else ''
        lines.append(f'    anim.smooth_skin({s.near!r}, frames={s.frames}, size={s.size}, strength={s.strength}{mesh})')
    return '\n'.join(lines) + '\n'


def report(clip, smooths):
    """A line for the Mender window: the skin fixes of clip, to play them after Overwrite."""
    print('SKIN', json.dumps({'clip': clip, 'fix': as_fix_file(smooths)}), flush=True)


def _biggest_rig():
    rigs = [o for o in bpy.context.view_layer.objects if o.type == 'ARMATURE']
    if not rigs:
        raise ValueError('The model file has no skeleton')
    return max(rigs, key=lambda o: len(o.data.bones))


def _keyed(action):
    from bpy_extras import anim_utils
    bag = anim_utils.action_get_channelbag_for_slot(action, action.slots[0])
    return {c.data_path[2:-2]: [tuple(p.co) for p in c.keyframe_points]
            for c in bag.fcurves if c.data_path.startswith(f'["{skin_fix.PREFIX}')}
