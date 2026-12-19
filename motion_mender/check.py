"""Check an animation's fix by measuring, not by looking: every frame of the original and the fixed version is posed,
and their skin and bones are compared.

    blender -b --factory-startup --python launch.py -- check <character> <animation> [near] [frames] [kind]
            [report.json]

near: the spot to judge, as a bone name (Spine) or point numbers joined by commas (the "mesh vertices" of a red box),
with the mesh's name and a colon in front when the character has several meshes (Body:6203,6207).
frames: first-last, such as 20-50, or all (the default).
kind: the fault being fixed at the spot: skin (folded over or torn), into (one part going into another), pop (a
sudden jerk), pose (a joint bent the wrong way: a knee is measured, any other joint is judged by eye), or any (the
default: every kind the spot clearly has).

It prints what the original has wrong, whether the spot is fixed, what is still there nearby, what the fix made worse
anywhere on the body, and what it moved. The last line is RESULT: and one of
    FIXED         the spot's fault is gone, the same kind of fault is gone from around it and from the limbs it
                  touches, a knee there bends the right way, and the fix made nothing worse
    NOT FIXED     any of that is not so
    CHECK BY EYE  nothing measurable at the spot (such as a pose that looks wrong): judge it with pictures
    NO SPOT       no near was given; the list of what the original has wrong is still printed
The result is kept beside the fix file, with the fix it measured, so the Mender window can show it.
"""
import json

import bpy
import numpy as np

from . import check_bends
from . import check_mesh
from . import history
from . import render
from . import repair
from .check_bends import JOINTS, KNEES, OFF, WORSE
from .check_mesh import part

SPOT = .08          # the spot reaches this far around the marked points, as a share of the character's height
AROUND = 2          # what is around the spot reaches this many times as far
WHILE = .5          # seconds: what is left this close in time to the marked fault is part of it
STILL = 1.          # seconds: a fix that stops a moving joint for this long freezes it
TURNS = 30          # degrees a joint turns over STILL in the original, so it clearly moves there
LEFT = {'flipped': 2, 'crossing': 4}    # what a fixed spot may have above its best frame in the original
MORE = 6            # this many more flipped triangles on a part than in the original is a new fold the fix made
CROSS = 4           # this many more triangles crossing another part is a new place where it goes in
SHARE = .25         # or a quarter more, on a part that had many already
POP = 10            # degrees: a joint that swings this far out of its path for 1 to 3 frames, and back, pops
JUMP = .0075        # a fix that moves a bone this much more suddenly than the original makes a jump
SKID = .005         # a foot on the ground that skids this much more per frame than in the original slides
GROUND = .015       # a foot is on the ground when it is this close to its lowest point in the animation
MOVED = .01         # a bone that moved this far is listed as moved by the fix
FEET = ('LeftFoot', 'RightFoot', 'LeftToeBase', 'RightToeBase')
KINDS = {'flipped': 'flipped triangles (skin folded over or torn)',
         'crossing': 'triangles going into another body part', 'pops': 'frames where it pops'}
ASKED = {'skin': 'flipped', 'into': 'crossing', 'pop': 'pops', 'pose': 'pose'}


def check(character, clip, near='', frames='', kind='any', report=''):
    rig, original = render.load(character, clip)
    text = history.fix_text(character, clip)            # the version measured, read before it runs
    fixed = repair.repaired_copy(bpy.context, rig, character, clip)
    body = check_mesh.Body(rig)
    whole = check_mesh.pose_all(rig, original, clip)    # the whole original: how its knees bend and its feet slide
    right = check_bends.right_ways(rig, whole)
    check_mesh.no_preserve_volume(body)
    first, last = (round(t) for t in original.frame_range)
    if frames and frames != 'all':
        a, b = (int(x) for x in frames.split('-'))
        first, last = max(first, a), min(last, b)
    numbers = list(range(first, last + 1))
    before, after = (_measure(body, numbers, right, *check_mesh.record(body, action, clip, numbers))
                     for action in (original, fixed))
    lines = ['In the original:'] + (_faults(body, numbers, before) or ['  nothing found'])
    result, left = 'NO SPOT', []
    if near:
        if kind != 'any' and kind not in ASKED:
            raise SystemExit(f'kind is skin, into, pop, pose or any, not {kind}')
        spot_lines, result, left = _judge_spot(body, numbers, before, after, _spot(body, rig, near), ASKED.get(kind))
        lines += spot_lines
    problems = _new_folds(body, numbers, before, after) + _new_inside(body, numbers, before, after)
    problems += _new_bends(numbers, before, after) + _frozen(body, numbers, before, after)
    problems += _jumps(body, numbers, before, after) + _skids(body, numbers, before, after, whole)
    lines += ['New problems the fix made:'] + (problems or ['  none'])
    lines += ['Moved by the fix:'] + (_moved(body, numbers, before, after) or ['  nothing'])
    if problems:
        result = 'NOT FIXED'
    print(f'Check of {character} {clip}, frames {first} to {last}, the fixed version against the original.')
    print('\n'.join(lines))
    print(f'RESULT: {result}')
    history.save_check(character, clip, text, {'result': result, 'near': near, 'frames': [first, last], 'kind': kind,
                                               'left': left + [p.strip() for p in problems]})
    if report:
        with open(report, 'w') as file:
            json.dump({'character': character, 'animation': clip, 'frames': [first, last], 'result': result,
                       'lines': lines}, file, indent=1)


def _measure(body, frames, right, points, bones, turns, own):
    """Every fault on every frame: flipped triangles, parts inside each other, pops, knees and elbows bent off their
    right way, and where the bones are."""
    inside = [body.inside(p) for p in points]
    measured = {'flipped': [body.flipped(p, t) for p, t in zip(points, turns)], 'inside': [i[0] for i in inside],
                'crossing': [i[1] for i in inside], 'bones': bones}
    measured['kick'] = _by_part(body, _kick(bones))
    measured['pops'] = _pops(body, frames, own)
    measured['speed'] = _speed(own)
    measured['off'] = check_bends.off(check_bends.recorded(body.rig, turns), right)
    return measured


def _kick(bones):
    """How suddenly each bone changes its movement on each frame (0 on the first and last frame)."""
    kick = np.zeros(bones.shape[:2])
    kick[1:-1] = np.linalg.norm(bones[2:] - 2 * bones[1:-1] + bones[:-2], axis=2)
    return kick


def _pops(body, frames, own):
    """{part: frames where a joint swings out of its path and back within 1 to 3 frames}. A foot that lands or a punch
    that stops changes its path and keeps the new one, so it does not count."""
    own = own / np.linalg.norm(own, axis=2, keepdims=True)
    angle = lambda a, b: np.degrees(2 * np.arccos(np.clip(np.abs(np.einsum('fbi,fbi->fb', a, b)), 0, 1)))
    popped = np.zeros(own.shape[:2])
    for k in (1, 2, 3):
        if len(own) <= 2 * k:
            break
        before, after = own[:-2 * k], own[2 * k:]
        after = after * np.sign(np.einsum('fbi,fbi->fb', before, after))[..., None]
        middle = (before + after) / np.linalg.norm(before + after, axis=2, keepdims=True)
        out = angle(own[k:-k], middle)                  # how far the joint is from the way between
        span = angle(before, after)                     # how far it went in all
        popped[k:-k] = np.maximum(popped[k:-k], np.where((out > POP) & (out > 2 * span), out, 0))
    pops = {}
    for name, values in _by_part(body, popped).items():
        if values.any():
            pops[name] = [f for f, v in zip(frames, values) if v]
    return pops


def _spot(body, rig, near):
    """The triangles of the marked spot, near the given points or bone in the rest pose, the triangles around it, and
    the spot's body parts."""
    mesh, _, numbers = near.rpartition(':')
    points = numbers.replace(',', '').replace(' ', '').isdigit()
    if points:
        centres = body.rest[check_mesh.point_numbers(body, [n for n in numbers.split(',') if n.strip()], mesh)]
    else:
        bone = next((b for b in rig.data.bones if part(b.name) == part(near)), None)
        if not bone:
            raise SystemExit(f'No bone called {near}')
        world = rig.matrix_world
        centres = np.array([tuple(world @ bone.head_local), tuple(world @ bone.tail_local)])
    distance = np.min(np.linalg.norm(body.rest[:, None] - centres[None], axis=2), axis=1)
    triangles, around = (np.flatnonzero((distance < reach * body.height)[body.triangles].all(1))
                         for reach in (SPOT, AROUND * SPOT))
    parts = {body.parts[p] for p in body.part_of_triangle[triangles] if p >= 0}
    if not points:
        parts.add(part(near))
    return triangles, around, parts


def _judge_spot(body, frames, before, after, spot, asked=None):
    """The kind of fault asked for (or each kind the spot clearly has in the original) must be gone: from the spot,
    from around it and from the limbs it touches. A knee at the spot must bend the right way. What the fix made worse
    anywhere, the spot included, is listed with the new problems. Returns the lines, the result and what is left."""
    triangles, around, parts = spot
    limbs = set(parts)                          # and the parts that go into them there
    lines, nearby, left, found = [], [], [], False
    for kind in ('flipped', 'crossing'):
        was, now = _counts(before[kind], triangles), _counts(after[kind], triangles)
        allowed = min(was) + LEFT[kind]         # what the spot has where it looks right, and a little more
        if max(was) > allowed and asked in (None, kind):
            found = True
            bad = [f for f, n in zip(frames, now) if n > allowed]
            left += [f'{KINDS[kind]} at the marked spot, frames {_spans(bad)}'] if bad else []
            lines.append(f'The marked spot, {KINDS[kind]}: {max(was)} at worst before, {max(now)} after,'
                         f' {min(was)} where it looks right. ' + (f'Still there on frames {_spans(bad)}.'
                                                                  if bad else 'Gone.'))
            big = SHARE * max(was)                  # a fault a quarter the size of the marked one is still there
            faulty = [n > allowed for n in was]
            during = _during(frames, faulty)
            if kind == 'flipped':
                nearby += _around(frames, before, after, around, max(MORE, big), during)
            else:
                limbs |= _partners(body, before['inside'], parts, faulty)
                nearby += _limbs(body, frames, before, after, limbs, max(CROSS, big), during)
    was = sorted({f for p in parts for f in before['pops'].get(p, [])})
    now = sorted({f for p in parts for f in after['pops'].get(p, [])})
    if (was or now) and asked in (None, 'pops'):
        found |= bool(was)
        left += [f'the marked spot pops on frames {_spans(now)}'] if now else []
        lines.append(f'The marked spot, {KINDS["pops"]}: {_spans(was) or "none"} before, {_spans(now) or "none"} after.')
    for name in KNEES:
        if name not in before['off'] or not check_bends.limb(body.rig, name) & limbs:
            continue
        was, now = (_wrong(frames, version['off'][name]) for version in (before, after))
        if was or now:
            found |= bool(was) and asked in (None, 'pose')
            left += [f'the {JOINTS[name]} bends the wrong way on frames {_spans(now)}'] if now else []
            lines.append(f'The {JOINTS[name]} at the marked spot bends the wrong way (sideways or backward):'
                         f' frames {_spans(was) or "none"} before, {_spans(now) or "none"} after.')
    if nearby:
        lines += ['Still there nearby (the same kind of fault around the spot or on the limbs it touches):'] + nearby
        left += [line.strip() for line in nearby]
    if left:
        return lines, 'NOT FIXED', left
    if not found:
        lines.append('The marked spot: nothing measurable wrong there in the original (such as a pose that only looks'
                     ' wrong). Judge it with pictures.')
        return lines, 'CHECK BY EYE', left
    return lines, 'FIXED', left


def _counts(found, triangles):
    """How many of the found triangles are among these, on each frame."""
    return [len(np.intersect1d(f, triangles)) for f in found]


def _during(frames, faulty):
    """The frames within WHILE seconds of a frame where the spot is at fault: a fault a second away is another one."""
    scene = bpy.context.scene
    reach = WHILE * scene.render.fps / scene.render.fps_base
    hits = [f for f, bad in zip(frames, faulty) if bad]
    return [any(abs(f - h) <= reach for h in hits) for f in frames]


def _around(frames, before, after, around, more, during):
    """Skin still folded over or torn just around the spot (what a small box leaves out): more flipped triangles
    than where it looks right. A few come and go as skin bends, so fewer than more do not count."""
    was, now = _counts(before['flipped'], around), _counts(after['flipped'], around)
    bad = [(f, n) for f, n, near in zip(frames, now, during) if near and n > min(was) + more]
    return [f'  skin folded over or torn around the spot: frames {_spans([f for f, _ in bad])}, up to'
            f' {max(n for _, n in bad)} flipped triangles ({min(was)} where it looks right)'] if bad else []


def _partners(body, inside, parts, crossed):
    """The parts that go into the spot's parts on the frames where the spot is crossed."""
    mine = {k for k, p in enumerate(body.parts) if p in parts}
    return {body.parts[k] for found, bad in zip(inside, crossed) if bad
            for pair, n in found.items() if n >= CROSS and mine & set(pair) for k in pair}


def _limbs(body, frames, before, after, parts, more, during):
    """These body parts still going into another part on any checked frame, not only at the marked points. Parts
    brush each other in many good animations (a heavy arm on the belly), so fewer than more triangles do not count."""
    mine = {k for k, p in enumerate(body.parts) if p in parts}
    lines = []
    for pair in sorted({pair for found in after['inside'] for pair in found if mine & set(pair)}):
        was = [found.get(pair, 0) for found in before['inside']]
        now = [found.get(pair, 0) for found in after['inside']]
        bad = [(f, n) for f, n, near in zip(frames, now, during) if near and n > min(was) + more]
        if bad:
            lines.append(f'  {_name(body, pair[0])} and {_name(body, pair[1])} go into each other: frames'
                         f' {_spans([f for f, _ in bad])}, up to {max(n for _, n in bad)} triangles crossing')
    return lines


def _wrong(frames, off):
    """The frames where a joint bends the wrong way."""
    return [f for f, d in zip(frames, off) if d > OFF]


def _faults(body, frames, measured):
    """What is wrong in one version: parts with clearly more flipped triangles than on their best frame, parts that go
    into each other, and pops. The worst first."""
    lines = []
    for p, values in sorted(_per_part(body, measured['flipped']).items(), key=lambda kv: -kv[1].max())[:6]:
        best = values.min()
        bad = [f for f, n in zip(frames, values) if n > best + MORE]
        if bad:
            lines.append(f'  skin folded over or torn at {_name(body, p)}: frames {_spans(bad)}, up to'
                         f' {values.max()} flipped triangles ({best} on its best frame)')
    crossings = [(pair, [(f, n) for f, n in hits if n >= CROSS]) for pair, hits in _pairs(frames, measured['inside'])]
    for (a, b), hits in sorted(crossings, key=lambda kv: -max((n for _, n in kv[1]), default=0))[:6]:
        if hits:
            lines.append(f'  {_name(body, a)} and {_name(body, b)} go into each other: frames'
                         f' {_spans([f for f, _ in hits])}, up to {max(n for _, n in hits)} triangles crossing')
    for name, bad in measured['pops'].items():
        lines.append(f'  {name} pops on frames {_spans(bad)}')
    for name in KNEES:
        bad = _wrong(frames, measured['off'].get(name, ()))
        if bad:
            lines.append(f'  {JOINTS[name]} ({name}) bends the wrong way, sideways or backward: frames {_spans(bad)},'
                         f' up to {measured["off"][name].max():.0f}° off the way it bends on other frames')
    return lines


def _per_part(body, found):
    """For each body part, how many of the found triangles it has on each frame."""
    counts = np.zeros((len(body.parts), len(found)), np.int64)
    for k, triangles in enumerate(found):
        parts = body.part_of_triangle[triangles]
        np.add.at(counts[:, k], parts[parts >= 0], 1)
    return dict(enumerate(counts))


def _new_folds(body, frames, before, after):
    was, now = _per_part(body, before['flipped']), _per_part(body, after['flipped'])
    lines = []
    for p in was:
        bad = [f for f, a, b in zip(frames, was[p], now[p]) if b > a + max(MORE, SHARE * a)]
        if bad:
            lines.append(f'  skin newly folded over or torn at {_name(body, p)}: frames {_spans(bad)},'
                         f' up to {(now[p] - was[p]).max()} more flipped triangles')
    return lines


def _new_inside(body, frames, before, after):
    """Parts that go into each other more than on that frame of the original, and more than they ever do in it (some
    characters' legs brush past each other in every step)."""
    most = {}
    for found in before['inside']:
        for pair, n in found.items():
            most[pair] = max(most.get(pair, 0), n)
    new = {}
    for frame, was, now in zip(frames, before['inside'], after['inside']):
        for pair, n in now.items():
            limit = max(was.get(pair, 0), most.get(pair, 0))
            if n > limit + max(CROSS, SHARE * limit):
                new.setdefault(pair, []).append((frame, n, was.get(pair, 0)))
    return [f'  {_name(body, a)} goes into {_name(body, b)} more: frames {_spans([h[0] for h in hits])},'
            f' up to {max(h[1] for h in hits)} triangles crossing (original {max(h[2] for h in hits)})'
            for (a, b), hits in new.items()]


def _new_bends(frames, before, after):
    """Knees and elbows the fix turns further off the way they bend than the original does."""
    lines = []
    for name, now in after['off'].items():
        was = before['off'][name]
        bad = [(f, b, a) for f, a, b in zip(frames, was, now) if b > OFF and b > a + WORSE]
        if bad:
            lines.append(f'  {JOINTS[name]} ({name}) newly bends the wrong way: frames {_spans([h[0] for h in bad])},'
                         f' up to {max(h[1] for h in bad):.0f}° off (original {max(h[2] for h in bad):.0f}°)')
    return lines


def _speed(own):
    """How many degrees each bone turns against its parent from the frame before (0 on the first frame)."""
    own = own / np.linalg.norm(own, axis=2, keepdims=True)
    speed = np.zeros(own.shape[:2])
    speed[1:] = np.degrees(2 * np.arccos(np.clip(np.abs(np.einsum('fbi,fbi->fb', own[1:], own[:-1])), 0, 1)))
    return speed


def _frozen(body, frames, before, after):
    """A joint the fix stops where the original moves it: holding one pose over a long stretch takes the motion
    away (a wave without its wave). Main bones only: fingers keep their own motion when the hand is held."""
    scene = bpy.context.scene
    span = max(2, round(STILL * scene.render.fps / scene.render.fps_base))
    lines = []
    for b, bone in enumerate(body.rig.pose.bones):
        name = bone.name.rsplit(':', 1)[-1]
        if name != part(bone.name) or name not in body.parts:
            continue
        popped = [abs(f - p) <= 3 for f in frames for p in [min(before['pops'].get(name, [-99]), key=lambda p: abs(f - p))]]
        was, now = (np.where(popped, 0., version['speed'][:, b]) for version in (before, after))    # a pop is no motion
        stopped = np.zeros(len(frames), bool)
        for k in range(max(0, len(frames) - span + 1)):
            moved = was[k + 1:k + span].sum()
            if moved > TURNS and now[k + 1:k + span].sum() < SHARE * moved:
                stopped[k:k + span] = True
        if stopped.any():
            lines.append(f'  {name} stops moving on frames {_spans([f for f, s in zip(frames, stopped) if s])}: it'
                         f' turns {was[stopped].sum():.0f}° there in the original, {now[stopped].sum():.0f}° in the fix'
                         ' (keep its motion: take away only the wrong extra turn)')
    return lines


def _jumps(body, frames, before, after):
    """A fix must change the motion smoothly: a part that moves more suddenly than on that frame of the original, and
    more suddenly than it ever does in the original, jumps."""
    lines = []
    for name, values in after['kick'].items():
        more = values - np.maximum(before['kick'][name], before['kick'][name].max())
        bad = [f for f, m in zip(frames, more) if m > JUMP * body.height]
        if bad:
            lines.append(f'  {name} jumps on frames {_spans(bad)} (moves {_cm(more.max())} more suddenly than in'
                         ' the original)')
    return lines


def _skids(body, frames, before, after, whole):
    """A foot on the ground must not skid more than in the original: on that frame, and anywhere in the whole
    animation (a fault can hide the foot's usual slide as it lifts off)."""
    lines, tails = [], check_mesh.tails(body.rig, whole)
    for name in FEET:
        was, now = (_skid(body, version['bones'], name) for version in (before, after))
        if was is None:
            continue
        most = max(was.max(), _skid(body, tails, name).max())
        bad = [f for f, a, b in zip(frames, was, now) if b - max(a, most) > SKID * body.height]
        if bad:
            lines.append(f'  {name} slides on the ground on frames {_spans(bad)} (up to {_cm((now - was).max())}'
                         ' a frame more than in the original)')
    return lines


def _skid(body, bones, name):
    """How far a foot moves sideways on each frame while it is on the ground (0 when it is in the air)."""
    found = [b for b, bone in enumerate(body.rig.pose.bones) if part(bone.name) == name]
    if not found:
        return None
    path = bones[:, found[0]]
    down = path[:, 2] < path[:, 2].min() + GROUND * body.height
    skid = np.zeros(len(path))
    skid[1:] = np.linalg.norm(path[1:, :2] - path[:-1, :2], axis=1) * (down[1:] & down[:-1])
    return skid


def _moved(body, frames, before, after):
    moved = _by_part(body, np.linalg.norm(after['bones'] - before['bones'], axis=2))
    lines = []
    for name, values in sorted(moved.items(), key=lambda kv: -kv[1].max())[:8]:
        if values.max() > MOVED * body.height:
            when = [f for f, m in zip(frames, values) if m > MOVED * body.height]
            lines.append(f'  {name}: up to {_cm(values.max())}, frames {_spans(when)}')
    return lines


def _by_part(body, values):
    """Per body part (fingers count as the hand), the largest value of its bones on each frame. Bones that move no
    skin, such as end bones, are left out."""
    parts = {}
    for b, bone in enumerate(body.rig.pose.bones):
        name = part(bone.name)
        if name in body.parts:
            parts[name] = np.maximum(parts[name], values[:, b]) if name in parts else values[:, b]
    return parts


def _pairs(frames, inside):
    pairs = {}
    for frame, found in zip(frames, inside):
        for pair, n in found.items():
            pairs.setdefault(pair, []).append((frame, n))
    return list(pairs.items())


def _name(body, p):
    return body.parts[p] if p >= 0 else 'unweighted skin'


def _cm(value):
    return f'{value * 100:.1f} cm'


def _spans(frames):
    """15, 16, 17, 20 -> '15-17, 20'."""
    spans, start = [], None
    for k, f in enumerate(frames):
        if start is None:
            start = f
        if k + 1 == len(frames) or frames[k + 1] != f + 1:
            spans.append(f'{start}' if start == f else f'{start}-{f}')
            start = None
    return ', '.join(spans)


def main(args):
    if len(args) < 2:
        raise SystemExit(__doc__)
    check(*args)
