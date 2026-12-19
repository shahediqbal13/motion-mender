"""How many tokens each agent reply used, and how full the agent's context is, from what Claude Code and Codex report.

Claude Code says it in its output: each model call's usage (what it read is the context so far), and at the end the
session's running total (it goes on counting when a session is resumed) and the model's context window. Codex says
its session's running total too; its context and context window are in the session log it keeps (see codex_context).
Each reply's own tokens are what the running total grew by (see since)."""
import json
import os
from pathlib import Path

TAIL = 1 << 20          # how much of the end of a Codex session log to read for its last token count


def short(count):
    """1234 as 1.2k, 1234567 as 1.2M."""
    for size, unit in ((1e6, 'M'), (1e3, 'k')):
        if count >= size:
            return f'{count / size:.1f}'.rstrip('0').rstrip('.') + unit
    return str(int(count))


def claude(event):
    """(kind, value) pairs from one line of Claude Code's output: call_usage ((call id, tokens it read)) and
    call_written (tokens one call wrote), for the count while it works; context (tokens in it now), window (how many fit), session_usage
    ({'in': n, 'out': n} so far in the session, compacting included) and compacted ((before, after))."""
    kind = event.get('type')
    if kind == 'assistant':
        message = event.get('message', {})
        used = message.get('usage') or {}
        if used:
            read = sum(used.get(k) or 0 for k in ('input_tokens', 'cache_creation_input_tokens', 'cache_read_input_tokens'))
            # One call comes in several lines, one per part of its answer, each saying what it read. What they say
            # it wrote is the count when it began, a handful: the real count comes when the call ends (below).
            yield 'call_usage', (message.get('id'), read)
            if not event.get('parent_tool_use_id'):         # a helper agent's calls are not in the main context
                yield 'context', read + (used.get('output_tokens') or 0)
    elif kind == 'stream_event' and event.get('event', {}).get('type') == 'message_delta':
        # The end of one model call, with what it wrote (Claude Code says it with --include-partial-messages).
        yield 'call_written', (event['event'].get('usage') or {}).get('output_tokens') or 0
    elif kind == 'result':
        models = (event.get('modelUsage') or {}).values()
        if models:
            read = sum(m.get('inputTokens', 0) + m.get('cacheReadInputTokens', 0) + m.get('cacheCreationInputTokens', 0)
                       for m in models)
            yield 'session_usage', {'in': read, 'out': sum(m.get('outputTokens', 0) for m in models)}
            yield 'window', max(m.get('contextWindow', 0) for m in models)
    elif kind == 'system' and event.get('subtype') == 'compact_boundary':
        meta = event.get('compact_metadata') or {}
        yield 'compacted', (meta.get('pre_tokens', 0), meta.get('post_tokens', 0))
        yield 'context', meta.get('post_tokens', 0)


def since(total, before):
    """What a run used: the session's running total now, less what it was before the run. A total smaller than before
    means the count started again, so it is all this run's."""
    if any(total[key] < before.get(key, 0) for key in total):
        return dict(total)
    return {key: total[key] - before.get(key, 0) for key in total}


def codex(event):
    """The session's running total of tokens, from one line of Codex's output."""
    if event.get('type') == 'turn.completed':
        used = event.get('usage') or {}
        yield 'session_usage', {'in': used.get('input_tokens', 0), 'out': used.get('output_tokens', 0)}


def codex_log(session):
    """The session log Codex keeps for this session, or None."""
    home = Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex')
    logs = sorted((home / 'sessions').glob(f'*/*/*/rollout-*-{session}.jsonl')) if session else []
    return logs[-1] if logs else None


def _last_count(log):
    """The last token count Codex wrote in its session log: it writes one after every model call."""
    with open(log, 'rb') as file:
        file.seek(max(0, file.seek(0, os.SEEK_END) - TAIL))
        lines = file.read().decode('utf-8', 'replace').splitlines()
    for line in reversed(lines):
        if '"token_count"' in line:
            try:
                info = json.loads(line)['payload']['info']
            except (ValueError, KeyError, TypeError):
                continue
            if info:
                return info
    return None


def codex_context(session):
    """(tokens in the context now, how many fit) from the session log Codex keeps, or None."""
    log = codex_log(session)
    try:
        info = _last_count(log)
        last = info['last_token_usage']
        return last['input_tokens'] + last['output_tokens'], info['model_context_window']
    except (OSError, KeyError, TypeError):
        return None


def codex_total(log):
    """The session's running total of tokens, {'in': n, 'out': n}, from its log; None before its first count. Codex
    reports it in its output only at the end, but writes it to its log after every step."""
    try:
        used = _last_count(log)['total_token_usage']
        return {'in': used['input_tokens'], 'out': used['output_tokens']}
    except (OSError, KeyError, TypeError):
        return None
