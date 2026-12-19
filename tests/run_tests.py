"""Motion Mender's tests. They build the Mannequin demo character in a temporary work folder and check each part on it.

Run them with Blender (no window opens):

    blender -b --factory-startup --python tests/run_tests.py

Each test prints PASS or FAIL. Blender exits with code 1 if any test failed.
"""
import json
import math
import shutil
from pathlib import Path
import sys
import tempfile
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import bpy  # noqa: E402
from mathutils import Matrix  # noqa: E402

from motion_mender import demo, fixes, library, paths, render, repair, stage, viewer_commands  # noqa: E402
from motion_mender.motion_export import export_character, export_clip  # noqa: E402

TESTS = []


def test(function):
    TESTS.append(function)
    return function


def load(clip='Wave'):
    """A fresh scene with the Mannequin playing clip. Returns the armature and the clip's action."""
    for scene in list(bpy.data.scenes)[1:]:
        bpy.data.scenes.remove(scene)
    rig = stage.new_scene(bpy.context, demo.NAME)
    action = library.import_action(bpy.context, rig, paths.character_folder(demo.NAME) / f'{demo.NAME}@{clip}.fbx')
    stage.show(bpy.context, rig, action, clip)
    return rig, action


@test
def demo_character_is_rigged():
    folder = paths.character_folder(demo.NAME)
    for name in ('Mannequin_rigged.fbx', 'Mannequin@Idle.fbx', 'Mannequin@Wave.fbx'):
        assert (folder / name).is_file(), f'{name} is missing'
    assert library.characters() == [demo.NAME]
    assert library.clips(demo.NAME) == ['Idle', 'Wave'], library.clips(demo.NAME)
    rig, _ = load('Idle')
    bones = {b.name.rsplit(':', 1)[-1]: rig.matrix_world @ b.head_local for b in rig.data.bones}
    assert bones['Head'].z > bones['Hips'].z > bones['LeftKnee' if 'LeftKnee' in bones else 'LeftLeg'].z > bones['LeftFoot'].z
    assert bones['LeftHand'].y > bones['LeftArm'].y > 0 > bones['RightArm'].y > bones['RightHand'].y, 'arms point the wrong way'


@test
def fix_file_changes_only_its_frames():
    rig, original = load()
    file = paths.fix_file(demo.NAME, 'Wave')
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text("def fix(anim):\n    anim.rotate('LeftForeArm', frames=(10, 20), z=45, ease=0)\n")
    try:
        stage.show(bpy.context, rig, original, 'Wave')
        fixed = repair.repaired_copy(bpy.context, rig, demo.NAME, 'Wave')
        anim, before = fixes.Animation(rig, fixed), fixes.Animation(rig, original)
        turned = math.degrees(anim.rotation('LeftForeArm', 15).rotation_difference(before.rotation('LeftForeArm', 15)).angle)
        kept = math.degrees(anim.rotation('LeftForeArm', 40).rotation_difference(before.rotation('LeftForeArm', 40)).angle)
        assert abs(turned - 45) < 1, turned
        assert kept < 1, kept
    finally:
        file.unlink()


@test
def skin_fix_changes_only_the_skin_on_its_frames():
    """A skin fix moves the skin near its spot on its frames, through shape keys that the fixed animation keys. The
    bones, the skin far from the spot, the other frames and the original stay as they were."""
    import numpy as np
    from motion_mender import check_mesh, skin_fix
    rig, original = load()
    file = paths.fix_file(demo.NAME, 'Wave')
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text("def fix(anim):\n    anim.smooth_skin('LeftForeArm', frames=(10, 30), size=2)\n")
    try:
        repair.repaired_copy(bpy.context, rig, demo.NAME, 'Wave')      # the smoothing itself runs
    finally:
        file.unlink()
    # The Mannequin's skin is made of hard pieces, so smoothing finds little to change: key a known shift instead.
    fixed = repair.repaired_copy(bpy.context, rig, demo.NAME, 'Wave')
    body = check_mesh.Body(rig)
    bone = next(b for b in rig.data.bones if b.name.endswith('LeftForeArm'))
    near = np.linalg.norm(body.rest - np.array(rig.matrix_world @ bone.head_local), axis=1) < .1 * body.height
    shift = np.where(near[:, None], (0., 0., .01 * body.height), 0.)
    skin_fix._keep(rig, body, fixed, 'Wave', {10: 10, 20: 20, 30: 30}, {10: shift, 20: shift, 30: shift},
                   skin_fix.STEP)
    before, after = (check_mesh.record(body, a, 'Wave', [5, 20]) for a in (original, fixed))
    again = check_mesh.record(body, original, 'Wave', [20])[0][0]          # the original plays without the fix
    moved = np.linalg.norm(after[0] - before[0], axis=2)
    assert moved[0].max() < 1e-6, 'the skin fix shows outside its frames'
    assert abs(moved[1][near].max() - .01 * body.height) < 1e-4 * body.height, moved[1][near].max()
    assert moved[1][~near].max() < 1e-6, 'skin far from the spot moved'
    assert np.abs(after[1] - before[1]).max() < 1e-6, 'a skin fix must not move a bone'
    assert np.abs(again - before[0][1]).max() < 1e-6, 'the original shows the skin fix'
    skin_fix.remove(rig, 'Wave')


@test
def export_and_overwrite_keep_a_skin_fix():
    """The skin fix goes into a file with the body, keyed in its own animation only."""
    from motion_mender import importer, overwrite
    rig, wave = load()
    idle = library.import_action(bpy.context, rig, paths.character_folder(demo.NAME) / f'{demo.NAME}@Idle.fbx')
    file = Path(paths.WORK) / 'Skin.fbx'
    export_character(bpy.context, rig, [('Wave', wave), ('Idle', idle)], str(file))
    importer.convert([str(file)], 'Skin')
    fix = paths.fix_file('Skin', 'Wave')
    fix.parent.mkdir(parents=True, exist_ok=True)
    fix.write_text("def fix(anim):\n    anim.smooth_skin('LeftForeArm', frames=(10, 30), size=2)\n")
    files = overwrite.targets('Skin')
    overwrite._write_back(file, files[str(file)], 'Skin')
    importer._load(file)
    keys = [a for a in bpy.data.actions if a.name.startswith('Key|')]
    peak = {a.name: max(abs(c.evaluate(f)) for layer in a.layers for strip in layer.strips for bag in strip.channelbags
                        for c in bag.fcurves if '"MM Wave' in c.data_path for f in range(1, 61)) for a in keys}
    assert peak.get('Key|Wave', 0) > .99 and peak.get('Key|Idle', 1) < 1e-6, peak
    bpy.ops.wm.read_factory_settings(use_empty=True)


@test
def a_folder_opens_with_its_body_found():
    """In a folder the model file can sort after its animation files (Hero@Wave.fbx before Hero_rigged.fbx)."""
    import json as js
    from motion_mender import importer
    folder = Path(paths.WORK) / 'HeroFiles'
    folder.mkdir(parents=True, exist_ok=True)
    rig, idle = load('Idle')
    export_character(bpy.context, rig, [('Idle', idle)], str(folder / 'Hero_rigged.fbx'))
    rig, wave = load()
    export_clip(bpy.context, rig, wave, 1, 60, str(folder / 'Hero@Wave.fbx'))
    assert sorted(p.name for p in folder.iterdir())[0] == 'Hero@Wave.fbx'
    clips = importer.convert([str(folder)], 'HeroFiles')
    assert 'Wave' in clips and 'Idle' in clips, clips
    files = js.loads((paths.CHARACTERS / 'HeroFiles' / 'sources.json').read_text())['files']
    assert Path(files[0]).name == 'Hero_rigged.fbx', files


@test
def several_files_take_their_shared_name_and_mixed_ones_are_split():
    """In a folder of several characters, Hero_rigged.fbx with Hero@Walk.fbx is Hero, not the folder's name.
    Files of two characters do not open together, as one body would play the other's animations: they come back
    split by character, for the person to pick one. Mixamo-style names without @ still take the folder's name."""
    from motion_mender import importer
    folder = Path(paths.WORK) / 'Test Files'
    folder.mkdir(parents=True, exist_ok=True)
    for name in ('Hero_rigged', 'Hero@Walk', 'Hero@Run', 'Villain_rigged', 'Villain@Walk', 'Character', 'Walking'):
        (folder / f'{name}.fbx').write_bytes(b'x')
    f = lambda *names: [str(folder / f'{n}.fbx') for n in names]
    assert importer.character_name(f('Hero_rigged', 'Hero@Walk', 'Hero@Run')) == 'Hero'
    assert importer.character_name(f('Hero@Walk', 'Hero@Run')) == 'Hero'
    assert importer.character_name(f('Character', 'Walking')) == 'TestFiles'
    names = lambda groups: {k: sorted(p.stem for p in v) for k, v in groups.items()}
    assert importer.by_character(f('Hero_rigged', 'Hero@Walk')) == {}
    assert importer.by_character(f('Character', 'Walking')) == {}
    assert names(importer.by_character(f('Hero@Walk', 'Villain@Walk'))) == {'Hero': ['Hero@Walk'], 'Villain': ['Villain@Walk']}
    assert names(importer.by_character(f('Villain_rigged', 'Hero@Walk'))) == {'Villain_rigged': ['Villain_rigged'],
                                                                               'Hero': ['Hero@Walk']}
    assert names(importer.by_character([str(folder)])) == {
        'Character': ['Character'], 'Hero': ['Hero@Run', 'Hero@Walk', 'Hero_rigged'], 'Villain': ['Villain@Walk', 'Villain_rigged'],
        'Walking': ['Walking']}
    for chosen in (f('Hero@Walk', 'Villain@Walk'), f('Villain_rigged', 'Hero@Walk'), [str(folder)]):
        try:
            importer.start(*chosen)
            assert False, f'opened {chosen}'
        except importer.SeveralCharacters as several:
            assert len(several.groups) > 1 and 'Choose which one' in str(several) and not importer.Job.process


@test
def a_second_model_among_the_files_is_skipped():
    """A second model of the character among its files (a simpler one) holds no animation: it adds nothing, and
    the rest still opens."""
    import json as js
    from motion_mender import importer
    folder = Path(paths.WORK) / 'Cast'
    folder.mkdir(parents=True, exist_ok=True)
    rig, idle = load('Idle')
    export_character(bpy.context, rig, [('Idle', idle)], str(folder / 'Hero_rigged.fbx'))
    rig, wave = load()
    export_clip(bpy.context, rig, wave, 1, 60, str(folder / 'Hero@Wave.fbx'))
    rig.animation_data.action = None
    bpy.ops.export_scene.fbx(filepath=str(folder / 'Hero_simple.fbx'), bake_anim=False)
    clips = importer.convert([str(folder)], 'Cast')
    assert 'Wave' in clips and not any('simple' in c for c in clips), clips
    files = js.loads((paths.CHARACTERS / 'Cast' / 'sources.json').read_text())['files']
    assert Path(files[0]).name == 'Hero_rigged.fbx', files


@test
def a_missing_idle_stands_in_the_rest_pose():
    """Files without an Idle get one: the rest pose, not the pose the last animation left behind."""
    from motion_mender import importer
    rig, wave = load()
    bpy.context.scene.frame_set(30)                 # mid-wave: the arm is up
    assert any(not b.matrix_basis.is_identity for b in rig.pose.bones)
    importer._rest_pose(rig)
    for frame in (1, 2):
        bpy.context.scene.frame_set(frame)
        bent = [b.name for b in rig.pose.bones if any(abs(v) > 1e-5 for row in b.matrix_basis - Matrix() for v in row)]
        assert not bent, bent


@test
def an_animation_file_alone_opens_with_the_model_beside_it():
    """Hero@Wave.fbx chosen alone: Hero_rigged.fbx beside it is the model, and the files named like it come too.
    In a folder whose only model has another name (Mixamo's Walking.fbx beside Character.fbx), that model is used.
    The animation chosen is the one shown first."""
    import json as js
    from motion_mender import importer
    rig, idle = load('Idle')
    rig, wave = load()
    hero, mixed = Path(paths.WORK) / 'HeroBeside', Path(paths.WORK) / 'Downloads'
    for folder, model, moves in ((hero, 'Hero_rigged', 'Hero@Wave'), (mixed, 'Character', 'Walking')):
        folder.mkdir(parents=True, exist_ok=True)
        export_character(bpy.context, rig, [('Idle', idle)], str(folder / f'{model}.fbx'))
        export_clip(bpy.context, rig, wave, 1, 60, str(folder / f'{moves}.fbx'))
    export_clip(bpy.context, rig, wave, 1, 30, str(hero / 'Hero@Jump.fbx'))
    rig, idle = load('Idle')
    export_character(bpy.context, rig, [('Idle', idle)], str(Path(paths.WORK) / 'Other.fbx'))
    for chosen, want, clip in ((hero / 'Hero@Wave.fbx', 'Hero', 'Wave'), (mixed / 'Walking.fbx', 'Downloads', 'Walking')):
        name, clips = importer.open_files([str(chosen)], 'Asked', '')
        assert name == want and clip in clips, (name, clips)
        known = js.loads((paths.CHARACTERS / name / 'sources.json').read_text())
        assert Path(known['files'][0]).stem in ('Hero_rigged', 'Character'), known['files']
        importer.Job.chosen = [chosen.resolve()]
        assert importer.chosen_clip(name) == clip, importer.chosen_clip(name)
    assert 'Jump' in importer.open_files([str(hero / 'Hero@Wave.fbx')], 'Asked', '')[1]
    shutil.move(str(Path(paths.WORK) / 'Other.fbx'), str(mixed / 'Other.fbx'))
    try:                                            # two models, neither named like it: the person has to choose
        importer.open_files([str(mixed / 'Walking.fbx')], 'Asked', '')
        assert False, 'opened with a guessed model'
    except importer.NoBody:
        pass


@test
def overwrite_keeps_a_skin_fix_beside_a_skeleton_only_file():
    """The body in a model file, the animation in a skeleton-only file of its own at other timing (24 frames a
    second, the window plays 30): the model gets the shape keys, the animation's file a copy of the body and their
    values, each key whole on one of the file's own frames, and its frames stay as they were."""
    import re
    import numpy as np
    from motion_mender import importer, overwrite, skin_fix
    model, moves = Path(paths.WORK) / 'Body.fbx', Path(paths.WORK) / 'Body@Wave.fbx'
    rig, idle = load('Idle')
    export_character(bpy.context, rig, [('Idle', idle)], str(model))
    rig, wave = load()
    bpy.context.scene.render.fps = 24
    export_clip(bpy.context, rig, wave, 1, 60, str(moves))
    importer._load(moves)
    span = next(a for a in bpy.data.actions if a.name.startswith('Armature|')).frame_range[:]
    importer.convert([str(model), str(moves)], 'Body')
    fix = paths.fix_file('Body', 'Wave')
    fix.parent.mkdir(parents=True, exist_ok=True)
    fix.write_text("def fix(anim):\n    anim.smooth_skin('LeftForeArm', frames=(10, 30), size=2)\n")
    shifts = skin_fix._shifts               # the Mannequin's hard pieces barely smooth: move the spot a known way
    skin_fix._shifts = lambda body, action, clip, reach, frames: [np.where(reach[:, None] > 0, (0., 0., .01), 0.)] * len(frames)
    try:
        files = overwrite.targets('Body')
        assert list(files) == [str(moves)], files
        skins = overwrite._skins_on_model(files, 'Body')
        overwrite._write_back(moves, files[str(moves)], 'Body', skins)
    finally:
        skin_fix._shifts = shifts
    importer._load(model)
    kept = {b.name for o in bpy.data.objects if o.type == 'MESH' and o.data.shape_keys
            for b in o.data.shape_keys.key_blocks if b.name.startswith('MM Wave')}
    assert kept, 'the model has no skin-fix shape keys'
    importer._load(moves)
    assert bpy.context.scene.render.fps == 24, bpy.context.scene.render.fps
    arm = next(a for a in bpy.data.actions if a.name.startswith('Armature|'))
    assert tuple(arm.frame_range) == span, (arm.frame_range, span)
    curves = [c for a in bpy.data.actions if a.name.startswith('Key|') for layer in a.layers for strip in layer.strips
              for bag in strip.channelbags for c in bag.fcurves if '"MM Wave' in c.data_path]
    assert {re.search(r'"(MM Wave [0-9]+)"', c.data_path)[1] for c in curves} == kept, 'keys and shapes differ'
    for curve in curves:
        frame = int(re.search(r'MM Wave ([0-9]+)', curve.data_path)[1])
        assert abs(curve.evaluate(frame) - 1) < 1e-3, (curve.data_path, curve.evaluate(frame))
    bpy.ops.wm.read_factory_settings(use_empty=True)


@test
def export_writes_an_fbx():
    """One animation for the work folder; the whole character, with what it holds and every animation, for others."""
    rig, action = load()
    clip = paths.EXPORTS / 'clip.fbx'
    export_clip(bpy.context, rig, action, 1, 60, str(clip))
    again = library.import_action(bpy.context, rig, clip)
    assert tuple(again.frame_range) == (1, 60), tuple(again.frame_range)

    idle = library.import_action(bpy.context, rig, paths.character_folder(demo.NAME) / f'{demo.NAME}@Idle.fbx')
    prop = bpy.data.objects.new('HeldProp', bpy.data.meshes.new('HeldProp'))     # something the hand holds
    prop.data.from_pydata([(0, 0, 0), (.1, 0, 0), (0, .1, 0)], [], [(0, 1, 2)])
    bpy.context.scene.collection.objects.link(prop)
    prop.parent, prop.parent_type, prop.parent_bone = rig, 'BONE', next(b.name for b in rig.data.bones if 'Hand' in b.name)
    whole = paths.EXPORTS / 'whole.fbx'
    export_character(bpy.context, rig, [('Wave', action), ('Idle', idle)], str(whole))
    bpy.data.objects.remove(prop)
    before, actions = set(bpy.data.objects), set(bpy.data.actions)
    bpy.ops.import_scene.fbx(filepath=str(whole))
    new = [o for o in bpy.data.objects if o not in before]
    takes = sorted(a.name.split('|')[-1] for a in bpy.data.actions if a not in actions)
    assert any(o.type == 'MESH' and o.find_armature() for o in new), 'the export has no body'
    assert any(o.name.startswith('HeldProp') for o in new), 'the export lost what the character holds'
    assert {'Idle', 'Wave'} <= set(takes), takes
    for obj in new:
        bpy.data.objects.remove(obj)


@test
def render_makes_a_picture():
    picture = paths.CHAT / 'work' / 'test.png'
    picture.parent.mkdir(parents=True, exist_ok=True)
    render.render(demo.NAME, 'Wave', 30, str(picture), 'fixed', 'front', 'right')
    assert picture.stat().st_size > 1000
    picture.unlink()
    render.render(demo.NAME, 'Wave', 30, str(picture), 'fixed', 'three', 'Spine')    # a close view on any bone
    assert picture.stat().st_size > 1000


@test
def sheet_shows_both_versions_in_one_picture():
    from motion_mender import sheet
    picture = paths.CHAT / 'work' / 'sheet.png'
    picture.parent.mkdir(parents=True, exist_ok=True)
    sheet.sheet(demo.NAME, 'Wave', '10,30,50', str(picture), 'front,other', 'right')
    image = bpy.data.images.load(str(picture))
    assert tuple(image.size) == (3 * 400, 4 * 400), tuple(image.size)     # 3 frames, 2 sides x 2 versions


@test
def viewer_understands_plain_words():
    names, clips = [demo.NAME], lambda name: ['Idle', 'Wave']
    steps = viewer_commands.parse('slow, then right hand from the front', names, clips, demo.NAME)
    assert steps == [{'speed': '.25'}, {'focus': 'RIGHT', 'look': 'FRONT'}], steps
    assert viewer_commands.parse('his wrist is twisted, fix it', names, clips, demo.NAME) is None


@test
def chosen_agent_program_is_used():
    """A program picked in the Mender window wins over the usual places, and a wrong file is turned down."""
    import threading
    from motion_mender import agent_chat
    agent_chat.remember('Codex', bpy.app.binary_path)          # any real program will do
    agent_chat.forget()
    assert agent_chat.found('Codex') == bpy.app.binary_path
    answers, done = [], threading.Event()
    agent_chat.try_program(str(paths.WORK / 'agents.json'), lambda ok, words: (answers.append(ok), done.set()))
    assert done.wait(30) and answers == [False]


@test
def chosen_model_and_effort_reach_the_agent():
    from motion_mender import agent_chat
    agent_chat.choose('Claude', 'model', 'sonnet')
    agent_chat.choose('Claude', 'effort', 'low')
    agent_chat.choose('Codex', 'effort', 'high')
    claude = agent_chat.Claude.command('claude', None, None)
    assert claude[claude.index('--model') + 1] == 'sonnet' and claude[claude.index('--effort') + 1] == 'low', claude
    assert 'model_reasoning_effort="high"' in agent_chat.Codex.command('codex', None, None)
    agent_chat.choose('Claude', 'model', '')                    # empty: the agent's own default, named on the menu
    claude = agent_chat.Claude.command('claude', None, None)
    assert claude[claude.index('--model') + 1] == agent_chat.Claude.default('model'), claude


@test
def reopening_a_file_starts_clean():
    """Fixes stay as versions, but a file opened again shows the original first."""
    from motion_mender import history
    history.add('Hero', 'Wave', 'AI fix', 'def fix(anim):\n    pass\n')
    assert history.current('Hero', 'Wave')[0] == 1 and paths.fix_file('Hero', 'Wave').is_file()
    history.start_clean('Hero')
    assert history.current('Hero', 'Wave')[0] == 0 and not paths.fix_file('Hero', 'Wave').is_file()
    assert history.step('Hero', 'Wave', 1) and paths.fix_file('Hero', 'Wave').is_file()     # Redo brings it back


@test
def reopened_window_goes_on_with_its_chat():
    """The agent keeps its context only while the chat does: a plain reopen must not start a new chat."""
    from motion_mender import viewer
    paths.CHAT.mkdir(parents=True, exist_ok=True)
    (paths.CHAT / 'last.json').write_text(json.dumps([demo.NAME, 'Wave']))
    assert viewer._first(()) == (demo.NAME, 'Wave')
    assert viewer._first(('welcome',)) == (None, None)
    assert viewer._first(('/files/Robot.fbx',)) == (None, None)


@test
def finished_agent_always_has_its_fix_checked():
    """An agent may write the fix file with a shell command its messages never mention."""
    from types import SimpleNamespace
    from motion_mender import agent_chat
    chat = agent_chat.Chat(paths.CHAT)
    chat.process, chat.reply = SimpleNamespace(returncode=0), 'Fixed the wrist.'
    chat.work = SimpleNamespace(keep=lambda folder: [])
    chat._finish()
    assert chat.changed and chat.messages[-1]['text'] == 'Fixed the wrist.'


@test
def each_window_gets_a_chat_of_its_own():
    """Two Mender windows never share a chat: the second one open takes Chat-2, and its agent saves pictures there."""
    from motion_mender import agent_chat
    first, held = paths.claim_chat(), paths._held
    second = paths.claim_chat()
    try:
        assert (first.name, second.name) == ('Chat', 'Chat-2'), (first, second)
        assert str(second / 'work') in agent_chat.Chat(second)._rules()
        held.close()                                # the first window closed: the next one gets Chat again
        assert paths.claim_chat().name == 'Chat'
    finally:
        held.close()
        paths._held.close()
        paths.reload_from(paths.WORK)


@test
def running_chat_gets_changed_rules_once():
    """An add-on update during a chat must reach the agent, which read the old rules when the chat began."""
    from motion_mender import agent_chat
    chat = agent_chat.Chat(paths.CHAT)
    chat.messages, chat.session, chat.rules = [], 'old-session', 'old-rules'
    chat.add('You', 'Still broken.', context='', picture='', fix='')
    assert chat._rules() in chat._prompt(0)
    assert chat._rules() not in chat._prompt(0)
    chat.add('Mender', 'Fixed.')                # the answer saves the chat
    assert agent_chat.Chat(paths.CHAT).rules == chat.rules


def finished_run(chat, agent, lines, compacting=False):
    """Feed an agent's output lines to the chat as if it ran, then finish it."""
    from types import SimpleNamespace
    chat.agent, chat.compacting, chat.used, chat.compacted = agent, compacting, {}, None
    chat.work = SimpleNamespace(step=lambda words: None, opened=lambda path: None, keep=lambda folder: [])
    for line in lines:
        chat._line(json.dumps(line))
    chat.process = SimpleNamespace(returncode=0)
    chat._finish()


@test
def replies_show_their_tokens_and_the_context():
    """Each reply keeps the tokens it used; the chat adds them up and knows how full Claude's context is."""
    from motion_mender import agent_chat, agent_usage
    chat = agent_chat.Chat(paths.CHAT)
    chat.new()
    call = {'input_tokens': 2, 'cache_creation_input_tokens': 7912, 'cache_read_input_tokens': 12023, 'output_tokens': 4}
    def result(read, cached, written):       # Claude Code's running total for the session, which a resume goes on with
        return {'type': 'result', 'result': 'Fixed.', 'session_id': 's1', 'modelUsage': {'claude-x': {
            'inputTokens': read, 'outputTokens': written, 'cacheReadInputTokens': cached, 'cacheCreationInputTokens': 7912,
            'contextWindow': 1000000}}}
    for total in (result(1207, 12023, 19), result(1209, 31958, 23)):
        finished_run(chat, 'Claude', [{'type': 'assistant', 'message': {'content': [], 'usage': call}}, total])
    assert chat.messages[-2]['tokens'] == {'in': 21142, 'out': 19}, chat.messages[-2]
    assert chat.messages[-1]['tokens'] == {'in': 19937, 'out': 4}, chat.messages[-1]
    assert chat.total() == {'in': 41079, 'out': 23} and chat.context == {'used': 19941, 'window': 1000000}
    assert agent_chat.Chat(paths.CHAT).context == chat.context                  # kept with the chat
    assert [agent_usage.short(n) for n in (950, 21142, 1500000)] == ['950', '21.1k', '1.5M']


@test
def codex_context_comes_from_its_session_log():
    import os
    from motion_mender import agent_chat, agent_usage
    home = Path(tempfile.mkdtemp())
    log = home / 'sessions' / '2026' / '12' / '19' / 'rollout-2026-12-19T18-41-06-t1.jsonl'
    log.parent.mkdir(parents=True)
    count = {'type': 'event_msg', 'payload': {'type': 'token_count', 'info': {'model_context_window': 258400,
             'last_token_usage': {'input_tokens': 14894, 'cached_input_tokens': 11136, 'output_tokens': 5}}}}
    log.write_text(json.dumps({'type': 'session_meta'}) + '\n' + json.dumps(count) + '\n')
    os.environ['CODEX_HOME'] = str(home)
    try:
        assert agent_usage.codex_context('t1') == (14899, 258400) and agent_usage.codex_context('t2') is None
        chat = agent_chat.Chat(paths.CHAT)
        chat.new()
        finished_run(chat, 'Codex', [{'type': 'thread.started', 'thread_id': 't1'},
                                     {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': 'Fixed.'}},
                                     {'type': 'turn.completed', 'usage': {'input_tokens': 14894, 'output_tokens': 5}}])
        assert chat.messages[-1]['tokens'] == {'in': 14894, 'out': 5} and chat.context == {'used': 14899, 'window': 258400}
        finished_run(chat, 'Codex', [{'type': 'turn.completed', 'usage': {'input_tokens': 29882, 'output_tokens': 21}}])
        assert chat.messages[-1]['tokens'] == {'in': 14988, 'out': 16}, chat.messages[-1]     # Codex counts on, too
    finally:
        del os.environ['CODEX_HOME']


@test
def tokens_count_up_while_the_agent_works():
    """Claude's count adds each model call once, though a call comes in several lines; Codex's comes from its log."""
    import os
    from types import SimpleNamespace
    from motion_mender import agent_chat
    chat = agent_chat.Chat(paths.CHAT)
    chat.new()
    chat.agent, chat.calls = 'Claude', {}
    call = lambda id, read, out: {'type': 'assistant', 'message': {'id': id, 'content': [], 'usage': {
        'input_tokens': 2, 'cache_read_input_tokens': read, 'cache_creation_input_tokens': 0, 'output_tokens': out}}}
    end = lambda out: {'type': 'stream_event', 'event': {'type': 'message_delta', 'usage': {'output_tokens': out}}}
    for line in (call('m1', 1000, 5), call('m1', 1000, 5)):
        chat._line(json.dumps(line))
    assert chat.so_far == {'in': 1002}, chat.so_far       # what it wrote is known when the call ends
    for line in (end(211), call('m2', 1100, 3), end(40)):
        chat._line(json.dumps(line))
    assert chat.so_far == {'in': 2104, 'out': 251}, chat.so_far
    home = Path(tempfile.mkdtemp())
    log = home / 'sessions' / '2026' / '12' / '19' / 'rollout-2026-12-19T18-41-06-t9.jsonl'
    log.parent.mkdir(parents=True)
    count = {'type': 'event_msg', 'payload': {'type': 'token_count', 'info': {'model_context_window': 258400,
             'total_token_usage': {'input_tokens': 280315, 'output_tokens': 1398},
             'last_token_usage': {'input_tokens': 19059, 'output_tokens': 5}}}}
    log.write_text(json.dumps({'type': 'event_msg', 'payload': {'type': 'token_count', 'info': None}}) + '\n' +
                   json.dumps(count) + '\n')
    os.environ['CODEX_HOME'] = str(home)
    try:
        chat.agent, chat.session, chat.counted, chat.looked, chat.log = 'Codex', 't9', {'in': 80315, 'out': 398}, 0., None
        chat.process = SimpleNamespace(returncode=None)        # working
        assert chat._count() and chat.so_far == {'in': 200000, 'out': 1000}, chat.so_far
        done = chat.total()
        assert done['in'] >= 200000 and done['out'] >= 1000, done     # the chat's total counts the reply as it grows
        assert not chat._count()                                # looks again only after a few seconds
    finally:
        chat.process = None
        del os.environ['CODEX_HOME']


@test
def compact_makes_room_and_sends_the_rules_again():
    """Compacting asks the agent to sum up the chat; the next message brings the rules back, as a summary may drop them."""
    from motion_mender import agent_chat
    codex = agent_chat.Codex.command('codex', 's1', None, compact=True)
    assert f'model_auto_compact_token_limit={agent_chat.Codex.compact_limit}' in codex, codex
    chat = agent_chat.Chat(paths.CHAT)
    chat.new()
    chat.session, chat.rules = 's1', 'rules-read'
    finished_run(chat, 'Claude', [{'type': 'system', 'subtype': 'compact_boundary',
                                   'compact_metadata': {'pre_tokens': 19941, 'post_tokens': 3964}},
                                  {'type': 'result', 'result': '', 'session_id': 's1'}], compacting=True)
    assert 'is 4k tokens now (it was 19.9k)' in chat.messages[-1]['text'], chat.messages[-1]
    assert chat.context['used'] == 3964 and chat.rules is None and not chat.changed     # no fix file to look at
    chat.add('You', 'Still broken.', context='', picture='', fix='')
    prompt = chat._prompt(len(chat.messages) - 1)
    assert chat._rules() in prompt and 'compacted' in prompt.split(chat._rules())[0]


@test
def overwrite_puts_the_fix_into_the_file():
    """The fix lands in the character's own file, on its own bones; bones the fix does not touch keep their keys."""
    from motion_mender import importer, overwrite
    rig, wave = load()
    file = Path(paths.WORK) / 'Hero.fbx'
    export_character(bpy.context, rig, [('Wave', wave), ('Idle', load('Idle')[1])], str(file))

    def turns(path):
        importer._load(path)
        hero = next(o for o in bpy.data.objects if o.type == 'ARMATURE')
        action = bpy.data.actions['Armature|Wave']
        hero.animation_data.action, hero.animation_data.action_slot = action, action.slots[0]
        bpy.context.scene.frame_set(15)
        return {b: hero.pose.bones[b].matrix_basis.to_quaternion() for b in ('LeftForeArm', 'RightForeArm')}
    importer.convert([str(file)], 'Hero')
    before = turns(file)
    fix = paths.fix_file('Hero', 'Wave')
    fix.parent.mkdir(parents=True, exist_ok=True)
    fix.write_text("def fix(anim):\n    anim.rotate('LeftForeArm', frames=(10, 20), z=45, ease=0)\n")
    files = overwrite.targets('Hero')
    assert list(files) == [str(file)] and list(files[str(file)]) == ['Wave'], files
    overwrite._write_back(file, files[str(file)], 'Hero')
    after = turns(file)
    turned = math.degrees(after['LeftForeArm'].rotation_difference(before['LeftForeArm']).angle)
    kept = math.degrees(after['RightForeArm'].rotation_difference(before['RightForeArm']).angle)
    assert abs(turned - 45) < 1 and kept < .5, (turned, kept)
    assert sorted(a.name for a in bpy.data.actions if a.name.startswith('Armature|')) == ['Armature|Idle', 'Armature|Wave']
    bpy.ops.wm.read_factory_settings(use_empty=True)


@test
def overwrite_keeps_the_file_units():
    """A file saved in metres stays in metres and one in centimetres stays in centimetres, at the same size:
    a game engine reads the units, so a change makes the character 100 times too big or too small."""
    from motion_mender import importer, overwrite
    for name, scaling, units in (('Metres', 'FBX_SCALE_UNITS', 100.0), ('Centimetres', 'FBX_SCALE_NONE', 1.0)):
        rig, wave = load()
        file = Path(paths.WORK) / f'{name}.fbx'
        export_character(bpy.context, rig, [('Wave', wave), ('Idle', load('Idle')[1])], str(file))
        importer._load(file)                # saved again in the units this round needs
        hero = next(o for o in bpy.data.objects if o.type == 'ARMATURE')
        hero.animation_data_create()
        overwrite._takes_on_tracks(hero)
        bpy.ops.export_scene.fbx(filepath=str(file), add_leaf_bones=False, bake_anim_use_all_actions=False,
                                 bake_anim_use_nla_strips=True, armature_nodetype='NULL', apply_scale_options=scaling)
        assert overwrite.fbx_units(file) == units, (name, overwrite.fbx_units(file))

        def height(path):
            importer._load(path)
            hero = next(o for o in bpy.data.objects if o.type == 'ARMATURE')
            bpy.context.scene.frame_set(1)
            return (hero.matrix_world @ hero.pose.bones['Head'].head).z
        importer.convert([str(file)], name)
        before = height(file)
        fix = paths.fix_file(name, 'Wave')
        fix.parent.mkdir(parents=True, exist_ok=True)
        fix.write_text("def fix(anim):\n    anim.rotate('LeftForeArm', frames=(10, 20), z=45, ease=0)\n")
        files = overwrite.targets(name)
        assert list(files) == [str(file)], files
        overwrite._write_back(file, files[str(file)], name)
        assert overwrite.fbx_units(file) == units, (name, overwrite.fbx_units(file))
        assert abs(height(file) - before) < .001, (name, before, height(file))
    bpy.ops.wm.read_factory_settings(use_empty=True)


@test
def overwrite_keeps_a_late_take_on_its_frames():
    """A file whose only take starts after frame 1 keeps its times, so a game's clip ranges still fit."""
    from io_scene_fbx import parse_fbx
    from motion_mender import importer, overwrite

    def take_times(path):
        root, _ = parse_fbx.parse(str(path))
        takes = next(e for e in root.elems if e.id == b'Takes')
        return [tuple(round(t / 46186158000, 4) for t in c.props) for take in takes.elems if take.id == b'Take'
                for c in take.elems if c.id == b'LocalTime']
    rig, wave = load()
    for curve in overwrite._curves(wave):
        for key in curve.keyframe_points:
            key.co.x += 4
            key.handle_left.x += 4
            key.handle_right.x += 4
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = (round(t) - 1 for t in wave.frame_range)   # written from time 4/fps
    file = Path(paths.WORK) / 'Late@Wave.fbx'
    bpy.ops.export_scene.fbx(filepath=str(file), add_leaf_bones=False, bake_anim_use_all_actions=False,
                             bake_anim_use_nla_strips=False, armature_nodetype='NULL')
    before = take_times(file)
    assert before and before[0][0] > 0, before
    body = paths.character_folder(demo.NAME) / f'{demo.NAME}_rigged.fbx'
    importer.convert([str(body), str(file)], 'Late')        # as a game keeps them: the body, then a file per animation
    fix = paths.fix_file('Late', 'Wave')
    fix.parent.mkdir(parents=True, exist_ok=True)
    fix.write_text("def fix(anim):\n    anim.rotate('LeftForeArm', frames=(10, 20), z=45, ease=0)\n")
    files = overwrite.targets('Late')
    assert list(files) == [str(file)], files
    overwrite._write_back(file, files[str(file)], 'Late')
    assert take_times(file) == before, (before, take_times(file))
    bpy.ops.wm.read_factory_settings(use_empty=True)


def write_fix(character, text="anim.rotate('LeftForeArm', frames=(10, 20), z=45, ease=0)", clip='Wave'):
    fix = paths.fix_file(character, clip)
    fix.parent.mkdir(parents=True, exist_ok=True)
    fix.write_text(f'def fix(anim):\n    {text}\n')


def overwrite_all(character):
    from motion_mender import overwrite
    files = overwrite.targets(character)
    assert files, f'no fixed animation of {character} to overwrite'
    for file, clips in files.items():
        overwrite._write_back(Path(file), clips, character)


def fbx_takes(path):
    """Each take's name and its start and end in seconds, in the file's order."""
    from io_scene_fbx import parse_fbx
    root, _ = parse_fbx.parse(str(path))
    takes = next(e for e in root.elems if e.id == b'Takes')
    return [(take.props[0], *(round(t / 46186158000, 4) for t in c.props)) for take in takes.elems if take.id == b'Take'
            for c in take.elems if c.id == b'LocalTime']


def turn(rig, action, bone, frame):
    rig.animation_data.action, rig.animation_data.action_slot = action, action.slots[0]
    bpy.context.scene.frame_set(frame)
    return rig.pose.bones[bone].matrix_basis.to_quaternion()


def degrees_between(a, b):
    return math.degrees(a.rotation_difference(b).angle)


@test
def overwrite_finds_bones_the_import_renamed():
    """The Mender window shows a bone called rig:Tail as rig_Tail. A fix that turns it still finds it in the file."""
    from motion_mender import importer
    rig, wave = load()
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT')
    hips = rig.data.edit_bones['Hips']
    tail = rig.data.edit_bones.new('Tail')
    tail.head, tail.tail, tail.parent = hips.head, hips.head + (hips.tail - hips.head) * .5, hips
    bpy.ops.object.mode_set(mode='OBJECT')
    for bone in rig.data.bones:
        bone.name = 'rig:' + bone.name
    file = Path(paths.WORK) / 'Tailed.fbx'
    export_character(bpy.context, rig, [('Wave', wave)], str(file))

    def tail_turn(path):
        importer._load(path)
        hero = next(o for o in bpy.data.objects if o.type == 'ARMATURE')
        return turn(hero, bpy.data.actions['Armature|Wave'], 'rig:Tail', 15)
    importer.convert([str(file)], 'Tailed')
    before = tail_turn(file)
    write_fix('Tailed', "anim.rotate('rig_Tail', frames=(10, 20), z=45, ease=0)")
    overwrite_all('Tailed')
    assert abs(degrees_between(tail_turn(file), before) - 45) < 1
    bpy.ops.wm.read_factory_settings(use_empty=True)


@test
def overwrite_keeps_pictures_beside_the_file():
    """A file that points at its picture beside it still does after Overwrite: it is not packed in."""
    from io_scene_fbx import parse_fbx
    from motion_mender import importer, overwrite
    rig, wave = load()
    folder = Path(paths.WORK) / 'Pictured'
    folder.mkdir()
    picture = bpy.data.images.new('skin', 8, 8)
    picture.filepath_raw, picture.file_format = str(folder / 'skin.png'), 'PNG'
    picture.save()
    material = bpy.data.materials.new('Skin')
    node = material.node_tree.nodes.new('ShaderNodeTexImage')
    node.image = picture
    material.node_tree.links.new(node.outputs[0], material.node_tree.nodes['Principled BSDF'].inputs[0])
    body = next(o for o in bpy.data.objects if o.type == 'MESH' and o.find_armature() == rig)
    body.data.materials.clear()
    body.data.materials.append(material)
    file = folder / 'Pictured.fbx'
    rig.animation_data.action, rig.animation_data.action_slot = wave, wave.slots[0]
    bpy.ops.export_scene.fbx(filepath=str(file), add_leaf_bones=False, bake_anim_use_nla_strips=False,
                             bake_anim_use_all_actions=False, armature_nodetype='NULL', path_mode='RELATIVE')

    def pictures(path):
        root, _ = parse_fbx.parse(str(path))
        videos = [e for e in next(e for e in root.elems if e.id == b'Objects').elems if e.id == b'Video']
        return [c.props[0] for v in videos for c in v.elems if c.id == b'RelativeFilename']
    assert pictures(file) == [b'skin.png'] and not overwrite.fbx_facts(file).embedded
    clip = next(c for c in importer.convert([str(file)], 'Pictured') if c != 'Idle')    # the take is named after the scene
    write_fix('Pictured', clip=clip)
    overwrite_all('Pictured')
    assert pictures(file) == [b'skin.png'] and not overwrite.fbx_facts(file).embedded, pictures(file)
    bpy.ops.wm.read_factory_settings(use_empty=True)


@test
def overwrite_keeps_every_take_on_its_times():
    """In a file of several takes, a take that starts late still starts there, and the takes keep their order."""
    from motion_mender import importer, overwrite
    rig, wave = load()
    idle = load('Idle')[1]
    rig = next(o for o in bpy.context.scene.objects if o.type == 'ARMATURE')
    for curve in overwrite._curves(wave):
        for key in curve.keyframe_points:
            key.co.x += 15
            key.handle_left.x += 15
            key.handle_right.x += 15
    file = Path(paths.WORK) / 'Takes.fbx'
    with overwrite._takes_keep_their_times():             # written as tools that keep takes on one timeline do
        export_character(bpy.context, rig, [('Wave', wave), ('Idle', idle)], str(file))
    before = fbx_takes(file)
    assert [t[0] for t in before] == [b'Wave', b'Idle'] and before[0][1] > .4, before
    importer.convert([str(file)], 'Takes')
    write_fix('Takes')
    overwrite_all('Takes')
    assert fbx_takes(file) == before, (before, fbx_takes(file))
    bpy.ops.wm.read_factory_settings(use_empty=True)


@test
def overwrite_keeps_gltf_times():
    """A glTF file keeps each animation's start and end: it is not sampled again at the scene's frame rate."""
    import json
    import struct
    from motion_mender import importer
    rig, wave = load()
    hero = Path(paths.WORK) / 'Gltf.fbx'
    export_character(bpy.context, rig, [('Wave', wave), ('Idle', load('Idle')[1])], str(hero))
    importer._load(hero)
    file = Path(paths.WORK) / 'Gltf.glb'
    bpy.ops.export_scene.gltf(filepath=str(file), export_format='GLB', export_animation_mode='ACTIONS')

    def times(path):
        data = path.read_bytes()
        gltf = json.loads(data[20:20 + struct.unpack('<I', data[12:16])[0]])
        inputs = lambda a: [gltf['accessors'][s['input']] for s in a['samplers']]
        return {a['name']: (round(min(i['min'][0] for i in inputs(a)), 4), round(max(i['max'][0] for i in inputs(a)), 4))
                for a in gltf['animations']}
    before = times(file)
    importer.convert([str(file)], 'Gltf')
    write_fix('Gltf')
    overwrite_all('Gltf')
    assert times(file) == before, (before, times(file))
    bpy.ops.wm.read_factory_settings(use_empty=True)


@test
def overwrite_keeps_other_bones_exact():
    """A bone the fix does not touch keeps its turn on every frame, even a slow, small move that leaving out keys
    would bend."""
    from mathutils import Quaternion
    from motion_mender import importer
    rig, wave = load()
    bag = wave.layers[0].strips[0].channelbags[0]
    path = 'pose.bones["RightShoulder"].rotation_quaternion'
    curves = sorted((c for c in bag.fcurves if c.data_path == path), key=lambda c: c.array_index)
    for keys in zip(*(c.keyframe_points for c in curves)):
        sway = Quaternion((1, 0, 0), math.radians(1.5 * math.sin(keys[0].co.x / 6)))
        for key, value in zip(keys, Quaternion([k.co.y for k in keys]) @ sway):
            key.co.y = value
    file = Path(paths.WORK) / 'Sway.fbx'
    export_character(bpy.context, rig, [('Wave', wave)], str(file))

    def shoulder(path):
        importer._load(path)
        hero = next(o for o in bpy.data.objects if o.type == 'ARMATURE')
        return [turn(hero, bpy.data.actions['Armature|Wave'], 'RightShoulder', f) for f in range(1, 61)]
    importer.convert([str(file)], 'Sway')
    before = shoulder(file)
    write_fix('Sway')
    overwrite_all('Sway')
    worst = max(degrees_between(a, b) for a, b in zip(shoulder(file), before))
    assert worst < .01, worst
    bpy.ops.wm.read_factory_settings(use_empty=True)


def two_characters_blend(name):
    """A .blend file of two characters: a bare skeleton plays Wave, its left forearm turning in XZY Euler angles; the
    character with the body, which has an extra bone, plays Idle. It is saved on frame 7 with the body selected."""
    from mathutils import Quaternion
    big, wave = load()
    big.name = 'Big'
    idle = library.import_action(bpy.context, big, paths.character_folder(demo.NAME) / f'{demo.NAME}@Idle.fbx')
    small = big.copy()
    small.name, small.data = 'Small', big.data.copy()
    bpy.context.scene.collection.objects.link(small)
    small.animation_data.action, small.animation_data.action_slot = wave, wave.slots[0]
    big.animation_data.action, big.animation_data.action_slot = idle, idle.slots[0]
    bag = wave.layers[0].strips[0].channelbags[0]
    path = 'pose.bones["LeftForeArm"].rotation_quaternion'
    quaternion = sorted((c for c in bag.fcurves if c.data_path == path), key=lambda c: c.array_index)
    turns = {f: Quaternion([c.evaluate(f) for c in quaternion]) for f in range(1, 61)}
    for curve in quaternion:
        bag.fcurves.remove(curve)
    euler = [bag.fcurves.new('pose.bones["LeftForeArm"].rotation_euler', index=i, group_name='LeftForeArm') for i in range(3)]
    for frame, q in turns.items():
        for curve, value in zip(euler, q.to_euler('XZY')):
            curve.keyframe_points.insert(frame, value)
    small.pose.bones['LeftForeArm'].rotation_mode = 'XZY'
    bpy.context.view_layer.objects.active = big
    bpy.ops.object.mode_set(mode='EDIT')
    big.data.edit_bones.new('Extra').tail = (0, 0, .1)
    bpy.ops.object.mode_set(mode='OBJECT')
    bpy.context.view_layer.objects.active = next(o for o in bpy.context.scene.objects if o.find_armature() == big)
    bpy.context.scene.frame_set(7)
    file = Path(paths.WORK) / f'{name}.blend'
    bpy.ops.wm.save_as_mainfile(filepath=str(file))
    return file, wave.name


@test
def overwrite_keys_the_character_that_plays_the_animation():
    """In a .blend file of two characters, the fix lands on the one that plays the animation, in its bones' own
    rotation mode. Keyed for the other one, the left forearm would lose its turns."""
    from motion_mender import importer
    file, wave = two_characters_blend('Two')

    def forearm(frame):
        bpy.ops.wm.open_mainfile(filepath=str(file))
        small = bpy.data.objects['Small']
        assert small.pose.bones['LeftForeArm'].rotation_mode == 'XZY'
        return turn(small, bpy.data.actions[wave], 'LeftForeArm', frame)
    before = forearm(15), forearm(40)
    importer.convert([str(file)], 'Two')
    write_fix('Two')
    overwrite_all('Two')
    after = forearm(15), forearm(40)
    turned, kept = degrees_between(after[0], before[0]), degrees_between(after[1], before[1])
    assert abs(turned - 45) < 1 and kept < .5, (turned, kept)
    bpy.ops.wm.read_factory_settings(use_empty=True)


@test
def overwrite_saves_a_blend_file_as_it_was():
    """Running the fix plays the animation, but the .blend file is saved on the frame, with the selection and the
    animation each character played before."""
    from motion_mender import importer
    file, wave = two_characters_blend('Kept')

    def state():
        bpy.ops.wm.open_mainfile(filepath=str(file))
        playing = {o.name: o.animation_data.action.name for o in bpy.data.objects if o.type == 'ARMATURE'}
        return bpy.context.scene.frame_current, bpy.context.view_layer.objects.active.name, playing
    before = state()
    importer.convert([str(file)], 'Kept')
    write_fix('Kept')
    overwrite_all('Kept')
    assert state() == before, (before, state())
    bpy.ops.wm.read_factory_settings(use_empty=True)


def _leg_rig():
    """A made-up left leg: thigh, shin and foot, enough for the knee checks."""
    from types import SimpleNamespace
    thigh, shin, foot = (SimpleNamespace(name=n, parent=None, children=[]) for n in ('LeftUpLeg', 'LeftLeg', 'LeftFoot'))
    shin.parent, foot.parent, thigh.children, shin.children = thigh, shin, [shin], [foot]
    return SimpleNamespace(pose=SimpleNamespace(bones=[thigh, shin, foot]))


@test
def knees_bent_the_wrong_way_are_found():
    """A knee bends one way: the way most of its bent frames share. Frames bent clearly another way (backward or
    sideways) are wrong; nearly straight frames have no way and are never wrong."""
    import numpy as np
    from motion_mender import check_bends
    frames = [(60, -165)] * 8 + [(10, 40)] * 3 + [(60, 15), (50, -100)]     # (how far, which way) on each frame
    posed = np.tile(np.eye(4), (len(frames), 3, 1, 1))
    for k, (angle, way) in enumerate(frames):         # the shin's direction in the thigh's axes; y runs along the thigh
        a, w = math.radians(angle), math.radians(way)
        posed[k, 1, :3, 1] = [math.sin(a) * math.cos(w), math.cos(a), math.sin(a) * math.sin(w)]
    rig = _leg_rig()
    right = check_bends.right_ways(rig, posed)
    assert abs(right['LeftLeg'] + 165) < 1, right
    off = check_bends.off({'LeftLeg': check_bends.ways(posed[:, 0, :3, :3], posed[:, 1, :3, 1])}, right)['LeftLeg']
    assert [k for k, d in enumerate(off) if d > check_bends.OFF] == [11, 12], off


@test
def fixed_only_when_the_fault_is_gone_around_the_spot_too():
    """A fix that clears the marked points but leaves the same limbs going into each other on another frame, or the
    knee above them bent the wrong way, is not fixed. A brush much smaller than the marked fault does not count."""
    from types import SimpleNamespace
    import numpy as np
    from motion_mender import check
    rig = _leg_rig()
    rig.pose.bones.append(SimpleNamespace(name='RightLeg', parent=None, children=[]))
    body = SimpleNamespace(parts=['LeftFoot', 'LeftLeg', 'LeftUpLeg', 'RightLeg', 'RightToeBase'], rig=rig)
    shin_shin, shin_toe = (1, 3), (1, 4)

    def version(spot, inside, knee):
        return {'flipped': [np.zeros(0, np.int64)] * 4, 'crossing': [np.arange(n) for n in spot], 'inside': inside,
                'pops': {}, 'off': {'LeftLeg': np.array(knee, float)}}
    spot = (np.arange(6), np.arange(6), {'RightLeg'})       # the person marked the right shin
    before = version([0, 0, 6, 0], [{}, {shin_toe: 40}, {shin_shin: 30}, {}], [0, 50, 50, 0])
    points_only = version([0] * 4, [{}, {shin_toe: 40}, {}, {}], [0, 50, 50, 0])
    _, result, left = check._judge_spot(body, [1, 2, 3, 4], before, points_only, spot, 'crossing')
    assert result == 'NOT FIXED', result
    assert any('LeftLeg and RightToeBase' in line for line in left) and any('left knee' in line for line in left), left
    whole = version([0] * 4, [{}, {shin_toe: 3}, {}, {}], [0] * 4)
    assert check._judge_spot(body, [1, 2, 3, 4], before, whole, spot, 'crossing')[1:] == ('FIXED', [])


@test
def a_fix_that_freezes_a_moving_joint_is_a_new_problem():
    """Holding one pose over a long stretch takes the motion away: a wave without its wave. Keeping the motion, or
    taking away a pop, is fine."""
    from types import SimpleNamespace
    import numpy as np
    from motion_mender import check
    body = SimpleNamespace(parts=['RightHand'], rig=SimpleNamespace(pose=SimpleNamespace(bones=[
        SimpleNamespace(name='RightHand')])))
    frames = list(range(1, 61))
    waving = {'speed': np.full((60, 1), 5.), 'pops': {}}
    assert check._frozen(body, frames, waving, {'speed': np.zeros((60, 1))})        # held still
    assert not check._frozen(body, frames, waving, waving)                         # still waves
    popping = {'speed': np.where(np.isin(np.arange(60), [30, 31]), 40., .2)[:, None], 'pops': {'RightHand': [30, 31]}}
    assert not check._frozen(body, frames, popping, {'speed': np.full((60, 1), .2)})    # the pop taken away


@test
def check_keeps_its_result_with_the_version_it_measured():
    """The check runs the whole way on the Mannequin and keeps what it measured beside the fix file. The Mender
    window shows that under the agent's reply, and says so when the version on screen was not measured."""
    from motion_mender import check, history, viewer_chat
    file = paths.fix_file(demo.NAME, 'Wave')
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text("def fix(anim):\n    anim.rotate('LeftForeArm', frames=(10, 20), z=45, ease=3)\n")
    try:
        check.check(demo.NAME, 'Wave', 'LeftForeArm', '', 'any')
        measured = history.last_check(demo.NAME, 'Wave')
        assert measured and measured['result'] in viewer_chat.MEANING, measured
        assert bool(measured['left']) == (measured['result'] == 'NOT FIXED'), measured
        history.save_check(demo.NAME, 'Wave', file.read_text(), {
            'result': 'NOT FIXED', 'frames': [10, 30], 'kind': 'into', 'near': 'LeftLeg',
            'left': ['the left knee bends the wrong way on frames 20-25']})
        said = viewer_chat._measured(demo.NAME, 'Wave')
        assert 'NOT fixed' in said and 'left knee' in said and '10 to 30' in said, said
        file.write_text(file.read_text() + '    # changed after the check\n')
        assert viewer_chat._measured(demo.NAME, 'Wave') == 'The check did not measure this version.'
    finally:
        file.unlink()
        file.with_suffix('.check.json').unlink(missing_ok=True)


@test
def addon_registers():
    import motion_mender
    motion_mender.register()
    assert hasattr(bpy.ops.mm, 'open_in_mender')
    motion_mender.unregister()
    assert not hasattr(bpy.types, 'MM_PT_mender')


def main():
    failed = 0
    with tempfile.TemporaryDirectory() as work:
        paths.reload_from(work)
        demo.make()
        for function in TESTS:
            try:
                function()
                print(f'PASS  {function.__name__}')
            except Exception:
                failed += 1
                print(f'FAIL  {function.__name__}')
                traceback.print_exc()
    print(f'{len(TESTS) - failed} of {len(TESTS)} tests passed')
    sys.exit(1 if failed else 0)


main()
