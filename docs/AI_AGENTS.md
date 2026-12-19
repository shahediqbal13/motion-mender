# Use Claude Code or Codex with Motion Mender

The Mender window's chat sends what you see to an AI agent, and the agent fixes the animation. It uses the agent you already
have on your computer, with your own login. You need only one of the two, and only if you want the chat.

## 1. Install one agent and sign in

| | Claude Code | Codex |
|---|---|---|
| Install | See [claude.com/claude-code](https://claude.com/claude-code) | `npm install -g @openai/codex` |
| Sign in | Run `claude` once and follow the steps | Run `codex login` |
| Account | A Claude plan or an API key | A ChatGPT plan or an API key |

## 2. Check that Motion Mender finds it

Open the Mender window. Claude is picked in the chips at the foot of the chat box; pick **Codex** there to switch. If the picked agent is not
found, the chat shows a setup box:

- **Choose Claude program** (or Codex) opens a file browser. Pick the program file. Motion Mender runs it once to check
  it works, then remembers it in `agents.json` in your work folder.
- **Check again** looks again, after you install it.

To find the program file, run `which claude` or `which codex` in a terminal (`where` on Windows). Codex from the
ChatGPT desktop app on a Mac is found by itself.

The add-on's preferences (**Edit > Preferences > Add-ons > Motion Mender**) also show each agent as found or not.
Or, from a terminal:

```sh
blender -b --factory-startup --python motion_mender/launch.py -- doctor
```

For scripts and tests you can also name the program with a setting, then start Blender from that same terminal:

```sh
export MM_CLAUDE="$(which claude)"      # macOS and Linux
export MM_CODEX="$(which codex)"
```

```bat
set MM_CLAUDE=C:\path\to\claude.exe     :: Windows
```

## Choose the model and effort

At the foot of the chat box, beside the agent chip, are a **model** and an **effort** chip for that agent. The same
choices are also in **Edit > Preferences > Add-ons > Motion Mender**. **Default** keeps
the agent's own setting (your Codex `config.toml`, or Claude's default). Lower effort is faster and uses less of your
plan; higher effort thinks longer about hard poses. A change counts from the next message.

## 3. Fix an animation from the chat

1. Select your character in Blender and click **Open in Motion Mender**. Pick **Claude** or **Codex** in the chips at the foot of the chat box.
2. Pick a character and an animation. Pause where it looks wrong.
3. Click the spot. A numbered box appears; drag it or its corners to fit.
4. Type what is wrong and press **Send**. Pressing **Send** with only a box asks the agent to find the problem itself.
5. The chat shows each step and the pictures the agent makes. When it is done, the fix shows as a new version, and you can ask for more on top of it.
6. Not right yet? Say so and send again: each fix builds on the last. **Undo** and **Redo** step between versions.

You can also type plain commands without an agent: `slow`, `front`, `right hand`, `frame 30`, `next animation`.
Type `help` for the full list.

## What the agent can do

- It works in your work folder (see the README). It writes the animation's fix file there, and its test pictures in
  `Chat/work`.
- It reads the add-on's code to learn how fix files work, but it does not change it.
- It runs Blender in the background to render frames and check its fix.
- Claude is limited to editing files in the work folder, and has no web access. Codex runs in its own workspace
  sandbox.
- Your messages and pictures go to Anthropic (Claude) or OpenAI (Codex), as when you use those tools yourself.

## Work on Motion Mender itself

Open a terminal in this repository and start your agent (`claude` or `codex`). Both read the project rules: Claude Code
reads [CLAUDE.md](../CLAUDE.md) and Codex reads [AGENTS.md](../AGENTS.md).

Prompts that work well:

- `Run the tests and fix anything that fails.`
- `Add a check that flags a foot sliding while it should stand still, with a test.`
- `Explain how head_clear.py moves a hand out of the head.`
