# Rules for AI agents working on Motion Mender

Motion Mender is a Blender add-on (Python, `bpy`). The code is in `motion_mender/`. Read these first:

- [docs/KNOWLEDGE.md](docs/KNOWLEDGE.md): how it works, why, and the traps already found.
- [CONTRIBUTING.md](CONTRIBUTING.md): what each file does, and the coding rules.

- **Run Blender in the background only:** `blender -b --factory-startup --python <script>`. Never open a Blender
  window unless the person asks, and never run two Blenders at once.
- **Test every change:** `blender -b --factory-startup --python tests/run_tests.py`. All tests must pass. Add a test
  for new behaviour.
- **Never change the user's original animation or files.** Repairs work on a baked copy; output goes to the work
  folder (`paths.py`).
- **Keep it simple:** simple English, short functions, comments that say why. No new dependencies.
- **Works on Windows, macOS and Linux:** no system-specific paths or tools.
- **Keep Blender responsive:** nothing slow on the UI thread (see section 5 of the knowledge base).
- **Update docs/KNOWLEDGE.md** when you change how something works or find a new trap.
- Do not commit, push or publish unless the person asks.
