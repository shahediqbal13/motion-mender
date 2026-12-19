"""Talk to Claude Code or Codex from the Mender window. Each runs its own installed command, so it uses its own login and limits.

The agent works in the work folder. It writes the animation's fix file there (see fixes.py) and never changes the add-on.
Claude may only edit files inside the work folder. Codex runs in its own workspace sandbox."""
import atexit
import hashlib
import json
import os
from pathlib import Path
import queue
import shutil
import signal
import subprocess
import sys
import threading
import time

from .agent_rules import BLENDER, HERE, RULES
from .agent_work import KINDS, Work
from . import agent_usage, paths


def _find(*places):
    """Programs started from a desktop icon may not get the shell's PATH, so look in the usual places too."""
    return next((str(p) for p in places if p and Path(p).is_file()), None)


def _saved():
    """What the person chose for each agent: its program, model and effort. Kept in the work folder, so the add-on's
    preferences and the Mender window share it."""
    try:
        saved = json.loads((paths.WORK / 'agents.json').read_text())
        return {name: value for name, value in saved.items() if isinstance(value, dict)}
    except (OSError, ValueError, AttributeError):
        return {}


def setting(name, key):
    """program, model or effort for this agent. Empty means the agent's own default."""
    return _saved().get(name, {}).get(key, '')


def in_use(name, key):
    """The model or effort the agent really gets: the one chosen in Motion Mender, else the agent's own default."""
    return setting(name, key) or AGENTS[name].default(key)


def _read(path, parse):
    try:
        return parse(Path(path).expanduser().read_text())
    except (OSError, ValueError):
        return {}


def choose(name, key, value):
    saved = _saved()
    saved.setdefault(name, {})[key] = str(value)
    paths.WORK.mkdir(parents=True, exist_ok=True)
    (paths.WORK / 'agents.json').write_text(json.dumps(saved, indent=1))
    _FOUND.clear()


def remember(name, program):
    """Use this program for this agent from now on."""
    choose(name, 'program', program)


_FOUND = {}


def found(name):
    """The agent's program, or None. Remembered, because the chat asks on every redraw; forget() looks again."""
    if name not in _FOUND:
        _FOUND[name] = AGENTS[name].program()
    return _FOUND[name]


def forget():
    _FOUND.clear()


def try_program(program, done):
    """Run "<program> --version" on another thread, so a slow or wrong file never holds up Blender.
    Calls done(ok, words) from that thread when it finishes."""
    def run():
        try:
            out = subprocess.run([program, '--version'], capture_output=True, text=True, timeout=30)
            words = (out.stdout or out.stderr).strip().splitlines()
            done(out.returncode == 0, words[0] if words else '')
        except (OSError, subprocess.SubprocessError) as error:
            done(False, str(error))
    threading.Thread(target=run, daemon=True).start()


class Claude:
    name = 'Claude'
    install = 'Install Claude Code from claude.com/claude-code'
    sign_in = 'Sign in: open a terminal, run claude once and follow the steps'
    efforts = ('low', 'medium', 'high', 'xhigh', 'max')
    compact_prompt = '/compact'     # Claude Code's own command: it sums up the chat so far and carries on from that

    @staticmethod
    def models():
        """Aliases that always mean the newest model of that kind."""
        return ['fable', 'opus', 'sonnet', 'haiku']

    @staticmethod
    def default(key):
        """From the person's Claude settings, else opus at high effort. Motion Mender starts Claude without those
        settings (so a project's rules cannot leak in), which is why it passes these on itself."""
        settings = _read('~/.claude/settings.json', json.loads)
        return settings.get('model', 'opus') if key == 'model' else settings.get('effortLevel', 'high')

    @staticmethod
    def program():
        home = Path.home()
        return _find(setting('Claude', 'program'), os.environ.get('MM_CLAUDE'), shutil.which('claude'), home / '.local/bin/claude',
                     home / '.local/bin/claude.exe', home / '.claude/local/claude', '/opt/homebrew/bin/claude',
                     '/usr/local/bin/claude')

    @staticmethod
    def command(program, session, picture, compact=False):
        allowed = ['Read', 'Grep', 'Glob', 'Edit', 'Write', f'Bash("{BLENDER}" -b *)']
        return [program, '-p', '--output-format', 'stream-json', '--verbose', '--include-partial-messages',
                '--permission-mode', 'acceptEdits', '--setting-sources', 'project', '--strict-mcp-config',
                '--add-dir', str(HERE), '--allowedTools', ','.join(allowed), '--disallowedTools', 'WebFetch,WebSearch',
                '--model', in_use('Claude', 'model'), '--effort', in_use('Claude', 'effort'),
                *(['--resume', session] if session else [])]

    @staticmethod
    def read(event):
        """Translate one line of output into (kind, value) pairs: session, doing, step, picture, answer or error."""
        if event.get('session_id'):
            yield 'session', event['session_id']
        if event.get('type') == 'assistant':
            for block in event['message']['content']:
                if block.get('type') == 'text':
                    yield 'step', block['text']
                if block.get('type') != 'tool_use':
                    continue
                path, tool = block['input'].get('file_path', ''), block['name']
                seen = tool == 'Read' and Path(path).suffix.lower() in KINDS
                if seen:
                    yield 'picture', path
                yield 'doing', {'Read': 'Looking at the picture' if seen else 'Reading', 'Edit': 'Making the fix',
                                'Write': 'Making the fix', 'Bash': 'Testing it in Blender'}.get(tool, 'Thinking')
                if tool == 'Bash' and block['input'].get('description'):
                    yield 'step', block['input']['description']
        elif event.get('type') == 'result':
            yield ('error' if event.get('is_error') else 'answer'), event.get('result') or ''
        yield from agent_usage.claude(event)


class Codex:
    name = 'Codex'
    install = 'Install Codex: open a terminal and run npm install -g @openai/codex'
    sign_in = 'Sign in: run codex login in a terminal'
    efforts = ('low', 'medium', 'high', 'xhigh')
    # Codex has no compact command outside its own window, but it compacts by itself when the chat passes a limit:
    # a turn with a limit far below what the chat holds makes it compact now.
    compact_limit = 2000
    compact_prompt = 'The chat was just compacted to save room. Reply with just: OK'

    @staticmethod
    def models():
        """The models Codex lists for this account, from the list it keeps. Empty if Codex has not run yet."""
        try:
            cache = json.loads((Path.home() / '.codex' / 'models_cache.json').read_text())
            return [m['slug'] for m in cache['models'] if m.get('visibility') == 'list']
        except (OSError, ValueError, KeyError, TypeError):
            return []

    @staticmethod
    def default(key):
        """What Codex itself would use: the person's ~/.codex/config.toml, else the first model it lists."""
        import tomllib
        config = _read('~/.codex/config.toml', tomllib.loads)
        if key == 'model':
            return config.get('model') or next(iter(Codex.models()), 'default')
        return config.get('model_reasoning_effort', 'medium')

    @staticmethod
    def program():
        return _find(setting('Codex', 'program'), os.environ.get('MM_CODEX'), shutil.which('codex'),
                     Path.home() / '.local/bin/codex', '/opt/homebrew/bin/codex', '/usr/local/bin/codex',
                     '/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex')   # the copy inside the ChatGPT app

    @staticmethod
    def command(program, session, picture, compact=False):
        # The work folder is not a git repository, so Codex must be told that is fine.
        model, effort = in_use('Codex', 'model'), in_use('Codex', 'effort')
        return [program, 'exec', *(['resume'] if session else []), '--skip-git-repo-check', '--json',
                '-c', 'sandbox_mode="workspace-write"', *(['-m', model] if model != 'default' else []),
                '-c', f'model_reasoning_effort="{effort}"',
                *(['-c', f'model_auto_compact_token_limit={Codex.compact_limit}'] if compact else []),
                *(['-i', str(picture)] if picture else []), *([session] if session else []), '-']

    @staticmethod
    def read(event):
        kind, item = event.get('type'), event.get('item', {})
        if kind == 'thread.started':
            yield 'session', event['thread_id']
        elif kind == 'item.started' and item.get('type') == 'command_execution':
            yield 'doing', 'Testing it in Blender' if 'Blender' in item['command'] else 'Reading'
        elif item.get('type') == 'file_change':
            yield 'doing', 'Making the fix'
        elif kind == 'item.completed' and item.get('type') == 'agent_message':
            yield 'step', item['text']
            yield 'answer', item['text']            # notes on the way count too; the last one stays
        elif kind in {'error', 'turn.failed'}:
            yield 'error', event.get('message') or event.get('error', {}).get('message', '')
        yield from agent_usage.codex(event)


AGENTS = {a.name: a for a in (Claude, Codex)}
COMPACT = -1            # in Chat.waiting: compact the chat, rather than send a message
LOOK = 3                # seconds between looks at Codex's log for its tokens so far


def _own_group():
    """Start the agent in its own process group, so Stop also ends the programs it started."""
    if sys.platform == 'win32':
        return {'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP}
    return {'start_new_session': True}


def _stop(process):
    try:
        if sys.platform == 'win32':
            subprocess.run(['taskkill', '/F', '/T', '/PID', str(process.pid)], capture_output=True)
        else:
            os.killpg(process.pid, signal.SIGTERM)
    except (ProcessLookupError, OSError):
        pass


class Chat:
    """One conversation, kept on disk. Call poll() often: it moves the agent's output into the messages."""

    def __init__(self, folder):
        self.folder = Path(folder)
        path = self.folder / 'chat.json'
        saved = json.loads(path.read_text()) if path.is_file() else {}
        self.agent, self.session = saved.get('agent', 'Claude'), saved.get('session')
        self.rules = saved.get('rules')         # which rules the agent of this session has read
        self.messages = saved.get('messages', [])
        self.context = saved.get('context', {})     # tokens in the agent's context now ('used') and how many fit ('window')
        self.counted = saved.get('counted', {})     # the agent's running total of tokens for this session, at the last reply
        self.waiting, self.process, self.lines = [], None, None
        self.compacting, self.used, self.compacted = False, {}, None    # of the run going on
        self.so_far, self.calls, self.written = {}, {}, 0      # its tokens while it works (see _line and _count)
        self.log, self.looked = None, 0.
        self.work = None                # the steps and pictures of the message it is working on
        self.doing = self.reply = self.failure = self.show = ''     # show: viewer commands from the agent
        self.changed = False            # the agent finished: the Mender window checks the fix file for a new version
        self.heard = 0.                 # when the agent last said or did anything
        self.stopped = False            # the person pressed Stop
        atexit.register(self.stop)

    @property
    def busy(self):
        return self.process is not None

    def save(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        keep = {k: getattr(self, k) for k in ('agent', 'session', 'rules', 'messages', 'context', 'counted')}
        (self.folder / 'chat.json').write_text(json.dumps(keep, indent=1, ensure_ascii=False))

    def add(self, who, text, **more):
        self.messages.append({'who': who, 'text': text, **more})
        self.save()

    def new(self):
        """Start again, and delete the old chat's pictures and the agent's scratch files. Fixes and exports stay."""
        self.stop()
        self.session, self.messages, self.context, self.counted = None, [], {}, {}
        # Moving is instant; deleting happens on another thread, so a big folder never holds up Blender.
        trash = self.folder / f'old-{time.time_ns()}'
        old = [p for p in (*self.folder.glob('*.png'), self.folder / 'work', self.folder / 'shown') if p.exists()]
        if old:
            trash.mkdir(parents=True)
            for path in old:
                path.rename(trash / path.name)
        for folder in self.folder.glob('old-*'):     # this one, and any left when Blender closed too soon
            threading.Thread(target=shutil.rmtree, args=(folder, True), daemon=True).start()
        self.save()

    def use(self, agent):
        """Switch agent. The new one gets the conversation so far with its first message."""
        forget()        # look for its program again: it may have been installed since
        if agent != self.agent:
            self.agent, self.session, self.context, self.counted = agent, None, {}, {}
            self.save()

    def compact(self):
        """Have the agent sum up the chat so far and carry on from that, so its context has room again."""
        if self.session and not self.busy:
            self.waiting.append(COMPACT)
            self._start()

    def total(self):
        """Tokens the agent read and wrote over the whole chat, the reply it is working on included: {'in': n, 'out': n}."""
        working = self.so_far if self.busy else {}
        return {key: working.get(key, 0) + sum(m.get('tokens', {}).get(key, 0) for m in self.messages)
                for key in ('in', 'out')}

    def send(self, text, context='', picture=None, fix=''):
        """Send now, or right after the issue the agent is working on. fix is the fix file of the animation on screen."""
        if not found(self.agent):
            raise ValueError(f'{self.agent} is not set up yet. Follow the steps in the chat.')
        self.add('You', text, context=context, picture=str(picture or ''), fix=str(fix))
        self.waiting.append(len(self.messages) - 1)
        if not self.busy:
            self._start()

    def _prompt(self, index):
        message = self.messages[index]
        parts = [message['context'], f"Picture: {message['picture']}" if message['picture'] else '', message['text']]
        rules = hashlib.sha1(RULES.encode()).hexdigest()[:12]      # the add-on's rules, whatever the folder
        if not self.session:
            earlier = '\n'.join(f"{m['who']}: {m['text']}" for m in self.messages[max(0, index - 12):index])
            parts = [self._rules(), 'Earlier in this chat:\n' + earlier if earlier else '', *parts]
        elif self.rules != rules:       # the add-on was updated during this chat, or the chat was compacted
            again = 'Your rules have changed' if self.rules else 'The chat was compacted, so here are your rules again'
            parts = [f'{again}. From now on follow these:\n' + self._rules(), *parts]
        self.rules = rules
        return '\n\n'.join(p for p in parts if p)

    def _rules(self):
        """The rules, with this chat's own folder for the agent's pictures: each Mender window has a chat of its own."""
        return RULES.replace('{pictures}', str(self.folder / 'work'))

    def _start(self):
        index, agent = self.waiting.pop(0), AGENTS[self.agent]
        self.compacting, self.used, self.compacted = index == COMPACT, {}, None
        self.so_far, self.calls, self.written, self.log, self.looked = {}, {}, 0, None, 0.
        # A viewer started by an agent must not pass on that session's settings.
        env = {k: v for k, v in os.environ.items() if not k.startswith(('CLAUDECODE', 'CLAUDE_CODE_', 'CODEX_'))}
        if agent is Codex:
            env['MM_RENDER'] = 'cpu'        # its sandbox keeps Blender off the graphics card (see render.py)
        self.lines, self.reply, self.failure = queue.Queue(), '', ''
        self.doing = 'Compacting the chat' if self.compacting else 'Reading your message'
        self.heard, self.stopped = time.time(), False
        self.work = Work(self.folder / 'work')
        (self.folder / 'work').mkdir(parents=True, exist_ok=True)      # where the agent saves its renders
        picture = '' if self.compacting else self.messages[index]['picture']
        command = agent.command(agent.program(), self.session, picture, compact=self.compacting)
        prompt = agent.compact_prompt if self.compacting else self._prompt(index)
        paths.WORK.mkdir(parents=True, exist_ok=True)
        self.process = subprocess.Popen(command, cwd=paths.WORK, env=env, text=True, **_own_group(),
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        threading.Thread(target=self._read, args=(self.process, self.lines, prompt), daemon=True).start()

    @staticmethod
    def _read(process, lines, prompt):
        try:
            process.stdin.write(prompt)
            process.stdin.close()
        except BrokenPipeError:
            pass                                # its own error message follows on stdout
        for line in process.stdout:
            lines.put(line)
        process.wait()
        lines.put(None)

    def poll(self):
        """Returns True when something changed on screen."""
        seen = self.busy and (bool(self.work.look()) | self._count())
        while self.busy and not self.lines.empty():
            line, seen = self.lines.get(), True
            self.heard = time.time()
            if line is None:
                self._finish()
            else:
                self._line(line)
        return seen

    def _count(self):
        """Codex's tokens so far, from the log it writes after every step: its output says them only at the end.
        Claude's come in its output, after each call (see _line). True when the count changed."""
        if not self.busy or self.agent != 'Codex' or self.used or time.time() - self.looked < LOOK:
            return False
        self.looked = time.time()
        self.log = self.log or agent_usage.codex_log(self.session)
        total = self.log and agent_usage.codex_total(self.log)
        so_far = agent_usage.since(total, self.counted) if total else {}
        if not any(so_far.values()) or so_far == self.so_far:     # no step counted yet
            return False
        self.so_far = so_far
        return True

    def _line(self, line):
        try:
            event = json.loads(line)
        except ValueError:                      # plain text: a notice, or the reason the command failed
            self.failure = line.strip() or self.failure
            return
        for kind, value in AGENTS[self.agent].read(event):
            if kind == 'session':
                self.session = value
            elif kind == 'doing':
                self.doing = value              # the line under the steps; it would repeat in them
            elif kind == 'step':
                self.work.step(value)
            elif kind == 'picture':
                self.work.opened(value)
            elif kind == 'answer':
                self.reply = value.strip()
            elif kind in {'call_usage', 'call_written'}:     # Claude's tokens so far: each call read, all it wrote
                if kind == 'call_usage':
                    self.calls[value[0]] = value[1]
                else:
                    self.written += value
                self.so_far = {'in': sum(self.calls.values()), **({'out': self.written} if self.written else {})}
            elif kind == 'session_usage':
                self.used, self.counted = agent_usage.since(value, self.counted), value
            elif kind in {'context', 'window'}:
                self.context[{'context': 'used'}.get(kind, kind)] = value
            elif kind == 'compacted':
                self.compacted = value
            elif value:
                self.failure = value

    def _finish(self):
        failed, self.process, self.doing = self.process.returncode, None, ''
        # Look at the fix file itself: an agent can write it in ways its messages do not report (a shell command).
        # Compacting only sums up the chat, so there is nothing to look at then.
        self.changed = not self.compacting
        made = self.work.keep(self.folder / 'shown')
        more = {'made': made} if made else {}
        before = self.context.get('used', 0)
        if self.agent == 'Codex':
            self.context.update(zip(('used', 'window'), agent_usage.codex_context(self.session) or ()))
        if self.used:
            more['tokens'] = self.used
        if self.compacting and not failed and not self.stopped:
            self._compacted(before, more)
        elif self.reply and not failed and not self.stopped:
            words, _, self.show = self.reply.partition('VIEWER:')
            self.add(self.agent, words.strip() or 'Here it is.', **more)
        else:
            self.add(self.agent, self._why(failed), error=True, **more)
            self.waiting.clear()                # the next one would fail the same way
        if self.waiting:
            self._start()

    def _compacted(self, before, more):
        """Say how much room compacting made. Rules go with the next message: the summary may have left them out."""
        before, after = self.compacted or (before, self.context.get('used', 0))
        self.rules = None
        self.add('Mender', f'Compacted the chat: its context is {agent_usage.short(after)} tokens now (it was '
                           f'{agent_usage.short(before)}). {self.agent} carries on from a summary of it.', **more)

    def _why(self, code):
        """Why the agent stopped, in plain words, with what to do about it."""
        if self.stopped:
            return 'Stopped. Nothing after the last version was kept.'
        said = self.failure or self.reply
        low = said.lower()
        if any(w in low for w in ('limit', 'quota', '429', 'rate_limit', 'too many requests')):
            return f'{self.agent} has hit its usage limit. Try again when it resets. ({said})'
        if any(w in low for w in ('log in', 'login', 'logged', 'auth', '401', 'credential', 'api key')):
            return (f'{self.agent} is not signed in. Open a terminal, run {self.agent.lower()} and sign in, then send '
                    f'again. ({said})')
        if any(w in low for w in ('overloaded', '529', '500', '502', '503', 'network', 'connect', 'timed out', 'timeout')):
            return f"{self.agent}'s service is busy or can't be reached. Wait a moment and send again. ({said})"
        if said:
            return f'{self.agent} stopped with an error: {said}'
        return f'{self.agent} stopped without an answer (exit code {code}). Send again, or press New chat.'

    def silent(self):
        """Seconds since the agent last did anything while it is working; 0 when it is not working."""
        return time.time() - self.heard if self.busy else 0.

    def stop(self):
        if self.busy:
            self.waiting.clear()
            self.failure = ''
            self.stopped = True
            _stop(self.process)
