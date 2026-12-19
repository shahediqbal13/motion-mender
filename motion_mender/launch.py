"""Start one part of Motion Mender in its own Blender process:

    blender --factory-startup --python launch.py -- viewer
    blender -b --factory-startup --python launch.py -- importer <name> <files>...

A separate Blender keeps the Mender window away from your open file and from your other add-ons."""
import importlib
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
args = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
part = args[0] if args else 'viewer'
importlib.import_module(f'{HERE.name}.{part}').main(args[1:])
