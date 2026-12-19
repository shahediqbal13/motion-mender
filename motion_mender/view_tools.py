"""Mouse and keys over the character.

A click marks a spot or selects a box. Dragging a box moves it over the skin, its handles resize it, and dragging elsewhere
turns the character. With Shift they select more boxes. A right click opens
a menu. R, G and Z turn, move and zoom with the mouse until the next click."""
import math

import bpy
from bpy_extras.view3d_utils import region_2d_to_location_3d
from mathutils import Quaternion, Vector

from . import overlay
from . import pose_marks
from . import work_preview

DRAG = 6                    # pixels before a press counts as a drag
TURN, ZOOM = .4, .006       # degrees, and share of the distance, per pixel of mouse movement
SHADE, EDGE = (1, .8, .25, .12), 2
TOOLS = {'turn': 'Rotate', 'move': 'Move', 'zoom': 'Zoom'}
POINTERS = {'turn': 'HAND', 'move': 'SCROLL_XY', 'zoom': 'ZOOM_IN'}     # the mouse pointer while a tool follows the mouse
KEYS = {'R': ('tool', 'turn'), 'G': ('tool', 'move'), 'Z': ('tool', 'zoom'), 'A': ('chooseall',), 'X': ('delete',),
        'ZERO': ('reset',), 'NUMPAD_0': ('reset',)}
viewer = viewer_chat = None


class Mouse:
    press = None            # where the left button went down on the character's side, in window pixels
    at = None               # the other corner of the box being drawn
    box = turned = False    # what the drag since the press does
    tool, last = '', None   # turn, move or zoom while it follows the mouse
    anchor = None           # what the zoom tool zooms toward, in window pixels
    pointer = None          # where the mouse was at the last event, in window pixels
    menu_at = None          # where the last right click opened the menu
    before = None           # the view to return to on Esc
    spot = None             # the skin under the last right click
    menu = False
    over = None             # the box under the pointer
    held = None             # the box being dragged: (box, handle or (0, 0), pointer to its middle, how it was before)


def _space():
    return viewer.view().spaces.active.region_3d


def _region():
    return pose_marks.window_region(viewer.view())


# ---------- selecting ----------

def chosen():
    return [m for m in viewer_chat.marks_here() if m.get('on')]


def choose(marks, add=False):
    """Select these boxes. With Shift the others stay selected, and a selected one is let go."""
    for mark in viewer_chat.marks_here():
        hit = any(mark is m for m in marks)
        mark['on'] = hit != bool(mark.get('on')) if add and hit else hit or add and bool(mark.get('on'))


def choose_all():
    choose(viewer_chat.marks_here())


def delete():
    viewer_chat.unmark(chosen())


def _box():
    (ax, ay), (bx, by) = Mouse.press, Mouse.at
    return min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)


def _boxed():
    left, low, right, top = _box()
    region, space = _region(), _space()
    found = []
    for mark in viewer_chat.marks_here():
        at, _ = pose_marks.rect(mark, region, space)
        if at and left <= at.x + region.x <= right and low <= at.y + region.y <= top:
            found.append(mark)
    return found


# ---------- turning, moving and zooming with the mouse ----------

def tool(name, at=None):
    """The view follows the mouse until a click. Esc or a right click puts it back. Picked from the menu, it starts where
    the menu was opened, so the pointer is on the spot that was clicked, not on the menu item."""
    space, window = _space(), bpy.context.window
    if at and window:
        window.cursor_warp(*at)
    Mouse.tool, Mouse.last, Mouse.anchor = name, None, at or Mouse.pointer
    Mouse.before = space.view_rotation.copy(), space.view_location.copy(), space.view_distance
    if window:
        window.cursor_modal_set(POINTERS[name])


def _end_tool():
    Mouse.tool = ''
    if bpy.context.window:
        bpy.context.window.cursor_modal_restore()


def _zoom_toward(at, factor):
    """Zoom so that what is under the pointer stays under it. Outside the pane it zooms around the middle."""
    space, region = _space(), _region()
    if at and 0 <= at[0] - region.x < region.width and 0 <= at[1] - region.y < region.height:
        point = region_2d_to_location_3d(region, space, (at[0] - region.x, at[1] - region.y), space.view_location)
        space.view_location = point + (space.view_location - point) * factor
    space.view_distance *= factor


def _drag(how, x, y):
    (dx, dy), space = (x - Mouse.last[0], y - Mouse.last[1]), _space()
    if how == 'turn':
        space.view_rotation = (Quaternion((0, 0, 1), math.radians(-dx * TURN)) @ space.view_rotation
                               @ Quaternion((1, 0, 0), math.radians(dy * TURN)))
    elif how == 'move':
        step = space.view_rotation @ Vector((dx, dy, 0))
        space.view_location -= step / pose_marks.scale_at(_region(), space, space.view_location)
    else:
        _zoom_toward(Mouse.anchor, math.exp(-(dx + dy) * ZOOM))


def _use_tool(event):
    if event.type in {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'}:
        here = event.mouse_x, event.mouse_y
        if Mouse.last:
            _drag(Mouse.tool, *here)
        Mouse.last = here
    elif event.value == 'PRESS' and event.type in {'ESC', 'RIGHTMOUSE'}:
        space = _space()
        space.view_rotation, space.view_location, space.view_distance = Mouse.before
        _end_tool()
    elif event.value == 'PRESS' and event.type in {'LEFTMOUSE', 'RET', 'NUMPAD_ENTER'}:
        _end_tool()
    elif event.value == 'PRESS' and KEYS.get(event.type, ('',))[0] == 'tool':
        tool(KEYS[event.type][1])
    elif 'WHEEL' in event.type or 'TRACKPAD' in event.type:
        return False
    return True


def reset():
    viewer.state().focus = 'BODY'
    viewer.look('SIDE')


# ---------- events ----------

def handle(event, over):
    """Over is True with the pointer on the character's side. Returns True when the event was for this side."""
    Mouse.pointer = event.mouse_x, event.mouse_y
    if work_preview.Large.path and event.value == 'PRESS' and (event.type == 'ESC' or over and event.type == 'LEFTMOUSE'):
        work_preview.close()
        return True
    if Mouse.tool:
        return _use_tool(event)
    if Mouse.held and event.type == 'ESC':
        Mouse.held[0].update(Mouse.held[3])
        Mouse.held = Mouse.press = None
        return True
    if event.type == 'LEFTMOUSE':
        return _left(event, over)
    if event.type == 'RIGHTMOUSE':
        return _right(event, over)
    if event.type == 'MOUSEMOVE':
        return _moved(event, over)
    return event.value == 'PRESS' and _key(event)


CURSORS = {(0, 0): 'HAND', (1, 0): 'MOVE_X', (0, 1): 'MOVE_Y'}


def _mark(event):
    """The box under the mouse and the handle it would hold."""
    region = _region()
    return pose_marks.mark_at(viewer_chat.marks_here(), region, _space(), event.mouse_x - region.x, event.mouse_y - region.y)


def _grab(mark, side, event):
    region = _region()
    middle, _ = pose_marks.rect(mark, region, _space())
    Mouse.press = event.mouse_x, event.mouse_y
    Mouse.held = mark, side, (middle.x + region.x - event.mouse_x, middle.y + region.y - event.mouse_y), dict(mark)


def _carry(x, y):
    """Slide the box over the skin, or move the edges its handle holds. Beside the character a box waits at the last spot."""
    mark, side, (dx, dy), before = Mouse.held
    if mark == before and math.dist((x, y), Mouse.press) <= DRAG:
        return                                  # an unsteady click must not move it
    region = _region()
    if side != (0, 0):
        pose_marks.resize(mark, region, _space(), side, x - region.x, y - region.y)
        return
    spot = pose_marks.under_mouse(viewer.rig(), viewer.view(), x + dx, y + dy)
    if spot:
        mark.update({**spot, 'size': mark['size'], 'tall': mark.get('tall', mark['size'])})


def _pointer(side):
    """Show what a drag would do: move the box, or pull an edge or a corner."""
    window = bpy.context.window
    if window:
        window.cursor_set('DEFAULT' if side is None else CURSORS.get((abs(side[0]), abs(side[1])), 'SCROLL_XY'))


def _moved(event, over):
    here = event.mouse_x, event.mouse_y
    if not Mouse.press:
        mark, side = _mark(event) if over else (None, None)
        _pointer(side)
        if mark is not Mouse.over:
            Mouse.over = mark
            viewer.view().tag_redraw()
        return False
    if Mouse.held:
        _carry(*here)
        return True
    if not Mouse.box and not Mouse.turned and math.dist(here, Mouse.press) <= DRAG:
        return True
    if event.shift and not Mouse.turned or Mouse.box:
        Mouse.box, Mouse.at = True, here
    else:
        Mouse.turned = True
        _drag('turn', *here)
    Mouse.last = here
    return True


def _left(event, over):
    if event.value == 'PRESS' and over:
        mark, side = _mark(event)
        if mark:
            choose([mark], event.shift)
            viewer_chat.Draft.typing = False    # the next key is for the box
            if not event.shift:
                _grab(mark, side, event)
        else:
            Mouse.press = Mouse.last = event.mouse_x, event.mouse_y
            Mouse.box = Mouse.turned = False
        return True
    if event.value == 'RELEASE' and Mouse.held:
        mark, _, _, before = Mouse.held
        Mouse.held = Mouse.press = None
        if mark != before:
            viewer.guarded(viewer_chat.retake)
        return True
    if event.value == 'RELEASE' and Mouse.press:
        if Mouse.box:
            choose(_boxed() + chosen())
            viewer_chat.Draft.typing = False
        elif not Mouse.turned:
            spot = pose_marks.under_mouse(viewer.rig(), viewer.view(), *Mouse.press)
            if spot:
                viewer.guarded(viewer.ACTIONS['mark'], spot)
            else:
                choose([])
                viewer_chat.Draft.typing = False
        Mouse.press = Mouse.at = None
        Mouse.box = Mouse.turned = False
        return True
    return over


def _right(event, over):
    if event.value == 'PRESS' and over:
        mark, _ = _mark(event)
        if mark and not mark.get('on'):
            choose([mark])
        Mouse.spot = None if mark else pose_marks.under_mouse(viewer.rig(), viewer.view(), event.mouse_x, event.mouse_y)
        Mouse.menu, Mouse.menu_at = True, (event.mouse_x, event.mouse_y)
        return True
    if event.value == 'RELEASE' and Mouse.menu:
        Mouse.menu = False                      # opened on the press, the menu would take the release as a choice
        bpy.ops.wm.call_menu('INVOKE_DEFAULT', name='MM_MT_view')
        return True
    return over


def _key(event):
    """Delete works while writing too. Letters only do when the chat box does not have the keyboard."""
    draft = viewer_chat.Draft
    if event.type == 'DEL' or event.type == 'BACK_SPACE' and not (draft.typing and draft.text):
        if chosen():
            delete()
            return True
        return False
    if draft.typing or event.ctrl or event.oskey or event.alt or event.type not in KEYS:
        return False
    action, *value = KEYS[event.type]
    viewer.guarded(viewer.ACTIONS[action], *value)
    return True


def mark_here():
    if Mouse.spot:
        viewer_chat.mark(Mouse.spot)


# ---------- on screen ----------

def draw(region):
    if Mouse.at:
        left, low, right, top = _box()
        x, y, w, h = left - region.x, low - region.y, right - left, top - low
        overlay.box(x, y, w, h, SHADE)
        for bar in ((x, y, w, EDGE), (x, y + h, w, EDGE), (x, y, EDGE, h), (x + w, y, EDGE, h)):
            overlay.box(*bar, overlay.GOLD)
    work_preview.draw_large(region, bpy.context.preferences.system.ui_scale)


def hint():
    """What the keyboard and mouse do right now."""
    if Mouse.tool:
        return f'{TOOLS[Mouse.tool]}: move the mouse, click to finish, Esc to cancel'
    if viewer_chat.Draft.typing:
        return 'Typing in the chat. Esc: shortcuts'
    if Mouse.held:
        return 'Drag the box to the right spot, or its handles to resize it. Esc: put it back'
    if chosen():
        return 'Drag: move box   Handles: resize   Delete: remove   Shift+click or Shift+drag: select more   Right-click: menu'
    return 'Click: mark   Drag: rotate   Scroll: zoom   Space: play   Right-click: menu'


class MM_MT_view(bpy.types.Menu):
    bl_label = 'Character'

    def draw(self, context):
        menu, button, marks, picked = self.layout, viewer._button, viewer_chat.marks_here(), len(chosen())
        if picked:
            button(menu, f'Delete {picked} markers' if picked > 1 else 'Delete marker', 'delete', 'Delete', icon='TRASH')
            button(menu, 'Check and fix the markers', 'send', 'Send all markers to the agent', icon='TOOL_SETTINGS')
        if Mouse.spot:
            button(menu, 'Mark this spot', 'markhere', 'Click', icon='ADD')
        if marks:
            button(menu, 'Select all markers', 'chooseall', 'A')
            button(menu, 'Clear all markers', 'clear', 'Also clears the text in the chat box')
        menu.separator()
        for key, (name, icon) in {'R': ('turn', 'ORIENTATION_GIMBAL'), 'G': ('move', 'VIEW_PAN'), 'Z': ('zoom', 'VIEW_ZOOM')}.items():
            button(menu, f'{TOOLS[name]}   ({key})', 'menutool:' + name, 'Follows the mouse until you click', icon=icon)
        button(menu, 'Reset view   (0)', 'reset', 'The whole body from the side the player sees', icon='HOME')
        menu.separator()
        for side in ('FRONT', 'SIDE', 'BACK'):
            button(menu, side.title(), 'look:' + side)
        menu.separator()
        button(menu, 'Pause' if viewer.Player.playing else 'Play', 'play', 'Space')
        button(menu, 'Show original' if viewer.state().fixed else 'Show fixed', 'swap')


def register(module, chat_module):
    global viewer, viewer_chat
    viewer, viewer_chat = module, chat_module
    bpy.utils.register_class(MM_MT_view)
    viewer.ACTIONS.update({'tool': tool, 'menutool': lambda name: tool(name, Mouse.menu_at), 'delete': delete, 'chooseall': choose_all, 'reset': reset, 'markhere': mark_here})
