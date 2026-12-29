import bpy
import os
from bpy.types import Operator, OperatorFileListElement, Panel
from bpy_extras.io_utils import ImportHelper, ExportHelper
from bpy.props import StringProperty, BoolProperty, CollectionProperty, PointerProperty, EnumProperty, FloatProperty
from .....common.i18n.i18n import i18n
from ...config import __addon_name__, editorVersion
from ..common.blender_functions import setModDirectoryFromFilePath
from ..common.message_functions import textColors, raiseWarning
from .blender_ctc import importMHWCTCFile, exportMHWCTCFile


class ImportMHWCTC(Operator, ImportHelper):
    """导入MHW CTC文件"""
    bl_idname = "mhw_ctc.import_mhw_ctc"
    bl_label = "Import MHW CTC"
    bl_description = "Import MHW CTC Files." \
                     "\nNOTE: Before importing ctc, make sure that at least one mod3 armature exists in the current scene"
    bl_options = {"PRESET", "REGISTER", "UNDO"}

    files: CollectionProperty(
        name="File Path",
        type=OperatorFileListElement,
    )
    directory: StringProperty(
        subtype='DIR_PATH',
        options={'SKIP_SAVE'},
    )
    filename_ext = ".ctc"
    filter_glob: StringProperty(default="*.ctc", options={'HIDDEN'})

    loadCCL: BoolProperty(
        name="Load CCL Collision",
        description="Load physical collision objects from the ccl file",
        default=True)
    armature_name: StringProperty(
        name="Armature Name",
        description="Optional armature object name override for headless/scripted import",
        default="",
        options={'SKIP_SAVE'},
    )

    def invoke(self, context, event):
        if self.directory:
            if bpy.context.preferences.addons[__addon_name__].preferences.dragDropImportOptions:
                return context.window_manager.invoke_props_dialog(self)
            else:
                return self.execute(context)
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def draw(self, context):
        scene = context.scene
        mhw_ctc_toolpanel = scene.mhw_ctc_toolpanel

        layout = self.layout
        box = layout.box()
        col = box.column(align=True)

        row = col.row(align=True)
        row.scale_y = 1.1
        row.prop(self, "loadCCL")

        row = col.row(align=True)
        # row.scale_y = 0.75
        row.label(text="Target Armature:")
        col.separator()

        row = col.row(align=True)
        row.scale_y = 1.2
        row.prop(mhw_ctc_toolpanel, "importCTCArmature", icon="OUTLINER_OB_ARMATURE")
        col.separator()

        row = col.row(align=True)
        # row.scale_y = 0.75
        row.label(text="Merge With CTC Collection:")
        col.separator()

        row = col.row(align=True)
        row.scale_y = 1.2
        row.prop(mhw_ctc_toolpanel, "importCTCCollection", icon="COLLECTION_COLOR_02")

    def execute(self, context):
        lang = bpy.context.preferences.view.language
        scene = context.scene
        mhw_ctc_toolpanel = scene.mhw_ctc_toolpanel
        if self.armature_name:
            target_armature = bpy.data.objects.get(self.armature_name)
            if target_armature is None:
                self.report({"ERROR"}, f"Armature not found: {self.armature_name}")
                return {"CANCELLED"}
        else:
            target_armature = mhw_ctc_toolpanel.importCTCArmature
        options = {"targetArmature": target_armature,
                   "mergeCollection": mhw_ctc_toolpanel.importCTCCollection, "loadCCL": self.loadCCL}

        version = ".".join(map(str, editorVersion))
        print(f"\n{textColors.BOLD}MHW Model Editor - ShapeKeys V{version}{textColors.ENDC}")
        # print(f"\n{textColors.BOLD}MHW Model Editor{textColors.ENDC}")
        print(f"{i18n('Blender Version')} {bpy.app.version[0]}.{bpy.app.version[1]}.{bpy.app.version[2]}")
        print("https://github.com/moon135246/MHW-Model-Editor-ShapeKeys")

        show_console = not bpy.app.background and bpy.context.preferences.addons[__addon_name__].preferences.showConsole
        if show_console:
            try:
                bpy.ops.wm.console_toggle()
            except:
                pass

        filepaths = [os.path.join(self.directory, entry.name) for entry in self.files]
        if not filepaths and self.filepath:
            filepaths.append(self.filepath)
        if not filepaths:
            self.report({"ERROR"}, "Select a CTC file")
            return {"CANCELLED"}
        multiFileImport = len(filepaths) > 1
        hasImportErrors = False

        for index, filepath in enumerate(filepaths):
            if multiFileImport:
                print(f"{i18n('Multi CTC Import')} ({index + 1} / {len(filepaths)})")

            if os.path.isfile(filepath):
                success = importMHWCTCFile(filepath, options)
                if not success:
                    hasImportErrors = True
            else:
                hasImportErrors = True
                raiseWarning(f"{i18n('Path does not exist, cannot import file.')}"
                             f"\n{i18n('If you are importing multiple files at once, they must all be in the same directory.')}"
                             f"\n{i18n('Invalid Path:')} {filepath}")

        if not hasImportErrors:
            if show_console:
                try:
                    bpy.ops.wm.console_toggle()
                except:
                    pass

            if not multiFileImport:
                self.report({"INFO"}, "Successfully imported MHW CTC file.")
            else:
                if lang in {"zh_CN", "zh_HANS", "zh_TW", "zh_HANT"}:
                    self.report({"INFO"}, f"成功导入 {len(filepaths)} 个MHW CTC文件.")
                else:
                    self.report({"INFO"}, f"Successfully imported {len(filepaths)} MHW CTC files.")

            return {"FINISHED"}
        else:
            if not multiFileImport:
                self.report({"ERROR"}, "Failed to import MHW CTC file. Check Window > Toggle System Console for details.")
            else:
                self.report({"ERROR"}, "Some MHW CTC files failed to import. Check Window > Toggle System Console for details.")
            return {"CANCELLED"}


class ExportMHWCTC(Operator, ExportHelper):
    """导出MHW CTC文件"""
    bl_idname = "mhw_ctc.export_mhw_ctc"
    bl_label = "Export MHW CTC"
    bl_description = "Export MHW CTC File"
    bl_options = {'PRESET'}
    filename_ext = ".ctc"
    filter_glob: StringProperty(default="*.ctc", options={'HIDDEN'})

    exportCCL: BoolProperty(
        name="Export CCL Collision",
        description="When exporting ctc file, also export collision objects as ccl file",
        default=True)
    collection_name: StringProperty(
        name="Collection Name",
        description="Optional collection name override for headless/scripted export",
        default="",
        options={'SKIP_SAVE'},
    )

    def invoke(self, context, event):
        scene = context.scene
        mhw_ctc_toolpanel = scene.mhw_ctc_toolpanel

        # 依次按照上一次导出的ctc集合、当前激活的ctc集合、上一次导入的ctc集合的顺序来获取导出时的集合和文件名
        col = None
        exportCollection = mhw_ctc_toolpanel.lastExportCollection
        if exportCollection in bpy.data.collections:
            col = bpy.data.collections[exportCollection]
        else:
            if mhw_ctc_toolpanel.ctcCollection:
                col = mhw_ctc_toolpanel.ctcCollection
            else:
                prevCollection = mhw_ctc_toolpanel.lastImportCollection
                if prevCollection in bpy.data.collections:
                    col = bpy.data.collections[prevCollection]

        mhw_ctc_toolpanel.exportCTCCollection = col
        if col and ".ctc" in col.name:
            self.filepath = col.name.split(".ctc")[0] + ".ctc"

        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def draw(self, context):
        scene = context.scene
        mhw_ctc_toolpanel = scene.mhw_ctc_toolpanel

        layout = self.layout
        box = layout.box()
        col = box.column(align=True)

        row = col.row(align=True)
        row.scale_y = 1.1
        row.prop(self, "exportCCL")

        row = col.row(align=True)
        # row.scale_y = 0.75
        row.label(text="CTC Collection:")
        col.separator()

        row = col.row(align=True)
        row.scale_y = 1.2
        row.prop(mhw_ctc_toolpanel, "exportCTCCollection", icon="COLLECTION_COLOR_02")
        if not mhw_ctc_toolpanel.exportCTCCollection:
            col.separator()
            row = col.row(align=True)
            row.alert = True
            row.label(icon="ERROR", text="Must select a ctc collection first !!!")

    def execute(self, context):
        scene = context.scene
        mhw_ctc_toolpanel = scene.mhw_ctc_toolpanel
        if self.collection_name:
            target_collection = bpy.data.collections.get(self.collection_name)
            if target_collection is None:
                self.report({"ERROR"}, f"Collection not found: {self.collection_name}")
                return {"CANCELLED"}
        else:
            target_collection = mhw_ctc_toolpanel.exportCTCCollection
        options = {"targetCollection": target_collection, "exportCCL": self.exportCCL}

        version = ".".join(map(str, editorVersion))
        print(f"\n{textColors.BOLD}MHW Model Editor - ShapeKeys V{version}{textColors.ENDC}")
        print(f"{i18n('Blender Version')} {bpy.app.version[0]}.{bpy.app.version[1]}.{bpy.app.version[2]}")
        print("https://github.com/moon135246/MHW-Model-Editor-ShapeKeys")

        show_console = not bpy.app.background and bpy.context.preferences.addons[__addon_name__].preferences.showConsole
        if show_console:
            try:
                bpy.ops.wm.console_toggle()
            except:
                pass

        success = exportMHWCTCFile(self.filepath, options)
        if success:
            self.report({"INFO"}, "Successfully exported MHW CTC file.")
            if scene.mhw_mrl3_toolpanel.modDirectory == "":
                setModDirectoryFromFilePath(self.filepath)
        else:
            self.report({"ERROR"}, "Failed to export MHW CTC file. Check Window > Toggle System Console for details.")

        if show_console:
            try:
                bpy.ops.wm.console_toggle()
            except:
                pass

        return {"FINISHED"} if success else {"CANCELLED"}