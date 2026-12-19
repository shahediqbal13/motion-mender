"""A scene for one character: the character, a dark background and a camera that frames it."""
import bpy
from mathutils import Vector

from . import library


def performer(scene=None):
    """The character's armature in this scene."""
    return (scene or bpy.context.scene).get('mm_rig')


def show(context, rig, action, label):
    """Play action on the character. label is the animation's name, kept on the action for the checks."""
    action['mm_actor'] = rig.get('mm_character', rig.name)      # a file's own skeleton has no name of ours
    action['mm_clip'] = label
    from . import skin_fix              # here, as skin_fix needs this module to measure the skin
    skin_fix.show(rig)
    library.play(context, rig, action)


def _frame_view(context):
    """Solid textured shading, no grid or bones, and a camera on the character's front."""
    for area in context.screen.areas:
        if area.type != 'VIEW_3D':
            continue
        view = area.spaces.active
        view.shading.type = 'SOLID'
        view.shading.color_type = 'TEXTURE'
        view.shading.studio_light = 'paint.sl'
        overlay = view.overlay
        overlay.show_floor = overlay.show_ortho_grid = overlay.show_bones = overlay.show_cursor = False
        overlay.show_axis_x = overlay.show_axis_y = False
        rv = view.region_3d
        rv.view_distance = 1.78
        rv.view_perspective = 'ORTHO'
        rv.view_rotation = Vector((-1, 1, -.18)).to_track_quat('-Z', 'Y')
        rv.view_location = Vector((0, 0, .51)) + rv.view_rotation @ Vector((.14, 0, 0))


def new_scene(context, name):
    """Make a new scene with the character called name in it, and switch to it. Returns its armature.
    In a background Blender, which has no window to switch, it empties the current scene and uses that."""
    window = context.window
    if window:
        previous, scene = window.scene, bpy.data.scenes.new(name)
        window.scene = scene
    else:
        previous, scene = None, context.scene
        for obj in list(scene.objects):
            bpy.data.objects.remove(obj)
    try:
        rig = library.load_character(context, name)
        from . import check_mesh            # here: check_mesh needs this module to pose the character
        check_mesh.game_bones(rig)
        scene['mm_rig'] = rig
        rig['mm_stance'] = rig.animation_data.action
        show(context, rig, rig['mm_stance'], 'Stance')
        scene.world = bpy.data.worlds.new('Background')
        scene.world.color = (.04, .055, .085)
        if context.screen:
            _frame_view(context)
        return rig
    except Exception:
        if previous:
            window.scene = previous
            bpy.data.scenes.remove(scene)
        raise
