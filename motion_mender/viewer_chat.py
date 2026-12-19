"""The Mender window's chat: click what looks wrong, say so, and an agent fixes it and shows the result. Nothing is edited by hand."""
from pathlib import Path
import sys
import time
import traceback

import bpy

from . import agent_chat
from .agent_chat import Chat
from . import chat_panel
from . import history
from . import importer
from . import overwrite
from . import paths
from .motion_export import export_character
from . import compare_view
from . import player_bar
from . import pose_marks
from . import viewer_commands
from . import view_tools

SHEET = 12              # captured frames in one picture
SETTLE = .5             # seconds the view must rest before the picture is taken again
CHECK = 'Check the marked spots. Tell me what is wrong there and fix it.'
viewer = chat = None


class Draft:
    """The message being written, for one pose. Typing is True while the chat box has the keyboard."""
    typing, text, picture, context, marks, pose = False, '', None, '', [], None
    seen, moved = None, 0.      # the view in the picture, and when it last changed


# ---------- marking and sending ----------

def _pose():
    return [viewer.rig()['mm_character'], viewer.clip_name(), round(viewer.Player.frame, 2), viewer.state().fixed]


def marks_here():
    """The boxes belong to the pose they were put on. None while a character is still loading."""
    return Draft.marks if viewer.rig() and Draft.pose == _pose() else []


def _where(close, pixels):
    """What an agent needs to know about the pose on screen."""
    v = viewer.state()
    name, clip, frame, _ = _pose()
    rows = [f'Character {name}, animation {clip}, frame {frame} of {viewer.bounds()[1]}.',
            f"On screen: {viewer.version_name()} (Original is the animation as it came in, with no fix file), "
            f"{viewer.FOCUS[v.focus][0].lower()}, {_seen_from()}."]
    for i, (mark, (pixel, (wide, tall))) in enumerate(zip(Draft.marks, pixels), 1):
        rows.append(f"Red box {i} covers {wide} by {tall} pixels around pixel {pixel} of the picture. Its middle is on the skin "
                    f"moved by bone {mark['bone']}, world position "
                    f"({', '.join(f'{c:.3f}' for c in mark['point'])}), mesh vertices {mark['vertices']}"
                    + (f" of the mesh called {mark['mesh']}." if mark.get('mesh') else '.'))
    if close:
        rows.append(f'Close-up of the boxes: {close}')
    return '\n'.join(rows)


def _seen_from():
    """The side the person looks from, in the words the sheet and render commands use, so the agent checks the fix
    from the same side."""
    side = viewer.side_now()
    names = {label.lower(): key.lower() for key, (label, _) in viewer.SIDES.items()}
    if side.lower() in names:
        return f'seen from the {side.lower()} (sheet side: {names[side.lower()]})'
    return 'seen from an angle between the sheet sides'


def _new_picture():
    used = [int(p.stem) for p in paths.CHAT.glob('*.png') if p.stem.isdigit()]
    return f'{max(used, default=0) + 1:03}.png'


def capture(frames):
    """Put pictures of these frames in the chat, twelve to a sheet. A click on one opens that frame."""
    name, clip, frame, _ = _pose()
    for i in range(0, len(frames), SHEET):
        part, picture = frames[i:i + SHEET], _new_picture()
        pose_marks.strip(viewer.view(), part, viewer.seek, paths.CHAT / picture)
        chat.add('Mender', f'{name} {clip}, frames {part[0]} to {part[-1]}. Click one to open it.',
                 picture=str(paths.CHAT / picture), sheet=[name, clip, part])
    viewer.seek(frame)


def open_frame(where):
    name, clip, frame = where.split('|')
    viewer.Player.playing = False
    if viewer.rig()['mm_character'] != name:
        viewer.show_character(name, clip)
    elif viewer.clip_name() != clip:
        viewer.show_clip(clip)
    viewer.seek(int(frame))


def mark(spot=None):
    """Stop on this pose, put a box on the spot if there is one, and put the picture in the chat box. A click while
    a character is still loading marks nothing."""
    if not viewer.rig():
        return
    viewer.Player.playing = False
    if Draft.pose != _pose():
        Draft.pose, Draft.marks, Draft.picture = _pose(), [], None
    if spot:
        for other in Draft.marks:
            other['on'] = False
        Draft.marks.append({**spot, 'on': True})
    if not Draft.picture:
        Draft.picture = _new_picture()
    retake()
    Draft.typing = True


def unmark(marks):
    """Remove some boxes. The text stays, and the others get new numbers."""
    Draft.marks = [m for m in Draft.marks if not any(m is gone for gone in marks)]
    if Draft.marks:
        retake()
    else:
        Draft.picture, Draft.context = None, ''


def retake():
    """Take the picture in the chat box again, after the view or a box has moved."""
    close, pixels = pose_marks.photograph(viewer.view(), Draft.marks, paths.CHAT / Draft.picture)
    Draft.context, Draft.seen, Draft.moved = _where(close, pixels), _angle(), 0.


def _angle():
    space = viewer.view().spaces.active.region_3d
    return [round(x, 4) for x in (*space.view_rotation, *space.view_location, space.view_distance)]


def _follow_view():
    """After a zoom or a turn, the picture in the chat box must show what is on screen."""
    if not Draft.marks or not marks_here() or _angle() == Draft.seen:
        return False
    if not Draft.moved or _angle() != Draft.moved[0]:
        Draft.moved = _angle(), time.time()
    elif time.time() - Draft.moved[1] > SETTLE:
        retake()
        return True
    return False


def clear():
    Draft.text, Draft.picture, Draft.context, Draft.marks, Draft.pose = '', None, '', [], None


def send():
    """Boxes alone are enough: the agent then looks for the problem itself."""
    text = Draft.text.strip() or (CHECK if Draft.marks else '')
    if not text:
        return
    chat_panel.Panel.scroll = 0
    steps = viewer_commands.parse_here(text)
    looking = steps and all(set(s) <= viewer_commands.VIEW_ONLY for s in steps)
    if steps and (looking or not Draft.marks):
        if Draft.marks:
            Draft.text = ''             # zooming or turning keeps the boxes
        else:
            clear()
        chat.add('You', text)
        viewer_commands.start(text)
        return
    if not agent_chat.found(chat.agent):
        viewer.state().status = f'Set up {chat.agent} first: the steps are in the chat'
        return                          # keep what was typed and marked until the agent is ready
    if not Draft.picture:
        mark()
    if Draft.marks and _angle() != Draft.seen:
        retake()
    picture, context = Draft.picture, Draft.context
    clear()
    chat.send(text, context, paths.CHAT / picture, paths.fix_file(viewer.rig()['mm_character'], viewer.clip_name()))


class MM_OT_export_clip(bpy.types.Operator):
    """Save the whole character as an FBX file: its body, textures and every animation, each at its latest version"""
    bl_idname = 'mm.export_clip'
    bl_label = 'Export FBX'
    filename_ext = '.fbx'
    filepath: bpy.props.StringProperty(subtype='FILE_PATH')
    filter_glob: bpy.props.StringProperty(default='*.fbx', options={'HIDDEN'})

    def invoke(self, context, event):
        """Ask where to save, starting in the work folder's Exports folder."""
        paths.EXPORTS.mkdir(parents=True, exist_ok=True)
        self.filepath = str(paths.EXPORTS / f"{viewer.rig()['mm_character']}@{viewer.clip_name()}.fbx")
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        rig, here, frame = viewer.rig(), viewer.clip_name(), viewer.Player.frame
        file = Path(bpy.path.ensure_ext(self.filepath, '.fbx'))
        # The animation on screen as it is shown; every other one at the version picked last in its history.
        takes = [(here, rig.animation_data.action)]
        try:
            for clip in viewer.state().clips:
                if clip.name != here:
                    takes.append((clip.name, viewer.clip_action(clip.name)))
        finally:
            viewer.show_clip(here)              # making a fixed version plays it on the rig for a moment
            viewer.seek(frame)
        export_character(context, rig, takes, str(file))
        chat.add('Mender', f'Saved {viewer.rig()["mm_character"]} with {len(takes)} animation{"s" * (len(takes) > 1)} '
                           f'({here}: {viewer.version_name()}) as {file}')
        chat_panel.redraw()
        return {'FINISHED'}


class MM_OT_find_agent(bpy.types.Operator):
    """Choose the program file of the agent picked at the foot of the chat box of the chat"""
    bl_idname = 'mm.find_agent'
    bl_label = 'Use this program'
    filepath: bpy.props.StringProperty(subtype='FILE_PATH')

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        name, program = chat.agent, Path(self.filepath)
        if not program.is_file():
            chat.add('Mender', f'Choose the {name} program file itself, not a folder.')
        else:
            chat.add('Mender', f'Checking {program} …')
            agent_chat.try_program(str(program), lambda ok, words: Checked.results.append((name, program, ok, words)))
        chat_panel.redraw()
        return {'FINISHED'}


class Checked:
    """Results of try_program, handed from its thread to the next tick."""
    results = []


def _checked():
    while Checked.results:
        name, program, ok, words = Checked.results.pop(0)
        if chat.messages and chat.messages[-1]['text'].startswith('Checking '):
            chat.messages.pop()
        if ok:
            agent_chat.remember(name, program)
            chat.add('Mender', f'{name} is ready ({words or program}). If it asks you to sign in, see the steps above.')
        else:
            chat.add('Mender', f'That file did not run as {name}: {words or "no answer"}. Choose another one.')
        chat_panel.redraw()


def find_agent():
    """Opens Blender's file browser to choose the agent's program."""
    with bpy.context.temp_override(window=bpy.context.window_manager.windows[0]):
        bpy.ops.mm.find_agent('INVOKE_DEFAULT')


def recheck():
    """Look for the agent's program again, after installing it."""
    agent_chat.forget()
    found = agent_chat.found(chat.agent)
    chat.add('Mender', f'Found {chat.agent}: {found}' if found else f'Still no {chat.agent}. Follow the steps above.')


def export():
    """Opens Blender's file browser to choose where the FBX goes."""
    with bpy.context.temp_override(window=bpy.context.window_manager.windows[0]):
        bpy.ops.mm.export_clip('INVOKE_DEFAULT')


class MM_OT_overwrite(bpy.types.Operator):
    """Put the fixed animations into the file the character was opened from, in place of the ones there"""
    bl_idname = 'mm.overwrite'
    bl_label = 'Overwrite'

    def invoke(self, context, event):
        character = viewer.rig()['mm_character']
        files = overwrite.targets(character)
        why = overwrite.problem(character, files)
        if why:
            chat.add('Mender', why)
            chat_panel.redraw()
            return {'CANCELLED'}
        clips = sorted({clip for found in files.values() for clip in found})
        them = 'them' if len(clips) > 1 else 'it'
        return context.window_manager.invoke_confirm(
            self, event, title=f'Overwrite {", ".join(Path(f).name for f in files)}?', confirm_text='Overwrite',
            message=f'{", ".join(clips)} in the file will be replaced by the fixed version. Undo cannot bring the old '
                    f'{them} back. If the file is open in Blender, choose File > Revert there afterwards.', icon='WARNING')

    def execute(self, context):
        character = viewer.rig()['mm_character']
        names = ', '.join(Path(f).name for f in overwrite.targets(character))
        overwrite.start(character)
        chat.add('Mender', f'Overwriting {names}…')
        chat_panel.redraw()
        return {'FINISHED'}


def overwrite_file():
    with bpy.context.temp_override(window=bpy.context.window_manager.windows[0]):
        bpy.ops.mm.overwrite('INVOKE_DEFAULT')


def _overwritten():
    """When Overwrite is done: the fix is part of the file now, so its versions go and the file opens again, its
    fixed animation now the original."""
    try:
        done = overwrite.finished()
    except ValueError as error:
        chat.messages.pop()                     # the "Overwriting…" line
        chat.add('Mender', str(error), error=True)
        return True
    if not done:
        return False
    character, clip = overwrite.Job.character, viewer.clip_name()
    for found in overwrite.Job.written.values():
        for name in found:
            history.clear(character, name)
            if name in overwrite.Job.skins:     # the window reads only the file's bones: it plays the skin fix itself
                history.load(character, name)
                history.add(character, name, 'Skin fix (saved in the file too)', fix=overwrite.Job.skins[name])
                paths.fix_file(character, name).write_text(overwrite.Job.skins[name])
    chat.messages.pop()
    files = overwrite.files_of(character)
    again = ' Opening it again: the fix is in the file now, so it shows as the Original.' if files else ''
    chat.add('Mender', f'Saved the fix into {", ".join(Path(f).name for f in done)}.{again}')
    if files:
        viewer.guarded(lambda: importer.start(*files, name=character))
        importer.Job.clip = clip
    return True


def swap():
    """With one pane open, show the other version in it instead."""
    if not compare_view.both():
        compare_view.only(not viewer.state().fixed)


def show(which):
    """Close or open the original's or the fixed version's pane."""
    compare_view.toggle(which)


# ---------- showing the fix ----------

def _here():
    return viewer.rig()['mm_character'], viewer.clip_name()


def _show_version(news):
    """Build the version now picked and show it. Runs a moment later, so the "Loading" line shows before Blender is busy."""
    chat.add('Mender', 'Loading…')
    chat_panel.redraw()

    def later():
        viewer.forget_fixed()
        viewer.state().fixed = compare_view.Panes.fixed = True
        viewer.guarded(viewer.show_clip, viewer.clip_name(), True)
        chat.messages.pop()                     # the "Loading…" line
        chat.add('Mender', f'{news} Now showing {viewer.version_name()}.')
    bpy.app.timers.register(later, first_interval=.2)


def refresh():
    """After the agent worked: its change to the fix file becomes a new version, shown at once."""
    chat.changed = False
    fix = Path(next((m['fix'] for m in reversed(chat.messages) if m.get('fix')), ''))
    if fix.name and history.picked_up(fix.parent.name, fix.stem, 'AI fix'):
        _show_version(f'The AI made a new version. {_measured(fix.parent.name, fix.stem)} Check it plays right.')
    elif not chat.messages[-1].get('error'):
        chat.add('Mender', f'No new version: the animation did not change. Still showing {viewer.version_name()}.')
        chat_panel.redraw()


MEANING = {'FIXED': 'fixed', 'NOT FIXED': 'NOT fixed', 'NO SPOT': 'no new problems, but no marked spot was judged',
           'CHECK BY EYE': 'nothing measurable at the marked spot, so judge it by eye'}


def _measured(character, clip):
    """What the check measured of this very version, so a reply cannot pass for fixed when the measuring says not."""
    checked = history.last_check(character, clip)
    if not checked:
        return 'The check did not measure this version.'
    first, last = checked['frames']
    said = f'Measured on frames {first} to {last}: {MEANING.get(checked["result"], checked["result"])}.'
    left = checked.get('left', [])
    if left:
        said += ' Still wrong: ' + '; '.join(left[:3]) + ('; and more.' if len(left) > 3 else '.')
    return said


def undo_redo(by):
    if history.step(*_here(), int(by)):
        _show_version('Undone.' if int(by) < 0 else 'Redone.')


def tick():
    """Blender drops a timer that fails, and the chat would stay dead without a word."""
    try:
        _tick()
    except Exception:
        traceback.print_exc()
    return .2


def _tick():
    changed = chat.poll()
    if chat.show and not chat.changed:
        viewer.guarded(viewer_commands.start, chat.show)
    chat.show = ''
    viewer.guarded(viewer_commands.tick)
    _checked()
    if chat.changed and not chat.busy and not (Draft.typing and Draft.text):
        refresh()
    changed |= importer.opened() or _overwritten() or _follow_view()
    if changed or chat.busy or Draft.typing or importer.Job.process or overwrite.Job.process or viewer.state().status.endswith('…'):
        chat_panel.redraw()
    chat_panel.keep_listening()


def register(module):
    """The Mender window passes itself in, so the two modules need not import each other."""
    global viewer, chat
    viewer, chat = module, Chat(paths.CHAT)
    viewer.ACTIONS.update({'mark': mark, 'send': send, 'clear': clear, 'stop': chat.stop, 'new': chat.new, 'compact': chat.compact,
                           'history': undo_redo, 'agent': chat.use, 'open': open_frame, 'export': export, 'overwrite': overwrite_file, 'swap': swap, 'pane': show,
                           'findagent': find_agent, 'recheck': recheck})
    bpy.utils.register_class(MM_OT_export_clip)
    bpy.utils.register_class(MM_OT_overwrite)
    bpy.utils.register_class(MM_OT_find_agent)
    chat_panel.register(viewer, chat, Draft)
    view_tools.register(viewer, sys.modules[__name__])
    player_bar.register(viewer)
    if not bpy.app.background:
        bpy.app.timers.register(tick, persistent=True)
