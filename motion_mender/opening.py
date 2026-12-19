"""How a character is opened in the Mender window: the file browser, a file dropped on the window, and a list to pick
one character from when the chosen files hold several."""
from pathlib import Path

import bpy

from . import importer

viewer = None       # the Mender window's module, given by register


def open_files(files):
    """Open these files as one character, or offer a list when they hold several. Why nothing opened goes in the
    window's status line, not in Blender's report: its error box stays over the view, even after the next good open."""
    try:
        name = importer.start(*files)
    except importer.SeveralCharacters as several:
        _ask_which(several.groups)
        return _say(str(several))
    except ValueError as error:
        return _say(str(error))
    viewer.state().status = f'Opening {name}…'
    return {'FINISHED'}


def _say(text):
    viewer.state().status = text
    viewer.chat_panel.redraw()
    return {'CANCELLED'}


def _ask_which(groups):
    MM_OT_open_one.groups = groups

    def draw(menu, context):
        for label, files in groups.items():
            count = f"{len(files)} file{'s' if len(files) > 1 else ''}"
            menu.layout.operator(MM_OT_open_one.bl_idname, text=f'{label}   ({count})').character = label
    bpy.context.window_manager.popup_menu(draw, title='Which character?', icon='QUESTION')


class MM_OT_open_character(bpy.types.Operator):
    """Open a humanoid from an FBX, glTF, GLB, VRM or .blend file, with all its animations. Choose several files, or a folder,
    for one character whose animations come in separate files"""
    bl_idname = 'mm.open_character'
    bl_label = 'Open in Motion Mender'      # also what a dropped file's menu calls it, beside Import FBX
    filepath: bpy.props.StringProperty(subtype='FILE_PATH', options={'SKIP_SAVE'})
    directory: bpy.props.StringProperty(subtype='DIR_PATH', options={'SKIP_SAVE'})
    files: bpy.props.CollectionProperty(type=bpy.types.OperatorFileListElement, options={'SKIP_SAVE'})
    filter_glob: bpy.props.StringProperty(default=';'.join('*' + k for k in importer.KINDS), options={'HIDDEN'})

    def invoke(self, context, event):
        if self.filepath or self.files:         # dropped on the window
            return self.execute(context)
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        chosen = [Path(self.directory, f.name) for f in self.files if f.name] or \
                 [Path(p) for p in (self.filepath or self.directory,) if p]
        if not chosen:
            print('Motion Mender: nothing chosen', repr(self.filepath), repr(self.directory), [f.name for f in self.files])
            return _say('No file was chosen. Click a character file or folder, then Open in Motion Mender')
        return open_files(chosen)


class MM_OT_open_one(bpy.types.Operator):
    """Open this character, from the files chosen together"""
    bl_idname = 'mm.open_one'
    bl_label = 'Open this character'
    bl_options = {'INTERNAL'}
    character: bpy.props.StringProperty(options={'SKIP_SAVE'})
    groups = {}             # the list offered last: each character's name and its files

    def execute(self, context):
        files = self.groups.get(self.character)
        return open_files(files) if files else {'CANCELLED'}


class MM_FH_character(bpy.types.FileHandler):
    bl_idname = 'MM_FH_character'
    bl_label = 'Open in Motion Mender'
    bl_import_operator = 'mm.open_character'
    bl_file_extensions = ';'.join(importer.KINDS)

    @classmethod
    def poll_drop(cls, context):
        """Both sides of the window. Dropped on the chat side, the files open straight away: Blender's own Import FBX
        only takes drops on a 3D view, so this is the only choice there. On the character's view Blender asks."""
        return context.area and (context.area.type == 'VIEW_3D' or context.area == viewer.chat_panel.area())


def register(module):
    global viewer
    viewer = importer.viewer = module       # the importer shows the character in the window when it is done
    for cls in (MM_OT_open_character, MM_OT_open_one, MM_FH_character):
        bpy.utils.register_class(cls)
    _only_ours()


def _only_ours():
    """In this window a dropped character file should just open, not ask how. Take away Blender's other importers
    of the same files where Python can (glTF's): they stay, but say no to drops here, so Blender does not ask.
    Import FBX is built into Blender and cannot be told, so a dropped FBX file still asks: Import FBX or Open in
    Motion Mender."""
    for cls in bpy.types.FileHandler.__subclasses__():
        if cls is not MM_FH_character and 'poll_drop' in vars(cls) and \
                set(getattr(cls, 'bl_file_extensions', '').split(';')) & set(importer.KINDS):
            cls.poll_drop = classmethod(lambda cls, context: False)
