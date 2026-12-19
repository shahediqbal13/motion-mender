"""Fix files: a small Python file per animation that changes its fixed copy.

A fix file lives at <work folder>/Fixes/<character>/<animation>.py and has one function:

    def fix(anim):
        # Turn the right wrist back 40 degrees on frames 20 to 60, easing in and out over 6 frames.
        anim.rotate('RightHand', frames=(20, 60), x=-40, ease=6)
        # The belly's skin tears on frames 20 to 40 while the pose looks right: smooth it there, pose untouched.
        anim.smooth_skin([6203, 6207, 6208], frames=(16, 44))

Bones go by their standard names: Hips, Spine, Head, LeftArm, LeftForeArm, LeftHand,
LeftUpLeg, LeftLeg, LeftFoot, and the same with Right. x, y and z are the bone's own axes, and y runs along the bone,
so y twists it. Which way x and z bend depends on how the model was rigged: render the frame to check, and flip the
sign if it went the wrong way.

You can write one by hand, or the AI agent in the Mender window writes it for you. The Mender window runs it on the "Fixed" copy only,
so the original animation is never changed.
"""
import math
import runpy

from mathutils import Euler, Quaternion

from . import paths
from .skin_fix import Smooth


class Animation:
    """What a fix file gets: a copy of one animation, with simple ways to change it."""

    def __init__(self, rig, action, names=None):
        self.rig, self.action = rig, action
        self.names = names or {}        # standard name to the file's own bone name, when it runs on the original file
        self.first, self.last = (round(t) for t in action.frame_range)
        self.touched = set()            # the bones it changed
        self.smooths = []               # the skin it smooths (see skin_fix.py)

    def bone(self, name):
        """Find a bone by its full name or by its short name, so 'RightHand' also finds 'rig:RightHand'."""
        name = self.names.get(name, name)
        for bone in self.rig.pose.bones:
            if name in (bone.name, bone.name.rsplit(':', 1)[-1]):
                return bone
        raise ValueError(f'No bone called {name}')

    def _keys(self, name):
        """The four rotation curves of a bone, one key per frame."""
        path = self.bone(name).path_from_id('rotation_quaternion')
        bag = self.action.layers[0].strips[0].channelbags[0]     # a baked copy has one layer, strip and slot
        curves = {c.array_index: c for c in bag.fcurves if c.data_path == path}
        if set(curves) != {0, 1, 2, 3}:
            raise ValueError(f'{name} has no rotation keys in this animation')
        return [curves[i] for i in range(4)]

    def rotation(self, name, frame):
        """A bone's rotation on one frame, as Blender stores it (relative to its rest pose)."""
        return Quaternion([c.evaluate(frame) for c in self._keys(name)])

    def change(self, name, frames, turn, ease=5):
        """Call turn(rotation, weight) on each frame in frames=(first, last) and store what it returns.
        weight goes from 0 to 1 over the first and last ease frames, so the change blends in and out."""
        start, end = max(frames[0], self.first), min(frames[1], self.last)
        curves = self._keys(name)
        previous = None
        for frame in range(start, end + 1):
            edge = min(frame - start, end - frame) + 1
            weight = 1. if ease <= 0 else min(1., edge / (ease + 1))
            weight = .5 - .5 * math.cos(math.pi * weight)       # smooth start and stop
            q = turn(Quaternion([c.evaluate(frame) for c in curves]), weight).normalized()
            if previous is not None:
                q.make_compatible(previous)
            previous = q
            for curve, value in zip(curves, q):
                curve.keyframe_points.insert(frame, value, options={'FAST', 'REPLACE'})
        for curve in curves:
            curve.update()
        self.touched.add(self.bone(name).name)

    def rotate(self, name, frames, x=0., y=0., z=0., ease=5):
        """Turn a bone by x, y and z degrees around its own axes, on top of the animation."""
        extra = Euler([math.radians(a) for a in (x, y, z)]).to_quaternion()
        self.change(name, frames, lambda q, w: q @ Quaternion().slerp(extra, w), ease)

    def smooth_skin(self, near, frames, size=1., strength=1., mesh=None):
        """Smooth a torn, folded, creased or jagged spot of skin on frames, with the pose left as it is. near is a
        bone name, or the mesh vertex numbers of a red box. size 1 reaches about a fist around the spot (2 is twice
        as far, .5 half). strength runs from 0 (nothing) to 1 (fully smoothed)."""
        near = self.names.get(near, near) if isinstance(near, str) else near
        self.smooths.append(Smooth(near, frames, size, strength, mesh))

    def hold(self, name, frames, like_frame, ease=5):
        """Give a bone, on frames, the rotation it has on like_frame (a frame where it looks right)."""
        goal = self.rotation(name, like_frame)
        self.change(name, frames, lambda q, w: q.slerp(goal, w), ease)


def apply_fix(rig, action, character, clip, names=None):
    """Run the animation's fix file on action, if it has one. Returns what it did: anim.touched, the names of the
    bones it changed, and anim.smooths, the skin it smooths."""
    file = paths.fix_file(character, clip)
    anim = Animation(rig, action, names)
    if not file.is_file():
        return anim
    fix = runpy.run_path(str(file)).get('fix')
    if not callable(fix):
        raise ValueError(f'{file.name} needs a function called fix(anim)')
    fix(anim)
    return anim
