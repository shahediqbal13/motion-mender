"""Skin fixes: smooth a torn, folded or jagged spot of skin over some frames, with the pose left as it is.

The smoothing is worked out once for the fixed animation, then kept as shape keys on the character's mesh: one key
every STEP frames, at full strength on its own frame and fading to nothing on the frames of its neighbours. How strong
each key is gets keyed in the animation itself, as a value on the skeleton that the key follows (a driver). So each
animation carries its own skin fixes: in the Mender window, and in an FBX or glTF file with several animations, where
the keys become blend shapes or morph targets that play in game engines.

The smoothing is Blender's Corrective Smooth: it irons out the posed skin, then puts back the skin's own small
details, so a torn or folded spot gets its shape back without going flat."""
import math
from contextlib import contextmanager

from bpy_extras import anim_utils
import numpy as np

from . import check_mesh

SIZE = .06          # how far the spot reaches, as a share of the character's height; it fades out over as much again
STEP = 2            # a shape key every this many frames; between them the keys blend
ROUNDS = 20         # smoothing rounds: more rounds iron out a bigger fold
PREFIX = 'MM '      # the shape keys made here start with this, so they can be found and replaced


class Smooth:
    """One skin fix of a fix file: where, on which frames, how big and how strong."""

    def __init__(self, near, frames, size=1., strength=1., mesh=None):
        self.near, self.frames, self.mesh = near, tuple(int(f) for f in frames), mesh
        self.size, self.strength = float(size), min(max(float(strength), 0.), 1.)


def key_name(clip, frame):
    return f'{PREFIX}{clip} {frame}'


def build(context, rig, action, clip, smooths, on_file=None):
    """Make the shape keys for the skin fixes of the animation action (playing on rig), and key them in an action
    of their own on each mesh. action remembers them, so showing it shows them (see show).
    on_file: for a fix saved into a file of other timing, the file's frame each frame of action plays on. The keys
    are then made on the file's own frames, so the game plays each key whole on its frame, not blended with the next."""
    remove(rig, clip)
    if not smooths:
        return
    body = check_mesh.Body(rig)
    first, last = (round(t) for t in action.frame_range)
    spans = []
    for smooth in smooths:
        a, b = max(first, smooth.frames[0]), min(last, smooth.frames[1])
        if a >= b:
            raise ValueError(f'smooth_skin: frames {smooth.frames} are not in the animation ({first} to {last})')
        spans.append((smooth, a, b, _reach(body, rig, smooth)))
    frames, step = _key_frames(spans, on_file)
    shifts = {t: 0 for t in frames}
    for smooth, a, b, reach in spans:
        inside = [t for t in sorted(frames) if a - 1e-6 <= t <= b + 1e-6]
        for frame, shift in zip(inside, _shifts(body, action, clip, reach, inside)):
            shifts[frame] = shifts[frame] + shift * smooth.strength
    _keep(rig, body, action, clip, frames, shifts, step)


def _key_frames(spans, on_file):
    """One set of key frames for all the fixes, so where two overlap each key holds both: every STEP frames of each
    span, and its last. Returns {frame of the animation: the frame its key is named by} and the frames between keys."""
    if not on_file:
        return {f: f for _, a, b, _ in spans for f in (*range(a, b + 1, STEP), b)}, STEP
    start, per = on_file(0), on_file(1) - on_file(0)
    frames = {}
    for _, a, b, _ in spans:
        first, last = math.ceil(on_file(a) - 1e-6), math.floor(on_file(b) + 1e-6)
        for f in (*range(first, last + 1, STEP), max(first, last)):
            frames[(f - start) / per] = f
    return frames, STEP / per


def show(rig):
    """Called whenever an animation is put on rig: every skin fix starts off, and the animation keys on its own."""
    for name in [k for k in rig.keys() if k.startswith(PREFIX)]:
        rig[name] = 0.


def remove(rig, clip, prefix=None):
    """Take away the shape keys made for clip's skin fixes, with the values they follow, so they can be made again."""
    prefix = prefix or key_name(clip, '')
    for obj in check_mesh.meshes(rig):
        _drop(obj, prefix)
    for name in [k for k in rig.keys() if k.startswith(prefix)]:
        del rig[name]


def remove_keys(obj, prefix):
    """Take the shape keys whose names start with prefix off one mesh."""
    _drop(obj, prefix)


def strip(obj):
    """Take every skin-fix shape key off a copy of a mesh (the Compare pane's original must not have them)."""
    _drop(obj, PREFIX)


def _drop(obj, prefix):
    key = obj.data.shape_keys
    if not key:
        return
    unfollow(obj, prefix)
    for block in [b for b in key.key_blocks if b.name.startswith(prefix)]:
        obj.shape_key_remove(block)


def drive(block, rig):
    """The shape key follows the value of its name on rig, which the animations key."""
    block.slider_max = 1.
    driver = block.driver_add('value').driver
    driver.type = 'AVERAGE'
    variable = driver.variables.new()
    variable.targets[0].id = rig
    variable.targets[0].data_path = f'["{block.name}"]'


def unfollow(obj, prefix=PREFIX):
    """The skin-fix shape keys stay, at rest, and follow nothing."""
    key = obj.data.shape_keys
    if key and key.animation_data:
        for curve in [d for d in key.animation_data.drivers if d.data_path.startswith(f'key_blocks["{prefix}')]:
            key.animation_data.drivers.remove(curve)
        for block in key.key_blocks:
            if block.name.startswith(prefix):
                block.value = 0.


def follow(obj, old, new):
    """A copy of a mesh with skin fixes, moved by another skeleton (an export's): its keys follow that one's values."""
    key = obj.data.shape_keys
    for driver in (key.animation_data.drivers if key and key.animation_data else ()):
        for variable in driver.driver.variables:
            for target in variable.targets:
                if target.id == old:
                    target.id = new
    for name in [k for k in old.keys() if k.startswith(PREFIX)]:
        new[name] = 0.


def _reach(body, rig, smooth):
    """How much each point of the body is smoothed, from 1 in the spot to 0 outside it. near is a bone name or a list
    of vertex numbers of one mesh (the first one, unless mesh names another)."""
    near = smooth.near
    if isinstance(near, str):
        bone = next((b for b in rig.pose.bones if near in (b.name, b.name.rsplit(':', 1)[-1])), None)
        if not bone:
            raise ValueError(f'smooth_skin: no bone called {near}')
        centre = np.array(rig.matrix_world @ bone.bone.head_local)
    else:
        centre = body.rest[check_mesh.point_numbers(body, near, smooth.mesh)].mean(0)
    size = SIZE * smooth.size * body.height
    distance = np.linalg.norm(body.rest - centre, axis=1)
    reach = np.clip((2 * size - distance) / size, 0, 1)
    return reach * reach * (3 - 2 * reach)


def _shifts(body, action, clip, reach, frames):
    """For each frame, how far each point moves when the spot is smoothed, worked back to the rest pose: a shape key
    moves the skin before the bones do, so its shift must be what the bones then turn into the smoothed spot."""
    with _smoothing(body, reach) as switch:
        switch(False)
        posed, _, turns, _ = check_mesh.record(body, action, clip, frames)
        switch(True)
        smoothed, _, _, _ = check_mesh.record(body, action, clip, frames)
    turn = np.einsum('vk,fvkij->fvij', body.weights, turns[:, body.bones])
    moved = reach > 0
    shift = np.zeros_like(posed)
    shift[:, moved] = np.linalg.solve(turn[:, moved], (smoothed - posed)[:, moved, :, None])[..., 0]
    return shift


@contextmanager
def _smoothing(body, reach):
    """A Corrective Smooth after the skeleton on every mesh the spot reaches, limited to the spot. Taken off after."""
    added, start = [], 0
    for obj in body.meshes:
        count = len(obj.data.vertices)
        part = reach[start:start + count]
        start += count
        if not part.any():
            continue
        group = obj.vertex_groups.new(name='MM smooth')
        for value in np.unique(np.round(part[part > 0], 3)):
            group.add([int(i) for i in np.flatnonzero(np.round(part, 3) == value)], float(value), 'REPLACE')
        modifier = obj.modifiers.new('MM smooth', 'CORRECTIVE_SMOOTH')
        modifier.vertex_group, modifier.iterations, modifier.factor = group.name, ROUNDS, .5
        modifier.rest_source, modifier.smooth_type = 'ORCO', 'LENGTH_WEIGHTED'
        modifier.use_only_smooth, modifier.use_pin_boundary = False, True
        added.append((obj, modifier, group))

    def switch(on):
        for _, modifier, _ in added:
            modifier.show_viewport = modifier.show_render = on
    try:
        yield switch
    finally:
        for obj, modifier, group in added:
            obj.modifiers.remove(modifier)
            obj.vertex_groups.remove(group)


def _keep(rig, body, action, clip, frames, shifts, step):
    """A shape key per frame on each mesh the fix moves, named by frames[frame]. It follows a value on the skeleton
    of the same name, keyed in action to 1 on its frame and to 0 on its neighbours' frames (step away at the ends)."""
    times = sorted(frames)
    start, made = 0, set()
    first, last = (round(t) for t in action.frame_range)
    for obj in body.meshes:
        count = len(obj.data.vertices)
        own = {f: s[start:start + count] for f, s in shifts.items()}
        start += count
        if not any(np.abs(s).max() > 1e-7 for s in own.values()):
            continue
        if not obj.data.shape_keys:
            obj.shape_key_add(name='Basis', from_mix=False)
        key = obj.data.shape_keys
        basis = np.empty(count * 3)
        key.reference_key.data.foreach_get('co', basis)
        basis = basis.reshape(-1, 3)
        into_mesh = np.array(obj.matrix_world.to_3x3().inverted())
        for frame in times:
            name = key_name(clip, frames[frame])
            block = obj.shape_key_add(name=name, from_mix=False)
            block.data.foreach_set('co', (basis + own[frame] @ into_mesh.T).ravel())
            drive(block, rig)
            made.add(name)
    bag = anim_utils.action_ensure_channelbag_for_slot(action, action.slots[0])
    for k, frame in enumerate(times):
        name = key_name(clip, frames[frame])
        if name not in made:
            continue
        rig[name] = 0.
        before = times[k - 1] if k else frame - step
        after = times[k + 1] if k + 1 < len(times) else frame + step
        curve = bag.fcurves.new(f'["{name}"]', group_name='Skin fixes')
        for at, value in ((before, 0.), (frame, 1.), (after, 0.)):
            if first <= at <= last:         # keys outside would make the animation longer
                curve.keyframe_points.insert(at, value, options={'FAST'}).interpolation = 'LINEAR'
        curve.update()
