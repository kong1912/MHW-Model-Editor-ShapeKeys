"""Stage 2 regression tests for api.py, cli.py, telemetry, dry-run, and report_json.

Usage:
  1. Headless Blender (creates MOD3 + tests api.py + report_json):
     blender -b --factory-startup --python tests/test_stage2_api_cli.py -- --mode blender --out <dir>
  2. Standalone Python (tests direct imports without stubs + cli.py commands):
     python tests/test_stage2_api_cli.py --mode cli --out <dir>
  3. Headless Blender (re-imports every CLI-patched MOD3):
     blender -b --factory-startup --python tests/test_stage2_api_cli.py -- --mode reimport --out <dir>
"""
import argparse
import importlib
import json
import os
import subprocess
import sys
import tempfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_PARENT = os.path.dirname(REPO_ROOT)
PKG_NAME = os.path.basename(REPO_ROOT)


def _run_cli(args):
    proc = subprocess.run(
        [sys.executable, os.path.join(REPO_ROOT, "cli.py")] + args,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"CLI failed ({proc.returncode}) for {args}:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return json.loads(proc.stdout)


def run_blender_api(out_dir):
    import bpy
    import bmesh
    import addon_utils

    os.makedirs(out_dir, exist_ok=True)
    addon_utils.enable(PKG_NAME, default_set=True, persistent=False)
    api = importlib.import_module(f"{PKG_NAME}.addons.MHW_Model_Editor.api")

    # 1. Invalid collection dry-run
    bad_col = bpy.data.collections.new("Stage2Bad.mod3")
    bpy.context.scene.collection.children.link(bad_col)
    bad_mesh = bpy.data.meshes.new("BadData")
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    bm.to_mesh(bad_mesh)
    bm.free()
    bad_obj = bpy.data.objects.new("BadNoMatNoUV", bad_mesh)
    bad_col.objects.link(bad_obj)

    val_bad = api.validate_collection(bad_col.name)
    assert val_bad["ok"] is False and val_bad["dry_run"] is True
    assert "NoMaterialOnSubMesh" in val_bad["errors"]
    assert "NoUVMapOnSubMesh" in val_bad["errors"]
    print(f"[PASS] api.validate_collection(bad): errors={sorted(val_bad['errors'].keys())}")

    # 2. Valid rigged cube with 2 shape keys
    good_col = bpy.data.collections.new("Stage2Good.mod3")
    bpy.context.scene.collection.children.link(good_col)
    good_col["Mod3_Group_000"] = [0, 0, 0, 10]

    arm_data = bpy.data.armatures.new("Stage2Arm")
    arm_obj = bpy.data.objects.new("Stage2Arm", arm_data)
    good_col.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")
    bone = arm_data.edit_bones.new("MhBone_000")
    bone.head = (0.0, 0.0, 0.0)
    bone.tail = (0.0, 0.0, 1.0)
    bpy.ops.object.mode_set(mode="OBJECT")

    mesh = bpy.data.meshes.new("Stage2CubeData")
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    uv_layer = bm.loops.layers.uv.new("UVMap")
    for f in bm.faces:
        for i, loop in enumerate(f.loops):
            loop[uv_layer].uv = (float(i % 2), float(i // 2))
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new("Group_0_Sub_0__BodyMat", mesh)
    good_col.objects.link(obj)
    obj.parent = arm_obj
    mod = obj.modifiers.new("Armature", "ARMATURE")
    mod.object = arm_obj
    vg = obj.vertex_groups.new(name="MhBone_000")
    vg.add(list(range(len(mesh.vertices))), 1.0, "REPLACE")

    obj.shape_key_add(name="Basis", from_mix=False)
    k1 = obj.shape_key_add(name="Key1", from_mix=False)
    for i, v in enumerate(k1.data):
        v.co.z += 0.25 if i % 2 == 0 else 0.05

    # 3. Shape key summary + static normal metadata helpers
    assert api.set_static_shape_normals(obj, ["Key1"], mode="SET") == ["Key1"]
    assert api.set_static_shape_normals(obj, ["Key1"], mode="REMOVE") == []
    assert api.set_static_shape_normals(obj, ["Key1"], mode="ADD") == ["Key1"]
    assert api.set_static_shape_normals(obj, mode="CLEAR") == []
    sk_summary = api.get_shape_key_summary(obj)
    assert sk_summary["has_shape_keys"] is True and len(sk_summary["keys"]) == 2
    print("[PASS] api.get_shape_key_summary & api.set_static_shape_normals")

    # 4. Dry-run validate valid collection
    val_good = api.validate_collection(good_col, shapeNormalMode="SURFACE")
    assert val_good["ok"] is True and val_good["dry_run"] is True
    assert val_good["shape_keys"]["version"] == 2
    assert val_good["shape_keys"]["total_delta_rows"] > 0
    print(f"[PASS] api.validate_collection(good): sk={val_good['shape_keys']['version']}, deltas={val_good['shape_keys']['total_delta_rows']}")

    # 5. Export via api.export_mod3
    mod3_path = os.path.join(out_dir, "stage2_v2.mod3")
    exp = api.export_mod3(mod3_path, good_col, shapeNormalMode="SURFACE")
    assert exp["ok"] is True and os.path.isfile(mod3_path)
    assert exp["shape_keys"]["version"] == 2
    assert exp["invisible_mantles_mod_fix"] is True
    print(f"[PASS] api.export_mod3: {os.path.getsize(mod3_path)} bytes, mats={exp['materials']}")

    # 6. Export via operator with report_json
    op_mod3 = os.path.join(out_dir, "stage2_op.mod3")
    op_json = os.path.join(out_dir, "stage2_op_report.json")
    bpy.ops.mhw_mod3.export_mhw_mod3(
        filepath=op_mod3,
        collection_name=good_col.name,
        exportShapeKeys=True,
        shapeNormalMode="SURFACE",
        report_json=op_json,
    )
    with open(op_json, "r", encoding="utf-8") as f:
        rep = json.load(f)
    assert rep["ok"] is True and rep["shape_keys"]["version"] == 2
    print(f"[PASS] ExportMHWMod3 report_json verified: {op_json}")

    # 7. Batch export (1 valid MOD3 + 1 missing MRL3)
    batch = api.export_batch([
        {"type": "MOD3", "collection": good_col.name, "filepath": os.path.join(out_dir, "batch_ok.mod3"), "options": {"shapeNormalMode": "SURFACE"}},
        {"type": "MRL3", "collection": "__MISSING_MRL3__", "filepath": os.path.join(out_dir, "batch_bad.mrl3")},
    ])
    assert batch["ok"] is False and batch["total"] == 2 and batch["succeeded"] == 1 and batch["failed"] == 1
    print(f"[PASS] api.export_batch: succeeded={batch['succeeded']}, failed={batch['failed']}")

    # 8. api.import_mod3
    bpy.ops.wm.read_factory_settings(use_empty=True)
    addon_utils.enable(PKG_NAME, default_set=True, persistent=False)
    imp = api.import_mod3(mod3_path, loadMaterials=False, importShapeKeys=True)
    assert imp["ok"] is True and imp["shape_keys"]["version"] == 2
    print(f"[PASS] api.import_mod3: collection={imp['collection']}, sk_version={imp['shape_keys']['version']}")


def run_cli_tests(out_dir):
    assert "bpy" not in sys.modules
    if REPO_PARENT not in sys.path:
        sys.path.insert(0, REPO_PARENT)

    # Direct package import with NO sys.modules stubs!
    file_mod3 = importlib.import_module(f"{PKG_NAME}.addons.MHW_Model_Editor.modules.mod3.file_mod3")
    assert "bpy" not in sys.modules
    src = os.path.join(out_dir, "stage2_v2.mod3")
    m = file_mod3.readMod3File(src)  # default options=None
    assert m.fileHeader.meshCount == 1
    print("[PASS] Direct standalone import (no stubs) + readMod3File(path) default options")

    ins_v2 = _run_cli(["inspect", src, "--json"])
    assert ins_v2["mhwkeys"]["present"] is True
    assert ins_v2["mhwkeys"]["version"] == 2
    assert ins_v2["mhwkeys"]["crc32_valid"] is True
    orig_max = ins_v2["mhwkeys"]["meshes"][0]["keys"][1]["max_delta"]
    print(f"[PASS] cli inspect v2: crc32_valid=True, max_delta={orig_max}")

    v1_path = os.path.join(out_dir, "stage2_v1.mod3")
    _run_cli(["shapekeys", "downgrade-v1", src, v1_path, "--json"])
    ins_v1 = _run_cli(["inspect", v1_path, "--json"])
    assert ins_v1["mhwkeys"]["version"] == 1 and ins_v1["mhwkeys"]["crc32_valid"] is True
    print("[PASS] cli shapekeys downgrade-v1")

    ren_path = os.path.join(out_dir, "stage2_renamed.mod3")
    _run_cli(["shapekeys", "rename", v1_path, ren_path, "--map", "Key1=Blink", "--json"])
    ins_ren = _run_cli(["inspect", ren_path, "--json"])
    assert [k["name"] for k in ins_ren["mhwkeys"]["meshes"][0]["keys"]] == ["Basis", "Blink"]
    print("[PASS] cli shapekeys rename")

    scl_path = os.path.join(out_dir, "stage2_scaled.mod3")
    _run_cli(["shapekeys", "scale", ren_path, scl_path, "--key", "Blink", "--factor", "2.0", "--json"])
    ins_scl = _run_cli(["inspect", scl_path, "--json"])
    new_max = ins_scl["mhwkeys"]["meshes"][0]["keys"][1]["max_delta"]
    assert abs(new_max - orig_max * 2.0) < 1e-4, (orig_max, new_max)
    print(f"[PASS] cli shapekeys scale: {orig_max} -> {new_max}")

    strip_path = os.path.join(out_dir, "stage2_stripped.mod3")
    _run_cli(["shapekeys", "strip", src, strip_path, "--json"])
    ins_strip = _run_cli(["inspect", strip_path, "--json"])
    assert ins_strip["mhwkeys"]["present"] is False
    print("[PASS] cli shapekeys strip")

    diff = _run_cli(["diff", src, ren_path, "--json"])
    assert diff["mhwkeys"]["version_a"] == 2 and diff["mhwkeys"]["version_b"] == 1
    assert diff["mhwkeys"]["meshes"][0]["keys_removed"] == ["Key1"]
    assert diff["mhwkeys"]["meshes"][0]["keys_added"] == ["Blink"]
    print("[PASS] cli diff v2 vs renamed v1")


def run_reimport(out_dir):
    import bpy
    import addon_utils

    for fname, expect_keys in (
        ("stage2_v1.mod3", ["Basis", "Key1"]),
        ("stage2_renamed.mod3", ["Basis", "Blink"]),
        ("stage2_scaled.mod3", ["Basis", "Blink"]),
        ("stage2_stripped.mod3", None),
    ):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        addon_utils.enable(PKG_NAME, default_set=True, persistent=False)
        api = importlib.import_module(f"{PKG_NAME}.addons.MHW_Model_Editor.api")
        path = os.path.join(out_dir, fname)
        imp = api.import_mod3(path, loadMaterials=False, importShapeKeys=True)
        assert imp["ok"] is True, f"Re-import failed for {fname}: {imp}"
        mesh_obj = next(o for o in bpy.data.objects if o.type == "MESH")
        sk = mesh_obj.data.shape_keys
        if expect_keys is None:
            assert sk is None, f"Expected no shape keys in {fname}"
        else:
            assert [k.name for k in sk.key_blocks] == expect_keys, (fname, [k.name for k in sk.key_blocks])
        print(f"[PASS] Re-imported {fname}: keys={expect_keys}")


def main():
    argv = sys.argv
    argv = argv[argv.index("--") + 1:] if "--" in argv else argv[1:]
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("blender", "cli", "reimport"), required=True)
    parser.add_argument("--out", default=tempfile.gettempdir())
    args = parser.parse_args(argv)
    if args.mode == "blender":
        run_blender_api(args.out)
    elif args.mode == "cli":
        run_cli_tests(args.out)
    else:
        run_reimport(args.out)


if __name__ == "__main__":
    main()
