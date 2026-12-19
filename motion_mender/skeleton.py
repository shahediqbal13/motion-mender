"""Turn whole poses of a standard-named skeleton into animation curves."""

NEEDED = {'Spine', 'Hips', 'Head', 'Neck'} | {side + part for side in ('Left', 'Right')
                                             for part in ('UpLeg', 'Leg', 'Foot', 'Arm', 'ForeArm', 'Hand')}


class Skeleton:
    """A pose as one armature-space matrix per bone, by short standard name (Hips, LeftHand ...).
    Set pose, then call sample() to add it as the next frame of the curves."""

    def __init__(self, rig):
        self.bones = {b.name.rsplit(':', 1)[-1]: b for b in rig.pose.bones}
        missing = NEEDED.difference(self.bones)
        if missing or len(self.bones) != len(rig.pose.bones):
            raise ValueError('Expected unique standard bone names. Check ' + ', '.join(sorted(missing)))
        self.pose = {k: b.matrix.copy() for k, b in self.bones.items()}

    def sample(self, curves, previous):
        """Add the pose to curves ({data path: [values per frame]}). previous keeps each bone's last
        rotation, so the next one turns the short way round."""
        for key, bone in self.bones.items():
            parent = bone.parent
            opts = {}
            if parent:
                opts = dict(parent_matrix=self.pose[parent.name.rsplit(':', 1)[-1]],
                            parent_matrix_local=parent.bone.matrix_local)
            local = bone.bone.convert_local_to_pose(self.pose[key], bone.bone.matrix_local, invert=True, **opts)
            loc, q, scale = local.decompose()
            if key in previous:
                q.make_compatible(previous[key])
            previous[key] = q
            for prop, values in [('location', loc), ('rotation_quaternion', q), ('scale', scale)]:
                curves.setdefault(bone.path_from_id(prop), []).append(tuple(values))
