"""Several frames and views of an animation, before and after its fix, in one picture. One Blender start and one
picture to look at instead of many, so the AI agent checks a fix much faster:

    blender -b --factory-startup --python launch.py -- sheet <character> <animation> <frames> <picture.png>
            [sides] [part]

frames: frame numbers joined by commas, such as 430,442,455. sides: front, three, side, back or other, joined by
commas (default front,other). part: body (default), face, left, right, feet, or a bone name such as Spine for a close
view centred on that bone. Rows go side by side: for each side
the original, then the fixed version; columns are the frames, in the order given. The layout is printed too."""
import tempfile
from pathlib import Path

import bpy
import numpy

from . import render
from . import repair

WIDTH = 1600        # the whole sheet at most, in pixels: what an agent sees without shrinking it
LINE = 4            # dark lines between pictures


def sheet(character, clip, frames, picture, sides='front,other', part='body'):
    frames = [round(float(f)) for f in frames.split(',') if f.strip()]
    rows = [(side, version) for side in sides.split(',') if side.strip() for version in ('original', 'fixed')]
    if not frames or not rows or len(frames) > 8 or len(rows) > 8:
        raise SystemExit('Give 1 to 8 frames and 1 to 4 sides')
    rig, original = render.load(character, clip)
    fixed = repair.repaired_copy(bpy.context, rig, character, clip)
    cell = max(200, min(600, WIDTH // max(len(frames), len(rows))))
    grid = numpy.zeros((len(rows) * cell, len(frames) * cell, 4), numpy.float32)
    grid[..., 3] = 1
    with tempfile.TemporaryDirectory() as temp:
        for row, (side, version) in enumerate(rows):
            for column, frame in enumerate(frames):
                path = Path(temp) / f'{row}_{column}.png'
                shown = fixed if version == 'fixed' else original
                render.picture_of(rig, original, shown, clip, frame, side.strip(), part, path, cell)
                top = (len(rows) - 1 - row) * cell          # a picture's pixel rows start at the bottom
                grid[top:top + cell, column * cell:(column + 1) * cell] = _pixels(path, cell)
    for k in range(1, len(rows)):
        grid[k * cell - LINE // 2:k * cell + LINE // 2] = (.1, .1, .1, 1)
    for k in range(1, len(frames)):
        grid[:, k * cell - LINE // 2:k * cell + LINE // 2] = (.1, .1, .1, 1)
    _save(grid, picture)
    print(f'Sheet {picture}: {len(rows)} rows, {len(frames)} columns.')
    print('Columns: ' + ', '.join(f'frame {f}' for f in frames))
    for row, (side, version) in enumerate(rows, 1):
        print(f'Row {row}: {version}, {side.strip()} view')


def _pixels(path, cell):
    image = bpy.data.images.load(str(path))
    pixels = numpy.empty(cell * cell * 4, numpy.float32)
    image.pixels.foreach_get(pixels)
    bpy.data.images.remove(image)
    return pixels.reshape(cell, cell, 4)


def _save(grid, picture):
    height, width = grid.shape[:2]
    image = bpy.data.images.new('Sheet', width, height, alpha=True)
    image.pixels.foreach_set(grid.ravel())
    image.filepath_raw, image.file_format = str(picture), 'PNG'
    image.save()


def main(args):
    if len(args) < 4:
        raise SystemExit(__doc__)
    sheet(*args)
