"""Thin wrappers around the SolidWorks feature calls with long argument lists.

One place holds every argument list, so the MCP tools, the pre-design builder and scripts cannot drift
apart. Lengths are mm and angles degrees, as in Sketch and in the pre-design spec; the API itself works in
metres and radians. Each function works on the current selection or on the given objects, and returns the
feature or None; the caller checks the geometry.
"""
from __future__ import annotations

import math

from .com import NOCALL, call, default_plane_name, pick, select, val

BLIND, THROUGH_ALL, MID_PLANE = 0, 1, 6                       # swEndConditions_e
FILLET_OPTIONS = 195                                          # propagate + uniform + attach edges + keep features
PLANE_DISTANCE, PLANE_FLIP = 8, 256                           # swRefPlaneReferenceConstraints_e


def _m(length, least=0.1):
    """mm to metres. A length that only makes sense in metres is refused: 10 * mm would be a hundredth of a millimetre."""
    if 0 < abs(length) < least:
        raise ValueError(f"{length:g} mm: lengths are mm here, write 10 and not 10 * mm")
    return length / 1000.0


def last(doc, name=None):
    feat = call(doc, "FeatureByPositionReverse", 0)
    if feat is not None and name:
        feat.Name = name
    return feat


def extrude(doc, depth, reverse=False, end=BLIND, merge=True):
    """Boss from the selected sketch (FeatureExtrusion3, 23 arguments)."""
    return call(doc.FeatureManager, "FeatureExtrusion3", True, False, bool(reverse), end, 0, _m(depth), 0.0,
                False, False, False, False, 0.0, 0.0, False, False, False, False, bool(merge), True, True, 0, 0.0, False)


def cut(doc, depth, reverse=False, end=BLIND):
    """Cut from the selected sketch (FeatureCut4, 27 arguments). reverse flips the direction, never the side to cut."""
    return call(doc.FeatureManager, "FeatureCut4", True, False, bool(reverse), end, 0, _m(depth) or 0.01, 0.01,
                False, False, False, False, 0.0, 0.0, False, False, False, False,
                False, True, True, False, False, False, 0, 0.0, False, False)


def revolve(doc, angle=360.0, is_cut=False, reverse=False):
    """Revolve the selected profile sketch about its centreline (FeatureRevolve2, 20 arguments)."""
    return call(doc.FeatureManager, "FeatureRevolve2", True, True, False, bool(is_cut), bool(reverse), False, 0, 0,
                math.radians(angle), 0.0, False, False, 0.0, 0.0, 0, 0.0, 0.0, True, True, True)


def fillet(doc, radius):
    """Constant-radius fillet on the selected edges (FeatureFillet3, 14 arguments; the arrays are empty)."""
    r = _m(radius, 0.05)
    return call(doc.FeatureManager, "FeatureFillet3", FILLET_OPTIONS, r, r, 0.0, 0, 0, 0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)


def chamfer(doc, distance, angle=45.0):
    """Distance-angle chamfer on the selected edges (InsertFeatureChamfer, 8 arguments; 4 = tangent propagation)."""
    return call(doc.FeatureManager, "InsertFeatureChamfer", 4, 1, _m(distance, 0.05), math.radians(angle), 0.0, 0.0, 0.0, 0.0)


def shell(doc, thickness, outward=False):
    """Shell with the selected faces open; the call itself returns nothing."""
    before = last(doc)
    call(doc, "InsertFeatureShell", _m(thickness), bool(outward))
    after = last(doc)
    return None if after is None or (before is not None and after.Name == before.Name) else after


def offset_plane(doc, base, distance, name):
    """Reference plane parallel to a default plane ("front", "top", "right"), signed distance along its normal."""
    call(doc, "ClearSelection2", True)
    if not select(doc, default_plane_name(doc, base), "PLANE"):
        raise RuntimeError(f"cannot select the {base} plane")
    feat = call(doc.FeatureManager, "InsertRefPlane", PLANE_DISTANCE + (PLANE_FLIP if distance < 0 else 0), _m(abs(distance)), 0, 0.0, 0, 0.0)
    feat = last(doc) if feat is None or not hasattr(feat, "Name") else feat
    if feat is None or val(feat, "GetTypeName2") != "RefPlane":
        raise RuntimeError(f"cannot create a plane {distance:g} mm from the {base} plane")
    feat.Name = name
    return feat


def axis(doc, direction, name=None):
    """Reference axis along model X, Y or Z through the origin (intersection of two default planes)."""
    name = name or f"{direction} axis"
    from .com import feature
    found = feature(doc, name)
    if found is not None:
        return found
    planes = {"X": ("front", "top"), "Y": ("front", "right"), "Z": ("top", "right")}[direction]
    call(doc, "ClearSelection2", True)
    for i, plane in enumerate(planes):
        select(doc, default_plane_name(doc, plane), "PLANE", append=bool(i))
    call(doc, "InsertAxis2", True)
    return last(doc, name)


def _marked(doc, reference, reference_mark, feats, feature_mark):
    call(doc, "ClearSelection2", True)
    if not pick(reference, False, reference_mark) or not all(pick(f, True, feature_mark) for f in feats):
        raise RuntimeError("cannot select the features to repeat")


def circular_pattern(doc, about, feats, count, geometry=False):
    """Equal spacing over 360 degrees (FeatureCircularPattern5, 14 arguments). geometry: copy the faces instead of solving
    the feature again for every position, which is what many equal teeth need."""
    _marked(doc, about, 1, feats, 4)
    return call(doc.FeatureManager, "FeatureCircularPattern5", int(count), 2 * math.pi, False, "NULL", bool(geometry), True,
                False, False, False, False, 1, 0.0, "NULL", False)


def linear_pattern(doc, along, feats, count, spacing, reverse=False):
    """One direction (FeatureLinearPattern5, 22 arguments)."""
    _marked(doc, along, 1, feats, 4)
    return call(doc.FeatureManager, "FeatureLinearPattern5", int(count), _m(spacing), 1, _m(spacing), bool(reverse), False, "NULL", "NULL",
                False, False, False, False, False, False, False, False, False, False, 0.0, 0.0, False, False)


def mirror(doc, plane, feats):
    """Mirror features about a default plane (InsertMirrorFeature2, 5 arguments)."""
    call(doc, "ClearSelection2", True)
    if not select(doc, default_plane_name(doc, plane), "PLANE", mark=2) or not all(pick(f, True, 1) for f in feats):
        raise RuntimeError("cannot select the features to mirror")
    return call(doc.FeatureManager, "InsertMirrorFeature2", False, False, False, False, 0)


def delete(doc, feat, with_sketch=False):
    call(doc, "ClearSelection2", True)
    if pick(feat):
        call(doc.Extension, "DeleteSelection2", 2 if with_sketch else 0)      # 2 = absorbed features


def solid_bodies(doc):
    return list(call(doc, "GetBodies2", 0, True) or ())


def _nearest(entities, points, tolerance):
    """For each point the entity that contains it (or None).

    One closest-point call costs about 4 ms, so entities are skipped when an earlier answer proves that
    they are too far away: the distance to a body cannot change by more than the point moved.
    """
    known, out = [[] for _ in entities], []
    for point in points:
        best, distance = None, tolerance
        for i, entity in enumerate(entities):
            if any(d - math.dist(point, p) > tolerance for p, d in known[i]):
                continue
            near = call(entity, "GetClosestPointOn", *point)
            d = math.dist(tuple(near)[:3], point) if near else math.inf
            if d < math.inf:
                known[i].append((point, d))
            if d <= distance:
                best, distance = entity, d
                if d < 1e-7:
                    break
        out.append(best)
    return out


def select_edges(doc, middles_mm, tolerance_mm=0.01):
    """Select the edges that contain the given points (mm). Returns how many were found.

    The comparison uses the model geometry, not the screen, so hidden edges work and the view does not matter.
    """
    edges = [edge for body in solid_bodies(doc) for edge in (val(body, "GetEdges") or ())]
    hits = _nearest(edges, [tuple(c / 1000.0 for c in p) for p in middles_mm], tolerance_mm / 1000.0)
    call(doc, "ClearSelection2", True)
    return sum(1 for edge in hits if edge is not None and pick(edge, True, 1, doc))


def select_face(doc, point_mm, tolerance_mm=0.01):
    """Select the face that contains a point (mm); False when no face is close enough."""
    faces = [face for body in solid_bodies(doc) for face in (val(body, "GetFaces") or ())]
    hit = _nearest(faces, [tuple(c / 1000.0 for c in point_mm)], tolerance_mm / 1000.0)[0]
    call(doc, "ClearSelection2", True)
    return hit is not None and pick(hit, False, 1, doc)


__all__ = ["BLIND", "THROUGH_ALL", "MID_PLANE", "NOCALL", "last", "extrude", "cut", "revolve", "fillet", "chamfer", "shell",
           "offset_plane", "axis", "circular_pattern", "linear_pattern", "mirror", "delete", "solid_bodies", "select_edges", "select_face"]
