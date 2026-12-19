"""Motion Mender: fix broken character animation in Blender, with the help of Claude or Codex.

The add-on adds one button, Open in Motion Mender, in the Motion Mender tab of the 3D view's sidebar (press N) and in
the right-click menu. It sends the selected character and its animations to the Mender window, a separate Blender
(see launch.py), so the file you have open never changes.
"""
import os
from pathlib import Path
import re
import subprocess
import tempfile

import bpy
import bpy.utils.previews

from . import agent_chat
from . import paths

HERE = Path(__file__).resolve().parent
ICON = HERE / 'icons' / 'motion_mender.png'
_icons = None       # Blender's preview collection that holds the icon while the add-on is on


def icon():
    """The Motion Mender icon's id, for icon_value= on a button."""
    return _icons['motion_mender'].icon_id if _icons else 0


def work_folder():
    """The folder that keeps characters, fix files, exports and the chat: the one set in the preferences,
    else MM_WORK, else MotionMender in the home folder."""
    addon = bpy.context.preferences.addons.get(__package__)
    chosen = addon and addon.preferences.work_folder
    if chosen:
        return Path(bpy.path.abspath(chosen))
    return Path(os.environ.get('MM_WORK') or Path.home() / 'MotionMender')


_CHOICES = {}     # Blender needs the list of a dynamic menu kept alive while it shows


def _choice(agent, key):
    """A menu of the agent's models or efforts. It reads and writes agents.json in the work folder, which the Mender
    window reads before each message, so a change counts from the next message on."""
    def items(self, context):
        known = list(AGENTS[agent].models() if key == 'model' else AGENTS[agent].efforts)
        now = agent_chat.setting(agent, key)
        if now and now not in known:
            known.insert(0, now)
        own = AGENTS[agent].default(key)
        _CHOICES[agent, key] = [('DEFAULT', f'Default ({own})', f"{agent}'s own setting")] + [(v, v, '') for v in known]
        return _CHOICES[agent, key]

    def get(self):
        paths.reload_from(work_folder())
        names = [item[0] for item in items(self, None)]
        now = agent_chat.setting(agent, key)
        return names.index(now) if now in names else 0

    def set(self, index):
        paths.reload_from(work_folder())
        value = items(self, None)[index][0]
        agent_chat.choose(agent, key, '' if value == 'DEFAULT' else value)

    return bpy.props.EnumProperty(name=key.title(), items=items, get=get, set=set,
                                  description=f'The {key} {agent} uses in the Mender window. Default keeps its own setting')


AGENTS = agent_chat.AGENTS


class MM_Preferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    work_folder: bpy.props.StringProperty(
        name='Work folder', subtype='DIR_PATH',
        description='Where Motion Mender keeps characters, fix files, exports and the chat. Empty means MotionMender in your home folder')
    claude_model: _choice('Claude', 'model')
    claude_effort: _choice('Claude', 'effort')
    codex_model: _choice('Codex', 'model')
    codex_effort: _choice('Codex', 'effort')

    def draw(self, context):
        self.layout.prop(self, 'work_folder')
        self.layout.label(text=f'Now: {_short(work_folder())}', icon='FILE_FOLDER')
        paths.reload_from(work_folder())        # the programs chosen in the Mender window are saved there
        box = self.layout.box()
        box.label(text='AI chat: it needs Claude Code or Codex, installed and signed in')
        for agent in AGENTS.values():
            found = agent.program()
            box.label(text=f'{agent.name}: {found or "not found. Open the Mender window to set it up"}',
                      icon='CHECKMARK' if found else 'ERROR')
            row = box.row()
            row.prop(self, f'{agent.name.lower()}_model')
            row.prop(self, f'{agent.name.lower()}_effort')
        box.label(text='Lower effort is faster and uses less of your plan. Changes count from the next message.')


def _short(folder):
    """A folder as people write it: ~ for the home folder."""
    home = str(Path.home())
    return '~' + str(folder)[len(home):] if str(folder).startswith(home) else str(folder)


def _launch(part, *args):
    """Start launch.py in a new Blender window, with the work folder from the preferences."""
    env = {**os.environ, 'MM_WORK': str(work_folder())}
    options = {'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == 'nt' else {'start_new_session': True}
    subprocess.Popen([bpy.app.binary_path, '--factory-startup', '--python', str(HERE / 'launch.py'), '--', part, *args],
                     env=env, **options)


class MM_OT_open_in_mender(bpy.types.Operator):
    """Open the selected character and all its animations in Motion Mender, to compare and fix them.
    With nothing selected, open Motion Mender on its own: open a character file there, or try the test character"""
    bl_idname = 'mm.open_in_mender'
    bl_label = 'Open in Motion Mender'

    def execute(self, context):
        rig = _picked_rig(context)
        if not rig:
            _launch('viewer', 'welcome')
            self.report({'INFO'}, 'Opening Motion Mender')
            return {'FINISHED'}
        meshes = [o for o in context.scene.objects if o.type == 'MESH' and o.find_armature() == rig]
        # "HeroRig" or "Hero_Armature" becomes Hero; a rig called only "Armature" takes its mesh's name.
        words = [w for w in re.findall(r'[A-Z]?[a-z0-9]+|[A-Z]+(?![a-z])', rig.name)
                 if w.lower() not in {'rig', 'armature', 'skeleton', 'root'}]
        if not words and meshes:
            words = re.findall(r'[A-Za-z0-9]+', meshes[0].name)
        name = ''.join(w[:1].upper() + w[1:] for w in words) or 'Character'
        # A small .blend with only this character and every animation; the Mender window opens it like any file.
        file = Path(tempfile.mkdtemp(prefix=paths.SENT)) / f'{name}.blend'
        scene = bpy.data.scenes.new(f'{name} for Motion Mender')
        try:
            for obj in (rig, *meshes):
                scene.collection.objects.link(obj)
            bpy.data.libraries.write(str(file), {scene, *bpy.data.actions}, fake_user=True)
        finally:
            bpy.data.scenes.remove(scene)
        action = rig.animation_data and rig.animation_data.action
        playing = re.sub(r'[^A-Za-z0-9_]+', '_', action.name.split('|')[-1]).strip('_') if action else ''
        _launch('viewer', str(file), f'clip:{playing}')        # opens on the animation that is playing here
        self.report({'INFO'}, f'Opening {name} in Motion Mender')
        return {'FINISHED'}


def _picked_rig(context):
    """The selected armature, or the armature of the selected mesh."""
    obj = context.active_object
    if obj and obj.type == 'MESH':
        obj = obj.find_armature()
    return obj if obj and obj.type == 'ARMATURE' else None


def _menu(self, context):
    """The same button in the 3D view's right-click menu, when a character is selected."""
    if _picked_rig(context):
        self.layout.separator()
        self.layout.operator(MM_OT_open_in_mender.bl_idname, icon_value=icon())


class MM_PT_mender(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Motion Mender'
    bl_label = 'Motion Mender'

    def draw_header(self, context):
        self.layout.label(icon_value=icon())

    def draw(self, context):
        picked = _picked_rig(context)
        if not picked:
            self.layout.label(text='No character selected. Open a file')
            self.layout.label(text='or the test character in Motion Mender.')
        row = self.layout.row()
        row.scale_y = 1.4
        row.operator(MM_OT_open_in_mender.bl_idname, icon_value=icon(),
                     text='Open in Motion Mender' if picked else 'Open Motion Mender')


classes = (MM_Preferences, MM_OT_open_in_mender, MM_PT_mender)


def register():
    global _icons
    _icons = bpy.utils.previews.new()
    _icons.load('motion_mender', str(ICON), 'IMAGE')
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.VIEW3D_MT_object_context_menu.append(_menu)


def unregister():
    bpy.types.VIEW3D_MT_object_context_menu.remove(_menu)
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    global _icons
    bpy.utils.previews.remove(_icons)
    _icons = None
