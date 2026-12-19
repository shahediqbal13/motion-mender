"""Shows an agent's work in the chat while it happens, and any chat picture large over the character."""
from pathlib import Path
import time

from . import overlay

STEPS = 5               # last steps shown
BIG = 250               # height limit of the newest picture
SHAPE, GAP = .62, 6     # height by width of a small picture, and the space between
MARGIN, CAPTION = 24, 40
SHADE, GREY = (.05, .05, .065, .97), (.62, .62, .7, 1)


class Large:
    path = ''


def enlarge(path):
    """A second click on the same picture closes it."""
    Large.path = '' if path == Large.path else path


def close():
    Large.path = ''


def _name(path):
    return Path(path).stem.replace('_', ' ')


def _cell(path, x, y, width, height, k, buttons):
    """One picture in the middle of its place, with its name. A click enlarges it."""
    overlay.box(x, y, width, height, SHADE)
    w, h = overlay.fit(Path(path), width, height - 18 * k)
    overlay.picture(Path(path), x + (width - w) / 2, y + 18 * k + (height - 18 * k - h) / 2, h, width)
    overlay.text(x + 6 * k, y + 6 * k, 11 * k, GREY, overlay.shorten(_name(path), 11 * k, width - 12 * k))
    buttons.append((x, y, width, height, 'enlarge:' + str(path)))


def gallery_height(paths, width, k, columns):
    rows = -(-len(paths) // columns)
    return rows * ((width - (columns - 1) * GAP * k) / columns * SHAPE + GAP * k)


def gallery(paths, x, y, width, k, columns, buttons):
    """Small pictures in rows, with the lower edge at y."""
    wide = (width - (columns - 1) * GAP * k) / columns
    tall, rows = wide * SHAPE, -(-len(paths) // columns)
    for i, path in enumerate(paths):
        _cell(path, x + i % columns * (wide + GAP * k), y + (rows - 1 - i // columns) * (tall + GAP * k), wide, tall, k, buttons)


def live(work, x, y, width, k, buttons):
    """The steps so far, the newest picture and the ones before it, with the lower edge at y. Returns the height."""
    start, size, step = y, 13 * k, 19 * k
    if work.pictures:
        earlier = work.pictures[-5:-1][::-1]
        gallery(earlier, x, y, width, k, 4, buttons)
        y += gallery_height(earlier, width, k, 4)
        tall = min(BIG * k, overlay.fit(Path(work.pictures[-1]), width, BIG * k)[1] + 18 * k)
        _cell(work.pictures[-1], x, y, width, tall, k, buttons)
        y += tall + 10 * k
    recent = work.steps[-STEPS:]
    for i, words in enumerate(reversed(recent)):
        lines = overlay.wrap(words, size, width - 14 * k)
        for line in reversed(lines):
            overlay.text(x + 14 * k, y + 4 * k, size, overlay.WHITE if i == 0 else GREY, line)
            y += step
        overlay.disc((x + 4 * k, y - step + 8 * k), 2.5 * k, overlay.GREEN if i == 0 else GREY)
        y += 3 * k
    return y - start + 6 * k


def clock(since):
    minutes, seconds = divmod(int(time.time() - since), 60)
    return f'{minutes}:{seconds:02}'


def draw_large(region, k):
    """The enlarged picture over the character."""
    if not Large.path:
        return
    overlay.box(0, 0, region.width, region.height, (*SHADE[:3], 1))
    path, room = Path(Large.path), (region.width - 2 * MARGIN * k, region.height - (2 * MARGIN + CAPTION) * k)
    w, h = overlay.fit(path, *room)
    overlay.picture(path, (region.width - w) / 2, (MARGIN + CAPTION) * k + (room[1] - h) / 2, h, w + 1)
    overlay.text(MARGIN * k, MARGIN * k, 14 * k, overlay.WHITE, f'{_name(path)}   ·   Click, X or Esc: back to the character')
    size = 32 * k                               # any click closes it; the X shows how
    overlay.close_button(region.width - size - 12 * k, region.height - size - 12 * k, size, k)
