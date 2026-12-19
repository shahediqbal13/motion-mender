"""Check that Motion Mender can run here: Blender's version, the work folder, and the AI agents.

    blender -b --factory-startup --python launch.py -- doctor"""
import subprocess

import bpy

from . import paths
from .agent_chat import AGENTS


def report():
    """Lines of (OK or MISSING, what)."""
    rows = [('OK' if bpy.app.version >= (5, 0, 0) else 'OLD', f'Blender {bpy.app.version_string} (5.0 or newer needed)')]
    try:
        paths.WORK.mkdir(parents=True, exist_ok=True)
        rows.append(('OK', f'Work folder {paths.WORK}'))
    except OSError as error:
        rows.append(('MISSING', f'Work folder {paths.WORK}: {error}'))
    for agent in AGENTS.values():
        program = agent.program()
        if not program:
            rows.append(('MISSING', f'{agent.name}: not found. See docs/AI_AGENTS.md'))
            continue
        version = subprocess.run([program, '--version'], capture_output=True, text=True, timeout=60).stdout.strip()
        rows.append(('OK', f'{agent.name} {version} at {program}'))
    return rows


def main(args=()):
    for state, what in report():
        print(f'{state:8}{what}')
    print('You need only one of Claude and Codex, and only for the AI chat.')
