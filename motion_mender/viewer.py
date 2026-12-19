"""The Motion Mender viewer: play every animation of every character, compare it with its fixed copy, and ask an AI
agent to fix what looks wrong. It runs in its own Blender window (see launch.py). The chat and its pictures are kept
in the work folder's Chat folder."""
import json
import math
import time
import sys

import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, IntProperty, PointerProperty, StringProperty
from mathutils import Quaternion, Vector

from . import history
from . import library
from . import overlay
from . import chat_panel
from . import player_bar
from . import pose_marks
from . import viewer_chat
from . import viewer_commands
from . import importer
from . import opening
from . import paths
from . import compare_view
from . import repair
from . import skin_fix
from . import stage
from . import view_tools

FPS, TICK = 30, 1 / 60
SPEEDS = [('1', '1×', 'Full speed'), ('.5', '½', 'Half speed'), ('.25', '¼', 'Quarter speed'), ('.1', '1/10', 'Very slow')]
# What to follow: label, bone, view width as a share of the character's height
FOCUS = {'BODY': ('Whole body', 'Hips', 1.9), 'FACE': ('Face', 'Head', .55), 'LEFT': ('Left hand', 'LeftHandMiddle1', .42),
         'RIGHT': ('Right hand', 'RightHandMiddle1', .42), 'FEET': ('Feet', None, .8)}
SIDES = {'SIDE': ('Side', 90), 'FRONT': ('Front', 0), 'THREE': ('3/4', 45), 'BACK': ('Back', 180), 'OTHER': ('Other side', -90)}


class Player:
    """Playback state. Blender's own playback cannot show the poses between frames, so slow motion would stutter."""
    playing = False
    frame = 1.
    last = 0.
    loops = 0           # animations played to the end
    every_clip = False  # play every animation of this character, once
    anchor = None
    quiet = False       # True while code, not the user, moves a list selection


class MM_Row(bpy.types.PropertyGroup):
    """One character or one animation. Its name is the visible text."""
    frame: IntProperty()


def _pick_character(self, context):
    if not Player.quiet:
        guarded(show_character, self.characters[self.character].name)


def _pick_clip(self, context):
    if not Player.quiet:
        guarded(show_clip, self.clips[self.clip].name)


def _pick_fixed(self, context):
    if not Player.quiet:
        guarded(show_clip, clip_name(), True)


class MM_Viewer(bpy.types.PropertyGroup):
    characters: CollectionProperty(type=MM_Row)
    character: IntProperty(update=_pick_character)
    clips: CollectionProperty(type=MM_Row)
    clip: IntProperty(update=_pick_clip)
    speed: EnumProperty(name='Speed', items=SPEEDS, default='1')
    chain: BoolProperty(name='Play all, one after another', description='Go to the next animation, then the next character')
    fixed: BoolProperty(name='Show fixed', update=_pick_fixed,
                        description="Show the repaired copy of this animation. Turn off to see the original")
    focus: StringProperty(default='BODY')
    status: StringProperty()


# ---------- what is on screen ----------

def state():
    return bpy.context.window_manager.mm_viewer


def rig():
    return stage.performer()


def version_name(main=True):
    """What the pane shows, in words: Original, or Version 2: AI fix."""
    if not main or not state().fixed or Shown.at == 0:
        return 'Original'
    return f'Version {Shown.at}: {Shown.note}'


def clip_name():
    v = state()
    return v.clips[v.clip].name if v.clips else ''


def guarded(step, *args):
    """Run a step from a list click, where Blender would hide an error in the console."""
    try:
        step(*args)
    except (ValueError, KeyError, OSError, RuntimeError) as error:
        state().status = str(error)
        Player.playing = False


def view():
    """The main pane: the one with the character the Mender window works on, not the original's pane beside it."""
    window, twin = bpy.context.window_manager.windows[0], compare_view.twin_area()
    return next((a for a in window.screen.areas if a.type == 'VIEW_3D' and a != twin), None)


def bone_at(name):
    actor = rig().evaluated_get(bpy.context.evaluated_depsgraph_get())
    bones = actor.pose.bones
    # Characters opened from a file may lack a finger; the hand stands in for it.
    bone = bones.get(name) or bones[name.split('Hand')[0] + 'Hand']
    return actor.matrix_world @ bone.head


def _select(collection, index, value):
    Player.quiet = True
    try:
        setattr(state(), index, value)
    finally:
        Player.quiet = False


def _fill(collection, rows):
    collection.clear()
    for name, frame in rows:
        item = collection.add()
        item.name, item.frame = name, frame


# ---------- characters and animations ----------

def show_character(name, clip=None):
    """Open a character. One that was opened before comes back at once."""
    window, space = bpy.context.window_manager.windows[0], view().spaces.active
    sidebar = space.show_region_ui
    scene = next((s for s in bpy.data.scenes if s.get('mm_viewer') == name), None)
    if scene:
        window.scene = scene
    else:
        stage.new_scene(bpy.context, name)
        bpy.context.scene['mm_viewer'] = name
        space.show_region_ui = sidebar
    v = state()
    _fill(v.clips, [(label, 0) for label in library.clips(name)])
    _select('characters', 'character', v.characters.find(name))
    names = [c.name for c in v.clips]
    show_clip(clip if clip in names else 'Idle')
    look('FRONT')
    focus(v.focus)


class Shown:
    """The version of the animation on screen: its number in the history (0 is the original) and how it was made."""
    at, note = 0, 'Original'


def _action(name, fixed):
    """The original animation, or the version picked in its history (see history.py). Both stay in memory once made."""
    actor = rig()['mm_character']
    label = f'{actor}@{name}'
    action = bpy.data.actions.get(label)
    if not action:
        action = library.import_action(bpy.context, rig(), paths.character_folder(actor) / f'{label}.fbx')
        action.name, action.use_fake_user = label, True
    at, version = history.current(actor, name)
    if fixed:                                   # the main pane; the Compare pane asks for the original only
        Shown.at, Shown.note = at, version['note']
    if not fixed or at == 0:
        return action
    repaired = bpy.data.actions.get(label + ' repaired')
    if not repaired:
        stage.show(bpy.context, rig(), action, name)
        repaired = repair.repaired_copy(bpy.context, rig(), actor, name)
        repaired.name, repaired.use_fake_user = label + ' repaired', True
    return repaired


def forget_character(name):
    """Drop the animations kept in memory for this character, so the next show reads its new files."""
    for action in [a for a in bpy.data.actions if a.name.startswith(f'{name}@')]:
        action.use_fake_user = False
        bpy.data.actions.remove(action)


def clip_action(name):
    """An animation at the version picked last in its history, made if needed. For Export."""
    return _action(name, True)


def forget_fixed():
    """Drop the repaired copy of the animation on screen, so the next show makes it again (after its version changed)."""
    skin_fix.remove(rig(), clip_name())
    old = bpy.data.actions.get(f"{rig()['mm_character']}@{clip_name()} repaired")
    if old:
        old.use_fake_user = False
        bpy.data.actions.remove(old)


def show_clip(name, keep_frame=False):
    v, frame = state(), Player.frame
    action = _action(name, v.fixed)
    stage.show(bpy.context, rig(), action, name)
    _select('clips', 'clip', v.clips.find(name))
    v.status = '' if any(o.type == 'MESH' and o.find_armature() == rig() for o in bpy.context.scene.objects) else \
        f"{rig()['mm_character']} has no body: it came from a file with only a skeleton. Open its model file too"
    seek(frame if keep_frame else 1)
    compare_view.refresh()
    _remember()


def _remember():
    """The next start opens where the person left off, and the welcome screen lists this character first."""
    name = rig()['mm_character']
    try:
        paths.CHAT.mkdir(parents=True, exist_ok=True)
        (paths.CHAT / 'last.json').write_text(json.dumps([name, clip_name()]))
        paths.RECENT.write_text(json.dumps([name] + [n for n in recent() if n != name]))
    except OSError:
        pass


def recent(count=10):
    """The characters opened last, newest first. Ones never opened here follow, newest file first."""
    saved = library.characters()
    try:
        shown = [n for n in json.loads(paths.RECENT.read_text()) if n in saved]
    except (OSError, ValueError):
        shown = []
    rest = sorted((n for n in saved if n not in shown), key=lambda n: -paths.character_folder(n).stat().st_mtime)
    return (shown + rest)[:count]


def _last():
    try:
        name, clip = json.loads((paths.CHAT / 'last.json').read_text())
    except (OSError, ValueError):
        name, clip = None, None
    names = library.characters()
    if name in names:
        return name, clip
    return (names[0] if names else None), None


def open_saved(name):
    """From the welcome screen: a character opened before. Says so first, as loading holds Blender for a moment."""
    state().status = f'Opening {name}…'

    def later():
        history.start_clean(name)               # like opening its file: the original first, earlier fixes a Redo away
        forget_character(name)
        show_character(name)
        compare_view.layout()
        _toggle()
    bpy.app.timers.register(lambda: guarded(later), first_interval=.2)


def step_clip(by):
    """The next or previous animation, running on into the neighbouring character."""
    v = state()
    index = v.clip + by
    if 0 <= index < len(v.clips):
        return show_clip(v.clips[index].name)
    name = v.characters[(v.character + by) % len(v.characters)].name
    show_character(name, library.clips(name)[0 if by > 0 else -1])


# ---------- playback ----------

def bounds():
    return tuple(map(round, rig().animation_data.action.frame_range))


def seek(frame):
    first, last = bounds()
    Player.frame = min(max(frame, first), last)
    bpy.context.scene.frame_set(math.floor(Player.frame), subframe=Player.frame % 1)
    _follow()


def _tick():
    now = time.perf_counter()
    passed, Player.last = min(now - Player.last, .1), now
    window = bpy.context.window_manager.windows[0] if bpy.context.window_manager.windows else None
    if window and stage.performer(window.scene):
        guarded(compare_view.follow)        # turning or zooming one pane turns the other, paused or not
    if not Player.playing or not window or not stage.performer(window.scene):
        return TICK * 4
    area = view()
    if not area:
        return TICK * 4
    with bpy.context.temp_override(window=window, area=area, region=next(r for r in area.regions if r.type == 'WINDOW')):
        guarded(_advance, passed)
    for pane in (area, compare_view.twin_area()):
        if pane:
            pane.tag_redraw()
    return TICK


def _advance(passed):
    first, last = bounds()
    frame = Player.frame + passed * FPS * float(state().speed)
    if frame <= last:
        seek(frame)
        return
    Player.loops += 1
    v = state()
    if Player.every_clip and v.clip == len(v.clips) - 1:
        Player.every_clip = Player.playing = False
    elif Player.every_clip or v.chain:
        step_clip(1)
    else:
        seek(first)


# ---------- camera ----------

def _target():
    bone = FOCUS[state().focus][1]
    if bone:
        return bone_at(bone)
    return (bone_at('LeftFoot') + bone_at('RightFoot')) / 2


def _follow():
    """Move the view with the followed part, keeping any pan, orbit or zoom the user made."""
    area, target = view(), _target()
    if state().focus == 'BODY':
        target.z = 0                        # a bobbing camera hides a bobbing body
    if area and Player.anchor:
        area.spaces.active.region_3d.view_location += target - Player.anchor
    Player.anchor = target
    compare_view.follow()


def _height():
    return max((rig().matrix_world @ b.head_local).z for b in rig().data.bones) * 1.12


def focus(part):
    """Frame a body part and keep following it."""
    state().focus = part
    space, target, height = view().spaces.active.region_3d, _target(), _height()
    if part == 'BODY':
        target.z = height * .56            # room above the head for raised arms
    elif part == 'FACE':
        target.z += height * .04
    space.view_distance = height * FOCUS[part][2]
    # The caption covers the bottom, and the sidebar the left when it is open.
    shift = Vector((-.07 if view().spaces.active.show_region_ui else 0, -.03, 0))
    space.view_location = target + space.view_rotation @ shift * space.view_distance
    Player.anchor = None
    _follow()


def _ahead():
    """The angle the character faces, from its feet at rest."""
    bones = {b.name.rsplit(':', 1)[-1]: rig().matrix_world @ b.head_local for b in rig().data.bones}
    ahead = bones['LeftToeBase'] - bones['LeftFoot'] + bones['RightToeBase'] - bones['RightFoot']
    return math.atan2(ahead.y, ahead.x)


def side_now():
    """The name of the side the view looks from (the nearest of SIDES), or Custom between them."""
    away = view().spaces.active.region_3d.view_rotation @ Vector((0, 0, 1))
    turned = math.degrees(_ahead() - math.atan2(away.y, away.x))
    off = lambda side: abs((turned - SIDES[side][1] + 180) % 360 - 180)
    nearest = min(SIDES, key=off)
    return SIDES[nearest][0] if off(nearest) <= 20 else 'Custom'


def look(side):
    """Turn the view around the character: FRONT, SIDE, THREE (3/4), BACK or OTHER (the other side)."""
    angle = _ahead() - math.radians(SIDES[side][1])
    away = Vector((math.cos(angle), math.sin(angle), .12))
    view().spaces.active.region_3d.view_rotation = (-away).to_track_quat('-Z', 'Y')
    focus(state().focus)


def turn(degrees):
    """Walk around the character. What is in the middle of the view stays there."""
    space = view().spaces.active.region_3d
    space.view_rotation = Quaternion((0, 0, 1), math.radians(degrees)) @ space.view_rotation


# ---------- buttons ----------

class MM_OT_viewer(bpy.types.Operator):
    """Mender window controls"""
    bl_idname = 'mm.viewer'
    bl_label = 'Motion Mender'
    do: StringProperty(options={'SKIP_SAVE'})
    tip: StringProperty(options={'SKIP_SAVE'})

    @classmethod
    def description(cls, context, properties):
        return properties.tip or 'Motion Mender control'

    def execute(self, context):
        kind, _, value = self.do.partition(':')
        guarded(ACTIONS[kind], *([value] if value else []))
        if view():
            view().tag_redraw()
        return {'FINISHED'}


def _toggle():
    Player.playing = not Player.playing
    Player.last = time.perf_counter()


def _set_speed(value):
    state().speed = value


def _nudge(by):
    Player.playing = False
    seek(round(Player.frame) + int(by))


def _jump(end):
    """To the first or the last frame."""
    Player.playing = False
    seek(bounds()[0 if end == 'start' else 1])


ACTIONS = {'play': _toggle, 'frame': _nudge, 'jump': _jump, 'clip': lambda by: step_clip(int(by)), 'speed': _set_speed,
           'focus': focus, 'look': look}


class MM_UL_rows(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname):
        layout.label(text=f'{item.frame}   {item.name}' if item.frame else item.name.replace('_', ' '))


# ---------- sidebar ----------

def _button(layout, text, do, tip='', **look_like):
    op = layout.operator('mm.viewer', text=text, **look_like)
    op.do, op.tip = do, tip


class MM_PT_viewer(bpy.types.Panel):
    bl_label = 'Motion Mender'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Motion Mender'

    def draw(self, context):
        v, col = context.window_manager.mm_viewer, self.layout.column()
        col.label(text='1. Character', icon='ARMATURE_DATA')
        col.template_list('MM_UL_rows', 'characters', v, 'characters', v, 'character', rows=7)
        col.separator()
        col.label(text='2. Animation', icon='ACTION')
        col.template_list('MM_UL_rows', 'clips', v, 'clips', v, 'clip', rows=7)
        self.playback(v, col)
        self.camera(v, col)

    def playback(self, v, col):
        row = col.row(align=True)
        row.scale_y = 1.6
        _button(row, '', 'frame:-1', 'One frame back', icon='FRAME_PREV')
        _button(row, 'Pause' if Player.playing else 'Play', 'play', 'Space', icon='PAUSE' if Player.playing else 'PLAY')
        _button(row, '', 'frame:1', 'One frame forward', icon='FRAME_NEXT')
        col.row(align=True).prop(v, 'speed', expand=True)
        col.prop(v, 'chain')

    def camera(self, v, col):
        col.separator()
        col.label(text='3. Look closer', icon='VIEW_CAMERA')
        grid = col.grid_flow(columns=2, even_columns=True, align=True)
        for key, (label, _, _) in FOCUS.items():
            _button(grid, label, 'focus:' + key, 'Zoom in and follow this part', depress=v.focus == key)
        row = col.row(align=True)
        for key, (label, _) in SIDES.items():
            _button(row, label.split()[0], 'look:' + key, label + ' view')

def draw_caption():
    context = bpy.context
    if not context.area or not context.scene.get('mm_viewer') or not rig():
        return
    compare_view.banner(context.area, context.region, context.region.height)
    if context.area != view():
        return
    v, k = state(), context.preferences.system.ui_scale
    first, last = bounds()
    left, right = overlay.free_span(context.area, context.region)
    pose_marks.draw(viewer_chat.marks_here(), context.region, context.area.spaces.active.region_3d, live=True,
                    under=view_tools.Mouse.over)
    overlay.box(left, 0, right - left, 84 * k)
    still = last - first < 3                    # a pose, not a motion: no frame counter or bar to flicker
    if not still:
        overlay.box(left, 84 * k, (right - left) * (Player.frame - first) / max(1, last - first), 4 * k, overlay.GOLD)
    bar = player_bar.draw(context.region, right, k)
    room = bar - left - 44 * k
    overlay.text(left + 22 * k, 50 * k, 23 * k, overlay.GOLD,
                 overlay.shorten(f"{rig()['mm_character']}   {clip_name().replace('_', ' ')}", 23 * k, room))
    where = 'Still pose' if still else f'Frame {Player.frame:.0f} of {last}'
    overlay.text(left + 22 * k, 22 * k, 14 * k, overlay.WHITE,
                 overlay.shorten(f"{where}  ·  {version_name()}  ·  {view_tools.hint()}", 14 * k, room))
    view_tools.draw(context.region)
    if v.status:                                    # still going (…): a spinner in front of the words
        overlay.rows(left + 22 * k, 104 * k, 14 * k, overlay.WHITE, [v.status], busy=v.status.endswith('…'))


# ---------- start ----------

KEYS = {'SPACE': 'play', 'LEFT_ARROW': 'frame:-1', 'RIGHT_ARROW': 'frame:1', 'HOME': 'jump:start', 'END': 'jump:end',
        'UP_ARROW': 'clip:-1', 'DOWN_ARROW': 'clip:1'}
classes = (MM_Row, MM_Viewer, MM_OT_viewer, MM_UL_rows, MM_PT_viewer)


def list_characters():
    _fill(state().characters, [(name, 0) for name in library.characters()])


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.mm_viewer = PointerProperty(type=MM_Viewer)
    list_characters()
    viewer_commands.viewer = sys.modules[__name__]
    viewer_chat.register(sys.modules[__name__])
    compare_view.register(sys.modules[__name__])
    opening.register(sys.modules[__name__])
    keys = bpy.context.window_manager.keyconfigs.addon
    if keys:
        # The same keymaps as Blender's own shortcuts for these keys. It reads them before the 3D view's.
        frames = keys.keymaps.new(name='Frames')
        for key, do in KEYS.items():
            frames.keymap_items.new('mm.viewer', key, 'PRESS', repeat=do.startswith('frame')).properties.do = do
        keys.keymaps.new(name='Object Mode').keymap_items.new('mm.viewer', 'M', 'PRESS').properties.do = 'mark'


def _first(files):
    """The character and animation to start with. Reopened, the window goes on where it was, chat included. Opened
    with a file or on the welcome screen it shows nothing until the file is in, not the character seen last."""
    sent = [a for a in files if not a.startswith('clip:') and a != 'welcome']
    return (None, None) if 'welcome' in files or sent else _last()


def _open(files=()):
    """Only the character and the chat. N shows the sidebar with all controls. Starts with the character and animation viewed last."""
    window = bpy.context.window_manager.windows[0]
    for kind in ('PROPERTIES', 'OUTLINER', 'DOPESHEET_EDITOR', 'TIMELINE'):
        for area in [a for a in window.screen.areas if a.type == kind]:
            with bpy.context.temp_override(window=window, area=area):
                bpy.ops.screen.area_close()
    yield
    chat_panel.dock()
    yield
    chat_panel.tidy()
    yield
    area = view()
    with bpy.context.temp_override(window=window, area=area, region=pose_marks.window_region(area)):
        area.spaces.active.show_region_ui = False   # N shows the controls; the chat is enough to start
        name, clip = _first(files)
        if not name:
            viewer_chat.chat.new()                  # an old chat would show another character's pictures
        if name:
            guarded(show_character, name, clip)
            guarded(compare_view.layout)
            _toggle()
        else:
            for obj in list(bpy.context.scene.objects):     # Blender's default cube, camera and light
                bpy.data.objects.remove(obj)
    bpy.app.timers.register(_tick, persistent=True)
    yield
    chat_panel.tidy()
    if rig():
        focus(state().focus)
    clip = next((a[5:] for a in files if a.startswith('clip:')), None)
    files = [a for a in files if not a.startswith('clip:') and a != 'welcome']
    if files:                                       # sent with Open in Motion Mender
        guarded(importer.start, *files)             # the welcome screen says "Opening …" while it runs
        importer.Job.clip = clip or None


def main(args=()):
    paths.claim_chat()      # before anything reads the chat folder
    register()
    bpy.context.preferences.view.show_splash = False
    apps = bpy.context.preferences.apps         # this Blender only shows the Mender window, so no hidden-bar arrows
    apps.show_regions_visibility_toggle = apps.show_corner_split = False
    bpy.context.preferences.inputs.use_zoom_to_mouse = True     # scroll and pinch zoom into what the pointer is on
    bpy.types.SpaceView3D.draw_handler_add(draw_caption, (), 'WINDOW', 'POST_PIXEL')
    steps = _open(args)     # Blender lays out the window between two steps
    bpy.app.timers.register(lambda: .3 if next(steps, 'done') is None else None, first_interval=.8)

