"""Where Motion Mender keeps its files. Everything lives in one work folder that you can choose."""
import os
from pathlib import Path

# Set MM_WORK to use another folder. The add-on sets it from its preferences when it opens the Mender window.
WORK = Path(os.environ.get('MM_WORK') or Path.home() / 'MotionMender').expanduser()
CHARACTERS = WORK / 'Characters'    # one folder per character: the rigged model and one FBX file per animation
FIXES = WORK / 'Fixes'              # one fix file per animation, written by you or by the AI agent
EXPORTS = WORK / 'Exports'          # fixed animations saved as FBX files
CHAT = WORK / 'Chat'                # the Mender window's chat, its pictures and the agent's scratch files
RECENT = WORK / 'Chat' / 'recent.json'      # the characters opened last, for every Mender window


def character_folder(name):
    return CHARACTERS / name


def fix_file(character, clip):
    return FIXES / character / f'{clip}.py'


def reload():
    """Read MM_WORK again, after the add-on's work folder setting changed."""
    reload_from(Path(os.environ.get('MM_WORK') or Path.home() / 'MotionMender').expanduser())


def reload_from(folder):
    """Use folder as the work folder from now on."""
    global WORK, CHARACTERS, FIXES, EXPORTS, CHAT, RECENT
    WORK = Path(folder)
    CHARACTERS, FIXES, EXPORTS, CHAT = WORK / 'Characters', WORK / 'Fixes', WORK / 'Exports', WORK / 'Chat'
    RECENT = CHAT / 'recent.json'

_held = None       # the open lock file that keeps this window's chat its own


def claim_chat():
    """Give this Mender window a chat of its own, so two windows never share messages or the agent's session: the
    first chat folder no other open window holds (Chat, then Chat-2, Chat-3...). One window alone always gets Chat,
    so it carries on the last conversation. The system lets go of the lock when Blender closes, even after a crash."""
    global CHAT, _held
    for number in range(1, 100):
        folder = WORK / ('Chat' if number == 1 else f'Chat-{number}')
        _held = _hold(folder / 'window.lock')
        if _held:
            CHAT = folder
            return folder
    return CHAT


def _hold(path):
    """The lock file, opened and locked; None when another window holds it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, 'a+')
    try:
        if os.name == 'nt':
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


SENT = 'motion_mender_sent_'        # the start of the temporary folder Open in Motion Mender puts its copy in
