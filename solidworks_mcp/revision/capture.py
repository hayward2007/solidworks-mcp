"""Read-only structure of a native document: features, dimensions, sketch status, mass, components.

A capture is what makes two versions comparable without opening them again. It takes about 4 ms per
COM read, so it runs against a deadline and marks itself partial instead of running into a client timeout.
"""
from __future__ import annotations

import hashlib
import json
import math
import time

from ..com import call, features, val
from ..verification import DOC_TYPES, _TREE_NOISE, _box, mass_properties

SKETCH_TYPES = ("ProfileFeature", "3DProfileFeature")
SKETCH_STATUS = {1: "unknown", 2: "under", 3: "fully", 4: "over", 5: "no solution", 6: "invalid", 7: "autosolve off"}
DIAMETER, DRIVEN = 6, 1               # swDiameterDimension, swDimensionDriven
_KINDS = {0: "length", 1: "angle", 2: "count"}
_HIDDEN = _TREE_NOISE | {"MateGroup", "RefPlane", "OriginProfileFeature", "AmbientLight", "DirectionLight"}


def walk(doc):
    """Every feature once in tree order, including sketches and mates that sit under another feature."""
    seen = set()

    def visit(feat):
        key = (feat.Name, val(feat, "GetTypeName2"))
        if key not in seen:
            seen.add(key)
            yield feat, key[1]
        sub = val(feat, "GetFirstSubFeature")
        while sub is not None:
            yield from visit(sub)
            sub = val(sub, "GetNextSubFeature")

    for feat in features(doc):
        yield from visit(feat)


def short_name(full_name):
    """'w@base@bracket.Part' -> 'w@base'."""
    return "@".join(str(full_name).split("@")[:2])


def read_dimension(display):
    """{name, value (mm, deg or count), kind, diameter?, driven?} of a display dimension."""
    dim = call(display, "GetDimension2", 0)
    kind = _KINDS.get(int(val(dim, "GetType")), "length")
    value = float(dim.SystemValue)
    value = value * 1000.0 if kind == "length" else math.degrees(value) if kind == "angle" else value
    out = {"name": short_name(dim.FullName), "value": round(value, 5), "kind": kind}
    try:
        if int(display.Type2) == DIAMETER:
            out["diameter"] = True
        if int(dim.DrivenState) == DRIVEN:
            out["driven"] = True
    except Exception:
        pass
    return out


def dimensions_of(feat):
    out, display = [], val(feat, "GetFirstDisplayDimension")
    while display is not None:
        out.append(read_dimension(display))
        display = call(feat, "GetNextDisplayDimension", display)
    return out


def sketch_status(feat):
    """under / fully / over ... of a sketch feature; None when it cannot be read."""
    try:
        return SKETCH_STATUS.get(int(val(val(feat, "GetSpecificFeature2"), "GetConstrainedStatus")), "unknown")
    except Exception:
        return None


def _equations(doc):
    manager = val(doc, "GetEquationMgr")
    return [str(call(manager, "Equation", i)) for i in range(int(val(manager, "GetCount")))] if manager else []


def _properties(doc):
    manager = call(doc.Extension, "CustomPropertyManager", "")
    return {str(n): str(call(manager, "Get", n)) for n in (val(manager, "GetNames") or ())} if manager else {}


def _components(doc):
    out = {}
    for comp in call(doc, "GetComponents", True) or ():
        entry = {"file": str(val(comp, "GetPathName")).replace("\\", "/").rsplit("/", 1)[-1],
                 "configuration": comp.ReferencedConfiguration, "suppressed": bool(val(comp, "IsSuppressed"))}
        transform = val(comp, "Transform2")
        if transform is not None:
            pose = list(transform.ArrayData)[:12]
            entry["pose"] = [round(v, 6) for v in pose[:9]] + [round(v * 1000.0, 3) for v in pose[9:12]]
        out[comp.Name2] = entry
    return out


def capture(doc, deadline=None):
    """Structure of a document; 'partial' lists what the deadline or an API error left out."""
    kind = DOC_TYPES.get(int(val(doc, "GetType")), "other")
    out = {"type": kind, "title": val(doc, "GetTitle"), "features": [], "partial": []}
    default_planes = 0
    for feat, type_name in walk(doc):
        if deadline and time.monotonic() > deadline:
            out["partial"].append("features: time limit")
            break
        if type_name == "RefPlane" and default_planes < 3:
            default_planes += 1
            continue
        if type_name in _HIDDEN and type_name != "RefPlane":
            continue
        entry = {"name": feat.Name, "type": type_name}
        try:
            if val(feat, "IsSuppressed"):
                entry["suppressed"] = True
            dims = dimensions_of(feat)
            if dims:
                entry["dims"] = dims
        except Exception as exc:
            out["partial"].append(f"{entry['name']}: {type(exc).__name__}")
        if type_name in SKETCH_TYPES:
            entry["sketch"] = sketch_status(feat)
        out["features"].append(entry)

    def read(key, function, *kinds):
        if kinds and kind not in kinds:
            return
        if deadline and time.monotonic() > deadline:
            out["partial"].append(f"{key}: time limit")
            return
        try:
            value = function()
            if value not in (None, {}, []):
                out[key] = value
        except Exception as exc:
            out["partial"].append(f"{key}: {type(exc).__name__}")

    read("configuration", lambda: doc.ConfigurationManager.ActiveConfiguration.Name, "part", "assembly")
    read("material", lambda: ((val(doc, "MaterialIdName") or "").split("|") + [""])[1] or None, "part")
    read("equations", lambda: _equations(doc), "part", "assembly")
    read("properties", lambda: _properties(doc))
    read("components", lambda: _components(doc), "assembly")
    read("mass", lambda: mass_properties(val(doc.Extension, "CreateMassProperty")), "part", "assembly")
    read("box_mm", lambda: _box(call(doc, "GetPartBox", True))["size"], "part")
    if not out["partial"]:
        del out["partial"]
    return out


def fingerprint(captured):
    """Content hash that ignores the window title, so an untouched file keeps its fingerprint."""
    content = {k: v for k, v in captured.items() if k != "title"}
    return hashlib.sha256(json.dumps(content, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
