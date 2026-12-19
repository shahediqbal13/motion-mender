"""Make the demo character, Mannequin, in the work folder: a simple body built from shapes, with a standard-named
skeleton made here, an Idle and a Wave whose right wrist twists too far in the middle. The Mender window's test character and the tests use it, so they need no download.

    blender -b --factory-startup --python launch.py -- demo"""
import math
from pathlib import Path
import tempfile

import bpy
from mathutils import Quaternion, Vector

from . import importer
from . import library
from . import paths
from .motion_export import export_clip

NAME = 'Mannequin'
FRAMES = 60
SKIN = (.86, .62, .45, 1.)


def _part(kind, size, place, name):
    if kind == 'ball':
        bpy.ops.mesh.primitive_uv_sphere_add(radius=1, location=place, segments=24, ring_count=12)
    else:
        bpy.ops.mesh.primitive_cube_add(size=2, location=place)
    obj = bpy.context.object
    obj.scale, obj.name = size, name
    return obj


def _body():
    """A 1.8 m figure in a T-pose, facing -Y, its feet on the floor. Boxes and balls joined into one mesh."""
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj)
    parts = [
        _part('ball', (.13, .14, .16), (0, 0, 1.64), 'head'),
        _part('box', (.05, .05, .06), (0, 0, 1.46), 'neck'),
        _part('box', (.19, .11, .26), (0, 0, 1.16), 'chest'),
        _part('box', (.16, .10, .12), (0, 0, .92), 'hips'),
    ]
    for side in (1, -1):
        parts += [
            _part('box', (.40, .055, .055), (side * .58, 0, 1.36), 'arm'),
            _part('box', (.09, .035, .07), (side * 1.07, 0, 1.36), 'hand'),
            _part('box', (.07, .07, .42), (side * .10, 0, .44), 'leg'),
            _part('box', (.06, .13, .04), (side * .10, -.06, .04), 'foot'),
        ]
    bpy.ops.object.select_all(action='DESELECT')
    for obj in parts:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = parts[0]
    bpy.ops.object.join()
    body = bpy.context.object
    body.name = NAME
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    remesh = body.modifiers.new('Even', 'REMESH')         # many even faces bend well, as a real model does
    remesh.mode, remesh.voxel_size = 'VOXEL', .02
    bpy.ops.object.modifier_apply(modifier=remesh.name)
    material = bpy.data.materials.new('Skin')
    material.diffuse_color = SKIN
    body.data.materials.append(material)
    return body


def _skeleton(body):
    """Standard-named bones at the body's joints (it faces -Y, arms along X), bound with Blender's automatic weights."""
    rig = bpy.data.objects.new(f'{NAME}_rig', bpy.data.armatures.new(f'{NAME}_rig'))
    bpy.context.scene.collection.objects.link(rig)
    bpy.ops.object.select_all(action='DESELECT')
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT')
    up, forward = Vector((0, 0, 1)), Vector((0, -1, 0))
    bones = {'Hips': ((0, .92), (0, 1.02), None), 'Spine': ((0, 1.02), (0, 1.12), 'Hips'),
             'Spine1': ((0, 1.12), (0, 1.24), 'Spine'), 'Spine2': ((0, 1.24), (0, 1.40), 'Spine1'),
             'Neck': ((0, 1.40), (0, 1.50), 'Spine2'), 'Head': ((0, 1.50), (0, 1.80), 'Neck')}
    for side, x in (('Left', 1), ('Right', -1)):
        bones.update({
            side + 'Shoulder': ((.05 * x, 1.36), (.18 * x, 1.36), 'Spine2'),
            side + 'Arm': ((.18 * x, 1.36), (.58 * x, 1.36), side + 'Shoulder'),
            side + 'ForeArm': ((.58 * x, 1.36), (.98 * x, 1.36), side + 'Arm'),
            side + 'Hand': ((.98 * x, 1.36), (1.14 * x, 1.36), side + 'ForeArm'),
            side + 'UpLeg': ((.10 * x, .88), (.10 * x, .46), 'Hips'),
            side + 'Leg': ((.10 * x, .46), (.10 * x, .07), side + 'UpLeg'),
        })
    edit = rig.data.edit_bones
    for name, ((x1, z1), (x2, z2), parent) in bones.items():
        bone = edit.new(name)
        bone.head, bone.tail = (x1, 0, z1), (x2, 0, z2)
        bone.align_roll(up if 'Arm' in name or 'Hand' in name or 'Shoulder' in name else forward)
        if parent:
            bone.parent = edit[parent]
    for side, x in (('Left', .10), ('Right', -.10)):     # feet point forward, so they need y
        foot = edit.new(side + 'Foot')
        foot.head, foot.tail, foot.parent = (x, 0, .07), (x, -.12, .03), edit[side + 'Leg']
        toe = edit.new(side + 'ToeBase')
        toe.head, toe.tail, toe.parent = (x, -.12, .03), (x, -.19, .03), foot
        for bone in (foot, toe):
            bone.align_roll(up)
    bpy.ops.object.mode_set(mode='OBJECT')
    body.select_set(True)
    rig.select_set(True)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.parent_set(type='ARMATURE_AUTO')
    return rig


def _face_plus_x(rig):
    """Turn the built figure from facing -Y to facing +X, the way Motion Mender's characters stand."""
    rig.rotation_euler.z = math.pi / 2
    bpy.ops.object.select_all(action='DESELECT')
    for obj in (rig, *rig.children):
        obj.select_set(True)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=False)


def _turn(bone, axis, degrees):
    """A rotation around an armature-space axis, as the bone's own rotation."""
    local = bone.bone.matrix_local.to_3x3().inverted() @ Vector(axis)
    return Quaternion(local, math.radians(degrees))


def _wave(rig):
    """Raise the right forearm and wave. Around frame 30 the wrist bends far past what a wrist can do."""
    bones = {b.name.rsplit(':', 1)[-1]: b for b in rig.pose.bones}
    action = bpy.data.actions.new('Wave')
    rig.animation_data_create().action = action
    for bone in rig.pose.bones:
        bone.rotation_mode = 'QUATERNION'
    forward = (1, 0, 0)                                 # the character faces +X, its right arm points to -Y
    for frame in range(1, FRAMES + 1):
        t = (frame - 1) / (FRAMES - 1)
        up = math.sin(math.pi * t)                      # arm up and down again
        wave = math.sin(6 * math.pi * t) * up           # three waves while it is up
        fault = max(0., 1 - abs(frame - 30) / 10) ** .5
        poses = {'RightArm': _turn(bones['RightArm'], forward, -20 * up),
                 'RightForeArm': _turn(bones['RightForeArm'], forward, -80 * up + 25 * wave),
                 'RightHand': _turn(bones['RightHand'], (0, 0, 1), 150 * fault)}
        for name, rotation in poses.items():
            bone = bones[name]
            bone.rotation_quaternion = rotation
            bone.keyframe_insert('rotation_quaternion', frame=frame)
    return action


def make(work=None):
    """Write the character into the work folder (or the given one). Returns its folder."""
    if work:
        paths.reload_from(work)
    with tempfile.TemporaryDirectory() as temp:
        model = Path(temp) / f'{NAME}.glb'
        rig = _skeleton(_body())
        _face_plus_x(rig)
        bpy.ops.export_scene.gltf(filepath=str(model), export_format='GLB')
        importer.convert([model], NAME)
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj)
    context = bpy.context
    rig, _ = library._import(paths.character_folder(NAME) / f'{NAME}_rigged.fbx')
    context.scene.render.fps = 30
    action = _wave(rig)
    export_clip(context, rig, action, 1, FRAMES, str(paths.character_folder(NAME) / f'{NAME}@Wave.fbx'))
    return paths.character_folder(NAME)


def main(args):
    make(*args[:1])
    print('IMPORTED', NAME)
