"""Make the fixed copy of an animation: bake it, then run the animation's fix file on the copy."""
from . import skin_fix, stage
from .fixes import apply_fix
from .motion_export import bake_action


def repaired_copy(context, rig, character, clip):
    """Bake the playing animation into a new action and run its fix file on that copy, then make the skin fixes it
    asks for (see skin_fix.py). The original is not changed. Returns the copy."""
    source = rig.animation_data.action
    first, last = (round(t) for t in source.frame_range)
    copy = bake_action(context, rig, first, last, source.name + ' fixed')
    try:
        smooths = apply_fix(rig, copy, character, clip).smooths
        skin_fix.build(context, rig, copy, clip, smooths)
    except Exception:
        context.blend_data.actions.remove(copy)
        raise
    if smooths:
        stage.show(context, rig, source, clip)      # the skin fixes played the copy: play what played before
    return copy
