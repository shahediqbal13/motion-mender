"""The chat docked on the right of the Mender window. Blender has no chat widget, so this draws one over an empty editor."""
import math
from pathlib import Path
import time

import bpy

from . import agent_chat, agent_usage
from .agent_chat import AGENTS, found
from . import compare_view
from . import history
from . import importer
from . import paths
from . import overlay
from . import player_bar
from . import pose_marks
from . import view_tools
from . import work_preview

BACK, FIELD, MINE, BUTTON, LINE = (.105, .105, .125, 1), (.16, .16, .19, 1), (.17, .19, .27, 1), (.24, .24, .29, 1), (.3, .3, .36, 1)
FADED = (.5, .5, .55, 1)
GREY, ACCENT = (.62, .62, .7, 1), (.85, .47, .3, 1)
RED, AMBER = (1., .45, .42, 1), (1., .75, .3, 1)
QUIET = 120        # seconds without a word from the agent before the chat says it may be stuck
HEAD = 52               # height of the pickers at the top
SHARE = .3              # of the window's width
PICTURE = 150           # height of a picture in the chat
CHIPS = 30              # height of the agent, model and effort pickers at the foot of the chat box
FULL = (.6, .85)        # how full the agent's context is when its ring turns amber, then red
viewer = chat = Draft = None


class Panel:
    scroll = 0.
    overflow = 0.
    foot = head = 0.    # the scrolling part lies between them
    buttons = []        # (x, y, width, height, action) in region pixels
    sheets = []         # the same, for captured frames in the scrolling part
    listening = False
    menu = ''           # opens when the mouse button comes up


def area():
    window = bpy.context.window_manager.windows[0]
    return next((a for a in window.screen.areas if a.type == 'IMAGE_EDITOR'), None)


def redraw():
    for a in (area(), viewer.view()):
        if a:
            a.tag_redraw()


def dock():
    """Split the 3D view and use the new right part for the chat."""
    window, view = bpy.context.window_manager.windows[0], viewer.view()
    before = {a.as_pointer() for a in window.screen.areas}
    with bpy.context.temp_override(window=window, area=view, region=pose_marks.window_region(view)):
        bpy.ops.screen.area_split(direction='VERTICAL', factor=1 - SHARE)
    next(a for a in window.screen.areas if a.as_pointer() not in before).type = 'IMAGE_EDITOR'


def tidy():
    """Hide Blender's own bars in both parts. Only works once a new layout has been drawn."""
    window = bpy.context.window_manager.windows[0]
    for part in (viewer.view(), area(), compare_view.twin_area()):
        if part:
            pose_marks.hide_bars(window, part)
    for part in (viewer.view(), compare_view.twin_area()):
        if part:
            marks = part.spaces.active.overlay
            marks.show_text = marks.show_object_origins = marks.show_relationship_lines = False


# ---------- drawing ----------

def _button(x, y, label, action, k, on=False, width=None):
    """A button. One with no action is drawn faded and does nothing, like Redo with nothing to redo."""
    size = 13 * k
    w, h = width or overlay.width(label, size) + 20 * k, 28 * k
    overlay.box(x, y, w, h, ACCENT if on else BUTTON)
    overlay.text(x + (w - overlay.width(label, size)) / 2, y + 9 * k, size, overlay.WHITE if action else FADED, label)
    if action:
        Panel.buttons.append((x, y, w, h, action))
    return w + 6 * k


def _row(x, y, limit, buttons, k):
    """Buttons from left to right, on as many rows as they need, upwards from y. Returns the next free height."""
    at = x
    for label, action, *on in buttons:
        if at > x and at + overlay.width(label, 13 * k) + 20 * k > limit:
            at, y = x, y + 34 * k
        at += _button(at, y, label, action, k, on=bool(on and on[0]))
    return y + 38 * k


def _working(x, y, width, k):
    """While the agent works: a spinner, the time, what it is doing, and a warning if it has gone quiet."""
    if chat.silent() > QUIET:
        words = (f'No word from {chat.agent} for {int(chat.silent() // 60)} min. It may be stuck: press Stop {chat.agent} '
                 'and send again.')
        lines = overlay.wrap(words, 13 * k, width - 24 * k)
        for i, line in enumerate(reversed(lines)):
            overlay.text(x + 12 * k, y + 6 * k + i * 19 * k, 13 * k, AMBER, line)
        y += len(lines) * 19 * k + 8 * k
    if chat.so_far:                     # the tokens this reply has used so far, under the line saying what it does
        overlay.text(x + 38 * k, y + 2 * k, 12 * k, GREY, f'This reply so far: {_tokens(chat.so_far)}')
        y += 18 * k
    overlay.spinner((x + 20 * k, y + 11 * k), k)
    more = f' ({len(chat.waiting)} more waiting)' if chat.waiting else ''
    overlay.text(x + 38 * k, y + 6 * k, 14 * k, overlay.GREEN,
                 overlay.shorten(f'{work_preview.clock(chat.work.since)}  {chat.agent}: {chat.doing}{more}', 14 * k, width - 50 * k))
    return y + 30 * k


def _chips():
    """The buttons over the text box."""
    if chat.busy:
        return [(f'Stop {chat.agent}', 'stop')]
    character, clip = viewer.rig()['mm_character'], viewer.clip_name()
    versions = [('Undo', 'history:-1' if history.can(character, clip, -1) else None),
                ('Redo', 'history:1' if history.can(character, clip, 1) else None),
                # lit while the original's pane is open; nothing to compare before the first fix
                ('Compare', 'pane:original' if viewer.Shown.at or compare_view.Panes.original else None,
                 compare_view.Panes.original)]
    return versions + [('Export', 'export'), ('Overwrite', 'overwrite' if history.can(character, clip, -1) else None)]


def _sheet_height(sheet, width):
    return width / pose_marks.COLUMNS * math.ceil(len(sheet[2]) / pose_marks.COLUMNS) * pose_marks.CELL_SHAPE


def _sheet_buttons(sheet, x, y, width, k):
    """The frame number on each captured frame, and a click that opens it."""
    name, clip, frames = sheet
    w = width / pose_marks.COLUMNS
    h, lines = w * pose_marks.CELL_SHAPE, math.ceil(len(frames) / pose_marks.COLUMNS)
    for i, frame in enumerate(frames):
        left, low = x + i % pose_marks.COLUMNS * w, y + (lines - 1 - i // pose_marks.COLUMNS) * h
        overlay.text(left + 6 * k, low + h - 16 * k, 12 * k, overlay.GOLD, str(frame))
        Panel.sheets.append((left, low, w, h, f'open:{name}|{clip}|{frame}'))


def _photo(path):
    """The close-up shows the boxes better, if there is one."""
    close = path.with_name(path.stem + '_close.png')
    return close if close.is_file() else path


def _message(message, y, x, width, k):
    """One message with its lower edge at y. Returns its height."""
    size, step, mine = 14 * k, 21 * k, message['who'] == 'You'
    lines = overlay.wrap(message['text'], size, width - 24 * k)
    picture = Path(message['picture']) if message.get('picture') else None
    tall = (_sheet_height(message['sheet'], width - 24 * k) if message.get('sheet') else PICTURE * k) + 10 * k if picture and picture.is_file() else 0
    made = [p for p in message.get('made', []) if Path(p).is_file()]
    below = work_preview.gallery_height(made, width - 24 * k, k, 2)
    tokens = message.get('tokens')
    height = (len(lines) + 1 + bool(tokens)) * step + tall + below + 18 * k
    if mine:
        overlay.box(x, y, width, height, MINE)
    top = y + height - 8 * k
    overlay.text(x + 12 * k, top - 14 * k, 12 * k, overlay.GOLD if mine else RED if message.get('error') else overlay.GREEN,
                 message['who'])
    top -= step
    if tall:
        low = top - tall + 6 * k
        overlay.picture(_photo(picture), x + 12 * k, low, tall - 10 * k, width - 24 * k)
        if message.get('sheet'):
            _sheet_buttons(message['sheet'], x + 12 * k, low, width - 24 * k, k)
        else:
            w, h = overlay.fit(_photo(picture), width - 24 * k, tall - 10 * k)
            Panel.sheets.append((x + 12 * k, low, w, h, f'enlarge:{_photo(picture)}'))
        top -= tall
    indent = 0
    if message['who'] == 'Mender' and message['text'].endswith('…') and message is chat.messages[-1]:
        indent = 22 * k                             # still going: a spinner in front of the words
        overlay.spinner((x + 20 * k, top - 9 * k), k)
    for i, line in enumerate(lines):
        overlay.text(x + 12 * k + indent, top - i * step - 14 * k, size, RED if message.get('error') else overlay.WHITE, line)
    if tokens:
        overlay.text(x + 12 * k, top - len(lines) * step - 12 * k, 11 * k, GREY, f'{_tokens(tokens)} tokens')
    work_preview.gallery(made, x + 12 * k, y + 6 * k, width - 24 * k, k, 2, Panel.sheets)
    return height


def _tokens(used):
    """'1.2M in · 15k out', or only the tokens in until Claude's first model call has ended."""
    return ' · '.join(f'{agent_usage.short(used[key])} {key}' for key in ('in', 'out') if key in used)


def _usage(x, y, width, k):
    """Above the chat box: the tokens the whole chat used, how full the agent's context is, and Compact to make room.
    Returns the next free height."""
    total, used, window = chat.total(), chat.context.get('used', 0), chat.context.get('window', 0)
    if not (total['in'] or used):
        return y
    right, size = x + width, 12 * k
    if chat.session and used and not chat.busy:
        w = overlay.width('Compact', 13 * k) + 20 * k
        _button(right - w, y, 'Compact', 'compact', k, width=w)
        right -= w + 10 * k
    if used:
        share = used / window if window else 0
        label = f'Context {agent_usage.short(used)}' + (f' of {agent_usage.short(window)}' if window else '')
        right -= overlay.width(label, size)
        overlay.text(right, y + 9 * k, size, overlay.WHITE, label)
        colour = overlay.GREEN if share < FULL[0] else AMBER if share < FULL[1] else RED
        overlay.ring((right - 14 * k, y + 14 * k), 8 * k, 3 * k, share, colour)
        right -= 30 * k
    if total['in']:
        overlay.text(x + 2 * k, y + 9 * k, size, GREY, overlay.shorten(f'This chat: {_tokens(total)}', size, right - x - 8 * k))
    return y + 34 * k


def _setup(x, y, width, k):
    """Shown while the agent picked at the foot of the chat box has no program yet: how to install it, and a way to point at it."""
    agent = AGENTS[chat.agent]
    lines = [f'{agent.name} is not set up yet', f'1. {agent.install}', f'2. {agent.sign_in}',
             '3. Already installed? Choose where its program is, or press Check again after installing.']
    wrapped = [(i, line) for i, text in enumerate(lines) for line in overlay.wrap(text, 14 * k, width - 24 * k)]
    height = (len(wrapped) * 21 + 60) * k
    overlay.box(x, y, width, height, FIELD)
    for row, (i, line) in enumerate(wrapped):
        overlay.text(x + 12 * k, y + height - (26 + row * 21) * k, 14 * k, overlay.GOLD if i == 0 else overlay.WHITE, line)
    at = x + 12 * k
    at += _button(at, y + 12 * k, f'Choose {agent.name} program', 'findagent', k, on=True)
    _button(at, y + 12 * k, 'Check again', 'recheck', k)
    return height


def _input(x, width, k):
    """The text box at the bottom: picture, words, hint and Send. Returns its top."""
    size, step, bottom = 14 * k, 21 * k, 14 * k
    lines = overlay.wrap(Draft.text + ('|' if Draft.typing and int(time.time() * 2) % 2 else ' '), size, width - 24 * k)[-8:]
    if not Draft.text and not Draft.typing:
        lines = overlay.wrap('Click a spot and say what is wrong, or type: slow, front, next character', size, width - 24 * k)
    tall = PICTURE * k + 10 * k if Draft.picture else 0
    height = len(lines) * step + tall + 56 * k + CHIPS * k
    overlay.box(x - 2 * k, bottom - 2 * k, width + 4 * k, height + 4 * k, ACCENT if Draft.typing else LINE)
    overlay.box(x, bottom, width, height, FIELD)
    _agent_chips(x + 8 * k, bottom + 8 * k, x + width - 8 * k, k)
    bottom += CHIPS * k
    top = bottom + height - CHIPS * k - 8 * k
    if tall:
        overlay.picture(_photo(paths.CHAT / Draft.picture), x + 12 * k, top - tall + 6 * k, PICTURE * k, width - 24 * k)
        top -= tall
    for i, line in enumerate(lines):
        overlay.text(x + 12 * k, top - i * step - 15 * k, size, overlay.WHITE if Draft.text or Draft.typing else GREY, line)
    send = overlay.width('Send', 13 * k) + 28 * k
    _button(x + width - send - 8 * k, bottom + 8 * k, 'Send', 'send', k, on=bool(Draft.text.strip() or Draft.marks), width=send)
    if Draft.picture or Draft.text:
        _button(x + 8 * k, bottom + 8 * k, 'Clear', 'clear', k)
    count = len(Draft.marks)
    if count:
        picked, at = len(view_tools.chosen()), x + 78 * k
        if picked:
            at += _button(at - 4 * k, bottom + 8 * k, f'Delete {picked}' if picked > 1 else 'Delete marker', 'delete', k)
        overlay.text(at, bottom + 17 * k, 12 * k, GREY, f"{count} spot{'s' * (count > 1)} marked")
    return bottom - CHIPS * k + height + 12 * k


def _agent_chips(x, y, limit, k):
    """Small pickers at the foot of the chat box: who answers, with which model and effort."""
    chips = [(chat.agent, 'menu:MM_MT_agent')] + [(agent_chat.in_use(chat.agent, key), 'menu:' + menu)
                                                    for key, menu in (('model', 'MM_MT_model'), ('effort', 'MM_MT_effort'))]
    size, h = 12 * k, 22 * k
    for label, action in chips:
        label = overlay.shorten(label, size, limit - x - 34 * k) + '  ▾'
        w = overlay.width(label, size) + 16 * k
        overlay.box(x, y, w, h, BUTTON)
        overlay.text(x + 8 * k, y + 7 * k, size, overlay.WHITE, label)
        Panel.buttons.append((x, y, w, h, action))
        x += w + 6 * k


def _head(region, head, x, width, k):
    """Which character and animation the chat is about, and a new chat."""
    overlay.box(0, head, region.width, HEAD * k, FIELD)
    new = overlay.width('New chat', 13 * k) + 20 * k
    half, y = (width - new - 12 * k) / 2, head + 12 * k
    _button(x, y, f"{viewer.rig()['mm_character']}  ▼", 'menu:MM_MT_characters', k, width=half)
    _button(x + half + 6 * k, y, f"{viewer.clip_name().replace('_', ' ')}  ▼", 'menu:MM_MT_clips', k, width=half)
    _button(x + width - new, y, 'New chat', 'new', k)


def _welcome(region, k):
    """Before the first character: what to do, and two ways to start."""
    x, width = 12 * k, region.width - 24 * k
    overlay.box(0, 0, region.width, region.height, BACK)
    Panel.buttons, Panel.sheets = [], []
    y = region.height - 50 * k
    overlay.text(x, y, 20 * k, overlay.GOLD, 'Welcome to Motion Mender')
    overlay.text(x, y - 36 * k, 14 * k, overlay.WHITE, 'Drop a character file here, or choose one: FBX, GLB, glTF, '
                 'VRM or .blend. Several files or a folder make one character with several animations.', width)
    y -= 150 * k
    _button(x, y, 'Open a character file…', 'openfile', k, width=width)
    _button(x, y - 40 * k, 'Try the test character', 'demo', k, width=width)
    status = viewer.state().status or (f'Opening {importer.Job.name}…' if importer.Job.process else '')
    if status.endswith('…'):                        # still going: a spinner in front of the words
        overlay.spinner((x + 8 * k, y - 75 * k), k)
        overlay.text(x + 24 * k, y - 80 * k, 14 * k, overlay.GREEN, status, width - 24 * k)
    else:
        overlay.text(x, y - 80 * k, 14 * k, overlay.GREEN, status, width)
    saved = viewer.recent()
    if saved:
        y -= 140 * k
        overlay.text(x, y, 14 * k, GREY, 'Or open a recent one:')
        for i, name in enumerate(saved):
            _button(x, y - (44 + i * 34) * k, name, 'opensaved:' + name, k, width=width)


def draw():
    context = bpy.context
    if not viewer or context.area != area():
        return
    k, region = context.preferences.system.ui_scale, context.region
    if not viewer.rig():
        return _welcome(region, k)
    x, width = 12 * k, region.width - 24 * k
    overlay.box(0, 0, region.width, region.height, BACK)
    Panel.buttons, Panel.sheets = [], []
    messages = chat.messages

    # Measure the fixed parts below first, then cover what scrolls behind them.
    foot = _usage(x, _input(x, width, k), width, k)
    chips = _chips()
    foot = _row(x, foot, x + width, chips, k)
    head = region.height - HEAD * k
    y = foot + 10 * k - Panel.scroll
    if chat.busy:
        y = _working(x, y, width, k)
    if not found(chat.agent):
        y += _setup(x, y, width, k) + 10 * k
    start = y
    if chat.busy:
        y += work_preview.live(chat.work, x + 12 * k, y, width - 24 * k, k, Panel.sheets)
    for message in reversed(messages):
        y += _message(message, y, x, width, k) + 10 * k
    Panel.overflow = max(0, y - start + (start - foot + Panel.scroll) - (head - foot))
    if not messages and found(chat.agent):
        for i, line in enumerate(overlay.wrap('Click the spot that looks wrong. A numbered box appears there: drag it or its handles to fit. Say what is wrong, or just '
                                              'press Send to have it checked. Each fix shows as a new version; Undo and Redo step between them.\n\nYou can also type what to show: next character, '
                                              'slow, front, right hand, frame by frame. Type help for all of them.', 14 * k, width)):
            overlay.text(x, head - (40 + i * 21) * k, 14 * k, GREY, line)
    overlay.box(0, 0, region.width, foot, BACK)
    Panel.foot, Panel.head = foot, head
    # Draw the fixed parts again on top. Of the buttons in the part that scrolls (Choose program, Check again) only
    # those in sight between them can be clicked.
    Panel.buttons = [b for b in Panel.buttons if foot <= b[1] and b[1] + b[3] <= head]
    _row(x, _usage(x, _input(x, width, k), width, k), x + width, chips, k)
    _head(region, head, x, width, k)


# ---------- mouse and keyboard ----------

def _inside(region, event):
    return region.x <= event.mouse_x < region.x + region.width and region.y <= event.mouse_y < region.y + region.height


def _key(event, clipboard):
    command = event.oskey or event.ctrl
    if event.type in {'RET', 'NUMPAD_ENTER'}:
        viewer.guarded(viewer.ACTIONS['send'])
    elif event.type == 'ESC':
        Draft.typing = False                    # the words and the picture stay
    elif event.type == 'BACK_SPACE':
        Draft.text = '' if command else Draft.text[:-1]
    elif event.type == 'V' and command:
        Draft.text += ' '.join(clipboard.split())
    elif event.unicode and event.unicode.isprintable() and not command:
        Draft.text += event.unicode


def _press(x, y):
    """A click in the chat: a button, or else the text box."""
    for bx, by, w, h, action in Panel.buttons + (Panel.sheets if Panel.foot < y < Panel.head else []):
        if bx <= x <= bx + w and by <= y <= by + h:
            kind, _, value = action.partition(':')
            if kind != 'enlarge':
                work_preview.close()            # the click is about the character again
            return run(action)
    if y < Panel.foot:
        Draft.typing = True


def run(action):
    """Do a button's action. A menu opens when the mouse button comes up: opened now, it would take the release
    as a choice."""
    kind, _, value = action.partition(':')
    if kind == 'menu':
        Panel.menu = value
        return None
    return viewer.guarded(viewer.ACTIONS[kind], *([value] if value else []))


class MM_MT_characters(bpy.types.Menu):
    bl_label = 'Which character?'

    def draw(self, context):
        flow = self.layout.column_flow(columns=3)
        for item in viewer.state().characters:
            viewer._button(flow, item.name, 'show:' + item.name)
        self.layout.separator()
        self.layout.operator_context = 'INVOKE_DEFAULT'     # show the file browser first, not open nothing
        self.layout.operator('mm.open_character', text='Open a character file…', icon='FILEBROWSER')


class MM_MT_clips(bpy.types.Menu):
    bl_label = 'Which animation?'

    def draw(self, context):
        for item in viewer.state().clips:
            viewer._button(self.layout, item.name.replace('_', ' '), 'animation:' + item.name)


class MM_MT_agent(bpy.types.Menu):
    bl_label = 'Who fixes it?'

    def draw(self, context):
        for name in AGENTS:
            viewer._button(self.layout, name, 'agent:' + name, f'{name} answers from the next message',
                           icon='CHECKMARK' if name == chat.agent else 'BLANK1')


class MM_MT_model(bpy.types.Menu):
    bl_label = 'Which model?'

    def draw(self, context):
        now = agent_chat.in_use(chat.agent, 'model')
        for name in dict.fromkeys([now, *AGENTS[chat.agent].models()]):
            viewer._button(self.layout, name, 'model:' + name, f'{chat.agent} uses {name} from the next message',
                           icon='CHECKMARK' if name == now else 'BLANK1')


class MM_MT_effort(bpy.types.Menu):
    bl_label = 'How hard should it think?'

    def draw(self, context):
        now = agent_chat.in_use(chat.agent, 'effort')
        for name in AGENTS[chat.agent].efforts:
            viewer._button(self.layout, name, 'effort:' + name, f'{chat.agent} thinks at {name} effort from the next message',
                           icon='CHECKMARK' if name == now else 'BLANK1')
        self.layout.label(text='Lower is faster and uses less of your plan')


def _set(key, value):
    agent_chat.choose(chat.agent, key, '' if value == 'DEFAULT' else value)
    redraw()


class MM_OT_listen(bpy.types.Operator):
    """Runs as long as the Mender window. Clicks on the character mark a spot, and clicks in the chat reach the chat"""
    bl_idname = 'mm.chat_listen'
    bl_label = 'Chat'

    def invoke(self, context, event):
        context.window_manager.modal_handler_add(self)
        Panel.listening = True
        return {'RUNNING_MODAL'}

    def cancel(self, context):
        Panel.listening = False

    def modal(self, context, event):
        right, view = area(), viewer.view()
        if not right or not view:
            return {'PASS_THROUGH'}
        in_chat = _inside(pose_marks.window_region(right), event)
        if in_chat and event.type in {'WHEELUPMOUSE', 'WHEELDOWNMOUSE', 'TRACKPADPAN'}:
            turn = {'WHEELUPMOUSE': 60, 'WHEELDOWNMOUSE': -60}.get(event.type, event.mouse_y - event.mouse_prev_y)
            Panel.scroll = min(max(Panel.scroll + turn, 0), Panel.overflow)
            right.tag_redraw()
            return {'RUNNING_MODAL'}
        if event.type == 'LEFTMOUSE' and event.value == 'RELEASE' and Panel.menu:
            return self.click(event, right, in_chat)
        if event.type == 'LEFTMOUSE' and event.value == 'PRESS' and compare_view.close_clicked(event):
            redraw()
            return {'RUNNING_MODAL'}
        played = event.type == 'LEFTMOUSE' and event.value == 'PRESS' and player_bar.clicked(event)
        if played:
            run(played)
            redraw()
            return {'RUNNING_MODAL'}
        bars = [r for r in view.regions if r.type != 'WINDOW' and r.width > 1 and r.height > 1]
        over = _inside(pose_marks.window_region(view), event) and not any(_inside(r, event) for r in bars)
        if view_tools.handle(event, over):
            redraw()
            return {'RUNNING_MODAL'}
        if event.type in {'LEFTMOUSE', 'RIGHTMOUSE', 'MIDDLEMOUSE'}:
            return self.click(event, right, in_chat)
        if in_chat and event.value == 'PRESS' and event.unicode.isalnum() and not (event.oskey or event.ctrl):
            Draft.typing = True                 # typing over the chat is meant for the chat
        if not Draft.typing or 'MOUSE' in event.type or event.type.startswith(('TRACKPAD', 'WHEEL', 'TIMER', 'WINDOW')):
            return {'PASS_THROUGH'}
        if event.value == 'PRESS':
            _key(event, context.window_manager.clipboard)
            redraw()
        return {'RUNNING_MODAL'}

    def click(self, event, right, in_chat):
        if event.type == 'LEFTMOUSE' and event.value == 'RELEASE' and Panel.menu:
            name, Panel.menu = Panel.menu, ''
            bpy.ops.wm.call_menu('INVOKE_DEFAULT', name=name)
            return {'RUNNING_MODAL'}
        if in_chat and event.type == 'LEFTMOUSE' and event.value == 'PRESS':
            region = pose_marks.window_region(right)
            _press(event.mouse_x - region.x, event.mouse_y - region.y)
            redraw()
        return {'RUNNING_MODAL'} if in_chat else {'PASS_THROUGH'}


def keep_listening():
    """Blender may drop a running tool, for example when the scene changes."""
    if not Panel.listening and viewer.view() and area():
        view = viewer.view()
        with bpy.context.temp_override(window=bpy.context.window_manager.windows[0], area=view, region=pose_marks.window_region(view)):
            bpy.ops.mm.chat_listen('INVOKE_DEFAULT')


def register(module, conversation, draft):
    global viewer, chat, Draft
    viewer, chat, Draft = module, conversation, draft
    for cls in (MM_OT_listen, MM_MT_characters, MM_MT_clips, MM_MT_agent, MM_MT_model, MM_MT_effort):
        bpy.utils.register_class(cls)
    viewer.ACTIONS.update({'show': viewer.show_character, 'animation': viewer.show_clip, 'enlarge': work_preview.enlarge,
                           'openfile': lambda: bpy.ops.mm.open_character('INVOKE_DEFAULT'), 'demo': importer.start_demo,
                           'opensaved': viewer.open_saved, 'model': lambda v: _set('model', v),
                           'effort': lambda v: _set('effort', v)})
    if not bpy.app.background:
        bpy.types.SpaceImageEditor.draw_handler_add(draw, (), 'WINDOW', 'POST_PIXEL')

