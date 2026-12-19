"""The characters in the work folder: list them, load one into the scene, and read their animations."""
from contextlib import contextmanager
import math

import bpy

from . import paths
from .motion_export import write_action
from .skeleton import Skeleton

IMAGES = {'.png', '.jpg', '.jpeg', '.tga', '.webp'}

FPS = 30        # the Mender window plays every animation at this rate; its frames, and so a fix's frames, count in it


def characters():
    """Names of the characters in the work folder that have a model and an Idle animation."""
    top = paths.CHARACTERS
    if not top.is_dir():
        return []
    return sorted(p.name for p in top.iterdir()
                  if (p / f'{p.name}_rigged.fbx').is_file() and (p / f'{p.name}@Idle.fbx').is_file())


def clips(name):
    """The animations of a character, Idle first."""
    found = sorted(p.stem.split('@', 1)[1] for p in paths.character_folder(name).glob(f'{name}@*.fbx'))
    return sorted(found, key=lambda clip: clip != 'Idle')


def _import(path):
    if not path.is_file():
        raise ValueError(f'Missing model {path.name}')
    before = set(bpy.data.objects)
    bpy.ops.import_scene.fbx(filepath=str(path), automatic_bone_orientation=False,
                             use_image_search=False)
    objects = set(bpy.data.objects) - before
    rigs = [obj for obj in objects if obj.type == 'ARMATURE']
    if len(rigs) != 1:
        raise ValueError(f'Expected one armature in {path.name}')
    return rigs[0], objects


@contextmanager
def _clip(context, path):
    # Blender changes the scene frame rate to the FBX rate on import.
    scene = context.scene
    previous = scene.frame_current, scene.frame_subframe
    fps = scene.render.fps, scene.render.fps_base
    selected, active = list(context.selected_objects), context.view_layer.objects.active
    data = [bpy.data.objects, bpy.data.actions, bpy.data.armatures, bpy.data.meshes]
    originals = [set(items) for items in data]
    try:
        try:
            src, _ = _import(path)
        finally:
            # Do not sweep up objects created by frame handlers during playback.
            imported = [set(items) - prior for items, prior in zip(data, originals)]
        action = src.animation_data and src.animation_data.action
        if not action:
            raise NoAnimation(f'No animation in {path.name}')
        yield src, action.frame_range, scene.render.fps / scene.render.fps_base
    finally:
        for items, owned in zip(data, imported):
            for item in set(items) & owned:
                if items is data[0]:
                    items.remove(item, do_unlink=True)
                elif item.users <= item.use_fake_user:     # FBX takes come with a fake user, so they would stay
                    items.remove(item)
        scene.render.fps, scene.render.fps_base = fps
        for obj in selected:
            obj.select_set(True)
        context.view_layer.objects.active = active
        scene.frame_set(previous[0], subframe=previous[1])


class NoAnimation(ValueError):
    """The file holds a model or a skeleton, but no animation."""


def import_action(context, rig, path, *, stance=False):
    """Read an FBX animation of rig's skeleton onto rig as a new action, pose by pose, so a file whose skeleton rests
    differently still gives the same motion. stance: read only one early frame, to get the character standing still."""
    if context.mode != 'OBJECT':
        raise ValueError('Use Object mode')
    scene = context.scene
    fps = scene.render.fps / scene.render.fps_base
    skeleton = Skeleton(rig)
    previous, curves = {}, {}
    with _clip(context, path) as (src, bounds, rate):
        first, last = bounds
        if set(src.pose.bones.keys()) != set(rig.pose.bones.keys()):
            raise ValueError('Choose a clip for the current character')
        steps = max(1, round((last-first)*fps/rate))
        for index in range(1 if stance else steps+1):
            t = min(first+4, last) if stance else first+(last-first)*index/steps
            scene.frame_set(math.floor(t), subframe=t-math.floor(t))
            skeleton.pose = {k: src.pose.bones[b.name].matrix.copy() for k,b in skeleton.bones.items()}
            skeleton.sample(curves, previous)
    label = path.stem.split('@')[-1]
    action = write_action(rig, 1, 'Stance' if stance else label, curves)
    action['mm_file_frames'] = (first, last, steps)     # frame m here plays the file's first + (m-1)*(last-first)/steps
    return action


def play(context, rig, action):
    """Swap takes and keep older versions in the file for comparison."""
    if not action or len(action.slots) != 1:
        raise ValueError("Choose a single-slot action")
    anim = rig.animation_data_create()
    if anim.action:
        anim.action.use_fake_user = True
    anim.action = action
    anim.action_slot = action.slots[0]
    scene = context.scene
    scene.use_preview_range = False
    first, last = (round(t) for t in action.frame_range)
    scene.frame_start, scene.frame_end = first, max(first+1, last)
    scene.frame_set(first)


def _texture(name, folder, objects):
    """Give the model its colour picture, if the folder has one."""
    picture = next((p for p in folder.glob(f'Textures/{name}_Color.*') if p.suffix.lower() in IMAGES), None)
    if not picture:
        return
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    nodes = material.node_tree.nodes
    texture = nodes.new('ShaderNodeTexImage')
    texture.image = bpy.data.images.load(str(picture), check_existing=True)
    nodes.active = texture
    material.node_tree.links.new(texture.outputs['Color'], nodes.get('Principled BSDF').inputs['Base Color'])
    for obj in objects:
        if obj.type == 'MESH':
            obj.data.materials.clear()
            obj.data.materials.append(material)


def load_character(context, name):
    """Load a character from the work folder into the scene, standing in the first pose of its Idle.
    Returns the armature. Its 'Stance' action is that one standing pose."""
    if context.mode != 'OBJECT' or name not in characters():
        raise ValueError(f'No character called {name} in {paths.CHARACTERS}')
    folder = paths.character_folder(name)
    rig, objects = _import(folder / f'{name}_rigged.fbx')
    rig['mm_character'] = name
    for bone in rig.pose.bones:
        bone.rotation_mode = 'QUATERNION'
    _texture(name, folder, objects)
    context.scene.render.fps, context.scene.render.fps_base = FPS, 1
    context.view_layer.objects.active = rig
    for obj in objects:
        obj.select_set(obj == rig)
    stance = import_action(context, rig, folder / f'{name}@Idle.fbx', stance=True)
    stance.name = 'Stance'
    play(context, rig, stance)
    return rig
