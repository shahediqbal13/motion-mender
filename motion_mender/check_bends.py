"""Knees and elbows that bend the wrong way: sideways or backward.

A knee or an elbow is a hinge: it bends one way only. The way it bends on most frames of the animation is taken as its
right way, and a frame where it bends clearly another way is a fault. Good animations keep their knees on that way,
but many twist their elbows far off it, so in the original only knees are judged. An elbow counts only when a fix turns
it further off than the original.
"""
import numpy as np

from .check_mesh import part

JOINTS = {'LeftLeg': 'left knee', 'RightLeg': 'right knee', 'LeftForeArm': 'left elbow', 'RightForeArm': 'right elbow'}
KNEES = ('LeftLeg', 'RightLeg')
BENT = 20           # degrees: a joint bent less than this has no clear way it bends
CLOSE = 10          # its right way is where the most bent frames lie within this many degrees of each other
OFF = 35            # bent more than this many degrees away from its right way, it bends the wrong way
WORSE = 15          # a fix that turns a joint this many degrees further off than the original makes it worse


def hinges(rig):
    """The rig's knee and elbow bones: {part name: (bone index, its parent's bone index)}."""
    bones = list(rig.pose.bones)
    index = {b.name: k for k, b in enumerate(bones)}
    return {part(b.name): (k, index[b.parent.name]) for k, b in enumerate(bones) if part(b.name) in JOINTS and b.parent}


def limb(rig, name):
    """The body parts next to a joint: its own, the one above it and the ones below it."""
    bone = next(b for b in rig.pose.bones if part(b.name) == name)
    return {name, part(bone.parent.name), *(part(c.name) for c in bone.children)}


def ways(upper, lower):
    """How far a hinge bends (degrees) and which way (degrees around the upper bone) on each frame, from the upper
    bone's axes (frames x 3 x 3) and the lower bone's direction (frames x 3), both in the same space."""
    upper = upper / np.linalg.norm(upper, axis=1, keepdims=True)
    local = np.einsum('fij,fi->fj', upper, lower)
    local /= np.maximum(np.linalg.norm(local, axis=1, keepdims=True), 1e-12)
    return np.degrees(np.arccos(np.clip(local[:, 1], -1, 1))), np.degrees(np.arctan2(local[:, 2], local[:, 0]))


def recorded(rig, turns):
    """{joint: (bend, way)} on the frames check_mesh.record posed, from how it turned each bone."""
    world = np.array(rig.matrix_world, np.float64)[:3, :3]
    rest = [world @ np.array(b.bone.matrix_local, np.float64)[:3, :3] for b in rig.pose.bones]
    return {name: ways(turns[:, upper] @ rest[upper], turns[:, lower] @ rest[lower][:, 1])
            for name, (lower, upper) in hinges(rig).items()}


def right_ways(rig, posed):
    """Each joint's right way: the way most of its bent frames share in the original (posed: check_mesh.pose_all of
    the whole animation), so a fault that fills most of the checked frames cannot pass for right."""
    right = {}
    for name, (lower, upper) in hinges(rig).items():
        bend, way = ways(posed[:, upper, :3, :3], posed[:, lower, :3, 1])
        bent = way[bend >= BENT]
        if len(bent):
            right[name] = bent[(_apart(bent[:, None], bent[None, :]) < CLOSE).sum(1).argmax()]
    return right


def off(bends, right):
    """{joint: how many degrees it bends off its right way on each frame}; 0 where it is nearly straight."""
    return {name: np.where(bend >= BENT, _apart(way, right[name]), 0.)
            for name, (bend, way) in bends.items() if name in right}


def _apart(a, b):
    return np.abs((a - b + 180) % 360 - 180)
