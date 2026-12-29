"""Programmatic Blender API for AI agents and headless scripts.

All functions return plain JSON-serializable dicts/lists so callers do not
need to scrape ANSI console output or mutate scene toolpanel pointers.
"""
import json
import os

import bpy

from .modules.mod3.blender_mod3 import exportMHWMod3File, importMHWMod3File
from .modules.mod3.shape_normals import CACHE, FLAGS, MODE, static_names
from .modules.mrl3.blender_mrl3 import exportMHWMrl3File
from .modules.ctc.blender_ctc import exportMHWCTCFile
from .modules.ccl.blender_ccl import exportMHWCCLFile


DEFAULT_MOD3_EXPORT_OPTIONS = {
    "selectedOnly": False,
    "visibleOnly": False,
    "exportAllLODs": True,
    "autoSolveRepeatedUVs": True,
    "preserveSharpEdges": True,
    "useBlenderMaterialName": False,
    "exportBoundingBoxes": False,
    "invisibleMantlesModFix": True,
    "exportShapeKeys": True,
    "shapeNormalMode": "AUTO",
}

DEFAULT_MOD3_IMPORT_OPTIONS = {
    "clearScene": False,
    "loadMaterials": False,
    "loadMrl3Data": False,
    "loadUnusedTextures": False,
    "loadUnusedProps": False,
    "useBackfaceCulling": False,
    "reloadCachedTextures": False,
    "mrl3Path": "",
    "ArmatureDisplayType": "OCTAHEDRAL",
    "BonesDisplaySize": 5,
    "createCollections": True,
    "importArmatureOnly": False,
    "importAllLODs": False,
    "importBoundingBoxes": False,
    "loadPhysics": False,
    "addNestedCollections": True,
    "importShapeKeys": True,
}


def _resolve_collection(collection):
    if collection is None:
        return None
    if isinstance(collection, str):
        col = bpy.data.collections.get(collection)
        if col is None:
            raise ValueError(f"Collection not found: {collection}")
        return col
    return collection


def _resolve_object(obj):
    if isinstance(obj, str):
        found = bpy.data.objects.get(obj)
        if found is None:
            raise ValueError(f"Object not found: {obj}")
        return found
    return obj


def validate_collection(collection, **options) -> dict:
    """Dry-run MOD3 export validation without writing any file or popping UI."""
    col = _resolve_collection(collection)
    opts = dict(DEFAULT_MOD3_EXPORT_OPTIONS)
    opts.update(options)
    opts["targetCollection"] = col
    report = {}
    exportMHWMod3File("", opts, dry_run=True, report=report)
    return report


def export_mod3(filepath: str, collection, **options) -> dict:
    """Export a collection to MOD3 and return a structured result dict."""
    col = _resolve_collection(collection)
    parent = os.path.dirname(os.path.abspath(filepath))
    if parent:
        os.makedirs(parent, exist_ok=True)
    opts = dict(DEFAULT_MOD3_EXPORT_OPTIONS)
    opts.update(options)
    opts["targetCollection"] = col
    report = {}
    try:
        exportMHWMod3File(filepath, opts, dry_run=False, report=report)
    except (ValueError, OSError, RuntimeError) as err:
        report.update({"ok": False, "filepath": filepath, "exception": str(err)})
    return report


def import_mod3(filepath: str, **options) -> dict:
    """Import a MOD3 file and return a structured result dict."""
    opts = dict(DEFAULT_MOD3_IMPORT_OPTIONS)
    opts.update(options)
    report = {}
    try:
        importMHWMod3File(filepath, opts, report=report)
    except (ValueError, OSError, RuntimeError) as err:
        report.update({"ok": False, "filepath": filepath, "exception": str(err)})
    return report


def get_shape_key_summary(obj) -> dict:
    """Return a JSON-serializable summary of an object's shape keys and MOD3 metadata."""
    target = _resolve_object(obj)
    if target.type != "MESH" or target.data is None or target.data.shape_keys is None:
        return {
            "object": target.name,
            "has_shape_keys": False,
            "relative": None,
            "eval_time": None,
            "normal_mode": None,
            "has_normal_cache": False,
            "static_normals": [],
            "keys": [],
        }
    data = target.data.shape_keys
    statics = sorted(static_names(data))
    static_set = set(statics)
    keys = []
    for index, block in enumerate(data.key_blocks):
        keys.append({
            "index": int(index),
            "name": str(block.name),
            "parent": str(block.relative_key.name) if block.relative_key is not None else None,
            "vertex_group": str(block.vertex_group) if block.vertex_group else "",
            "mute": bool(block.mute),
            "value": float(block.value),
            "min": float(block.slider_min),
            "max": float(block.slider_max),
            "frame": float(block.frame),
            "interpolation": str(block.interpolation),
            "static_normal": str(block.name) in static_set,
        })
    return {
        "object": target.name,
        "has_shape_keys": True,
        "relative": bool(data.use_relative),
        "eval_time": float(data.eval_time),
        "normal_mode": str(data.get(MODE, "STATIC")),
        "has_normal_cache": CACHE in data,
        "static_normals": statics,
        "keys": keys,
    }


def set_static_shape_normals(obj, key_names=(), mode: str = "SET") -> list[str]:
    """Update MHW_StaticNormals metadata on an object without changing active_shape_key_index."""
    target = _resolve_object(obj)
    if target.type != "MESH" or target.data is None or target.data.shape_keys is None:
        raise ValueError(f"Object has no shape keys: {target.name}")
    data = target.data.shape_keys
    valid_names = {block.name for block in list(data.key_blocks)[1:]}
    requested = set(key_names)
    mode_upper = mode.upper()
    current = static_names(data) & valid_names
    if mode_upper == "SET":
        updated = requested & valid_names
    elif mode_upper == "ADD":
        updated = current | (requested & valid_names)
    elif mode_upper == "REMOVE":
        updated = current - requested
    elif mode_upper == "CLEAR":
        updated = set()
    else:
        raise ValueError(f"Unknown mode '{mode}' (expected SET, ADD, REMOVE, or CLEAR)")
    result = sorted(updated)
    data[FLAGS] = json.dumps(result)
    return result


def export_batch(manifest) -> dict:
    """Export multiple MOD3/MRL3/CTC/CCL collections from a list or JSON manifest file."""
    if isinstance(manifest, str):
        with open(manifest, "r", encoding="utf-8") as f:
            raw = json.load(f)
        items = raw["items"] if isinstance(raw, dict) else raw
    else:
        items = list(manifest)

    results = []
    succeeded = 0
    failed = 0
    for entry in items:
        item_type = str(entry.get("type", "")).upper()
        col_name = entry.get("collection")
        filepath = entry.get("filepath")
        opts = dict(entry.get("options") or {})
        res = {"type": item_type, "collection": col_name, "filepath": filepath}
        try:
            col = _resolve_collection(col_name)
            if not filepath:
                raise ValueError("Missing filepath in manifest entry")
            parent = os.path.dirname(os.path.abspath(filepath))
            if parent:
                os.makedirs(parent, exist_ok=True)
            if item_type == "MOD3":
                detail = export_mod3(filepath, col, **opts)
                ok = bool(detail.get("ok"))
                res["report"] = detail
            elif item_type == "MRL3":
                ok = bool(exportMHWMrl3File(filepath, {"targetCollection": col}))
            elif item_type == "CTC":
                ok = bool(exportMHWCTCFile(filepath, {"targetCollection": col, "exportCCL": opts.get("exportCCL", True)}))
            elif item_type == "CCL":
                ok = bool(exportMHWCCLFile(filepath, {"targetCollection": col}))
            else:
                raise ValueError(f"Unsupported export type: {item_type}")
            res["ok"] = ok
        except Exception as err:
            ok = False
            res["ok"] = False
            res["error"] = str(err)
        if ok:
            succeeded += 1
        else:
            failed += 1
        results.append(res)

    return {
        "ok": failed == 0,
        "total": len(items),
        "succeeded": succeeded,
        "failed": failed,
        "results": results,
    }
