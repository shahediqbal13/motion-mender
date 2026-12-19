"""Plain words that drive the Mender window: "auto play, then next character, then slow from the front, then frame by frame".

Words joined by "then" happen one after another. Everything else in a message happens together. A message with any word that is
not listed here is not a command, and goes to the agent instead."""
import re

from . import compare_view

# Read in this order. Each match is taken out of the message, so longer phrases come first.
PHRASES = [
    (r'(?:stop|end) (?:auto ?play(?:ing)?|play(?:ing)? all)', ('all', False)),
    (r'auto ?play(?:ing)?|play(?:ing)? (?:all|everything|every)|all animations|every animation|one by one', ('all', True)),
    (r'(?:clear|remove|delete|erase) (?:the )?(?:mark(?:er)?|ring|spot|circle|box|rectangle) (\d+)', ('unmark', None)),
    (r'(?:clear|remove|delete|erase)(?: all)?(?: the| my)? (?:mark(?:er|ing)?s?|rings?|spots?|circles?|box(?:es)?|rectangles?)|clear', ('clear', None)),
    (r'(?:every|all|each) frames?', ('capture', 'every')),
    (r'frame by frame|(?:capture|screenshot|captured|contact) (?:images?|frames?|pictures?|sheet)|screenshots?|captures?', ('capture', 'some')),
    (r'next (?:character|one)|(?:another|different|other) (?:character|one)', ('character', 1)),
    (r'(?:previous|last) (?:character|one)', ('character', -1)),
    (r'(?:next|another|different|other) (?:animation|move|clip)', ('clip', 1)), (r'(?:previous|last) (?:animation|move|clip)', ('clip', -1)),
    (r'(?:next|forward one) frame', ('step', 1)), (r'(?:previous|last|back one) frame', ('step', -1)),
    (r'frame (\d+)', ('frame', None)),
    (r'(?:very|super|extra|really) slow(?:ly)?|1/10|slowest', ('speed', '.1')), (r'quarter|1/4', ('speed', '.25')),
    (r'half|1/2', ('speed', '.5')), (r'slow(?:er|ly)?(?: ?mo(?:tion)?)?', ('speed', '.25')),
    (r'(?:normal|full|real|original) speed|real ?time|fast(?:er)?', ('speed', '1')),
    (r'reset|whole body|full body|zoom reset', ('reset', None)), (r'zoom in|closer', ('zoom', .7)), (r'zoom out|further|farther', ('zoom', 1.45)),
    (r'left hand|left fist', ('focus', 'LEFT')), (r'right hand|right fist|hands?|fists?', ('focus', 'RIGHT')),
    (r'face|head', ('focus', 'FACE')), (r'feet|foot|shoes|boots', ('focus', 'FEET')),
    (r'(?:other|opposite|left) side', ('look', 'OTHER')), (r'three quarters?|3/4', ('look', 'THREE')),
    (r'front', ('look', 'FRONT')), (r'back|behind|rear', ('look', 'BACK')), (r'(?:right )?side|profile', ('look', 'SIDE')),
    (r'repaired|fixed version', ('fixed', True)), (r'original(?: version)?|unrepaired', ('fixed', False)),
    (r'pause|stop|freeze', ('play', False)),
    (r'play(?:ing)?|start|resume|continue|animate', ('play', True)), (r'help|commands', ('help', None)),
]
FILLER = set("""please can could would you now me the a an just it its this that as in with at on for from to of i want show see view is are
let lets us go make do character characters animation animations move clip change switch open load set zoom look turn rotate camera facing
face-on angle speed motion image images picture pictures frame frames captured etc him her his and also by side-on too again one""".split())
ORDER = ['help', 'unmark', 'clear', 'character', 'clip', 'fixed', 'speed', 'reset', 'look', 'focus', 'turn', 'zoom', 'frame', 'step', 'play', 'all', 'capture']
VIEW_ONLY = {'clear', 'unmark', 'reset', 'look', 'turn', 'zoom', 'help'}      # these leave the marked pose as it is
TURN = 45               # degrees
HELP = ('Try: next character, show Robot walk, slow, very slow, normal speed, play, pause, auto play, front, back, side, other side, '
        'rotate left, rotate right, right hand, face, feet, zoom in, zoom out, reset, clear, frame 20, frame by frame, repaired, original. '
        'Join steps with "then". For a fix, click the spot and say what is wrong.')
MAX_STRIP = 24          # frames in a short capture
viewer = None


def _spoken(name):
    """Names as people type them: BigRobot, Mx_dash_slide and Robot2 become big robot, dash slide and robot."""
    words = re.sub(r'(?<=[a-z])(?=[A-Z])|_', ' ', name.removeprefix('Mx_')).lower()
    return {words, words.replace(' ', ''), words.rstrip('0123456789 ')} | {name.lower()}


def _take_name(words, names):
    """Find the longest name in the words. A newer model such as Robot2 wins over Robot."""
    found = [(len(s), name[-1].isdigit(), name, s) for name in names for s in _spoken(name) if re.search(rf'\b{re.escape(s)}\b', words)]
    if not found:
        return None, words
    _, _, name, said = max(found)
    return name, re.sub(rf'\b{re.escape(said)}\b', ' ', words, count=1)


def _stage(words, names, clips_of, actor):
    """One step of a message as {command: value}, or None if it says anything else."""
    done = {}
    # A few names, such as Haymaker, are a character and a move. The move wins unless the word character is there.
    if not re.search(r'\b(character|model)\b', words):
        clip, words = _take_name(words, clips_of(actor))
        if clip:
            done['clip'] = clip
    name, words = _take_name(words, names)
    if name:
        done['character'] = name
        if 'clip' in done and done['clip'] not in clips_of(name):
            del done['clip']
        if 'clip' not in done:
            clip, words = _take_name(words, clips_of(name))
            if clip:
                done['clip'] = clip
    for pattern, (command, value) in PHRASES:
        match = re.search(rf'(?<![\w/])(?:{pattern})(?![\w/])', words)
        if match:
            done.setdefault(command, int(match.group(1)) if command in {'frame', 'unmark'} else value)
            words = re.sub(rf'(?<![\w/])(?:{pattern})(?![\w/])', ' ', words)
    spin = re.search(r'\b(?:rotate|turn|spin)\b', words)
    if spin and not {'look', 'focus'} & set(done):
        angle = re.search(r'\b(\d+)(?: degrees?)?\b', words)
        done['turn'] = (int(angle.group(1)) if angle else TURN) * (-1 if re.search(r'\bleft\b', words) else 1)
        words = re.sub(r'\b(?:\d+|degrees?|left|right|around|by)\b', ' ', words)
    if re.search(r'\bchange\b.*\bcharacter\b', words) and 'character' not in done:
        done['character'] = 1
    left = [w for w in words.split() if w not in FILLER]
    return done if done and not left else None


def parse(text, names, clips_of, actor):
    """A list of steps, or None when the message is not only commands."""
    stages = []
    for part in re.split(r'\b(?:and then|then|after that|afterwards)\b', text.lower()):
        words = re.sub(r"[^\w/ ]+", ' ', part.replace("'s ", ' '))
        if not words.strip():
            continue
        stage = _stage(words, names, clips_of, actor)
        if stage is None:
            return None
        if isinstance(stage.get('character'), str):
            actor = stage['character']
        stages.append(stage)
    return stages or None


# ---------- carrying them out ----------

class Runner:
    stages = []
    loops = 0           # wait until the player has finished this many animations
    every_clip = False


def parse_here(text):
    return parse(text, [c.name for c in viewer.state().characters], viewer.library.clips,
                 viewer.rig()['mm_character'])


def start(text):
    """Run a message made of commands, typed by the person or sent by the agent."""
    Runner.stages = parse_here(text) or []
    Runner.every_clip = viewer.Player.every_clip = viewer.state().chain = False
    if Runner.stages:
        _next()


def tick():
    """Go on to the next step once the current animation, or the whole character, has played."""
    player = viewer.Player
    if Runner.stages and (not player.playing or (not player.every_clip if Runner.every_clip else player.loops > Runner.loops)):
        _next()


def _next():
    stage, player = Runner.stages.pop(0), viewer.Player
    for command in ORDER:
        if command in stage:
            globals()['_do_' + command](stage[command])
    if {'character', 'clip', 'speed', 'fixed'} & set(stage) and not {'play', 'frame', 'step', 'capture', 'all'} & set(stage):
        player.playing = True
    Runner.loops, Runner.every_clip = player.loops, player.every_clip


def _do_help(_):
    viewer.viewer_chat.chat.add('Mender', HELP)


def _do_character(value):
    v = viewer.state()
    viewer.show_character(value if isinstance(value, str) else v.characters[(v.character + value) % len(v.characters)].name)


def _do_clip(value):
    if isinstance(value, str):
        viewer.show_clip(value)
    else:
        viewer.step_clip(value)


def _do_fixed(value):
    compare_view.only(value)


def _do_speed(value):
    viewer.state().speed = value


def _do_reset(_):
    viewer.ACTIONS['reset']()


def _do_look(value):
    viewer.look(value)


def _do_focus(value):
    viewer.focus(value)


def _do_turn(value):
    viewer.turn(value)


def _do_unmark(number):
    marks = viewer.viewer_chat.marks_here()
    if not 1 <= number <= len(marks):
        raise ValueError(f'There is no marker {number}')
    viewer.viewer_chat.unmark([marks[number - 1]])


def _do_clear(_):
    viewer.viewer_chat.clear()


def _do_zoom(value):
    viewer.view().spaces.active.region_3d.view_distance *= value


def _do_frame(value):
    viewer.Player.playing = False
    viewer.seek(value)


def _do_step(value):
    viewer.Player.playing = False
    viewer.seek(round(viewer.Player.frame) + value)


def _do_play(value):
    viewer.Player.playing = value


def _do_all(value):
    """Every animation of this character once. The sidebar's Play all goes on to the next character."""
    viewer.Player.every_clip = viewer.Player.playing = value
    if value:
        viewer.show_clip(viewer.state().clips[0].name)


def _do_capture(value):
    first, last = viewer.bounds()
    count = last - first + 1
    frames = list(range(first, last + 1))
    if value != 'every' and count > MAX_STRIP:
        frames = sorted({round(first + i * (last - first) / (MAX_STRIP - 1)) for i in range(MAX_STRIP)})
    viewer.Player.playing = False
    viewer.viewer_chat.capture(frames)

