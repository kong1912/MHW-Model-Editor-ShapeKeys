#!/usr/bin/env python3
"""Standalone (no-Blender) CLI for inspecting, diffing, and patching MHW MOD3 / MHWKEYS files."""
import argparse
import os
import sys
import json
import tempfile
import zlib
from types import SimpleNamespace

import numpy as np

REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
REPO_PARENT = os.path.dirname(REPO_ROOT)
PKG_NAME = os.path.basename(REPO_ROOT)

if REPO_PARENT not in sys.path:
    sys.path.insert(0, REPO_PARENT)

# Import submodules through the top-level package (which lazy-imports Blender registration).
import importlib

file_mod3 = importlib.import_module(f"{PKG_NAME}.addons.MHW_Model_Editor.modules.mod3.file_mod3")
shape_codec = importlib.import_module(f"{PKG_NAME}.addons.MHW_Model_Editor.modules.mod3.shape_codec")


def _read_raw_mhwkeys_header(raw_bytes, remap_offset):
    if not remap_offset:
        return {"present": False, "version": 0, "payload_bytes": 0, "crc32_valid": None}
    start = remap_offset + 24
    if start >= len(raw_bytes):
        return {"present": False, "version": 0, "payload_bytes": 0, "crc32_valid": None}
    magic = raw_bytes[start : start + len(shape_codec.MAGIC)]
    if magic != shape_codec.MAGIC:
        return {"present": False, "version": 0, "payload_bytes": 0, "crc32_valid": None}
    hdr_start = start + len(shape_codec.MAGIC)
    hdr_end = hdr_start + shape_codec.HEADER.size
    version, size, checksum = shape_codec.HEADER.unpack(raw_bytes[hdr_start:hdr_end])
    payload = raw_bytes[hdr_end : hdr_end + size]
    return {
        "present": True,
        "version": int(version),
        "payload_bytes": int(size),
        "crc32_stored": int(checksum),
        "crc32_valid": (len(payload) == size) and ((zlib.crc32(payload) & 0xFFFFFFFF) == (checksum & 0xFFFFFFFF)),
    }


def _load_mod3_and_records(path):
    import contextlib

    with open(path, "rb") as f:
        raw = f.read()
    with contextlib.redirect_stdout(sys.stderr):
        mod3 = file_mod3.readMod3File(
            path,
            {"importShapeKeys": True, "importArmatureOnly": False, "importAllLODs": True, "importBoundingBoxes": False},
        )
    hdr = mod3.fileHeader
    mhwkeys_hdr = _read_raw_mhwkeys_header(raw, hdr.vertexRemapOffset)

    # Also read raw records keyed by exact on-disk header ordinal (0..meshCount-1).
    records = {}
    mesh_infos = []
    vertex_counts = []
    if hdr.meshCount and hdr.meshOffset:
        import io

        bio = io.BytesIO(raw)
        for ordinal in range(hdr.meshCount):
            bio.seek(hdr.meshOffset + ordinal * 80)
            m = file_mod3.Mesh()
            m.read(bio)
            info = m.meshInfo
            vertex_counts.append(info.vertexCount)
            mat_name = (
                mod3.materialNameList[info.materialID]
                if 0 <= info.materialID < len(mod3.materialNameList)
                else None
            )
            mesh_infos.append({
                "ordinal": int(ordinal),
                "lod": int(info.lod),
                "group_id": int(info.groupID),
                "vertex_count": int(info.vertexCount),
                "face_count": int(info.faceCount // 3),
                "material_id": int(info.materialID),
                "material_name": mat_name,
            })
        if mhwkeys_hdr["present"] and hdr.vertexRemapOffset:
            bio.seek(0)
            records = shape_codec.read_block(bio, hdr.vertexRemapOffset + 24, vertex_counts)
    return raw, mod3, mesh_infos, mhwkeys_hdr, records


def _summarize_records(records):
    meshes = []
    for ordinal in sorted(records.keys()):
        sk = records[ordinal]
        keys_out = []
        for k in sk["keys"]:
            rows = k["rows"]
            n_delta = int(len(rows))
            max_delta = float(np.abs(rows["delta"]).max()) if n_delta else 0.0
            normals = k.get("normals")
            n_norm = int(len(normals)) if normals is not None else 0
            keys_out.append({
                "name": str(k["name"]),
                "parent": int(k["parent"]),
                "mask": int(k["mask"]),
                "mute": bool(k["mute"]),
                "static": bool(k.get("static", False)),
                "delta_rows": n_delta,
                "normal_rows": n_norm,
                "max_delta": round(max_delta, 6),
            })
        meshes.append({
            "ordinal": int(ordinal),
            "vertices": int(sk["vertices"]),
            "normal_mode": int(sk.get("normal_mode", 0)),
            "relative": bool(sk.get("relative", True)),
            "key_count": len(keys_out),
            "keys": keys_out,
        })
    return meshes


def _inspect_path(path):
    raw, mod3, mesh_infos, mhwkeys_hdr, records = _load_mod3_and_records(path)
    hdr = mod3.fileHeader
    mhwkeys = dict(mhwkeys_hdr)
    mhwkeys["meshes"] = _summarize_records(records)
    return {
        "filepath": os.path.abspath(path),
        "file_size": len(raw),
        "header": {
            "version": int(hdr.version),
            "mesh_count": int(hdr.meshCount),
            "valid_mesh_count": int(mod3.validMeshCount),
            "vertex_count": int(hdr.vertexCount),
            "face_count": int(hdr.faceCount // 3),
            "bone_count": int(hdr.boneCount),
            "material_count": int(hdr.materialCount),
        },
        "materials": list(mod3.materialNameList),
        "meshes": mesh_infos,
        "mhwkeys": mhwkeys,
    }


def _write_patched_mod3(out_path, prefix, mesh_count, records):
    out_dir = os.path.dirname(os.path.abspath(out_path))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=out_dir, prefix=".mhw-cli-", suffix=".tmp", delete=False) as f:
            temporary = f.name
            f.write(prefix)
            if records:
                # Preserve exact on-disk mesh header ordinals 0..mesh_count-1.
                stubs = [SimpleNamespace(shapeKeys=records.get(i)) for i in range(mesh_count)]
                shape_codec.write_block(f, {"ALL": stubs})
        os.replace(temporary, out_path)
    finally:
        if temporary and os.path.exists(temporary):
            os.remove(temporary)


def _get_prefix_and_validate(raw, mod3):
    remap = mod3.fileHeader.vertexRemapOffset
    if not remap or remap + 24 > len(raw):
        raise ValueError("MOD3 file has no valid vertexRemapOffset header for MHWKEYS patching")
    return raw[: remap + 24]


def _emit(data, as_json):
    if as_json:
        print(json.dumps(data, indent=2, ensure_ascii=False))
    else:
        print(json.dumps(data, indent=2, ensure_ascii=False))


def cmd_inspect(args):
    data = _inspect_path(args.file)
    if args.json:
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0
    h = data["header"]
    mk = data["mhwkeys"]
    print(f"File: {data['filepath']} ({data['file_size']} bytes)")
    print(
        f"MOD3 v{h['version']}: {h['mesh_count']} mesh(es) ({h['valid_mesh_count']} valid), "
        f"{h['vertex_count']} verts, {h['face_count']} tris, {h['bone_count']} bones, {h['material_count']} mats"
    )
    if mk["present"]:
        print(f"MHWKEYS v{mk['version']}: {mk['payload_bytes']} bytes, crc32_valid={mk['crc32_valid']}")
        for m in mk["meshes"]:
            names = [k["name"] for k in m["keys"]]
            print(f"  mesh[{m['ordinal']}]: mode={m['normal_mode']}, keys={names}")
    else:
        print("MHWKEYS: none")
    return 0


def cmd_diff(args):
    a = _inspect_path(args.file_a)
    b = _inspect_path(args.file_b)
    mat_a = set(a["materials"])
    mat_b = set(b["materials"])
    mk_a = {m["ordinal"]: m for m in a["mhwkeys"]["meshes"]}
    mk_b = {m["ordinal"]: m for m in b["mhwkeys"]["meshes"]}
    all_ords = sorted(set(mk_a) | set(mk_b))
    sk_diffs = []
    for ord_i in all_ords:
        ma = mk_a.get(ord_i)
        mb = mk_b.get(ord_i)
        if ma is None or mb is None:
            sk_diffs.append({"ordinal": ord_i, "status": "added" if ma is None else "removed"})
            continue
        ka = {k["name"]: k for k in ma["keys"]}
        kb = {k["name"]: k for k in mb["keys"]}
        changed = []
        for name in sorted(set(ka) & set(kb)):
            if ka[name] != kb[name]:
                changed.append({
                    "key": name,
                    "delta_rows_a": ka[name]["delta_rows"],
                    "delta_rows_b": kb[name]["delta_rows"],
                    "normal_rows_a": ka[name]["normal_rows"],
                    "normal_rows_b": kb[name]["normal_rows"],
                    "max_delta_a": ka[name]["max_delta"],
                    "max_delta_b": kb[name]["max_delta"],
                })
        added = sorted(set(kb) - set(ka))
        removed = sorted(set(ka) - set(kb))
        if ma["normal_mode"] != mb["normal_mode"] or added or removed or changed:
            sk_diffs.append({
                "ordinal": ord_i,
                "normal_mode_a": ma["normal_mode"],
                "normal_mode_b": mb["normal_mode"],
                "keys_added": added,
                "keys_removed": removed,
                "keys_changed": changed,
            })
    result = {
        "file_a": a["filepath"],
        "file_b": b["filepath"],
        "header_diff": {
            k: {"a": a["header"][k], "b": b["header"][k]}
            for k in a["header"]
            if a["header"][k] != b["header"][k]
        },
        "materials": {
            "added": sorted(mat_b - mat_a),
            "removed": sorted(mat_a - mat_b),
            "order_changed": a["materials"] != b["materials"],
        },
        "mhwkeys": {
            "version_a": a["mhwkeys"]["version"],
            "version_b": b["mhwkeys"]["version"],
            "meshes": sk_diffs,
        },
    }
    _emit(result, args.json)
    return 0


def cmd_sk_strip(args):
    raw, mod3, _, mhwkeys_hdr, _ = _load_mod3_and_records(args.input)
    prefix = _get_prefix_and_validate(raw, mod3)
    _write_patched_mod3(args.output, prefix, mod3.fileHeader.meshCount, {})
    _emit({
        "ok": True,
        "op": "strip",
        "input": os.path.abspath(args.input),
        "output": os.path.abspath(args.output),
        "removed_mhwkeys": bool(mhwkeys_hdr["present"]),
    }, args.json)
    return 0


def cmd_sk_downgrade_v1(args):
    raw, mod3, _, mhwkeys_hdr, records = _load_mod3_and_records(args.input)
    if not mhwkeys_hdr["present"]:
        raise ValueError("Input MOD3 has no MHWKEYS block")
    prefix = _get_prefix_and_validate(raw, mod3)
    patched = {}
    for ordinal, sk in records.items():
        new_keys = []
        for k in sk["keys"]:
            nk = dict(k)
            nk.pop("static", None)
            nk.pop("normals", None)
            new_keys.append(nk)
        patched[ordinal] = {
            "normal_mode": 0,
            "vertices": sk["vertices"],
            "relative": sk["relative"],
            "time": sk["time"],
            "keys": new_keys,
            "masks": sk["masks"],
        }
    _write_patched_mod3(args.output, prefix, mod3.fileHeader.meshCount, patched)
    _emit({
        "ok": True,
        "op": "downgrade-v1",
        "input": os.path.abspath(args.input),
        "output": os.path.abspath(args.output),
        "version_from": mhwkeys_hdr["version"],
        "version_to": 1,
    }, args.json)
    return 0


def cmd_sk_rename(args):
    mapping = {}
    for item in args.map:
        if "=" not in item:
            raise ValueError(f"Invalid --map '{item}' (expected OLD=NEW)")
        old, new = item.split("=", 1)
        if not new or "\0" in new or len(new.encode("utf-8")) > 63:
            raise ValueError(f"Invalid target key name '{new}' (must be 1..63 UTF-8 bytes)")
        mapping[old] = new

    raw, mod3, _, mhwkeys_hdr, records = _load_mod3_and_records(args.input)
    if not mhwkeys_hdr["present"]:
        raise ValueError("Input MOD3 has no MHWKEYS block")
    prefix = _get_prefix_and_validate(raw, mod3)
    renamed_count = 0
    for ordinal, sk in records.items():
        seen = set()
        for k in sk["keys"]:
            if k["name"] in mapping:
                k["name"] = mapping[k["name"]]
                renamed_count += 1
            if k["name"] in seen:
                raise ValueError(f"Duplicate shape key name '{k['name']}' on mesh ordinal {ordinal}")
            seen.add(k["name"])
    _write_patched_mod3(args.output, prefix, mod3.fileHeader.meshCount, records)
    _emit({
        "ok": True,
        "op": "rename",
        "input": os.path.abspath(args.input),
        "output": os.path.abspath(args.output),
        "renamed_occurrences": renamed_count,
    }, args.json)
    return 0


def cmd_sk_scale(args):
    factor = float(args.factor)
    if not np.isfinite(factor):
        raise ValueError("Scale factor must be finite")
    raw, mod3, _, mhwkeys_hdr, records = _load_mod3_and_records(args.input)
    if not mhwkeys_hdr["present"]:
        raise ValueError("Input MOD3 has no MHWKEYS block")
    prefix = _get_prefix_and_validate(raw, mod3)
    scaled_keys = 0
    for ordinal, sk in records.items():
        for idx, k in enumerate(sk["keys"]):
            if idx == 0:
                continue
            if not args.all and k["name"] != args.key:
                continue
            rows = k["rows"]
            if len(rows):
                new_delta = (rows["delta"].astype(np.float64) * factor).astype(np.float32)
                if not np.isfinite(new_delta).all():
                    raise ValueError(f"Non-finite delta after scaling key '{k['name']}' on mesh {ordinal}")
                keep = np.any(new_delta != 0, axis=1)
                out_rows = np.empty(int(np.count_nonzero(keep)), dtype=shape_codec.ROW)
                out_rows["index"] = rows["index"][keep]
                out_rows["delta"] = new_delta[keep]
                k["rows"] = out_rows
            scaled_keys += 1
    _write_patched_mod3(args.output, prefix, mod3.fileHeader.meshCount, records)
    _emit({
        "ok": True,
        "op": "scale",
        "input": os.path.abspath(args.input),
        "output": os.path.abspath(args.output),
        "factor": factor,
        "scaled_keys": scaled_keys,
    }, args.json)
    return 0


def build_parser():
    parser = argparse.ArgumentParser(description="Standalone MHW MOD3 / MHWKEYS CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_ins = sub.add_parser("inspect", help="Inspect a MOD3 file and its MHWKEYS block")
    p_ins.add_argument("file")
    p_ins.add_argument("--json", action="store_true")
    p_ins.set_defaults(func=cmd_inspect)

    p_diff = sub.add_parser("diff", help="Diff two MOD3 files")
    p_diff.add_argument("file_a")
    p_diff.add_argument("file_b")
    p_diff.add_argument("--json", action="store_true")
    p_diff.set_defaults(func=cmd_diff)

    p_sk = sub.add_parser("shapekeys", help="Binary MHWKEYS operations")
    sk_sub = p_sk.add_subparsers(dest="sk_command", required=True)

    p_strip = sk_sub.add_parser("strip", help="Remove MHWKEYS block")
    p_strip.add_argument("input")
    p_strip.add_argument("output")
    p_strip.add_argument("--json", action="store_true")
    p_strip.set_defaults(func=cmd_sk_strip)

    p_down = sk_sub.add_parser("downgrade-v1", help="Convert MHWKEYS v2 to static v1")
    p_down.add_argument("input")
    p_down.add_argument("output")
    p_down.add_argument("--json", action="store_true")
    p_down.set_defaults(func=cmd_sk_downgrade_v1)

    p_ren = sk_sub.add_parser("rename", help="Rename shape keys inside MHWKEYS")
    p_ren.add_argument("input")
    p_ren.add_argument("output")
    p_ren.add_argument("--map", action="append", required=True, help="OLD=NEW")
    p_ren.add_argument("--json", action="store_true")
    p_ren.set_defaults(func=cmd_sk_rename)

    p_scl = sk_sub.add_parser("scale", help="Scale shape key deltas inside MHWKEYS")
    p_scl.add_argument("input")
    p_scl.add_argument("output")
    grp = p_scl.add_mutually_exclusive_group(required=True)
    grp.add_argument("--key")
    grp.add_argument("--all", action="store_true")
    p_scl.add_argument("--factor", type=float, required=True)
    p_scl.add_argument("--json", action="store_true")
    p_scl.set_defaults(func=cmd_sk_scale)

    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except Exception as err:
        print(json.dumps({"ok": False, "error": str(err)}, indent=2), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
