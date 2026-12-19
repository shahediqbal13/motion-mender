"""The player bar at the bottom of the character's view: go to the start, a frame back, play or pause, a frame
forward, go to the end, and menus for the speed and the side to look from."""
import bpy

from . import overlay

viewer = None
BUTTON, LIT = (.24, .24, .29, 1), (.85, .45, .25, 1)


class Bar:
    buttons = []        # (x, y, w, h, action), in window pixels


def _shape(kind, x, y, s):
    """The icon in a button whose lower left corner is x, y and side s."""
    m, a, b = y + s / 2, s * .3, s * .7
    left = lambda tip, back: overlay.triangle([(tip, m), (back, m + s * .2), (back, m - s * .2)], overlay.WHITE)
    if kind == 'play':
        overlay.triangle([(x + b, m), (x + a, y + b), (x + a, y + a)], overlay.WHITE)
    elif kind == 'pause':
        overlay.box(x + s * .32, y + a, s * .12, s * .4, overlay.WHITE)
        overlay.box(x + s * .56, y + a, s * .12, s * .4, overlay.WHITE)
    elif kind in {'back', 'start'}:
        left(x + s * .34, x + s * .62)
        overlay.box(x + s * (.62 if kind == 'back' else .26), y + a, s * .08, s * .4, overlay.WHITE)
    else:                                       # next, end: the mirror of back, start
        overlay.triangle([(x + s * .66, m), (x + s * .38, m + s * .2), (x + s * .38, m - s * .2)], overlay.WHITE)
        overlay.box(x + s * (.30 if kind == 'next' else .66), y + a, s * .08, s * .4, overlay.WHITE)


def draw(region, right, k):
    """Draw the bar at the right of the box at the bottom of the view. Returns where it starts, for the text."""
    Bar.buttons = []
    s, gap, y = 32 * k, 4 * k, 26 * k
    speed = next(label for key, label, _ in viewer.SPEEDS if key == viewer.state().speed)
    # Each menu is as wide as its longest choice, so the bar stays put while its words change (as the view turns).
    menus = [(speed, 'menu:MM_MT_speed', [label for _, label, _ in viewer.SPEEDS]),
             (viewer.side_now(), 'menu:MM_MT_look', [name for name, _ in viewer.SIDES.values()] + ['Custom'])]
    x = right - 18 * k
    for label, action, choices in reversed(menus):
        w = max(overlay.width(f'{c}  ▼', 13 * k) for c in choices) + 20 * k
        x -= w
        overlay.box(x, y, w, s, BUTTON)
        overlay.text(x + 10 * k, y + 11 * k, 13 * k, overlay.WHITE, f'{label}  ▼')
        Bar.buttons.append((region.x + x, region.y + y, w, s, action))
        x -= gap
    x -= 10 * k
    playing = viewer.Player.playing
    keys = [('end', 'jump:end'), ('next', 'frame:1'), ('pause' if playing else 'play', 'play'),
            ('back', 'frame:-1'), ('start', 'jump:start')]
    for kind, action in keys:
        x -= s
        overlay.box(x, y, s, s, LIT if action == 'play' else BUTTON)
        _shape(kind, x, y, s)
        Bar.buttons.append((region.x + x, region.y + y, s, s, action))
        x -= gap
    return x


def clicked(event):
    """The action of the bar's button under this click, or ''."""
    for x, y, w, h, action in Bar.buttons:
        if x <= event.mouse_x <= x + w and y <= event.mouse_y <= y + h:
            return action
    return ''


class MM_MT_speed(bpy.types.Menu):
    bl_label = 'Speed'

    def draw(self, context):
        for key, label, tip in viewer.SPEEDS:
            viewer._button(self.layout, label, 'speed:' + key, tip,
                           icon='CHECKMARK' if key == viewer.state().speed else 'BLANK1')


class MM_MT_look(bpy.types.Menu):
    bl_label = 'Look from'

    def draw(self, context):
        now = viewer.side_now()
        for key, (label, _) in viewer.SIDES.items():
            viewer._button(self.layout, label, 'look:' + key, label + ' view', icon='CHECKMARK' if label == now else 'BLANK1')


def register(module):
    global viewer
    viewer = module
    for cls in (MM_MT_speed, MM_MT_look):
        bpy.utils.register_class(cls)
