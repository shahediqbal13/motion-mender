"""Boxes the person puts on a character, and the pictures that show them to an agent."""
import math

import bpy
from bpy_extras.view3d_utils import location_3d_to_region_2d, region_2d_to_origin_3d, region_2d_to_vector_3d
import gpu
from mathutils import Matrix, Vector
import numpy as np

from . import overlay

WIDE, CLOSE = 2560, 900         # pixels across the full render, and across the close-up cut from it
CELL, COLUMNS, CELL_SHAPE = 360, 3, 1.2     # CELL_SHAPE is height by width
# One frame in a sheet of captured frames
BOX = .03                       # half the width of a new box as a share of the view's width
BADGE, LINE, HANDLE = 11, 2.5, 5    # radius of the number, thickness of the edge and half a handle, in pixels on screen
GRIP = 2.                       # how near the mouse must be to a handle, in handle sizes
HOVER, DARK = (1, .68, .62, 1), (.1, .03, .03, 1)
SMALL, LARGE = .006, .3         # the smallest and largest half side after zooming, as a share of the view's width
SIDES = [(x, y) for x in (-1, 0, 1) for y in (-1, 0, 1) if x or y]     # the handles; (0, 0) holds the whole box


def window_region(area):
    return next(r for r in area.regions if r.type == 'WINDOW')


BARS = ('show_region_tool_header', 'show_region_header', 'show_region_toolbar', 'show_region_ui', 'show_region_hud', 'show_gizmo')


def hide_bars(window, area):
    """Hide Blender's own header, tool bars, sidebar and view buttons in one part of the window.
    Plain settings: turned off inside a context override, Blender 5.3 turns the header, tool bar and sidebar back on."""
    space = area.spaces.active
    for bar in BARS:
        setattr(space, bar, False)


def bars_shown(area):
    space = area.spaces.active
    return any(getattr(space, bar) for bar in BARS)


def hit(rig, origin, direction):
    """The skin under a ray: where it is, which bone moves it and which vertices it has. None beside the character."""
    deps = bpy.context.evaluated_depsgraph_get()
    found, point, _, index, obj, _ = bpy.context.scene.ray_cast(deps, origin, direction)
    if not found or obj.find_armature() != rig:
        return None
    vertices = list(obj.data.polygons[index].vertices)
    weights = {}
    for v in vertices:
        for g in obj.data.vertices[v].groups:
            weights[g.group] = weights.get(g.group, 0) + g.weight
    bone = obj.vertex_groups[max(weights, key=weights.get)].name.rsplit(':', 1)[-1] if weights else '?'
    return {'point': tuple(point), 'bone': bone, 'vertices': vertices, 'mesh': obj.name}


def under_mouse(rig, area, x, y):
    region, space = window_region(area), area.spaces.active.region_3d
    at = Vector((x - region.x, y - region.y))
    direction = region_2d_to_vector_3d(region, space, at)
    # An orthographic view starts its rays at the view plane, which can be inside the body.
    mark = hit(rig, region_2d_to_origin_3d(region, space, at) - direction * 20, direction)
    if mark:
        mark['size'] = mark['tall'] = BOX * region.width / scale_at(region, space, Vector(mark['point']))
    return mark


def scale_at(region, space, point):
    """Pixels per metre at a point, so that a ring stays as large as the spot it was drawn around."""
    across = space.view_rotation @ Vector((.01, 0, 0))
    a, b = (location_3d_to_region_2d(region, space, p) for p in (point, point + across))
    return (b - a).length * 100 if a and b else 1.


def rect(mark, region, space):
    """Where a box is on screen: its middle, and half its width and height, in region pixels. No middle when it is behind the
    viewer. Sizes are kept in metres, so a box stays as large as the spot it was drawn around when the view zooms."""
    point = Vector(mark['point'])
    at, scale = location_3d_to_region_2d(region, space, point), scale_at(region, space, point)
    low, high = SMALL * region.width, LARGE * region.width
    return at, Vector([min(max(m * scale, low), high) for m in (mark['size'], mark.get('tall', mark['size']))])


def resize(mark, region, space, side, x, y):
    """Move the edges a handle holds to the mouse. The middle stays, so the box grows on both sides."""
    at, half = rect(mark, region, space)
    scale = scale_at(region, space, Vector(mark['point']))
    if side[0]:
        mark['size'] = max(abs(x - at.x), SMALL * region.width) / scale
    if side[1]:
        mark['tall'] = max(abs(y - at.y), SMALL * region.width) / scale


def mark_at(marks, region, space, x, y):
    """The box under the mouse, and what the mouse would hold: a handle as (side x, side y), or (0, 0) for the whole box.
    Handles come first, then the nearest box. (None, None) beside every box."""
    found, size = [], bpy.context.preferences.system.ui_scale
    for mark in marks:
        at, half = rect(mark, region, space)
        if not at:
            continue
        off, grip = Vector((x, y)) - at, HANDLE * size * GRIP
        for side in SIDES:
            if (off - Vector((side[0] * half.x, side[1] * half.y))).length <= grip:
                found.append((0, off.length, len(found), mark, side))
        if (off - _badge(half, size)).length <= BADGE * size or abs(off.x) <= half.x + grip and abs(off.y) <= half.y + grip:
            found.append((1, off.length, len(found), mark, (0, 0)))
    return min(found)[3:] if found else (None, None)


def _badge(half, size):
    """The number sits off the upper right corner and keeps its size, so it never covers the spot."""
    return half + Vector((1, 1)) * BADGE * size * .8


def _handles(at, half, size, scale):
    for side in SIDES:
        middle = at + Vector((side[0] * half.x, side[1] * half.y))
        overlay.square(middle, HANDLE * size * scale + 1.5, (0, 0, 0, .6))
        overlay.square(middle, HANDLE * size * scale, overlay.WHITE)


def draw(marks, region, space, scale=1., live=False, under=None):
    """Numbered boxes, in the live view or in a picture that is scale times as large. The live view also shows selected ones
    in gold with handles to resize them, and lights up the one under the mouse."""
    size = bpy.context.preferences.system.ui_scale
    for i, mark in enumerate(marks, 1):
        at, half = rect(mark, region, space)
        if at:
            on = live and mark.get('on')
            colour = overlay.GOLD if on else HOVER if live and mark is under else overlay.RED
            line = LINE * size * (1.5 if on else 1) * scale
            number, badge = at * scale + _badge(half, size) * scale, BADGE * size * scale
            at, half = at * scale, half * scale
            overlay.frame(at, half, (0, 0, 0, .45), line * 2.2)
            overlay.frame(at, half, colour, line)
            if live and (on or mark is under):
                _handles(at, half, size, scale)
            overlay.disc(number, badge * 1.14, (0, 0, 0, .6))
            overlay.disc(number, badge, colour)
            words = str(i)
            overlay.text(number.x - overlay.width(words, badge * 1.3) / 2, number.y - badge * .46, badge * 1.3, DARK, words)


def _save(pixels, path):
    image = bpy.data.images.new(path.name, pixels.shape[1], pixels.shape[0])
    image.pixels.foreach_set((pixels.astype(np.float32) / 255).ravel())
    image.filepath_raw, image.file_format = str(path), 'PNG'
    image.save()
    bpy.data.images.remove(image)


def _render(area, width, paint):
    """The 3D view without captions as rows of pixels from the bottom up. Paint draws on top, in picture pixels."""
    region, view = window_region(area), area.spaces.active
    space, height = view.region_3d, round(region.height * width / region.width)
    screen = gpu.types.GPUOffScreen(width, height)
    try:
        screen.draw_view3d(bpy.context.scene, bpy.context.view_layer, view, region, space.view_matrix, space.window_matrix,
                           do_color_management=True)
        with screen.bind(), gpu.matrix.push_pop(), gpu.matrix.push_pop_projection():
            gpu.matrix.load_matrix(Matrix.Identity(4))
            gpu.matrix.load_projection_matrix(Matrix.Translation((-1, -1, 0)) @ Matrix.Diagonal((2 / width, 2 / height, 1, 1)))
            paint(region, space, width / region.width)
        pixels = np.array(screen.texture_color.read(), dtype=np.uint8).reshape(height, width, 4)
    finally:
        screen.free()
    pixels[..., 3] = 255
    return pixels


def photograph(area, marks, path):
    """Save the view with the boxes on it. Returns the close-up's path, and each box's middle and size in the picture's pixels."""
    region, space = window_region(area), area.spaces.active.region_3d
    pixels = _render(area, WIDE, lambda *where: draw(marks, *where))
    height, width = pixels.shape[:2]
    scale = width / region.width
    path.parent.mkdir(parents=True, exist_ok=True)
    _save(pixels[::2, ::2], path)
    boxes = [(at * scale, half * scale) for at, half in (rect(m, region, space) for m in marks) if at]
    if not boxes:
        return None, []
    spots = [at for at, _ in boxes]
    middle = sum(spots, Vector((0, 0))) / len(spots)
    size = int(min(height, width, max([CLOSE, *(((s - middle).length + h.length) * 2.2 for s, h in boxes)])))
    # Pad with the background, so the boxes stay in the middle even next to the picture's edge.
    padded = np.empty((height + 2 * size, width + 2 * size, 4), dtype=np.uint8)
    padded[:] = pixels[0, 0]
    padded[size:size + height, size:size + width] = pixels
    left, low = (int(c - size / 2) + size for c in middle)
    close = path.with_name(path.stem + '_close.png')
    _save(padded[low:low + size, left:left + size], close)
    return close, [((round(s.x / 2), round((height - s.y) / 2)), (round(h.x), round(h.y))) for s, h in boxes]


def strip(area, frames, seek, path):
    """Photograph several frames into one sheet, COLUMNS across, each with its number."""
    left, right = overlay.free_span(area, window_region(area))
    cells = []
    for frame in frames:
        seek(frame)
        pixels = _render(area, CELL * 4, lambda *_: None)
        middle = round((left + right) / 2 / window_region(area).width * pixels.shape[1])
        half = min(round(pixels.shape[0] / CELL_SHAPE / 2), middle, pixels.shape[1] - middle)
        cut = pixels[:, middle - half:middle + half]
        rows = np.linspace(0, cut.shape[0] - 1, round(CELL * CELL_SHAPE)).astype(int)
        cells.append(cut[rows][:, np.linspace(0, cut.shape[1] - 1, CELL).astype(int)])
    lines = math.ceil(len(cells) / COLUMNS)
    tall = cells[0].shape[0]
    sheet = np.zeros((lines * tall, COLUMNS * CELL, 4), dtype=np.uint8)
    sheet[..., 3] = 255
    for i, cell in enumerate(cells):
        low, side = (lines - 1 - i // COLUMNS) * tall, i % COLUMNS * CELL
        sheet[low:low + tall, side:side + CELL] = cell
        sheet[low:low + 2, side:side + CELL, :3] = sheet[low:low + tall, side:side + 2, :3] = 90
    path.parent.mkdir(parents=True, exist_ok=True)
    _save(sheet, path)
