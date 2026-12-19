"""Compare: the original beside the version on screen, in two panes of the same scene.

The main pane shows the character the Mender window works on (marks, problems, export), at the version picked with Undo
and Redo. Compare opens a second pane on its left with a copy of the character playing the original, far off to the
side so neither pane sees the other's copy. The scene's frame drives both, so they stay in step."""
import bpy
from mathutils import Vector

from . import overlay
from . import pose_marks
from . import skin_fix

AWAY = Vector((80., 0., 0.))        # where the copy stands: out of sight of the main pane
NEAR = 1e-4                         # smaller view changes are rounding, not the user
SHARE = .5                          # the share of the width the original's pane takes
ORIGINAL, FIXED = (.55, .78, 1., 1.), (.45, .9, .5, 1.)
viewer = None


class Panes:
    """Which versions are open, and the second pane while there is one. It starts with one pane; Compare adds the original.
    close is the Close button on the original's pane, in window pixels: x, y, width, height."""
    original, fixed = False, True
    twin = None
    close = None
    synced = None   # the main pane's view when the two last agreed: rotation, distance, location


def twin_area():
    """The pane showing the copy, if it is still on screen."""
    screen = bpy.context.window_manager.windows[0].screen
    return Panes.twin if Panes.twin and any(a == Panes.twin for a in screen.areas) else None


def both():
    return Panes.original and Panes.fixed


def toggle(which):
    """Close or open one version's pane. The last one open stays."""
    if which == 'original' and (Panes.fixed or not Panes.original):
        Panes.original = not Panes.original
    elif which == 'fixed' and (Panes.original or not Panes.fixed):
        Panes.fixed = not Panes.fixed
    viewer.state().fixed = Panes.fixed
    layout()


def only(fixed):
    """Show just one version, in one pane."""
    Panes.original, Panes.fixed = not fixed, fixed
    viewer.state().fixed = fixed
    layout()


def layout():
    """Open or close the second pane to match, and give the copy the original animation."""
    if viewer.state().fixed != Panes.fixed:
        viewer.state().fixed = Panes.fixed        # the main pane shows fixed whenever fixed is open
    area = twin_area()
    if both() and not area:
        _split()
    elif not both() and area:
        with bpy.context.temp_override(window=bpy.context.window_manager.windows[0], area=area):
            bpy.ops.screen.area_close()
        Panes.twin = Panes.synced = None
    refresh()


def _split():
    window, main = bpy.context.window_manager.windows[0], viewer.view()
    before = set(window.screen.areas[:])
    with bpy.context.temp_override(window=window, area=main):
        bpy.ops.screen.area_split(direction='VERTICAL', factor=SHARE)
    new = next(a for a in window.screen.areas if a not in before)
    # The new pane is the copy's, on the left, so the fixed one stays beside the chat.
    Panes.twin, Panes.synced = (new if new.x < main.x else main), None    # a new pane starts from the main pane's view
    for pane in (new, main):
        pose_marks.hide_bars(window, pane)
        marks = pane.spaces.active.overlay
        marks.show_text = marks.show_object_origins = marks.show_relationship_lines = False


# ---------- the copy ----------

def _copy():
    """The copy of the character in this scene, made once."""
    rig, scene = viewer.rig(), bpy.context.scene
    twin = scene.get('mm_twin')
    if twin and twin.name in scene.objects:
        return twin
    twin = rig.copy()
    twin.animation_data_create()
    twin['mm_twin'] = True
    scene.collection.objects.link(twin)
    for child in rig.children:
        part = child.copy()
        if part.type == 'MESH':         # its own skin, without the skin fixes the fixed version plays
            part.data = child.data.copy()
            skin_fix.strip(part)
        part.parent = twin
        for modifier in part.modifiers:
            if modifier.type == 'ARMATURE':
                modifier.object = twin
        scene.collection.objects.link(part)
    twin.location = rig.location + AWAY
    scene['mm_twin'] = twin
    return twin


def refresh():
    """Put the original animation on screen on the copy, or hide it when its pane is closed."""
    if not viewer.rig():
        return
    twin = _copy()
    shown = both()
    for obj in (twin, *twin.children):
        obj.hide_set(not shown)
        obj.hide_viewport = not shown
    if not shown:
        return
    action = viewer._action(viewer.clip_name(), False)
    twin.animation_data.action = action
    if action.slots:
        twin.animation_data.action_slot = action.slots[0]
    follow()


def follow():
    """The copy's pane looks at the copy exactly as the main pane looks at the character."""
    area, window = twin_area(), bpy.context.window_manager.windows[0]
    for pane in (area, viewer.view()):
        if pane and pose_marks.bars_shown(pane):
            pose_marks.hide_bars(window, pane)     # Blender may bring them back when it first draws a new pane
    if not area or not viewer.view():
        return
    main, side = viewer.view().spaces.active.region_3d, area.spaces.active.region_3d
    if Panes.synced:
        _lead_from_original(main, side)
    where = main.view_location + AWAY
    if not (side.view_rotation == main.view_rotation and side.view_distance == main.view_distance
            and side.view_location == where):
        side.view_rotation, side.view_distance, side.view_location = main.view_rotation, main.view_distance, where
        area.tag_redraw()
    Panes.synced = main.view_rotation.copy(), main.view_distance, main.view_location.copy()


def _lead_from_original(main, side):
    """Zooming, moving or turning the original's pane does the same to the main pane, so the two never disagree.
    Changes are taken as differences, so the main pane following a part while it plays is kept too."""
    turn, distance, location = Panes.synced
    moved = side.view_location - AWAY - location
    if moved.length > NEAR * distance:
        main.view_location += moved
    if abs(side.view_distance - distance) > NEAR * distance:
        main.view_distance = side.view_distance
    if side.view_rotation.rotation_difference(turn).angle > NEAR:
        main.view_rotation = side.view_rotation


# ---------- banners ----------

def banner(area, region, top):
    """A clear name at the top of each pane: which version it is."""
    k = bpy.context.preferences.system.ui_scale
    name = viewer.version_name(main=area != twin_area())
    text, colour = ('ORIGINAL  ·  as in your file', ORIGINAL) if name == 'Original' else ('FIXED  ·  ' + name, FIXED)
    height = 40 * k
    overlay.box(0, top - height, region.width, height)
    overlay.box(0, top - height, region.width, 3 * k, colour)
    overlay.text(18 * k, top - 28 * k, 18 * k, colour, text)
    if area == twin_area():
        _close_button(region, top - height, k)


def _close_button(region, bottom, k):
    """An X on the original's pane ends the comparison."""
    w = h = 26 * k
    x, y = region.width - w - 10 * k, bottom + 8 * k
    overlay.close_button(x, y, w, k)
    Panes.close = (region.x + x, region.y + y, w, h)


def close_clicked(event):
    """True if this click is on Close: the comparison pane is closed."""
    if not twin_area() or not Panes.close:
        return False
    x, y, w, h = Panes.close
    if not (x <= event.mouse_x <= x + w and y <= event.mouse_y <= y + h):
        return False
    Panes.close = None
    toggle('original')
    return True


def register(module):
    global viewer
    viewer = module
