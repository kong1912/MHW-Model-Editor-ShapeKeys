"""Stage 1 regression tests for headless Blender and standalone Python I/O.

Usage:
  Standalone Python (no bpy):
      python tests/test_stage1_headless.py --mode standalone [--mod3 <path>]

  Headless Blender (with a temp BLENDER_USER_SCRIPTS dir or repo on sys.path):
      blender -b --factory-startup --python tests/test_stage1_headless.py -- --mode blender --out <dir>
"""
import argparse
import os
import sys
import tempfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_PARENT = os.path.dirname(REPO_ROOT)
PKG_NAME = os.path.basename(REPO_ROOT)


def run_standalone(mod3_path=None):
    assert "bpy" not in sys.modules, "Standalone test must run without bpy"
    if REPO_PARENT not in sys.path:
        sys.path.insert(0, REPO_PARENT)

    import importlib
    import types

    # Create lightweight namespace package entries so importing submodules
    # outside Blender does not trigger addons/MHW_Model_Editor/__init__.py (which registers bpy classes).
    for mod_name, mod_path in (
        (PKG_NAME, REPO_ROOT),
        (f"{PKG_NAME}.addons", os.path.join(REPO_ROOT, "addons")),
        (f"{PKG_NAME}.addons.MHW_Model_Editor", os.path.join(REPO_ROOT, "addons", "MHW_Model_Editor")),
    ):
        pkg = types.ModuleType(mod_name)
        pkg.__path__ = [mod_path]
        sys.modules[mod_name] = pkg

    i18n = importlib.import_module(f"{PKG_NAME}.common.i18n.i18n")
    msg = importlib.import_module(f"{PKG_NAME}.addons.MHW_Model_Editor.modules.common.message_functions")
    dicts = importlib.import_module(f"{PKG_NAME}.addons.MHW_Model_Editor.modules.mrl3.mrl3_dicts")
    shape_codec = importlib.import_module(f"{PKG_NAME}.addons.MHW_Model_Editor.modules.mod3.shape_codec")
    file_mod3 = importlib.import_module(f"{PKG_NAME}.addons.MHW_Model_Editor.modules.mod3.file_mod3")
    file_mrl3 = importlib.import_module(f"{PKG_NAME}.addons.MHW_Model_Editor.modules.mrl3.file_mrl3")
    file_ctc = importlib.import_module(f"{PKG_NAME}.addons.MHW_Model_Editor.modules.ctc.file_ctc")
    file_ccl = importlib.import_module(f"{PKG_NAME}.addons.MHW_Model_Editor.modules.ccl.file_ccl")

    assert "bpy" not in sys.modules, "Importing file_* modules must not import bpy"
    assert i18n.get_language_code() == "en_US"
    assert dicts.get_master_material_dict() is not None
    assert msg._is_background() is True
    msg.showMessageBox("headless test message", title="Test", icon="INFO")
    msg.showErrorMessageBox("headless test error")

    missing = os.path.join(tempfile.gettempdir(), "__definitely_missing_stage1__.mod3")
    try:
        file_mod3.readMod3File(missing, {})
        raise AssertionError("Expected FileNotFoundError for missing .mod3")
    except FileNotFoundError:
        pass

    for fn, args in (
        (file_mrl3.readMrl3File, (missing,)),
        (file_ctc.readCTCFile, (missing, {})),
        (file_ccl.readCCLFile, (missing, {})),
    ):
        try:
            fn(*args)
            raise AssertionError(f"Expected FileNotFoundError for {fn.__name__}")
        except FileNotFoundError:
            pass

    if mod3_path:
        m = file_mod3.readMod3File(
            mod3_path,
            {
                "importShapeKeys": True,
                "importArmatureOnly": False,
                "importAllLODs": True,
                "importBoundingBoxes": False,
            },
        )
        meshes = [mesh for entries in m.meshDict.values() for mesh in entries]
        assert meshes, "Expected at least 1 mesh in exported MOD3"
        sk = meshes[0].shapeKeys
        assert sk is not None, "Expected embedded shape keys in exported MOD3"
        assert sk["normal_mode"] == shape_codec.NORMAL_MODES.index("SURFACE"), sk["normal_mode"]
        assert len(sk["keys"]) == 2, [k["name"] for k in sk["keys"]]
        assert len(sk["keys"][1]["rows"]) > 0, "Expected non-empty delta rows for Key1"
        print(
            f"[PASS] Standalone MOD3 read: {len(meshes)} mesh(es), "
            f"normal_mode={sk['normal_mode']}, keys={[k['name'] for k in sk['keys']]}, "
            f"key1_rows={len(sk['keys'][1]['rows'])}"
        )

    print("[PASS] Standalone Python (no bpy) checks passed")


def run_blender(out_dir):
    import bpy
    import bmesh
    import addon_utils

    os.makedirs(out_dir, exist_ok=True)
    # Register using the module name Blender loaded from BLENDER_USER_SCRIPTS
    enabled = addon_utils.enable(PKG_NAME, default_set=True, persistent=False)
    assert enabled is not None, f"Failed to enable addon {PKG_NAME}"

    def assert_cancelled(label, fn):
        try:
            res = fn()
        except RuntimeError as err:
            print(f"[PASS] {label} (raised RuntimeError as expected on ERROR report: {str(err).strip()})")
            return
        assert res == {"CANCELLED"}, f"{label} failed: {res}"
        print(f"[PASS] {label} (returned CANCELLED)")

    # Test 1: Export with missing collection_name -> CANCELLED / RuntimeError, no popup crash
    dummy_mod3 = os.path.join(out_dir, "missing.mod3")
    assert_cancelled(
        "Test 1: Missing collection_name",
        lambda: bpy.ops.mhw_mod3.export_mhw_mod3(filepath=dummy_mod3, collection_name="__NO_SUCH_COL__"),
    )

    # Test 2: Export an invalid collection (mesh with no weights / no material) -> CANCELLED / RuntimeError, error list populated
    bad_col = bpy.data.collections.new("BadMod3.mod3")
    bpy.context.scene.collection.children.link(bad_col)
    bad_mesh = bpy.data.meshes.new("BadMeshData")
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    bm.to_mesh(bad_mesh)
    bm.free()
    bad_obj = bpy.data.objects.new("BadMeshNoMat", bad_mesh)
    bad_col.objects.link(bad_obj)
    assert_cancelled(
        "Test 2: Invalid collection",
        lambda: bpy.ops.mhw_mod3.export_mhw_mod3(
            filepath=os.path.join(out_dir, "bad.mod3"),
            collection_name=bad_col.name,
        ),
    )
    assert len(bpy.context.scene.mhw_mod3_error_list) > 0, "Expected mhw_mod3_error_list populated"
    print(
        f"[PASS] Test 2 details: mhw_mod3_error_list has "
        f"{len(bpy.context.scene.mhw_mod3_error_list)} error entry(ies)"
    )

    # Test 3: Build valid rigged cube with MhBone__000, UV, material, and 2 shape keys
    good_col = bpy.data.collections.new("Stage1Test.mod3")
    bpy.context.scene.collection.children.link(good_col)
    good_col["Mod3_Group_000"] = [0, 0, 0, 10]

    arm_data = bpy.data.armatures.new("Stage1Arm")
    arm_obj = bpy.data.objects.new("Stage1Arm", arm_data)
    good_col.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")
    bone = arm_data.edit_bones.new("MhBone_000")
    bone.head = (0.0, 0.0, 0.0)
    bone.tail = (0.0, 0.0, 1.0)
    bpy.ops.object.mode_set(mode="OBJECT")

    mesh = bpy.data.meshes.new("Stage1CubeData")
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    uv_layer = bm.loops.layers.uv.new("UVMap")
    for f in bm.faces:
        for i, loop in enumerate(f.loops):
            loop[uv_layer].uv = (float(i % 2), float(i // 2))
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new("Group_0_Sub_0__TestMat", mesh)
    good_col.objects.link(obj)
    obj.parent = arm_obj
    mod = obj.modifiers.new("Armature", "ARMATURE")
    mod.object = arm_obj
    vg = obj.vertex_groups.new(name="MhBone_000")
    vg.add(list(range(len(mesh.vertices))), 1.0, "REPLACE")

    basis = obj.shape_key_add(name="Basis", from_mix=False)
    key1 = obj.shape_key_add(name="Key1", from_mix=False)
    for i, v in enumerate(key1.data):
        v.co.z += 0.25 if i % 2 == 0 else 0.05

    export_path = os.path.join(out_dir, "stage1_test.mod3")
    res = bpy.ops.mhw_mod3.export_mhw_mod3(
        filepath=export_path,
        collection_name=good_col.name,
        exportShapeKeys=True,
        shapeNormalMode="SURFACE",
    )
    assert res == {"FINISHED"}, f"Test 3 failed: {res}"
    assert os.path.isfile(export_path) and os.path.getsize(export_path) > 0
    print(f"[PASS] Test 3: Exported valid MOD3 ({os.path.getsize(export_path)} bytes) to {export_path}")

    # Test 5: Re-import exported MOD3 with filepath fallback and importShapeKeys=True
    bpy.ops.wm.read_factory_settings(use_empty=True)
    addon_utils.enable(PKG_NAME, default_set=True, persistent=False)
    res = bpy.ops.mhw_mod3.import_mhw_mod3(
        filepath=export_path,
        loadMaterials=False,
        importShapeKeys=True,
    )
    assert res == {"FINISHED"}, f"Test 5 failed: {res}"
    imported_meshes = [o for o in bpy.data.objects if o.type == "MESH"]
    assert imported_meshes, "Expected imported mesh object"
    sk = imported_meshes[0].data.shape_keys
    assert sk is not None and len(sk.key_blocks) == 2, f"Expected 2 shape keys, got {sk}"
    assert [k.name for k in sk.key_blocks] == ["Basis", "Key1"]
    print(f"[PASS] Test 5: Re-imported MOD3 with shape keys {[k.name for k in sk.key_blocks]}")

    # Test 6: ExportMHWMrl3, ExportMHWCTC, ExportMHWCCL fail cleanly when collection missing/unset
    for op_name, op in (
        ("mhw_mrl3.export_mhw_mrl3", bpy.ops.mhw_mrl3.export_mhw_mrl3),
        ("mhw_ctc.export_mhw_ctc", bpy.ops.mhw_ctc.export_mhw_ctc),
        ("mhw_ccl.export_mhw_ccl", bpy.ops.mhw_ccl.export_mhw_ccl),
    ):
        assert_cancelled(
            f"Test 6a: {op_name} missing collection",
            lambda _op=op: _op(filepath=os.path.join(out_dir, "missing.bin"), collection_name="__NO_SUCH_COL__"),
        )
        assert_cancelled(
            f"Test 6b: {op_name} unset collection",
            lambda _op=op: _op(filepath=os.path.join(out_dir, "empty.bin")),
        )
    print("[PASS] Test 6: MRL3/CTC/CCL exports fail cleanly on missing/unset collection")


def main():
    argv = sys.argv
    if "--" in argv:
        argv = argv[argv.index("--") + 1:]
    else:
        argv = argv[1:]
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("standalone", "blender"), required=True)
    parser.add_argument("--out", default=tempfile.gettempdir())
    parser.add_argument("--mod3", default=None)
    args = parser.parse_args(argv)
    if args.mode == "standalone":
        run_standalone(mod3_path=args.mod3)
    else:
        run_blender(args.out)


if __name__ == "__main__":
    main()
