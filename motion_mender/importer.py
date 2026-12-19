"""Bring any humanoid into Motion Mender: FBX, glTF, GLB, VRM or .blend.

The model must already have a skeleton. Its bones get standard humanoid names (Hips, Spine, LeftArm …) and every action becomes an animation. The result goes
to the work folder's Characters folder, where the Mender window finds it.

A folder or several files make one character: the first file gives the body, and every file's moves become animations
named after the file, as animation libraries often send them. It runs in a background Blender, so the Mender window stays usable.
"""
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

import bpy
from mathutils import Matrix, Vector

from . import history
from . import library
from . import paths

LAUNCH = Path(__file__).with_name('launch.py')
KINDS = ('.fbx', '.glb', '.gltf', '.vrm', '.blend')
SOURCES = 'sources.json'   # in a character's folder: the file each animation came from, for Overwrite
LIMBS = [  # words in a bone's name, and the standard name; earlier rows win, so forearm is tried before arm
    (('forearm', 'lowerarm', 'elbow'), 'ForeArm'), (('upperarm', 'arm'), 'Arm'), (('shoulder', 'clavicle', 'collar'), 'Shoulder'),
    (('hand', 'wrist', 'fist'), 'Hand'), (('thigh', 'upleg', 'upperleg'), 'UpLeg'), (('shin', 'calf', 'lowerleg', 'knee', 'leg'), 'Leg'),
    (('foot', 'ankle'), 'Foot'), (('toe', 'ball'), 'ToeBase')]
FINGERS = {'thumb': 'Thumb', 'index': 'Index', 'middle': 'Middle', 'ring': 'Ring', 'pinky': 'Pinky', 'little': 'Pinky'}
MITTEN = re.compile(r'fist\d')     # simple rigs bend all four fingers with one chain; it stands in for the middle finger
SKIP = ('twist', 'roll', 'palm', 'metacarpal', 'ik', 'pole', 'target', 'end', 'nub', 'tip', 'robo', 'hair', 'rope', 'bag')
NEEDED = ['Hips', 'Spine', 'Neck', 'Head'] + [s + p for s in ('Left', 'Right') for p in ('Arm', 'ForeArm', 'Hand', 'UpLeg', 'Leg', 'Foot')]
HEIGHT = 1.            # metres: every character is scaled to this height, so the Mender window's camera and the checks fit it


def _words(name):
    """Lower case words with the side taken out: 'J_Bip_L_UpperArm' gives ('Left', 'jbipupperarm')."""
    name = name.rsplit(':', 1)[-1]
    spaced = re.sub(r'([a-z])([A-Z])', r'\1 \2', name)
    parts = [p for p in re.split(r'[^A-Za-z0-9]+', spaced) if p]
    side = ''
    for i, p in enumerate(parts):
        low = p.lower()
        if low in {'l', 'left'} or low.startswith('left'):
            side, parts[i] = 'Left', p[4:] if low.startswith('left') else ''
        elif low in {'r', 'right'} or low.startswith('right'):
            side, parts[i] = 'Right', p[5:] if low.startswith('right') else ''
    return side, ''.join(parts).lower()


def _depth(bone):
    return len(bone.parent_recursive)


def standard_names(rig):
    """Old name to standard name, for the bones it can tell. Raises with the parts it cannot find."""
    names, bones = {}, sorted(rig.data.bones, key=_depth)
    for bone in bones:
        side, word = _words(bone.name)
        if any(s in word for s in SKIP) or not side:
            continue
        finger = next((f for f in FINGERS if f in word), None) or MITTEN.search(word)
        if finger:
            continue
        limb = next((m for keys, m in LIMBS if any(k in word for k in keys)), None)
        if limb and side + limb not in names.values():
            names[bone.name] = side + limb
    _fingers(bones, names)
    _torso(rig, names)
    missing = [n for n in NEEDED if n not in names.values()]
    if missing:
        raise ValueError('Not a humanoid rig the Mender window can read. Missing: ' + ', '.join(missing))
    return names


def mender_names(rig):
    """Each bone's name in the Mender window: its standard name, or its own name with ':' made '_'. Overwrite turns
    a fix's names back with it, so a fix may turn any bone the window showed."""
    names = standard_names(rig)
    return {bone.name: names.get(bone.name, bone.name.replace(':', '_')) for bone in rig.data.bones}


def _fingers(bones, names):
    """Each finger's first three bones below the palm, in order from the hand."""
    chains = {}
    for bone in bones:
        side, word = _words(bone.name)
        finger = next((FINGERS[f] for f in FINGERS if f in word), None) or MITTEN.search(word) and 'Middle'
        if side and finger and not any(s in word for s in SKIP if s != 'tip'):
            chains.setdefault(side + 'Hand' + finger, []).append(bone.name)
    for stem, chain in chains.items():
        for i, name in enumerate(chain[:4], 1):
            names[name] = f'{stem}{i}'


def _torso(rig, names):
    """Hips, spine and neck from the chain between the legs and the head, whatever they are called."""
    found = {v: k for k, v in names.items()}
    bones = rig.data.bones
    head = next((b for b in bones if re.sub(r'\d+$', '', _words(b.name)[1]).endswith('head') and not _words(b.name)[0]), None)
    if not head or 'LeftUpLeg' not in found:
        return
    names[head.name] = 'Head'
    hips = bones[found['LeftUpLeg']].parent
    chain = [b for b in head.parent_recursive if b in hips.children_recursive or b == hips][::-1]
    if hips and len(chain) >= 3:
        names[hips.name], names[chain[-1].name] = 'Hips', 'Neck'
        for i, bone in enumerate(chain[1:-1]):
            names[bone.name] = 'Spine' + (str(i) if i else '')


def _tips(rig, mapped):
    """Give every finger a fourth, end bone. Some checks measure the fingertip with it."""
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT')
    bones = rig.data.edit_bones
    for side in ('Left', 'Right'):
        for finger in set(FINGERS.values()):
            last = next((bones.get(f'{side}Hand{finger}{i}') for i in (3, 2) if bones.get(f'{side}Hand{finger}{i}')), None)
            _tip(bones, last, f'{side}Hand{finger}4', .6, mapped)
        _tip(bones, bones.get(f'{side}Foot'), f'{side}ToeBase', .5, mapped)    # the Mender window finds forward from the toes
    bpy.ops.object.mode_set(mode='OBJECT')


def _tip(bones, last, name, share, mapped):
    """Name the unnamed end bone after last, or add one in line with it."""
    if not last or bones.get(name):
        return
    ends = [c for c in last.children if c.name not in mapped]
    if len(last.children) == 1 and ends:
        ends[0].name = name
    elif not last.children:
        tip = bones.new(name)
        tip.head, tip.tail, tip.roll, tip.parent = last.tail, last.tail + (last.tail - last.head) * share, last.roll, last
        tip.use_connect = True


def _resize(rig, actions):
    """Scale the character and its moves so it stands HEIGHT tall."""
    meshes = [o for o in bpy.context.view_layer.objects if o.type == 'MESH' and o.find_armature() == rig]
    rig.animation_data_create()
    rig.animation_data.action = None
    for bone in rig.pose.bones:
        bone.matrix_basis.identity()
    bpy.context.view_layer.update()
    heights = [(o.matrix_world @ Vector(c)).z for o in meshes for c in o.bound_box]
    if not heights or max(heights) - min(heights) < 1e-6:
        return
    factor = HEIGHT / (max(heights) - min(heights))
    rig.scale *= factor
    moves = rig.scale.x                         # bone moves follow the rig's whole scale, e.g. a 0.01 scale from centimetres, once applied
    for o in meshes:
        if o.parent != rig:
            o.matrix_world = Matrix.Scale(factor, 4) @ o.matrix_world
    bpy.ops.object.select_all(action='DESELECT')
    for o in [rig, *meshes]:
        o.select_set(True)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
    for action in actions:                      # moves are in the old units too
        for layer in action.layers:
            for strip in layer.strips:
                for bag in strip.channelbags:
                    for curve in bag.fcurves:
                        if curve.data_path.endswith('.location'):
                            for key in curve.keyframe_points:
                                key.co.y *= moves
                                key.handle_left.y *= moves
                                key.handle_right.y *= moves


def _load(path):
    if path.suffix.lower() == '.blend':
        bpy.ops.wm.open_mainfile(filepath=str(path))
        return
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if path.suffix.lower() == '.fbx':
        bpy.ops.import_scene.fbx(filepath=str(path), automatic_bone_orientation=False, use_image_search=True)
    else:
        if path.suffix.lower() == '.vrm':           # a VRM file is a GLB with extra data
            with tempfile.TemporaryDirectory() as temp:
                copy = Path(temp) / (path.stem + '.glb')
                shutil.copy(path, copy)
                bpy.ops.import_scene.gltf(filepath=str(copy))     # its pictures are packed in, so the copy can go
            return
        bpy.ops.import_scene.gltf(filepath=str(path))


def _moves_bones(action):
    """Files also hold animations of meshes, cameras and face shapes, which are not animations of the body."""
    return any(c.data_path.startswith('pose.bones') for layer in action.layers for strip in layer.strips
               for bag in strip.channelbags for c in bag.fcurves)


def _clip_name(action, rig):
    name = action.get('mm_label', '').strip() or 'Clip'
    return re.sub(r'[^A-Za-z0-9_]+', '_', name).strip('_')


def _export(rig, path, action=None):
    bpy.ops.object.mode_set(mode='OBJECT') if bpy.context.object and bpy.context.object.mode != 'OBJECT' else None
    rig.animation_data_create()
    rig.animation_data.action = action
    if action and action.slots and not rig.animation_data.action_slot:
        rig.animation_data.action_slot = action.slots[0]
    for o in bpy.context.view_layer.objects:
        o.select_set(o == rig or action is None and o.type == 'MESH' and o.find_armature() == rig)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = ((int(action.frame_range[0]), max(int(action.frame_range[1]), int(action.frame_range[0]) + 1))
                                          if action else (1, 1))
    bpy.ops.export_scene.fbx(filepath=str(path), use_selection=True, add_leaf_bones=False, bake_anim=bool(action),
                             bake_anim_use_all_actions=False, bake_anim_use_nla_strips=False, path_mode='COPY',
                             embed_textures=True, armature_nodetype='NULL')


def _texture(path, folder, name):
    """Many free models keep their texture beside the model instead of inside it. The Mender window looks for Textures/<name>_Color.png."""
    used = [n.image for m in bpy.data.materials if m.node_tree for n in m.node_tree.nodes if n.type == 'TEX_IMAGE' and n.image]
    if used:
        return
    wanted = {m.name.lower() for m in bpy.data.materials} | {path.stem.lower() + '_texture', path.stem.lower()}
    # Only nearby: the model's folder, its subfolders such as Textures, and the folder above. Never a deep search,
    # which in Downloads or the home folder could take minutes.
    folders = [path.parent, path.parent.parent, *(p for p in path.parent.iterdir() if p.is_dir())]
    near = [p for top in folders for p in top.iterdir() if p.suffix.lower() in {'.png', '.jpg', '.jpeg'}]
    found = next((p for p in near if p.stem.lower() in wanted), None)
    if found:
        (folder / 'Textures').mkdir(exist_ok=True)
        shutil.copy(found, folder / 'Textures' / f'{name}_Color{found.suffix.lower()}')


def _blocked(folder):
    """A Mac can keep Blender out of a folder such as Downloads. Say so: it is not the file's fault."""
    return ValueError(f'Blender is not allowed to read {folder}. On a Mac, allow it in System Settings > '
                      'Privacy & Security > Files and Folders > Blender, then try again')


def _readable(path):
    try:
        path.stat()
    except PermissionError:
        raise _blocked(path.parent) from None
    except OSError:
        return False
    return path.is_file()


def sources(files):
    """The model files in these files and folders, a folder's in name order (_body_first finds the body)."""
    found, paths = [], [Path(bpy.path.abspath(str(f))) for f in files]
    for path in paths:
        if path.is_dir():
            try:
                found += sorted(p for p in path.iterdir() if p.suffix.lower() in KINDS)
            except PermissionError:
                raise _blocked(path) from None
        else:
            found.append(path)
    found = [p for p in found if p.suffix.lower() in KINDS and _readable(p)]
    if not found:
        names = ', '.join(p.name or str(p) for p in paths)
        raise ValueError(f'{names}: not a character file. Choose FBX, glTF, GLB, VRM or .blend files, or a folder with them')
    return found


def _labelled(path, several):
    """The moves a file brought in, named after the file when each file is one animation (Hero@Wave.fbx gives Wave)."""
    new = [a for a in bpy.data.actions if _moves_bones(a) and 'mm_label' not in a]
    for action in new:
        action['mm_label'] = path.stem.split('@')[-1] if several and len(new) == 1 else action.name.split('|')[-1]
        action['mm_from'] = [str(path), action.name]        # where Overwrite puts it back
    return new


def _more_moves(path):
    """Only the animation of another glTF file, its curves as they are. Its own body is dropped."""
    before = set(bpy.data.objects)
    if path.suffix.lower() == '.fbx':
        bpy.ops.import_scene.fbx(filepath=str(path), automatic_bone_orientation=False, use_image_search=False)
    elif path.suffix.lower() in {'.glb', '.gltf'}:
        bpy.ops.import_scene.gltf(filepath=str(path))
    else:
        raise ValueError(f'{path.name}: only FBX, glTF and GLB files can add animations')
    for o in set(bpy.data.objects) - before:
        bpy.data.objects.remove(o)


def _moves_from(path, rig):
    """Another file's animation for rig. An FBX is read pose by pose, so a file whose skeleton rests differently
    (another export, another bone roll) still gives the same motion."""
    if path.suffix.lower() != '.fbx':
        _more_moves(path)
        return _labelled(path, True)
    try:
        action = library.import_action(bpy.context, rig, path)
    except library.NoAnimation:
        return []                                           # another model of the character, such as a simpler one

    action['mm_label'] = path.stem.split('@')[-1]
    action['mm_from'] = [str(path), '']                     # read pose by pose: the file's only animation
    return [action]


def _rename_moves(actions, names):
    """Moves from other files still use the old bone names."""
    for action in actions:
        for layer in action.layers:
            for strip in layer.strips:
                for bag in strip.channelbags:
                    for curve in bag.fcurves:
                        old = curve.data_path.split('"')[1] if curve.data_path.startswith('pose.bones["') else None
                        if old in names:
                            curve.data_path = curve.data_path.replace(f'["{old}"]', f'["{names[old]}"]', 1)


def _rig():
    rigs = [o for o in bpy.context.view_layer.objects if o.type == 'ARMATURE']
    return max(rigs, key=lambda o: len(o.data.bones), default=None)


def _has_body(rig):
    return rig and any(o.type == 'MESH' and o.find_armature() == rig for o in bpy.context.view_layer.objects)


def _body_first(files):
    """The files with the one that holds the character's body first, loaded. A folder lists them by name, and a model
    file can sort after its animation files (Hero@Walk.fbx before Hero_rigged.fbx), so look: files named name@clip
    usually hold only animation, so the others are tried first. With no body anywhere, the first file is loaded and
    convert says what is missing."""
    for path in sorted(files, key=lambda p: '@' in p.stem):
        _load(path)
        if _has_body(_rig()):
            return [path, *(f for f in files if f != path)]
    _load(files[0])
    return files


class NoBody(ValueError):
    """The chosen files hold animation only."""


MOVES = ('.fbx', '.glb', '.gltf')           # the kinds that can add animations to a character


def _camel(text):
    words = re.findall(r'[A-Za-z0-9]+', text) or ['Character']
    return ''.join(w[:1].upper() + w[1:] for w in words)


def _model_beside(files):
    """For animation files chosen without their model: the character's name and the files to open, or None.
    First a model named like them (Hero_rigged.fbx for Hero@Walk.fbx): it opens with the files named like it.
    Else the folder's only model: the whole folder opens. Else the person has to choose."""
    first = Path(bpy.path.abspath(str(files[0])))
    chosen = [Path(bpy.path.abspath(str(f))) for f in files]
    if first.is_dir():
        return None
    try:
        others = [p for p in sources([first.parent]) if p not in chosen]
    except ValueError:
        return None
    prefix = first.stem.split('@')[0] if '@' in first.stem else ''
    alike = lambda p: bool(prefix) and p.stem.lower().startswith(prefix.lower())
    bodies = []
    for path in sorted(others, key=lambda p: (not alike(p), '@' in p.stem)):
        _load(path)
        if not _has_body(_rig()):
            continue
        if alike(path):
            return _camel(prefix), [path, *chosen, *(p for p in others if alike(p) and p != path and p.suffix.lower() in MOVES)]
        bodies.append(path)
    if len(bodies) == 1:
        return _camel(first.parent.name), [bodies[0], *chosen, *(p for p in others if p != bodies[0] and p.suffix.lower() in MOVES)]
    return None


def open_files(files, name, source=''):
    """convert, or with animation files chosen alone, convert them with the model found beside them.
    Returns the character's name and its animations."""
    try:
        return name, convert(files, name, source)
    except NoBody:
        found = _model_beside(files)
        if not found:
            raise
        return found[0], convert(found[1], found[0], source)


def convert(files, name, source=''):
    """Write name_rigged.fbx and one name@Clip.fbx per action. Returns the animation names. source: the file a
    copy sent by Open in Motion Mender stands for."""
    files = _body_first(sources(files))
    path, several = files[0], len(files) > 1
    rig = _rig()
    if not rig:
        raise ValueError(f'{path.name} has no skeleton. Motion Mender fixes animation, so it needs a rigged character')
    if not _has_body(rig):
        raise NoBody(f'{path.name} has only a skeleton and animation, no body, and no model file was found beside it. '
                     "Choose it together with the character's model file")
    actions = _labelled(path, several)
    for other in files[1:]:
        actions += _moves_from(other, rig)
    names = standard_names(rig)
    renamed = mender_names(rig)
    _rename_moves(actions, {old: new for old, new in names.items() if new != old})
    for bone in rig.data.bones:
        bone.name = renamed[bone.name]
    _tips(rig, set(names.values()))
    _resize(rig, actions)
    folder = paths.CHARACTERS / name
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    _export(rig, folder / f'{name}_rigged.fbx')
    _texture(path, folder, name)
    clips = {}
    for action in actions:
        label = 'Idle' if 'idle' in _clip_name(action, rig).lower() and 'Idle' not in clips else _clip_name(action, rig)
        while label in clips:
            label += '_2'
        clips[label] = action
    if 'Idle' not in clips:                     # every tool here starts a character from its idle
        clips['Idle'] = _rest_pose(rig)
    for label, action in clips.items():
        _export(rig, folder / f'{name}@{label}.fbx', action)
    _remember_sources(folder, files, clips, source)
    return sorted(clips)


def _rest_pose(rig):
    """A stand-in Idle: the character standing in its rest pose. Every bone is keyed, or the pose the last
    animation left (a crouch from a get-up) would stay in it."""
    rest = bpy.data.actions.new('Idle')
    rig.animation_data_create()
    rig.animation_data.action = rest
    for bone in rig.pose.bones:
        bone.matrix_basis = Matrix()
        turn = 'rotation_quaternion' if bone.rotation_mode == 'QUATERNION' else \
            'rotation_axis_angle' if bone.rotation_mode == 'AXIS_ANGLE' else 'rotation_euler'
        for path in ('location', turn, 'scale'):
            bone.keyframe_insert(path, frame=1)
            bone.keyframe_insert(path, frame=2)
    return rest


def _remember_sources(folder, files, clips, source):
    """For Overwrite: the files, body first, and each animation's file and its name there. A copy from Open in
    Motion Mender stands for the Blender file it came from; one from an unsaved file has nowhere to go back to."""
    real = lambda file: source if Path(file).parent.name.startswith(paths.SENT) else str(file)
    found = {}
    for label, action in clips.items():
        if 'mm_from' in action and real(action['mm_from'][0]):
            found[label] = {'file': real(action['mm_from'][0]), 'action': action['mm_from'][1]}
    files = [real(f) for f in files]
    (folder / SOURCES).write_text(json.dumps({'files': files if all(files) else [], 'clips': found}, indent=1))


def _owner(path):
    """The character a file's name says it belongs to: Hero for Hero@Walk.fbx. None for a name without @."""
    return path.stem.split('@')[0] if '@' in path.stem else None


class SeveralCharacters(ValueError):
    """The chosen files are named for more than one character. groups: each character's name and its files."""

    def __init__(self, groups):
        self.groups = groups
        super().__init__(f"These files are from {len(groups)} characters ({', '.join(groups)}). Choose which one "
                         'to open')


def by_character(files):
    """These files by the character their names say they belong to (Hero@Walk.fbx and Hero_rigged.fbx to Hero), when
    they are more than one; else an empty dict. Names without @ (Mixamo's Walking.fbx) say nothing, so files with
    only such names are one character."""
    found = sources(files)
    owners = {o.lower(): o for o in filter(None, map(_owner, found))}
    if not owners:
        return {}
    groups = {}
    for path in found:
        stem = path.stem.lower()
        key = (_owner(path) or '').lower() or max((o for o in owners if stem.startswith(o)), key=len, default='')
        groups.setdefault(owners[key] if key else path.stem, []).append(path)
    return groups if len(groups) > 1 else {}


def character_name(files):
    """CamelCase from the file name. Several files take the name they share (Hero for Hero_rigged.fbx and
    Hero@Walk.fbx), else their folder's."""
    found = sources(files)
    if len(found) == 1:
        return _camel(found[0].stem)
    owner = next(filter(None, map(_owner, found)), None)
    return _camel(owner or found[0].parent.name)


class Job:
    """One import running in the background, and the animation to show when it is done."""
    process, name, log, clip, chosen = None, '', None, None, []


def start(*files, name=None, source=''):
    """Open these files as one character, in a background Blender. Returns the character's name."""
    groups = by_character(files)
    if groups:                                  # one body would play the others' animations: the person picks one
        raise SeveralCharacters(groups)
    name = name or character_name(files)
    _run(name, ['importer', name, *map(str, files), *([f'source:{source}'] if source else [])])
    Job.clip, Job.chosen = None, [Path(bpy.path.abspath(str(f))).resolve() for f in files]
    return name


def start_demo():
    """Make the Mannequin test character in a background Blender, as an import, and show its Wave."""
    _run('Mannequin', ['demo'])
    Job.clip = 'Wave'


def _run(name, args):
    if Job.process:
        raise ValueError(f'Still opening {Job.name}')
    Job.name = name
    paths.CHARACTERS.mkdir(parents=True, exist_ok=True)
    Job.log = paths.CHARACTERS / f'{name}.log'
    Job.process = background(args, Job.log)


def background(args, log):
    """Run a part of Motion Mender in a background Blender, its output in log."""
    group = {'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP} if sys.platform == 'win32' else {'start_new_session': True}
    with open(log, 'w') as out:
        return subprocess.Popen([bpy.app.binary_path, '-b', '--factory-startup', '-P', str(LAUNCH), '--', *args],
                                stdout=out, stderr=subprocess.STDOUT, **group)


def finished():
    """None while it runs, then the character's name. Raises with the reason when it failed."""
    if not Job.process or Job.process.poll() is None:
        return None
    process, Job.process = Job.process, None
    lines = Job.log.read_text(errors='replace').splitlines()
    done = next((l.split()[1] for l in lines if l.startswith('IMPORTED ')), None)
    if process.returncode or not done:
        reason = next((l.split('Error: ', 1)[-1] for l in reversed(lines) if 'Error' in l), 'see ' + Job.log.name)
        raise ValueError(f'Could not open {Job.name}: {reason}')
    return done                                     # found beside an animation file, the model can give another name


# ---------- in the Mender window ----------

viewer = None


def chosen_clip(name):
    """The first animation from an animation file the person chose: they picked it to look at, so it shows, not Idle."""
    try:
        known = json.loads((paths.CHARACTERS / name / SOURCES).read_text())
    except (OSError, ValueError):
        return None
    body = Path(known['files'][0]).resolve() if known.get('files') else None
    for path in (p for p in Job.chosen if p != body):
        for label, place in known.get('clips', {}).items():
            if Path(place['file']).resolve() == path:
                return label
    return None


def opened():
    """Called often by the Mender window: shows the character once its import is done."""
    try:
        name = finished()
    except ValueError as error:
        viewer.state().status = str(error)
        return True
    if not name:
        return False
    history.start_clean(name)                         # a file opened again starts as the original
    viewer.forget_character(name)                     # what the window still holds of an earlier opening is stale
    viewer.list_characters()
    viewer.state().status = ''
    viewer.guarded(viewer.show_character, name, Job.clip or chosen_clip(name))
    viewer.guarded(viewer.compare_view.layout)       # the first character also sets up the panes
    viewer.Player.playing = True
    return True


def main(args):
    """In a background Blender: importer <name> <file or folder>... [source:<file>]"""
    wanted, *given = args
    source = next((a[7:] for a in given if a.startswith('source:')), '')
    given = [a for a in given if not a.startswith('source:')]
    try:
        print('IMPORTED', *open_files(given, wanted, source))
    except Exception as error:
        print(f'Error: {error}')
        sys.exit(1)
    finally:
        for file in map(Path, given):           # the copy Open in Motion Mender made is not needed any more
            if file.parent.name.startswith(paths.SENT):
                shutil.rmtree(file.parent, ignore_errors=True)
