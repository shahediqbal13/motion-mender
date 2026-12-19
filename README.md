<img src="docs/media/icon.png" alt="" width="96" align="right">

# Motion Mender

A Blender add-on that fixes any problem in a character animation, in plain words. Open your character in Motion
Mender, click the spot that looks wrong, say what you want changed, and Claude or Codex fixes it. A twisted joint, a
limb through the body, sliding feet, a pose that looks stiff or a move that is too fast: if you can point at it and
describe it, the agent can change it. Every fix is a new version you can undo, compare with the original, export, or write back into your file.

![Demo: mark a twisted wrist, ask Claude, get a fixed version and compare it with the original](docs/media/demo.gif)

*Above: a character's wrist twists the wrong way. Click it, say what is wrong, and Claude writes a fix (the wait is sped
up). The fix is Version 1: the chat shows what the check measured of it, and Compare shows it beside the original.*

## What it does

- **Open.** One button sends your rigged character and its animations to the Mender window.
- **Ask an AI.** Click a spot, say what is wrong ("his wrist is twisted", "lift the arm higher", "the feet slide"), and Claude or Codex writes a fix.
- **Compare.** Every fix is a new version. **Undo** and **Redo** step through them, and **Compare** shows the original beside the one on screen.
- **Export.** Saves the whole character as one FBX file: body, materials, textures, anything it holds or wears, and
  every animation, each at its latest version. It opens in Blender, game engines, or Motion Mender again.
- **Overwrite.** Puts the fixed animations back into the file you opened (.blend, FBX, glTF or GLB), after a warning.
  Only the bones the fix changed get new keys; everything else in the file stays as it was.

Your files are never changed unless you press **Overwrite**.

## Before you start

- **Blender 5.0 or newer.** Motion Mender is tested on macOS; Windows and Linux should work but are not tested yet.
- **Claude Code or Codex**, for the AI fixes. You need only one, signed in with your own account:

  | | Install | Sign in |
  |---|---|---|
  | Claude Code (the default) | See [claude.com/claude-code](https://claude.com/claude-code) | Run `claude` once in a terminal |
  | Codex | `npm install -g @openai/codex`, or the ChatGPT desktop app | Run `codex login` |

## Install

1. Download `motion_mender-1.0.0.zip` from the [Releases](../../releases) page.
2. In Blender: **Edit > Preferences > Get Extensions**, click the **⌄** menu at the top right, then **Install from Disk**,
   and choose the zip.
3. Press **N** in the 3D view and open the **Motion Mender** tab. It has one button: **Open in Motion Mender**, which works with or without a character selected.

## Quick start

1. Load your rigged character in Blender, select it, and click **Open in Motion Mender** (also in the right-click
   menu). The Mender window opens with the character and all its animations. With nothing selected, the button opens
   the Mender window on its welcome screen: open a character file, try the test character, or reopen one from before.
2. Pick an animation. It plays as it is in your file. The player bar at the bottom goes to the start, a frame back,
   plays or pauses, a frame forward, and to the end (or press ← → and Home / End). Its menus show and set the speed and the
   side to look from.
3. Click the spot that looks wrong, say what is wrong and press **Send** (see AI chat below). Each fix is a new
   version, and you can keep fixing from there. **Undo** and **Redo** step between versions.
4. Click **Export** and choose where to save. You get one FBX file with the whole character and all its animations:
   the one on screen as shown, and each other one at the version you picked last.
   Or click **Overwrite** to put the fixes back into the file you opened. A dialog warns first. A .blend file keeps
   its previous version as `.blend1`. If that file is open in Blender, choose **File > Revert** there afterwards.
   The fix is then part of the file, so it opens again showing the fixed animation as the Original.

The Mender window is a separate Blender window, so it never changes the file you have open. In it you can also open
character files directly (FBX, GLB, glTF, VRM or .blend; several files or a folder make one character with several
animations), or click **Try the test character**. An animation file on its own, such as `Hero@Walk.fbx`, opens with
the model beside it (`Hero_rigged.fbx`) and Hero's other animations, starting on the one you chose. Files from more
than one character never open together: a **Which character?** list asks which one to open. Files dropped on the chat
side open straight away; dropped on the character's view, Blender first asks: Import FBX or Open in Motion Mender.

![The Mender window comparing the original and Version 1, with the AI chat on the right](docs/media/viewer.png)

![The Motion Mender tab](docs/media/panel.png)

## Ask Claude or Codex to fix it

Claude is picked at the foot of the chat box. Motion Mender looks for it in the usual install places. If it can't find it,
the chat shows how to install it and a **Choose Claude program** button: pick the `claude` program file and Motion
Mender tests it and remembers it. Pick **Codex** in the same menu to use Codex instead; it is checked the same way.
Beside it, two more menus pick the agent's **model** and **effort** ("default" keeps the agent's own setting).

1. Pick **Claude** or **Codex** in the chips at the foot of the chat box (Claude unless you change it), and its model and effort.
2. Click the spot that looks wrong. A numbered box appears.
3. Type what is wrong, for example "the right wrist bends backwards", and press **Send**.
4. Watch the agent work. When it is done, its fix shows as a new version. **Undo** takes it back.

The agent remembers the whole chat, so you can say "still not fixed" and it knows what it tried. Under each of its
answers you see the tokens it used (while it works, they count up under the working line), and above the chat box the total for the chat (counting up too) and how full the agent's context is
(the ring). When the context gets full, press **Compact**: the agent sums up the chat so far and carries on from that.
**New chat** starts over.

The agent writes a small *fix file* for that animation in your work folder. It never changes the add-on or your
original files. Setup and safety: [docs/AI_AGENTS.md](docs/AI_AGENTS.md).

## Fix files

A fix file changes one animation's fixed version. You can write one yourself. Put it at
`<work folder>/Fixes/<character>/<animation>.py`:

```python
def fix(anim):
    # Turn the right wrist back 40 degrees on frames 20 to 60, easing in and out over 6 frames.
    anim.rotate('RightHand', frames=(20, 60), x=-40, ease=6)
    # Give the left hand, on frames 70 to 90, the pose it has on frame 65.
    anim.hold('LeftHand', frames=(70, 90), like_frame=65)
    # Skin that tears or folds while the pose looks right: smooth it on frames 16 to 44, the pose left as it is.
    anim.smooth_skin([6203, 6207, 6208], frames=(16, 44))
```

Bones fix a pose. `smooth_skin` fixes the skin itself: give it the "mesh vertices" of a red box, or a bone name. It
adds shape keys to the character's mesh, and the fixed animation keys them on and off. Export and Overwrite save them
with the body, as blend shapes that game engines play. Many games keep the body in a model file and each animation in
a skeleton-only file of its own: then Overwrite puts the blend shapes into the model file, and gives the animation's
file a copy of the body with their keyed values, so the engine plays them with that animation. Skin fixes are worked
out as game engines skin a character, with the 4 strongest bones of each point. If your game engine compresses the
character's mesh, turn that off for characters with skin fixes: compression can round the bone weights, and the skin
then bends differently from what Motion Mender fixed.

The Mender window uses the fix file the next time it shows that animation. All the options are explained at the top of
[motion_mender/fixes.py](motion_mender/fixes.py).

To check a fix by measuring instead of looking (the agent does this itself):

```sh
blender -b --factory-startup --python motion_mender/launch.py -- check <character> <animation> [near] [frames] [kind]
```

It compares every frame of the fixed version with the original. It ends with `RESULT: FIXED`, `NOT FIXED` or
`CHECK BY EYE`. FIXED needs the fault gone from the marked spot, from around it and from the limbs there (the parts
that go into them included), a knee there bending the right way, and no new problem anywhere: skin folded over, parts
going into each other, a knee or elbow bent the wrong way, a joint that stops moving where it moved, jumps, or feet
sliding.

After the AI makes a version, the chat shows what the check measured of that very version, under the AI's reply, so
you see at once if the reply and the measuring disagree.

## Where your files go

Everything goes in one work folder: `MotionMender` in your home folder, unless you choose another one in
**Preferences > Add-ons > Motion Mender**.

```
MotionMender/
  Characters/   one folder per character: the model and one FBX file per animation
  Fixes/        fix files, one per animation
  Exports/      where Export starts; you can save anywhere else
  Chat/         the Mender window's chat and its pictures (Chat-2 and on: a second window open at the same time)
```

## Run it from a terminal

`blender` here means your Blender program, for example `/Applications/Blender.app/Contents/MacOS/Blender` on a Mac or
`"C:\Program Files\Blender Foundation\Blender 5.3\blender.exe"` on Windows.

```sh
blender --factory-startup --python motion_mender/launch.py -- viewer      # open the Mender window
blender -b --factory-startup --python motion_mender/launch.py -- doctor   # check the setup and the AI agents
```

## For developers

```sh
blender -b --factory-startup --python tests/run_tests.py                                  # run the tests
blender --command extension build --source-dir motion_mender --output-dir dist           # build the zip
```

The tests build a simple test character, the Mannequin, so they need no downloads. How the code is laid out:
[CONTRIBUTING.md](CONTRIBUTING.md). How it works inside, for people and AI agents: [docs/KNOWLEDGE.md](docs/KNOWLEDGE.md).

## Troubleshooting

- **"Claude is not set up yet"** in the chat: install it and sign in, then press **Check again**. If it is installed
  somewhere unusual, press **Choose Claude program** and pick it. Find it with `which claude` in a terminal
  (`where claude` on Windows). More in [docs/AI_AGENTS.md](docs/AI_AGENTS.md).
- **"has no skeleton"** when opening a model: Motion Mender fixes animation, so the character must be rigged first.
- **A model does not open in the Mender window:** the chat shows the reason. The full log is in
  `MotionMender/Characters/<name>.log`.

## License

Motion Mender is free software under the [GNU General Public License v3.0 or later](LICENSE), the same license as
Blender. It includes no characters or animations.
