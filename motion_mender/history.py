"""The versions of one animation, for Undo and Redo.

Version 0 is the original, as it is in the character's file. Each fix adds a version on top of the one on screen:
a change to the animation's fix file, by the AI agent or by hand. A version is the text of the fix file, so going back
or forward rewrites the fix file to match.
The list is saved next to the fix file as <clip>.history.json.
"""
import json

from . import paths

ORIGINAL = {'fix': '', 'note': 'Original'}


def _file(character, clip):
    return paths.fix_file(character, clip).with_suffix('.history.json')


def fix_text(character, clip):
    fix = paths.fix_file(character, clip)
    return fix.read_text() if fix.is_file() else ''


def _check_file(character, clip):
    return paths.fix_file(character, clip).with_suffix('.check.json')


def save_check(character, clip, text, record):
    """What the check measured of one version of the fix. text: that version's fix file, as the check ran it."""
    path = _check_file(character, clip)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'fix': text, **record}, indent=1))


def last_check(character, clip):
    """What the check measured of the fix file as it is now, or None when nothing checked this version."""
    path = _check_file(character, clip)
    if path.is_file():
        record = json.loads(path.read_text())
        if record.pop('fix', None) == fix_text(character, clip):
            return record
    return None


def load(character, clip):
    """{'versions': [...], 'at': index of the one on screen}. A fix file written before there was a history is version 1."""
    path = _file(character, clip)
    if path.is_file():
        return json.loads(path.read_text())
    saved = {'versions': [ORIGINAL], 'at': 0}
    text = fix_text(character, clip)
    if text:
        saved = {'versions': [ORIGINAL, {'fix': text, 'note': 'Fix file'}], 'at': 1}
    _save(character, clip, saved)       # from now on a change to the fix file is a new version, never the starting point
    return saved


def _save(character, clip, saved):
    path = _file(character, clip)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(saved, indent=1, ensure_ascii=False))
    fix = paths.fix_file(character, clip)
    text = saved['versions'][saved['at']]['fix']
    if text:
        fix.write_text(text)
    else:
        fix.unlink(missing_ok=True)


def current(character, clip):
    saved = load(character, clip)
    return saved['at'], saved['versions'][saved['at']]


def add(character, clip, note, fix):
    """A new version on top of the one on screen. Versions after it (undone ones) are dropped, as in any editor."""
    saved = load(character, clip)
    version = {'fix': fix, 'note': note}
    saved['versions'] = saved['versions'][:saved['at'] + 1] + [version]
    saved['at'] += 1
    _save(character, clip, saved)


def picked_up(character, clip, note):
    """After the agent worked: if it changed the fix file, that change becomes a new version. Returns True if so."""
    text = fix_text(character, clip)
    if text == current(character, clip)[1]['fix']:
        return False
    add(character, clip, note, fix=text)
    return True


def step(character, clip, by):
    """Undo (by=-1) or Redo (by=1). Returns True if the version on screen changed."""
    saved = load(character, clip)
    at = min(max(saved['at'] + by, 0), len(saved['versions']) - 1)
    if at == saved['at']:
        return False
    saved['at'] = at
    _save(character, clip, saved)
    return True


def start_clean(character):
    """A character opened again from its file starts as the original. Earlier fixes stay as versions, so Redo brings
    them back."""
    folder = paths.FIXES / character
    clips = {p.name.split('.')[0] for p in folder.glob('*.py')} | {p.name.split('.')[0] for p in folder.glob('*.history.json')}
    for clip in clips:
        saved = load(character, clip)
        if saved['at']:
            saved['at'] = 0
            _save(character, clip, saved)


def clear(character, clip):
    """Forget every version: after Overwrite the fix is part of the file, the new original."""
    for file in (paths.fix_file(character, clip), _file(character, clip), _check_file(character, clip)):
        file.unlink(missing_ok=True)


def can(character, clip, by):
    saved = load(character, clip)
    return 0 <= saved['at'] + by < len(saved['versions'])
