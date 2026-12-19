"""Overwrite: put the fixed animations back into the file the character was opened from.

A fix file is a small change to an animation, so it runs again on the animation as it is in that file, with the
file's own bone names. Only the bones the fix changed get new keys: the rest of the file stays as it was. A .blend
file keeps its last version as .blend1, as Blender always does.

    blender -b --factory-startup --python launch.py -- overwrite <character>
"""
from contextlib import contextmanager
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import bpy
from bpy_extras import anim_utils

from . import check_mesh, fixes, importer, library, overwrite_skin, paths, skin_fix
from .motion_export import _sample, write_action

WRITES = ('.blend', '.fbx', '.glb', '.gltf')


def _sources(character):
    try:
        return json.loads((paths.CHARACTERS / character / importer.SOURCES).read_text())
    except (OSError, ValueError):
        return {}


def files_of(character):
    """The character's files, body first, to open it again after Overwrite. Empty when one was never saved."""
    return _sources(character).get('files', [])


def targets(character):
    """{file: {animation: its name in the file}} for the animations that have a fix now."""
    files = {}
    for clip, where in _sources(character).get('clips', {}).items():
        if paths.fix_file(character, clip).is_file():
            files.setdefault(where['file'], {})[clip] = where['action']
    return files


def problem(character, files):
    """Why Overwrite cannot run, or ''."""
    if not files:
        return (f'Nothing to overwrite: no fixed animation of {character} has a file to go back to. A character sent '
                'from an unsaved Blender file has none: save it there and open it again. Export works always.')
    for file in files:
        if Path(file).suffix.lower() not in WRITES:
            return f'{Path(file).name}: Overwrite writes .blend, FBX, glTF and GLB files. Use Export instead.'
        if not Path(file).is_file():
            return f'{file} is not there any more. Use Export instead.'
    return ''


class Job:
    """One overwrite running in the background, and what it writes."""
    process, character, log, written, skins = None, '', None, {}, {}


def start(character):
    if Job.process:
        raise ValueError('Still overwriting')
    Job.character, Job.written = character, targets(character)
    Job.log = paths.CHARACTERS / f'{character}.overwrite.log'
    Job.process = importer.background(['overwrite', character], Job.log)


def finished():
    """None while it runs, then the files written. Raises with the reason when it failed."""
    if not Job.process or Job.process.poll() is None:
        return None
    process, Job.process = Job.process, None
    lines = Job.log.read_text(errors='replace').splitlines()
    done = list(dict.fromkeys(l.split(' ', 1)[1] for l in lines if l.startswith('OVERWROTE ')))
    Job.skins = {d['clip']: d['fix'] for d in (json.loads(l.split(' ', 1)[1]) for l in lines if l.startswith('SKIN '))}
    if process.returncode or not done:
        reason = next((l.split('Error: ', 1)[-1] for l in reversed(lines) if 'Error' in l), 'see ' + Job.log.name)
        raise ValueError(f'Could not overwrite: {reason}')
    return done


# ---------- in the background Blender ----------

def _write_back(path, clips, character, skins=None):
    """skins: {animation: (smooth_skin calls, keyed values)} for skin fixes made on the model file's body."""
    skins = skins or {}
    importer._load(path)
    rigs = [o for o in bpy.context.view_layer.objects if o.type == 'ARMATURE']
    if not rigs:
        raise ValueError(f'{path.name} has no skeleton any more')
    biggest = max(rigs, key=lambda o: len(o.data.bones))
    if any(clip in skins for clip in clips):
        overwrite_skin.attach_body(files_of(character)[0], biggest, [c for c in clips if c in skins])
    for clip, wanted in clips.items():
        action = (bpy.data.actions.get(wanted) if wanted else
                  next((a for a in bpy.data.actions if importer._moves_bones(a)), None))
        if not action:
            raise ValueError(f'{path.name} has no animation called {wanted} any more')
        # A .blend file may hold several characters: the fix is keyed for the one that plays the animation, in
        # its bones' own rotation modes, or that character would lose those bones' turns.
        rig = next((r for r in rigs if r.animation_data and r.animation_data.action == action), biggest)
        names = {new: old for old, new in importer.mender_names(rig).items()}
        with _as_it_was(rig):
            _fix(rig, action, character, clip, names, skins.get(clip))
    _save(path, biggest)


@contextmanager
def _as_it_was(rig):
    """Running a fix plays its animation on the rig. Afterwards the rig plays what it played before, on the frame
    it was on, so a .blend file is saved as it was apart from the fixed bones."""
    scene, layer = bpy.context.scene, bpy.context.view_layer
    frame, active, span = scene.frame_current, layer.objects.active, (scene.frame_start, scene.frame_end)
    playing = rig.animation_data and (rig.animation_data.action, rig.animation_data.action_slot)
    layer.objects.active = rig
    rig.animation_data_create()
    try:
        yield
    finally:
        if playing:
            rig.animation_data.action = playing[0]
            if playing[1]:
                rig.animation_data.action_slot = playing[1]
        else:
            rig.animation_data_clear()
        layer.objects.active = active
        scene.frame_start, scene.frame_end = span
        scene.frame_set(frame)


def _fix(rig, action, character, clip, names, skin=None):
    """Run the fix on a copy timed like the Mender window, then give the original the new rotations of the bones
    it changed, on its own frames."""
    rig.animation_data.action = action
    if action.slots and not rig.animation_data.action_slot:
        rig.animation_data.action_slot = action.slots[0]
    first, last = (round(t) for t in action.frame_range)
    copy, steps = _mender_copy(rig, first, last, action.name + ' fixed')
    try:
        bag = anim_utils.action_ensure_channelbag_for_slot(action, rig.animation_data.action_slot)
        fixed = fixes.Animation(rig, copy)
        on_mender = lambda frame: 1 + (frame - first) * steps / max(last - first, 1)
        done = fixes.apply_fix(rig, copy, character, clip, names)
        for bone in done.touched:
            _put_rotation(rig.pose.bones[bone], fixed, bag, first, last, on_mender)
        on_file = lambda m: first + (m - 1) * (last - first) / steps
        if skin:                                # made on the model file's body
            overwrite_skin.key_in(rig, bag, clip, skin[1], on_file)
        else:
            _put_skin(rig, copy, bag, clip, done.smooths, on_file)
        if done.smooths:
            overwrite_skin.report(clip, done.smooths)
    finally:
        bpy.data.actions.remove(copy)


def _put_skin(rig, copy, bag, clip, smooths, on_file):
    """Make the skin fixes on the file's own meshes, and key them in its animation on its own frames. A fix made
    before is replaced, and taken away when the fix file no longer smooths any skin."""
    for curve in [c for c in bag.fcurves if c.data_path.startswith(f'["{skin_fix.key_name(clip, "")}')]:
        bag.fcurves.remove(curve)
    taken = check_mesh.game_bones(rig)          # worked out as the game skins; saved as the file had it
    skin_fix.build(bpy.context, rig, copy, clip, smooths, on_file)
    check_mesh.put_back(taken)
    made = anim_utils.action_get_channelbag_for_slot(copy, copy.slots[0])
    for curve in [c for c in made.fcurves if c.data_path.startswith(f'["{skin_fix.PREFIX}')]:
        new = bag.fcurves.new(curve.data_path, group_name='Skin fixes')
        for point in curve.keyframe_points:
            new.keyframe_points.insert(round(on_file(point.co.x), 4), point.co.y,
                                       options={'FAST'}).interpolation = 'LINEAR'
        new.update()


def _mender_copy(rig, first, last, name):
    """The animation sampled as the Mender window plays it: from frame 1, at library.FPS. Returns it and its last
    frame's distance from the first."""
    scene = bpy.context.scene
    steps = max(1, round((last - first) * library.FPS / (scene.render.fps / scene.render.fps_base)))
    previous, curves = {}, {}
    for index in range(steps + 1):
        t = first + (last - first) * index / steps
        scene.frame_set(int(t), subframe=t - int(t))
        _sample(rig.evaluated_get(bpy.context.evaluated_depsgraph_get()), index + 1, previous, curves)
    return write_action(rig, 1, name, curves), steps


def _put_rotation(bone, fixed, bag, first, last, on_mender):
    """Key the bone on every frame, in its own rotation mode, so the file's other animations still work."""
    for curve in [c for c in bag.fcurves if c.data_path.startswith(f'pose.bones["{bone.name}"].rotation')]:
        bag.fcurves.remove(curve)
    mode = bone.rotation_mode
    prop = {'QUATERNION': 'rotation_quaternion', 'AXIS_ANGLE': 'rotation_axis_angle'}.get(mode, 'rotation_euler')
    curves = [bag.fcurves.new(bone.path_from_id(prop), index=i, group_name=bone.name)
              for i in range(3 if prop == 'rotation_euler' else 4)]
    previous = None
    for frame in range(first, last + 1):
        q = fixed.rotation(bone.name, on_mender(frame)).normalized()
        if prop == 'rotation_quaternion':
            values = q
        elif prop == 'rotation_euler':
            values = previous = q.to_euler(mode, previous) if previous else q.to_euler(mode)
        else:
            axis, angle = q.to_axis_angle()
            values = (angle, *axis)
        for curve, value in zip(curves, values):
            # Straight lines between the frames, as the fixed copy has: a glTF file keeps them as they are.
            curve.keyframe_points.insert(frame, value, options={'FAST'}).interpolation = 'LINEAR'
    for curve in curves:
        curve.update()


def _save(path, rig):
    kind = path.suffix.lower()
    if kind == '.blend':
        bpy.ops.wm.save_mainfile(filepath=str(path))
    elif kind == '.fbx':
        facts = fbx_facts(path)
        _takes_on_tracks(rig, facts.takes)
        # Read in with every bone as it is, so written out without extra end bones it matches the file. Every frame
        # is keyed, as most game files are, so the bones the fix did not touch keep their exact turns. Pictures
        # are packed in only when the file had them packed; otherwise it points at the same files as before.
        with _takes_keep_their_times():
            bpy.ops.export_scene.fbx(filepath=str(path), add_leaf_bones=False, bake_anim_use_all_actions=False,
                                     bake_anim_use_nla_strips=True, bake_anim_simplify_factor=0.0,
                                     path_mode='COPY' if facts.embedded else 'RELATIVE', embed_textures=facts.embedded,
                                     armature_nodetype='NULL', apply_scale_options=_fbx_scaling(facts.units))
    else:
        # Not sampled again: each key keeps its time, where sampling would move them onto this scene's frames.
        bpy.ops.export_scene.gltf(filepath=str(path), export_format='GLB' if kind == '.glb' else 'GLTF_SEPARATE',
                                  export_animation_mode='ACTIONS', export_force_sampling=False)


def fbx_facts(path):
    """What an FBX file keeps that Blender does not remember: units (its unit in centimetres: 1 for a file in
    centimetres, 100 for one in metres), takes (their names in the file's order) and embedded (it holds its pictures)."""
    from io_scene_fbx import parse_fbx
    root, _ = parse_fbx.parse(str(path))
    facts = SimpleNamespace(units=1.0, takes=[], embedded=False)
    for elem in root.elems:
        if elem.id == b'GlobalSettings':
            for group in (e for e in elem.elems if e.id == b'Properties70'):
                facts.units = next((p.props[4] for p in group.elems if p.props[0] == b'UnitScaleFactor'), facts.units)
        elif elem.id == b'Takes':
            facts.takes = [t.props[0].decode('utf-8', 'replace') for t in elem.elems if t.id == b'Take']
        elif elem.id == b'Objects':
            facts.embedded = any(c.id == b'Content' and c.props and c.props[0] for e in elem.elems if e.id == b'Video'
                                 for c in e.elems)
    return facts


def fbx_units(path):
    """The file's unit in centimetres."""
    return fbx_facts(path).units


def _fbx_scaling(units):
    """Write the file in the units it had. Game engines read the units, so a change of units makes the
    character and its moves come out 100 times too big or too small. Blender writes a file in metres
    when asked to scale units, and otherwise one in centimetres with the skeleton scaled up by 100."""
    return 'FBX_SCALE_NONE' if abs(units - 1.0) < 1e-6 else 'FBX_SCALE_UNITS'


def _takes_on_tracks(rig, order=()):
    """An FBX file read in gives each object one action per take, named "Object|Take". Only the skeleton's takes
    are written, one NLA strip each, in the file's order: the other objects stand still in every take, as they did."""
    takes = []
    for action in bpy.data.actions:
        owner, _, take = action.name.partition('|')
        obj = bpy.data.objects.get(owner)
        if not take or not obj:
            continue
        if obj == rig:
            takes.append((take, action))
        elif _moves(action):
            raise ValueError(f'{obj.name} moves in the take {take}, and an FBX file can only get back the '
                             "skeleton's takes. Use Export instead")
        else:
            obj.animation_data.action = None
    rig.animation_data_create().action = None
    takes.sort(key=lambda t: order.index(t[0]) if t[0] in order else len(order))
    for take, action in takes:
        _one_frame_earlier(action)
        strip = rig.animation_data.nla_tracks.new().strips.new(take, int(action.frame_range[0]), action)
        strip.name = take
        if action.slots:
            strip.action_slot = action.slots[0]


@contextmanager
def _takes_keep_their_times():
    """Blender writes each NLA strip as a take that starts at time 0, so a take that started later in the file would
    move earlier and a game's clip ranges would point at the wrong frames. Told not to start each take at 0, it
    writes every take at its strip's own frames, so with each take one frame earlier it keeps the file's times."""
    from io_scene_fbx import export_fbx_bin
    bake = export_fbx_bin.fbx_animations_do

    def at_own_times(scene_data, ref_id, first, last, start_zero, *rest, **named):
        return bake(scene_data, ref_id, first, last, False, *rest, **named)
    export_fbx_bin.fbx_animations_do = at_own_times
    try:
        yield
    finally:
        export_fbx_bin.fbx_animations_do = bake


def _curves(action):
    for layer in action.layers:
        for strip in layer.strips:
            for bag in strip.channelbags:
                yield from bag.fcurves


def _moves(action):
    """True when any curve of the action changes value."""
    for curve in _curves(action):
        values = [k.co.y for k in curve.keyframe_points]
        if values and max(values) - min(values) > 1e-5:
            return True
    return False


def _one_frame_earlier(action):
    """Blender reads an FBX take's time 0 as frame 1 but writes frame 1 at time 1/fps: moved one frame earlier,
    the take is written at the times it was read from."""
    for curve in _curves(action):
        for key in curve.keyframe_points:
            key.co.x -= 1
            key.handle_left.x -= 1
            key.handle_right.x -= 1
        curve.update()


def _skins_on_model(files, character):
    """Skin fixes of animations kept outside the model file are made on the model file's body, which then keeps
    their shape keys. Returns {animation: (smooth_skin calls, keyed values)}."""
    model = next(iter(files_of(character)), '')
    outside = {clip: file for file, clips in files.items() for clip in clips
               if file != model and overwrite_skin.smooths_skin(character, clip)}
    if not outside:
        return {}
    if not model or not Path(model).is_file():
        raise ValueError('A skin fix lives on the body, and the model file with the body is not there any more. '
                         'Export saves the body and its animations with the fix.')
    made = overwrite_skin.into_model(model, outside, character)
    print('OVERWROTE', model, flush=True)
    return made


def main(args):
    """In a background Blender: overwrite <character>"""
    character = args[0]
    try:
        files = targets(character)
        if problem(character, files):
            raise ValueError(problem(character, files))
        skins = _skins_on_model(files, character)
        for file, clips in files.items():
            _write_back(Path(file), clips, character, skins)
            print('OVERWROTE', file, flush=True)
    except Exception as error:
        print(f'Error: {error}')
        sys.exit(1)
