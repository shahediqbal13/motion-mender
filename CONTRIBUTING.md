# Contributing

Thank you for helping. Keep changes small, and run the tests before you send them.

```sh
blender -b --factory-startup --python tests/run_tests.py
```

## How the code is laid out

Everything is in `motion_mender/`, one file per job.

| Part | Files | What they do |
|---|---|---|
| Add-on | `__init__.py` | The Open in Motion Mender button and the preferences |
| Start | `launch.py` | Starts the Mender window, render, importer, demo or doctor in its own Blender |
| Characters | `importer.py`, `opening.py`, `library.py`, `stage.py`, `skeleton.py` | Bring a rigged model in (from the file browser, a drop, or a pick when the files hold several characters), read its animations, put it on a scene |
| Fixes | `repair.py`, `fixes.py`, `history.py` | Make the fixed copy from the fix file; the versions |
| Mender window | `viewer.py`, `compare_view.py`, `overlay.py`, `view_tools.py`, `pose_marks.py`, `viewer_commands.py` | The window, Compare, drawing, marks and typed commands |
| Checks | `check.py`, `check_mesh.py`, `check_bends.py`, `sheet.py`, `skin_fix.py` | Measure a fix on every frame, pictures for the agent, skin smoothing |
| Chat | `viewer_chat.py`, `chat_panel.py`, `agent_chat.py`, `agent_rules.py`, `agent_work.py` | The chat panel and the Claude / Codex connection |
| Other | `render.py`, `motion_export.py`, `paths.py`, `demo.py`, `doctor.py` | Rendering, FBX export, folders, the test character, the setup check |

The fixed copy is always made the same way (`repair.repaired_copy`): bake the animation into a new action, then run
the animation's fix file on it. The original action is never edited. More in [docs/KNOWLEDGE.md](docs/KNOWLEDGE.md).

## Rules

- **Simple English** in names, comments, messages and docs. Short sentences.
- **Comments say why**, not what. Every module starts with a one-line summary.
- **Small files and functions.** Split a file that grows past about 500 lines.
- **Numbers that tune behaviour** get a name and a comment at the top of their module.
- **Never change the user's original animation or files.** Work on a copy, and write only to the work folder.
- **Works everywhere.** No paths or tools that exist on only one system. Use `bpy.app.binary_path` for Blender.
- **No bundled art.** Tests and the test character use the generated Mannequin (`demo.py`).

## Add a fix tool

Fix files call the tools of `fixes.Animation` (`rotate`, `hold`, `change` …).

1. Add a method there, with a docstring the agent can read.
2. Explain it in the help at the top of `fixes.py`.
3. Add a test in `tests/run_tests.py` that runs a fix file with it on the Mannequin.
