"""Render one frame of a character's animation to a picture, without opening a window. The AI agent uses it to look at
its fix, and you can too:

    blender -b --factory-startup --python launch.py -- render <character> <animation> <frame> <picture.png>
            [fixed|original] [front|three|side|back|other] [body|face|left|right|feet|<bone>]

A bone name as the part, such as Spine or LeftForeArm, gives a close view centred on that bone.
"fixed" (the default) shows the animation with its fix file, as the Mender window shows it; "original" without it.
sheet.py puts several frames and views of both versions in one picture."""
import math
import os

import bpy
from mathutils import Vector

from . import library
from . import paths
from . import repair
from . import stage

SIDES = {'front': 0, 'three': 45, 'side': 90, 'back': 180, 'other': -90}     # three: three-quarter view
# What the picture shows: the bone it centres on, and its width as a share of the character's height
PARTS = {'body': (None, 1.3), 'face': ('Head', .55), 'left': ('LeftHandMiddle1', .42),
         'right': ('RightHandMiddle1', .42), 'feet': ('Feet', .8)}
CLOSE = .35         # a bone's close view: its width as a share of the character's height
SIZE = 900          # pixels


def _bones(rig):
    return {b.name.rsplit(':', 1)[-1]: b for b in rig.pose.bones}


def _aim(rig, side, part):
    """Put an orthographic camera in front of (or beside, or behind) the part of the body."""
    bones = _bones(rig)
    world = rig.matrix_world
    rest = {k: world @ b.bone.head_local for k, b in bones.items()}
    ahead = rest['LeftToeBase'] - rest['LeftFoot'] + rest['RightToeBase'] - rest['RightFoot']
    angle = math.atan2(ahead.y, ahead.x) - math.radians(SIDES[side])
    bone, share = PARTS.get(part, (part, CLOSE))     # any other part is a bone name: a close view centred on it
    corners = [o.matrix_world @ Vector(c) for o in rig.children if o.type == 'MESH' for c in o.bound_box]
    low, high = min(p.z for p in corners), max(p.z for p in corners)       # the model, hair and shoes included
    height = high - low
    if bone == 'Feet':
        target = (world @ bones['LeftFoot'].head + world @ bones['RightFoot'].head) / 2
    elif bone:
        if bone not in bones and part in PARTS:     # a rig without fingers: centre on the hand itself
            bone = bone.replace('Middle1', '')
        if bone not in bones:
            raise SystemExit(f'No bone called {bone}. Use body, face, left, right, feet or a bone name such as Spine')
        target = world @ bones[bone].head
    else:                                   # the whole body: from the floor to the top of the head
        hips = world @ bones['Hips'].head
        target = Vector((hips.x, hips.y, (low + high) / 2))
    old = bpy.data.objects.get('Camera')
    if old:                                 # one camera, moved for each picture of a sheet
        bpy.data.objects.remove(old)
    camera = bpy.data.objects.new('Camera', bpy.data.cameras.new('Camera'))
    bpy.context.scene.collection.objects.link(camera)
    camera.data.type, camera.data.ortho_scale = 'ORTHO', share * height
    camera.location = target + Vector((math.cos(angle), math.sin(angle), .12)).normalized() * 5 * height
    camera.rotation_euler = (target - camera.location).to_track_quat('-Z', 'Y').to_euler()
    bpy.context.scene.camera = camera


def render(character, clip, frame, picture, version='fixed', side='front', part='body'):
    rig, original = load(character, clip)
    shown = repair.repaired_copy(bpy.context, rig, character, clip) if version == 'fixed' else original
    picture_of(rig, original, shown, clip, frame, side, part, picture, SIZE)


def load(character, clip):
    """A new scene with the character playing its original animation. Returns the skeleton and that action."""
    context = bpy.context
    rig = stage.new_scene(context, character)
    original = library.import_action(context, rig, paths.character_folder(character) / f'{character}@{clip}.fbx')
    stage.show(context, rig, original, clip)
    return rig, original


def picture_of(rig, original, shown, clip, frame, side, part, picture, size):
    """Render shown at frame. The camera is aimed on the original, so both versions get the same view."""
    context, scene = bpy.context, bpy.context.scene
    stage.show(context, rig, original, clip)
    scene.frame_set(int(frame))
    _aim(rig, side, part)
    if shown is not original:
        stage.show(context, rig, shown, clip)
        scene.frame_set(int(frame))
    if os.environ.get('MM_RENDER') == 'cpu':
        _cpu(scene)
    else:
        scene.render.engine = 'BLENDER_WORKBENCH'
        scene.display.shading.color_type = 'TEXTURE'
    scene.render.resolution_x = scene.render.resolution_y = size
    scene.render.filepath = str(picture)
    bpy.ops.render.render(write_still=True)


def _cpu(scene):
    """Render without the graphics card. A sandboxed agent (Codex) may not use it: Blender would abort when it tried."""
    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'CPU'
    scene.cycles.samples = 16
    scene.cycles.use_denoising = False
    if not scene.world:
        scene.world = bpy.data.worlds.new('Light')
    scene.world.use_nodes = True
    background = scene.world.node_tree.nodes.get('Background')
    if background:
        background.inputs['Color'].default_value = (.8, .8, .85, 1)
        background.inputs['Strength'].default_value = 1.2


def main(args):
    if len(args) < 4:
        raise SystemExit(__doc__)
    render(*args)
