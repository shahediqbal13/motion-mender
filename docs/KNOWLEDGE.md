# Motion Mender knowledge base

What an agent or a new developer needs to know before changing Motion Mender: how it is built, why, and the traps
already found. Read [AGENTS.md](../AGENTS.md) for the rules and [CONTRIBUTING.md](../CONTRIBUTING.md) for the file
map. Keep this file up to date when you change how something works.

## 1. The big picture

Motion Mender runs in **two Blenders**:

| Where | What runs there | Started by |
|---|---|---|
| The person's own Blender | The add-on: one button, **Open in Motion Mender** (sidebar tab and right-click menu) | Installing the zip |
| A second Blender, `--factory-startup` | The **Mender window**: one pane, the chat, Undo / Redo / Compare / Export / Overwrite | `launch.py -- viewer` |

The second Blender never touches the person's open file, and `--factory-startup` keeps their add-ons and settings
out of it. `launch.py` puts the package's parent folder on `sys.path` and calls `motion_mender.<part>.main(args)`.
Parts: `viewer`, `render`, `sheet`, `importer`, `overwrite`, `demo`, `doctor`.

**Open in Motion Mender** (add-on) writes the selected rig, its meshes and every action to a small `.blend` in a
temporary folder whose name starts with `paths.SENT`, then starts the Mender window with that file and
`clip:<playing action>`. The window imports it like a dropped file; the importer deletes the temporary folder after.

A file dropped on the Mender window opens with `mm.open_character` (named Open in Motion Mender). Files named for more than one character (Hero@Walk.fbx with Villain@Run.fbx, or a folder of several) never open together, as one body would play another's animations: `importer.by_character` splits them and a Which character? list opens the one picked (`mm.open_one`). Why nothing opened goes in the window's status line, not in Blender's report, whose error box stays over the view after the next good open. Blender's other importers of the same files are told to refuse drops there (`opening._only_ours`, glTF's), so Blender does not ask. Import FBX is built into Blender: Python cannot remove it (replacing its file handler crashes Blender, its operator cannot be replaced), so an FBX file dropped on the character's view still gets Blender's menu: Import FBX or Open in Motion Mender. Blender's menus pile up when a second file is dropped before choosing, and choosing in one leaves the other open: Python cannot close them. Import FBX only takes drops on a 3D view's main region (`poll_file_object_drop` in Blender's io_utils.cc), so the chat side (an Image Editor area) takes drops too: there Open in Motion Mender is the only choice and Blender runs it without a menu.

The Mender window's controls: the chat panel's header picks the character and the animation (`chat_panel._head`);
small chips at the foot of the chat box pick the agent, its model and effort (`chat_panel._agent_chips`). The player bar at the bottom of the character's view (`player_bar.py`) has
start, frame back, play / pause, frame forward, end, and the Speed and View menus. Its clicks are taken in
`chat_panel`'s modal before the view's own clicks, so they never mark the character.

## 2. The work folder

`paths.py`. Default `~/MotionMender`; the add-on's preferences or `MM_WORK` change it.

```
Characters/<Name>/<Name>_rigged.fbx      the model, its bones given standard names
Characters/<Name>/<Name>@<Clip>.fbx      one animation per file
Characters/<Name>/sources.json           the files it came from, and each animation's name there (for Overwrite)
Fixes/<Name>/<Clip>.py                   the fix file: def fix(anim)
Fixes/<Name>/<Clip>.history.json         the versions, for Undo and Redo
Exports/                                 where Export starts
Chat/chat.json, NNN.png, work/, shown/   the chat, the marked pictures, the agent's renders
Chat/last.json                           the character and clip shown last
Chat/window.lock, Chat-2/, Chat-3/...    each open Mender window holds its own chat folder (`paths.claim_chat`):
                                         two windows never share messages or the agent's session. One window
                                         alone gets Chat. Chat/recent.json is shared by all of them
```

Every character goes through `importer.convert` in a background Blender: any FBX / glTF / GLB / VRM / .blend,
refused if it has no skeleton (Motion Mender only fixes animation), bones renamed to standard humanoid names (`Hips`, `Spine`, `LeftArm` …, no prefix), scaled to
`HEIGHT`, an `Idle` added if missing (a 2-frame still pose).

## Overwrite

`overwrite.py`, in a background Blender (`launch.py -- overwrite <character>`). For each file in `sources.json` with a
fixed animation, it opens the file as it is and runs the same fix file on that animation. It uses the file's own bone
names (`fixes.Animation(names=...)`, the reverse of `importer.mender_names`) and runs on a copy sampled like the
Mender window plays it (frame 1 on, `library.FPS`), so a fix's frame numbers mean the same. It then keys only the
bones the fix touched back into the original action, on the file's own frames and in each bone's own rotation mode.

- `importer.mender_names` is what the import named each bone: its standard name, or its own name with `:` made
  `_`. Turned back with it, a fix may turn any bone the window showed.
- .blend: saved in place, and Blender keeps the old one as `.blend1`. In a file of several characters the fix is
  keyed for the armature that plays the animation (in the current scene), in its bones' own rotation modes.
  `_as_it_was` gives back the frame, the active object and each rig's animation, so only the fixed bones change.
- FBX: only the skeleton's takes are written, one NLA strip each, in the file's take order; another object with the
  same take would overwrite it, so if another object really moves, Overwrite refuses. Blender writes each strip as a
  take starting at time 0, which would move a take that started later (a single take after time 0, or takes kept
  on one timeline). `_takes_keep_their_times` stops that (it wraps the exporter's `fbx_animations_do` while
  exporting), and each take is moved one frame earlier (Blender reads time 0 as frame 1 but writes frame 1 at
  1/fps), so every take keeps its times. If a Blender update renames that function, the take tests fail.
- FBX keys: every frame is written (`bake_anim_simplify_factor=0`), so bones the fix did not touch keep their exact
  turns; leaving keys out bent slow, small moves by up to a quarter of a degree. A file that had sparse keys comes
  back larger.
- FBX units: the file's `UnitScaleFactor` picks the export scaling. 100 (metres) needs `FBX_SCALE_UNITS`, 1
  (centimetres, skeleton scaled by 100) needs `FBX_SCALE_NONE`. A change of units makes a game engine import the
  character and its moves 100 times too big or too small.
- FBX pictures: packed in only if the file had them packed (`fbx_facts(...).embedded`); otherwise written as paths
  relative to the file, as they were.
- FBX frame rate: kept. A 29.97 fps file comes back 0.1% slower: Blender's FBX importer places keys at a rounded
  30 fps but the exporter writes 29.97. Rare in game files, so left.
- glTF / GLB: written again with every action and not sampled again (`export_force_sampling=False`), so each key
  keeps its time. Only the fixed bones are keyed on the scene's frames, which glTF import sets to 24 fps. VRM
  cannot be written.

- Skin fixes (`smooth_skin`): `_put_skin` makes them again on the file's own meshes (`skin_fix.build` on the file's
  rig, with a copy timed like the Mender window), then moves the keyed values into the file's action.
- A skin fix for an animation in a file with no body (game engines often keep each animation in a skeleton-only file,
  the body in a model file): `overwrite_skin.into_model` makes the shape keys on the model file's body, playing the
  animation read pose by pose as the Mender window does (at `library.FPS`: the model file's own rate would put the
  keys on the wrong frames), and saves the model. `attach_body` then gives the animation's file a copy of that body
  (same mesh names, no materials) and `key_in` keys the values there. Reading the model file takes on its frame rate
  and frames, so `_borrow_body` puts the animation file's own back.
- Skin-fix keys are made on the saved file's own frames (`build(..., on_file)`), not the Mender window's: a file at
  24 fps has its frames between the window's 30, and keys between them reach a game blended with their neighbours
  (each at about 80%). The tear then shows again.
- Skin fixes are worked out with the 4 strongest bones of each point (`check_mesh.game_bones`), as game engines skin.
- Checked in a game engine on a 24 fps model + skeleton-only animation, playing the clip in play mode: the model
  gets the blend shapes, the clip binds their curves, and the torn triangles near the fix drop as in Blender (239 to
  14 over the clip).
- Mesh compression in a game engine can round each point's bone weights (one engine keeps them in steps of 1/31, the
  last bone taking what the others lose). The skin then bends differently, a fold can tear several times as much, and
  a skin fix made for the file's own weights covers only part of it. A fix made for one engine's rounding was tried
  and dropped: with the file's own weights (Blender, other tools) it made some frames tear more than the original. So
  the add-on always uses the file's weights, and the README asks to turn compression off for such characters.

Afterwards the Mender window clears those animations' versions (the fix is part of the file now) and opens the
files again. A character sent from an unsaved Blender file has no file to go back to.

## 3. Versions: how a fix is shown

`history.py`. Version 0 is the original. A version is only `{'fix': <fix file text>, 'note': ...}`.

- The first time an animation is shown, its history file is saved. From then on any change to the fix file is a
  new version. (Before this was saved, the agent's first fix looked like the starting point and never showed.)
- After the agent finishes, `viewer_chat.refresh` calls `history.picked_up`: if the fix file text changed, that is a
  new version "AI fix", shown at once.
- Undo / Redo (`history.step`) rewrite the fix file to the chosen version's text. A new fix after an Undo drops the
  undone versions.
- `repair.repaired_copy` builds what a version looks like: bake the playing action into a copy, then run the fix
  file on it. The Mender window and `render.py` both use it, so the agent sees exactly what the person sees.

`viewer.Shown` holds the version on the main pane; `viewer.version_name()` says it in words ("Original",
"Version 2: AI fix"). Compare (`compare_view.py`) puts a copy of the character, far to the side, in a second pane
playing the original; its X closes it. Zooming, moving or turning either pane does the same to the other
(`compare_view.follow`, both ways, taken as differences so the main pane can still follow a part while it plays).

Zoom goes toward the pointer: the Mender window turns on Blender's own zoom to mouse (its preferences are never saved,
as it starts with `--factory-startup`), so scroll and pinch keep what is under the pointer in place; zooming around the
middle of the pane pushed the part being looked at off screen. The Zoom tool (Z) does the same toward where it started.
Rotate, Move and Zoom picked from the right-click menu start where the menu was opened (`cursor_warp`), not on the menu
item, and show a pointer for the tool.

## Skin fixes and the check

Bones can't fix skin that tears or folds while the pose is right: turning them moves the body and makes new faults
(a belly tear fixed by bending the spine left a pinch, new folds at the thigh and a fist sinking into the belly).
`skin_fix.py` instead smooths the spot with Blender's Corrective Smooth after the skeleton (it irons the posed skin
and puts the skin's own detail back), works each moved point back through its blended bone turns to the rest pose,
and keeps that as a shape key every `STEP` frames. Each key follows a value of the same name on the skeleton (a
driver), and the fixed animation keys that value 0, 1, 0. Because the values live in each animation, a file with
several takes plays each take's own skin fix: the FBX exporter samples the driven keys per take. Corrective Smooth
itself does not export, the shape keys do. `stage.show` zeroes the values before an animation plays; the Compare
pane's copy has its own mesh without the keys (`skin_fix.strip`).

`check.py` measures instead of looking (`check_mesh.py` reads the posed mesh of every frame with numpy). A skin fault
is a triangle whose normal points more than 120° away from where its bones turn it (`FLIP`); "into" is triangles of
two parts at least 3 bones apart crossing (`BVHTree.overlap`); a pop is a joint swinging 10° out of its path for 1
to 3 frames and back. New problems are counted only above both the same frame of the original and the original's
worst, so faults the original already has are not blamed on the fix. On a belly tear in a get-up animation: the bone fix scored
NOT FIXED (14 flipped at the spot, new folds and crossings), `smooth_skin` scored FIXED (14 to 1, nothing new, no
bone moved).

The check used to judge only the marked points, so an agent said FIXED on a run whose crossing legs came from a left
knee bent sideways: it turned the thigh, the marked points cleared, and the same legs still crossed two frames away.
Now FIXED also needs:
- Around the spot (`AROUND` times as far): no more flipped skin than where it looks right.
- The limbs: the spot's parts and the parts that go into them there (`_partners`) go into nothing on any checked
  frame.
- Knees (`check_bends.py`): a knee or elbow is a hinge, so its right way is the way most of its bent frames share in
  the whole original (`check_mesh.pose_all`, bones only). A knee more than 35° off it (`OFF`) is wrong. Clean game
  clips (runs, walks, kicks, get-ups, swings on 3 characters) stay within 23°; planted faults went 44 to 95° off.
  Elbows twist up to 178° off in clean punches and get-ups, so they count only when a fix turns them 15° further off
  (`WORSE`).

Leftovers count only if they are at least a quarter of the marked fault (`SHARE`): a heavy boss's arm brushes his
belly by 12 triangles in the clean walk. A foot may slide as much as it does anywhere in the whole original: a fault
can hide its usual slide as it lifts off. On planted faults (backward knees, arm into chest, fingers into palm, two
one-frame pops) every no-fix run scored NOT FIXED and every true fix FIXED; the agent's thigh turn now scores NOT
FIXED (knee still wrong, legs still crossing on frame 21), and the get-up belly `smooth_skin` too (the skin just
around the box still tears on frames 30 to 40).

A fix must keep the motion (`check._frozen`): a main bone that turns more than 30° (`TURNS`) over a second (`STILL`)
in the original, and under a quarter of that in the fix, "stops moving". The agent once fixed a twisted waving wrist
by holding one pose over 75 frames: the check could not see a fault at the spot (CHECK BY EYE), yet the wave was
gone. Now that scores NOT FIXED (346° of turning became 82°), while the exact undo of the twist passes. Frames next to
a pop do not count as motion, so taking a pop away is never "stopping".

Each run keeps its result beside the fix file (`<animation>.check.json`, with the fix text it measured), and the
Mender window shows it under the agent's reply (`viewer_chat._measured`), or says the version was not measured.

## 4. The AI agent

`agent_chat.py`, `viewer_chat.py`, `agent_work.py`, `chat_panel.py`.

- The installed `claude` or `codex` command runs in the work folder, in its own process group. Its output is read
  on a thread into a queue; `Chat.poll()` (every 0.2 s from a timer) moves it into the chat.
- Claude: `-p --output-format stream-json --verbose --permission-mode acceptEdits --setting-sources project
  --strict-mcp-config --add-dir <package> --allowedTools Read,Grep,Glob,Edit,Write,Bash("<blender>" -b *)`.
  Codex: `exec --json -c sandbox_mode="workspace-write"`.
- `RULES` (`agent_rules.py`) is added to the first message of each session, not as a system prompt. It says:
  look at the picture, write only the fix file, keep earlier fixes in it, check with `sheet.py` pictures (several
  frames and two sides, original above fixed, one Blender start), judge skin, cloth and fingers only in close views
  (part = the red box's bone), check the fault's whole stretch, and say "fixed" only after a final close sheet from
  the person's side, the three-quarter view and the other side (one side and at most 3 frames per sheet, so the
  pictures are big enough; frames no more than 4 apart over the whole stretch) shows no trace of it and nothing new (no sharp point, pinch, crease, hole or
  stretched skin, jagged edge or part sinking into another that a right-looking frame of the same part, put in the same sheet, does not have), and a
  whole-body sheet over every frame the fix touches shows nothing else changed (feet planted, nothing through the
  body, no jump where the fix blends in or out); "Not fixed" or "Better, but not fixed" otherwise. These checks came
  from a belly tear whose fix left a sharp pinch. When `RULES` changes during a chat (an add-on update), the next
  message sends them again (`Chat.rules` holds a hash of the rules the session has read). The
  answer ends with the frames and sides it checked. Don't read the add-on's other files, write only in the work
  folder, short plain answers, `VIEWER:` commands to drive the window. Each message says which side the person looks
  from (`_seen_from`), in the sheet's words. The window says a new version exists and what the check measured of that
  very version; it never takes the agent's word that it is fixed. On a real fault (chest skin through a vest edge in an idle) these rules took
  252 s against 430 s before, and fixed it where the old rules left a speck.
- The rules send skin faults to `smooth_skin` and pose faults to bone turns, and make the agent run `check` on every
  version: never "fixed" after NOT FIXED.
- Each message also carries `_where()`: character, clip, frame, the version on screen, each red box's bone, world
  position and vertices, and the close-up picture (`pose_marks.photograph`, centred on the boxes).
- A tool call that edits a file under `Fixes/` sets `chat.changed`; the version is picked up when the agent ends.
- Failures become one red message from `Chat._why`: usage limit, not signed in, service busy, stopped by the
  person, or the raw error. The panel shows a spinner while it works and an amber warning after `QUIET` seconds of
  silence. Never suggest switching to the other agent in these messages.
- New chat moves old pictures and scratch folders to `Chat/old-*` and deletes them on a thread.
- The chat (and the agent session it resumes) lasts until New chat. Reopening the window goes on with it and with the
  character seen last (`viewer._first`); only opening a file or the welcome screen starts a new chat.
- Tokens and context (`agent_usage.py`). Both agents report a running total for the session that goes on counting
  when it is resumed (Claude: the result's `modelUsage`; Codex: `turn.completed` usage), so a reply's tokens are what
  that total grew by (`since`, kept in `Chat.counted`). Claude's context is the last model call's usage (input, cache
  reads and writes, output) and its window is `modelUsage[...].contextWindow`. Codex's context and window are in its
  session log (`$CODEX_HOME/sessions/*/*/*/rollout-*-<thread>.jsonl`, the last `token_count`). The panel shows each
  reply's tokens, the chat total and a ring with Compact above the chat box (`chat_panel._usage`).
- While it works, "This reply so far" counts up (`Chat._count`, `call_usage`, `call_written`). Claude's output has
  each model call's usage, but its tokens out there are the count when the call began (a handful): the real count is
  in the `message_delta` that ends each call, which Claude Code prints only with `--include-partial-messages`. Codex's output has usage only at the end, but its session log gets the running total after every call: read
  every 3 s (`LOOK`) while it works. The reply's own tokens still come from the final total. The chat total above
  the chat box (`Chat.total`) adds the reply in progress, so it shows from the first reply on.
- Compact (`Chat.compact`): Claude gets `/compact` on its session (`compact_boundary` gives the context before and
  after). Codex has no compact command in `exec`, so it gets one turn with `model_auto_compact_token_limit` far below
  what the chat holds, which makes it compact first. Both tested end to end: Claude 35.4k to 6.7k, Codex 25.9k to
  18.9k (Codex's own instructions are most of what stays), and both still knew a word from before. A summary may drop
  the rules, so `Chat.rules` is cleared and the next message sends them again.

## 5. Keep Blender responsive

Blender's Python runs on its UI thread, and `bpy` must not be used from other threads. So:

- Long jobs go to a **background Blender** (`importer`, `demo`, `render`) or a **subprocess** (the agents).
- Long loops over frames run **a slice at a time** from a timer, a few frames per tick.
- Plain file work (deleting, copying) can go on a `threading.Thread`, never touching `bpy`.
- No `subprocess.run` / `.wait()` on the UI thread (the agent's `.wait()` is on its reader thread).

Measured on a 136-frame clip of a textured character, on a MacBook: load character 0.55 s, load clip 0.44 s, fixed copy 0.35 s,
export 0.2 s. Switching clip in the
Mender window still costs about 1 s on the UI thread.

## 6. Testing

```sh
blender -b --factory-startup --python tests/run_tests.py
```

Tests use the generated **Mannequin** (`demo.py`): boxes and balls, voxel-remeshed, with a skeleton built in code and Blender's automatic weights, and a `Wave` clip
whose right wrist bends 150° around frame 30. No downloads, no bundled art.

To check the window by eye, start it with a second `--python` script that registers a timer, acts through
`viewer.ACTIONS[...]`, and saves `bpy.ops.screen.screenshot(filepath=...)` under a `temp_override(window=...)`,
then quits. Use a throwaway `MM_WORK`. To test the chat without spending usage, point `MM_CLAUDE` at a small script
that prints stream-json lines (a `Write` tool_use to a fix file, then a `result`), or an `is_error` result to see
the error message.

Codex runs commands in a sandbox that keeps Blender off the graphics card (Blender aborts if it tries), so the chat
starts Codex with `MM_RENDER=cpu` and `render.py` then uses Cycles on the CPU instead of Workbench.

Settings for tests and debugging: `MM_WORK` (work folder), `MM_CLAUDE` and `MM_CODEX` (the agent programs). An agent
program is looked for in this order: the one chosen in the chat (`agents.json` in the work folder), `MM_CLAUDE` or
`MM_CODEX`, the PATH, then the usual install folders (`agent_chat.py`).

## 7. Traps already found

- **Blender 5 actions are layered:** read curves through `action.layers[0].strips[0].channelbags[0].fcurves`
  (`curves.py`), and set `animation_data.action_slot` after assigning an action.
- **Hidden-bar arrows:** a pane with its header or toolbar hidden shows small < > arrows that catch clicks. The
  Mender window turns them off with `preferences.apps.show_regions_visibility_toggle = False` (safe: factory-startup
  preferences are not saved).
- **Header and sidebar come back:** turning bars off inside a context override can be undone by Blender; set them
  on the space directly (`pose_marks.hide_bars`).
- **Clicks over the panes** go through the chat's modal operator first (`chat_panel.MM_OT_listen`); anything that
  should reach Blender must return `PASS_THROUGH`.
- **2-frame Idle:** a still pose; the caption shows "Still pose" instead of a jumping frame counter.
- **Close-up pictures** pad with the background so a mark near the edge stays in the middle.
- **Manifest** strings (tagline, permissions) must be 64 characters or fewer.
- **pyflakes** reports names inside `bpy.props` annotations (`'FILE_PATH'`, `'SKIP_SAVE'`) as undefined; ignore those.
- **One Blender at a time** while testing on a laptop: several can hang it.

## 8. Decisions and why

| Decision | Why |
|---|---|
| The agent writes a fix file per animation, never the add-on's code | Works from an installed zip, needs no sandbox, every fix can be undone |
| The Mender window starts with the original only, and only the AI or a fix file makes versions | A simple loop: mark, ask, see the new version, undo if needed |
| No rigging | The tool only fixes animation; characters come in already rigged |
| No built-in checks or automatic repairs; the add-on is one button | The tool's job is one loop: open, mark, ask the AI, compare, export |
| GPL-3.0-or-later | Blender's license; needed for extensions.blender.org |
| No bundled characters | Licenses; the Mannequin is made by code |
| Two Blenders | The person's file and add-ons are never at risk |

## 9. Release

```sh
blender --command extension build --source-dir motion_mender --output-dir dist
blender --command extension validate dist/motion_mender-<version>.zip
```

Bump `version` in `motion_mender/blender_manifest.toml`. Only macOS has been tested so far.
