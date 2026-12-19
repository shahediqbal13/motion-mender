"""What the checker measures on the skin: the posed mesh of every frame, and the faults that show in it.

Each frame of an animation is posed and the deformed mesh is read as numbers, so faults are found by measuring, not by
looking at pictures. The skin is judged with the plain skinning game engines use (no Preserve Volume), so a fix that
passes here also looks right in the game.
"""
import math

import bpy
import numpy as np
from mathutils.bvhtree import BVHTree

from . import stage

APART = 3           # parts this many bones apart or more must not go into each other (closer ones touch: armpits)
MOST = 4            # a point is moved by at most this many bones: game engines commonly keep the strongest 4, so
                    # the Mender window, the checks and the skin fixes all skin as the game does
FLIP = -.5          # a triangle facing this far away from where its bones turn it has flipped over (-1: fully)


def meshes(rig):
    """The meshes the skeleton moves."""
    return [o for o in rig.children_recursive if o.type == 'MESH'
            and any(m.type == 'ARMATURE' and m.show_render for m in o.modifiers)]


def _matrix(obj):
    return np.array(obj.matrix_world, np.float64)


class Body:
    """The shape of the character's meshes: their triangles and edges, which bone moves each point, and the rest
    pose. Every frame of every version shares it."""

    def __init__(self, rig):
        self.rig, self.meshes = rig, meshes(rig)
        if not self.meshes:
            raise SystemExit('This character has no mesh the skeleton moves')
        rest, triangles, weights, start = [], [], [], 0
        for obj in self.meshes:
            mesh = obj.data
            co = np.empty(len(mesh.vertices) * 3, np.float64)
            mesh.vertices.foreach_get('co', co)
            matrix = _matrix(obj)
            rest.append(co.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3])
            mesh.calc_loop_triangles()
            tris = np.empty(len(mesh.loop_triangles) * 3, np.int64)
            mesh.loop_triangles.foreach_get('vertices', tris)
            triangles.append(tris.reshape(-1, 3) + start)
            weights.append(_weights(obj, rig))
            start += len(mesh.vertices)
        self.rest, self.triangles = np.concatenate(rest), np.concatenate(triangles)
        self.bones = np.concatenate([w[0] for w in weights])        # the bones that move each point, strongest first
        self.weights = np.concatenate([w[1] for w in weights])      # and how much, adding up to 1
        self.height = float(np.ptp(self.rest[:, 2]))
        names = [part(b.name) for b in rig.pose.bones]
        moved = self.weights[:, 0] > 0
        self.parts = sorted({names[b] for b in self.bones[moved, 0]})
        index = {p: k for k, p in enumerate(self.parts)}
        self.owner = np.where(moved, [index.get(names[b], -1) for b in self.bones[:, 0]], -1)    # each point's part
        self.part_of_triangle = self.owner[self.triangles[:, 0]]
        self.apart = _apart(rig, self.parts)
        self.rest_normals = self.normals(self.rest)

    def normals(self, points):
        a, b, c = (points[self.triangles[:, k]] for k in range(3))
        n = np.cross(b - a, c - a)
        return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)

    def flipped(self, points, turns):
        """The triangles that face the wrong way: skin folded over or torn. Each triangle should face the way its
        bones turn it (turns: each bone's turn on this frame); one that faces away from that has flipped over."""
        turn = np.einsum('vk,vkij->vij', self.weights, turns[self.bones])        # how skinning turns each point
        expected = np.einsum('tij,tj->ti', turn[self.triangles].mean(1), self.rest_normals)
        expected /= np.maximum(np.linalg.norm(expected, axis=1, keepdims=True), 1e-12)
        return np.flatnonzero(np.einsum('ij,ij->i', self.normals(points), expected) < FLIP)

    def inside(self, points):
        """Body parts that go into each other: {(part, part): how many triangles cross}, and the crossing triangles.
        Neighbouring parts are left out, as they touch (armpits, the crotch)."""
        tree = BVHTree.FromPolygons(points.tolist(), self.triangles.tolist(), all_triangles=True)
        hits = np.array(tree.overlap(tree), np.int64).reshape(-1, 2)
        if not len(hits):
            return {}, hits[:, 0]
        a, b = self.part_of_triangle[hits[:, 0]], self.part_of_triangle[hits[:, 1]]
        keep = (a >= 0) & (b >= 0) & (self.apart[a.clip(0), b.clip(0)] >= APART)
        pairs, counts = np.unique(np.sort(np.stack([a[keep], b[keep]], 1), axis=1), axis=0, return_counts=True)
        return {tuple(p): int(n) for p, n in zip(pairs.tolist(), counts)}, np.unique(hits[keep])


def part(bone):
    """The body part a bone belongs to: its short name, with fingers counted as the hand."""
    name = bone.rsplit(':', 1)[-1]
    for side in ('Left', 'Right'):
        if name.startswith(side + 'Hand') and name != side + 'Hand':
            return side + 'Hand'
    return name


def game_bones(rig):
    """Keep only the MOST strongest bones on each point, adding up to 1 again, as game engines do. Changes the
    character in this Blender only. Returns what it took away, for put_back."""
    taken = []
    for obj in meshes(rig):
        bones = {g.index for g in obj.vertex_groups if g.name in rig.data.bones}
        groups = obj.vertex_groups
        for vertex in obj.data.vertices:
            found = sorted(((g.weight, g.group) for g in vertex.groups if g.group in bones and g.weight > 0),
                           reverse=True)
            if len(found) <= MOST:
                continue
            taken.append((obj, vertex.index, found))
            total = sum(w for w, _ in found[:MOST])
            for _, group in found[MOST:]:
                groups[group].remove([vertex.index])
            for w, group in found[:MOST]:
                groups[group].add([vertex.index], w / total, 'REPLACE')
    return taken


def put_back(taken):
    """The weights as they were before game_bones, so a file is saved unchanged."""
    for obj, index, found in taken:
        for w, group in found:
            obj.vertex_groups[group].add([index], w, 'REPLACE')


def _weights(obj, rig):
    """For each point, the bones that move it (strongest first) and how much, adding up to 1."""
    index = {b.name: k for k, b in enumerate(rig.pose.bones)}
    groups = {g.index: index[g.name] for g in obj.vertex_groups if g.name in index}
    bones = np.zeros((len(obj.data.vertices), MOST), np.int64)
    weights = np.zeros((len(obj.data.vertices), MOST))
    for vertex in obj.data.vertices:
        found = sorted(((g.weight, groups[g.group]) for g in vertex.groups if g.group in groups and g.weight > 0),
                       reverse=True)[:MOST]
        total = sum(w for w, _ in found)
        for k, (w, b) in enumerate(found):
            bones[vertex.index, k], weights[vertex.index, k] = b, w / total
    return bones, weights


def _apart(rig, parts):
    """How many bones apart each two body parts are in the skeleton."""
    bones = {part(b.name): b for b in rig.data.bones if part(b.name) == b.name.rsplit(':', 1)[-1]}
    chains = {}
    for name in parts:
        bone, chain = bones.get(name), []
        while bone:
            chain.append(bone.name)
            bone = bone.parent
        chains[name] = chain
    steps = np.zeros((len(parts), len(parts)), np.int64)
    for i, a in enumerate(parts):
        for j, b in enumerate(parts):
            common = next((k for k, name in enumerate(chains[a]) if name in chains[b]), None)
            steps[i, j] = 99 if common is None else common + chains[b].index(chains[a][common])
    return steps


def point_numbers(body, numbers, mesh=None):
    """Points of the whole body from vertex numbers of one of its meshes: the one called mesh, or the first."""
    start = 0
    for obj in body.meshes:
        if mesh in (None, '', obj.name):
            return [start + int(n) for n in numbers]
        start += len(obj.data.vertices)
    raise ValueError(f'No mesh called {mesh}')


def record(body, action, label, frames):
    """Pose every frame and read the posed points of all meshes, where the tip of every bone is (it moves when the
    bone turns), how each bone turns the skin (its turn from the rest pose), and each bone's own turn against its
    parent (as w, x, y, z). In the scene's units."""
    context, rig = bpy.context, body.rig
    stage.show(context, rig, action, label)
    points = np.empty((len(frames), len(body.rest), 3), np.float64)
    bones = np.empty((len(frames), len(rig.pose.bones), 3), np.float64)
    turns = np.empty((len(frames), len(rig.pose.bones), 3, 3), np.float64)
    own = np.empty((len(frames), len(rig.pose.bones), 4), np.float64)
    world = rig.matrix_world
    for k, frame in enumerate(frames):
        whole = math.floor(frame)               # a key on a saved file's own frame can fall between two here
        context.scene.frame_set(whole, subframe=frame - whole)
        graph = context.evaluated_depsgraph_get()
        start = 0
        for obj in body.meshes:
            posed = obj.evaluated_get(graph)
            mesh = posed.to_mesh()
            count = len(mesh.vertices)
            if count != len(obj.data.vertices):
                raise SystemExit(f'{obj.name} changes its number of points when posed: the check cannot follow it')
            co = np.empty(count * 3, np.float64)
            mesh.vertices.foreach_get('co', co)
            posed.to_mesh_clear()
            matrix = _matrix(obj)
            points[k, start:start + count] = co.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3]
            start += count
        bones[k] = [tuple(world @ b.tail) for b in rig.pose.bones]
        turns[k] = [(world @ b.matrix @ b.bone.matrix_local.inverted() @ world.inverted()).to_3x3()
                    for b in rig.pose.bones]
        own[k] = [tuple(b.matrix_basis.to_quaternion()) for b in rig.pose.bones]
    return points, bones, turns, own


def pose_all(rig, action, label):
    """Every bone's place and turn in the world (its matrix) on every frame of an animation: frames x bones x 4 x 4.
    Only the skeleton is read, so it is quick enough for the whole animation."""
    context, world = bpy.context, rig.matrix_world
    stage.show(context, rig, action, label)
    first, last = (round(t) for t in action.frame_range)
    posed = np.empty((last - first + 1, len(rig.pose.bones), 4, 4))
    for k in range(len(posed)):
        context.scene.frame_set(first + k)
        posed[k] = [world @ b.matrix for b in rig.pose.bones]
    return posed


def tails(rig, posed):
    """Where the tip of every bone is on each frame of pose_all."""
    lengths = np.array([b.length for b in rig.pose.bones])
    return posed[:, :, :3, 3] + posed[:, :, :3, 1] * lengths[:, None]


def no_preserve_volume(body):
    """Game engines skin without it, so the check must too."""
    for obj in body.meshes:
        for modifier in obj.modifiers:
            if modifier.type == 'ARMATURE':
                modifier.use_deform_preserve_volume = False
