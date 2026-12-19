"""Boxes, lines and text drawn over the 3D view, for the Mender window."""
import math
import time

import blf
import bpy
import gpu
from gpu_extras.batch import batch_for_shader

GOLD, WHITE, RED, GREEN = (1, .78, .3, 1), (.93, .93, .96, 1), (1, .38, .33, 1), (.45, .92, .5, 1)
PANEL = (.05, .04, .08, .85)
_loaded = {}                     # picture file: (when it was written, its image's name)
SEGMENTS, SOFT = 96, 1.2         # corners of a circle, and pixels its edge fades over


def box(x, y, w, h, colour=PANEL):
    shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    batch = batch_for_shader(shader, 'TRI_FAN', {'pos': [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]})
    gpu.state.blend_set('ALPHA')
    shader.uniform_float('color', colour)
    batch.draw(shader)


def triangle(points, colour):
    shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    gpu.state.blend_set('ALPHA')
    shader.uniform_float('color', colour)
    batch_for_shader(shader, 'TRIS', {'pos': points}).draw(shader)


def line(points, colour, width):
    shader = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
    shader.uniform_float('viewportSize', gpu.state.viewport_get()[2:])
    shader.uniform_float('lineWidth', width)
    shader.uniform_float('color', colour)
    batch_for_shader(shader, 'LINE_STRIP', {'pos': [(*p, 0) for p in points]}).draw(shader)


def _bands(centre, colour, bands):
    """Circles inside each other as (radius, opacity), filled in between. Opacity fading to 0 over a pixel gives a smooth edge."""
    turns = [(math.cos(i / SEGMENTS * math.tau), math.sin(i / SEGMENTS * math.tau)) for i in range(SEGMENTS + 1)]
    for (inner, a), (outer, b) in zip(bands, bands[1:]):
        points = [(centre[0] + r * c, centre[1] + r * s) for c, s in turns for r in (inner, outer)]
        colours = [(*colour[:3], colour[3] * share) for _ in turns for share in (a, b)]
        shader = gpu.shader.from_builtin('SMOOTH_COLOR')
        gpu.state.blend_set('ALPHA')
        batch_for_shader(shader, 'TRI_STRIP', {'pos': points, 'color': colours}).draw(shader)


def disc(centre, radius, colour):
    _bands(centre, colour, [(0, 1), (radius, 1), (radius + SOFT, 0)])


def ring(centre, radius, thick, share, colour, back=(.3, .3, .36, 1)):
    """A ring, filled clockwise from the top as far as share (0 to 1): how full something is."""
    for part, tint in ((1, back), (min(max(share, 0), 1), colour)):
        if part <= 0:
            continue
        steps = max(2, int(SEGMENTS * part))
        angles = [math.pi / 2 - i / steps * part * math.tau for i in range(steps + 1)]
        points = [(centre[0] + r * math.cos(a), centre[1] + r * math.sin(a)) for a in angles for r in (radius - thick, radius)]
        shader = gpu.shader.from_builtin('UNIFORM_COLOR')
        gpu.state.blend_set('ALPHA')
        shader.uniform_float('color', tint)
        batch_for_shader(shader, 'TRI_STRIP', {'pos': points}).draw(shader)


def frame(centre, half, colour, width):
    """The edge of a box, as four bars that overlap at the corners."""
    (x, y), (w, h), t = centre, half, width / 2
    for bar in ((x - w - t, y - h - t, 2 * (w + t), width), (x - w - t, y + h - t, 2 * (w + t), width),
                (x - w - t, y - h - t, width, 2 * (h + t)), (x + w - t, y - h - t, width, 2 * (h + t))):
        box(*bar, colour)


def square(centre, half, colour):
    box(centre[0] - half, centre[1] - half, 2 * half, 2 * half, colour)


def width(words, size):
    blf.size(0, size)
    return blf.dimensions(0, words)[0]


def _image(path):
    """The file as a Blender image, read again after it was written again. None without a readable file."""
    try:
        written = path.stat().st_mtime_ns
    except OSError:
        return None
    stamp, name = _loaded.get(path, (None, ''))
    image = bpy.data.images.get(name)
    if not image:
        image = bpy.data.images.load(str(path))
    elif stamp != written:
        image.reload()
    _loaded[path] = written, image.name
    return image if min(image.size) else None


def fit(path, width, height):
    """How large a picture is drawn inside this room."""
    image = _image(path)
    if not image:
        return 0, 0
    scale = min(width / image.size[0], height / image.size[1])
    return image.size[0] * scale, image.size[1] * scale


def picture(path, x, y, height, limit):
    """Draw an image file with its lower left corner at x, y, as high as it fits."""
    image = _image(path)
    if not image:
        return
    w, h = fit(path, limit, height)
    shader = gpu.shader.from_builtin('IMAGE_SCENE_LINEAR_TO_REC709_SRGB')
    shader.uniform_sampler('image', gpu.texture.from_image(image))
    batch_for_shader(shader, 'TRI_FAN', {'pos': [(x, y), (x + w, y), (x + w, y + h), (x, y + h)],
                                         'texCoord': [(0, 0), (1, 0), (1, 1), (0, 1)]}).draw(shader)


def shorten(words, size, limit):
    if width(words, size) <= limit:
        return words
    while words and width(words + '…', size) > limit:
        words = words[:-1]
    return words + '…'


def wrap(words, size, width=None):
    """Split text into lines that fit the width."""
    blf.size(0, size)
    lines = []
    for paragraph in words.splitlines() or ['']:
        current = ""
        for word in paragraph.split(' '):
            trial = (current + ' ' + word) if current else word
            if width and current and blf.dimensions(0, trial)[0] > width:
                lines.append(current)
                current = word
            else:
                current = trial
        lines.append(current)
    return lines


def text(x, y, size, colour, words, width=None):
    """Draw wrapped text downwards from y."""
    lines = wrap(words, size, width)
    blf.color(0, *colour)
    for i, part in enumerate(lines):
        blf.position(0, x, y - i * size * 1.35, 0)
        blf.draw(0, part)


def rows(x, y, size, colour, lines, busy=False):
    """A panel that fits a short list of lines, with its lower left corner at x, y. With busy, a spinner turns
    inside it, in front of the first line."""
    blf.size(0, size)
    room = 1.9 * size if busy else 0
    w = max(blf.dimensions(0, r)[0] for r in lines) + 2.3 * size + room
    h = (len(lines) * 1.6 + .9) * size
    box(x, y, w, h)
    if busy:
        spinner((x + 1.8 * size, y + h - 1.15 * size), size / 14)
    for i, row in enumerate(lines):
        text(x + 1.15 * size + room, y + h - (i * 1.6 + 1.5) * size, size, colour, row)


def free_span(area, region):
    """Where the part of the 3D view starts and ends that the sidebar does not cover."""
    side = next((r for r in area.regions if r.type == 'UI' and r.width > 1), None)
    if not side:
        return 0, region.width
    return (side.width, region.width) if side.x < region.x + region.width / 2 else (0, region.width - side.width)


def close_button(x, y, size, k):
    """A square button with an X: closes what it sits on."""
    box(x, y, size, size, (.24, .24, .29, 1))
    a, b = 8 * k, size - 8 * k
    line([(x + a, y + a), (x + b, y + b)], WHITE, 2 * k)
    line([(x + a, y + b), (x + b, y + a)], WHITE, 2 * k)


def spinner(centre, k):
    """Eight dots in a ring; the bright one goes round while something long runs. Redraw often to animate it."""
    lead = int(time.time() * 10) % 8
    for i in range(8):
        angle = -i * math.pi / 4
        fade = (lead - i) % 8                   # 0 is the bright one, the rest trail behind it
        colour = (*GREEN[:3], max(.15, 1 - fade * .12))
        disc((centre[0] + math.cos(angle) * 7 * k, centre[1] + math.sin(angle) * 7 * k), 2 * k, colour)
