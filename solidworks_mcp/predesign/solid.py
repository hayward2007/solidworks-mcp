"""Exact solid of a spec in Python with the Open CASCADE kernel (package cadquery-ocp-novtk, about 48 MB).

Only the kernel is used, not CadQuery, so nothing heavy such as VTK is installed. The solid is a true
B-rep: volumes agree with SolidWorks to rounding, fillets are real, and STEP opens in any CAD program.
"""
from __future__ import annotations

import importlib.util
import math
from dataclasses import dataclass

from .spec import AXES, PLANES, SpecError

INSTALL = "pip install cadquery-ocp-novtk"
TOL = 1e-6


def available():
    return importlib.util.find_spec("OCP") is not None


def _static(cls, name):
    """OCP 7.x names static methods Edge_s, 8.x mostly Edge."""
    return getattr(cls, name + "_s", None) or getattr(cls, name)


def shape_list(shapes):
    """Kernel list of shapes; the class moved between OCP 7.x and 8.x."""
    try:
        from OCP.collections import List_TopoDS_Shape as Shapes
    except ImportError:
        from OCP.TopTools import TopTools_ListOfShape as Shapes
    out = Shapes()
    for shape in shapes:
        out.Append(shape)
    return out


@dataclass
class EdgeInfo:
    """An edge of the model with what a selector or another CAD program needs to find it."""
    shape: object
    kind: str                         # line, circle, other
    start: tuple
    end: tuple
    middle: tuple
    length: float
    direction: tuple = ()
    diameter: float = 0.0
    centre: tuple = ()


@dataclass
class Built:
    shape: object
    tools: dict                       # feature id -> tool solid (what it adds or removes)
    edges: dict                       # fillet / chamfer id -> [EdgeInfo] it was applied to
    faces: dict                       # shell id -> a point on the opened face
    steps: list                       # [{id, volume_mm3, center_mm}] after each feature: the native build checks against it


# ----------------------------------------------------------------------------------------
# small kernel helpers
# ----------------------------------------------------------------------------------------
def to3d(plane, u, v, w):
    out = [0.0, 0.0, 0.0]
    a, b, c = PLANES[plane]
    out[a], out[b], out[c] = u, v, w
    return tuple(out)


def _pnt(p):
    from OCP.gp import gp_Pnt
    return gp_Pnt(*[float(c) for c in p])


def _vec(p):
    from OCP.gp import gp_Vec
    return gp_Vec(*[float(c) for c in p])


def _dir(p):
    from OCP.gp import gp_Dir
    return gp_Dir(*[float(c) for c in p])


def _unit(axis, sign=1.0):
    out = [0.0, 0.0, 0.0]
    out[AXES[axis] if isinstance(axis, str) else axis] = sign
    return tuple(out)


def _wire(edges):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeWire
    maker = BRepBuilderAPI_MakeWire()
    for edge in edges:
        maker.Add(edge)
    if not maker.IsDone():
        raise SpecError("the outline is not closed")
    return maker.Wire()


def _line(a, b):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
    return BRepBuilderAPI_MakeEdge(_pnt(a), _pnt(b)).Edge()


def _circle(centre, normal, radius):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
    from OCP.gp import gp_Ax2, gp_Circ
    return BRepBuilderAPI_MakeEdge(gp_Circ(gp_Ax2(_pnt(centre), _dir(normal)), float(radius))).Edge()


def _arc(a, mid, b):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
    from OCP.GC import GC_MakeArcOfCircle
    return BRepBuilderAPI_MakeEdge(GC_MakeArcOfCircle(_pnt(a), _pnt(mid), _pnt(b)).Value()).Edge()


def _spline(points):
    """Cubic spline through the points (natural ends), as SolidWorks draws it."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
    from OCP.GeomAPI import GeomAPI_Interpolate
    try:
        from OCP.collections import HArray1_gp_Pnt as Points
    except ImportError:
        from OCP.TColgp import TColgp_HArray1OfPnt as Points
    row = Points(1, len(points))
    for i, p in enumerate(points, 1):
        row.SetValue(i, _pnt(p))
    curve = GeomAPI_Interpolate(row, False, 1e-9)
    curve.Perform()
    return BRepBuilderAPI_MakeEdge(curve.Curve()).Edge()


def _explore(shape, what):
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS
    kind, cast = {"edge": (TopAbs_EDGE, "Edge"), "face": (TopAbs_FACE, "Face"), "solid": (TopAbs_SOLID, "Solid")}[what]
    explorer, seen, out = TopExp_Explorer(shape, kind), [], []
    while explorer.More():
        item = _static(TopoDS, cast)(explorer.Current())
        if not any(item.IsSame(s) for s in seen):
            seen.append(item)
            out.append(item)
        explorer.Next()
    return out


def solids(shape):
    return _explore(shape, "solid")


def _integral(shape):
    """Volume integral of a solid. The plain one is exact for flat and round faces but 0.1 % off for faces between tooth
    flanks, so shapes with free curves take the adaptive one (seconds for a ring gear: the last result is kept)."""
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    if _last and shape.IsEqual(_last[0]):
        return _last[1]
    props = GProp_GProps()
    if any(edge_info(e).kind == "other" for e in _explore(shape, "edge")):
        _static(BRepGProp, "VolumePropertiesGK")(shape, props, 1e-5, False, True, True, False, False)
        _last[:] = [shape, props]
    else:
        _static(BRepGProp, "VolumeProperties")(shape, props)
    return props


_last = []                                                       # [shape, its integral]


def volume(shape):
    return _integral(shape).Mass()


def properties(shape):
    """Volume (mm3), area (mm2) and centre of volume (mm)."""
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    solid, skin = _integral(shape), GProp_GProps()
    _static(BRepGProp, "SurfaceProperties")(shape, skin)
    c = solid.CentreOfMass()
    return {"volume_mm3": solid.Mass(), "area_mm2": skin.Mass(), "center_mm": [c.X(), c.Y(), c.Z()]}


def box(shape):
    """Tight bounding box: (min, max)."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    bounds = Bnd_Box()
    _static(BRepBndLib, "AddOptimal")(shape, bounds, False, False)
    low, high = bounds.CornerMin(), bounds.CornerMax()
    return (low.X(), low.Y(), low.Z()), (high.X(), high.Y(), high.Z())


def _boolean(kind, a, b):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
    op = {"fuse": BRepAlgoAPI_Fuse, "cut": BRepAlgoAPI_Cut, "common": BRepAlgoAPI_Common}[kind](a, b)
    op.Build()
    if not op.IsDone():
        raise SpecError(f"{kind} failed in the geometry kernel")
    if kind == "fuse":
        op.SimplifyResult()                                   # merge coplanar faces like a CAD feature does
    return op.Shape()


def _moved(shape, transform):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    return BRepBuilderAPI_Transform(shape, transform, True).Shape()


# ----------------------------------------------------------------------------------------
# sketches -> faces
# ----------------------------------------------------------------------------------------
def placements(shape):
    """Centres (u, v) of a shape after its grid or polar repetition."""
    u0, v0 = shape["at"][0].value, shape["at"][1].value
    if "grid" in shape:
        du, dv = (q.value / 2 for q in shape["grid"])
        return [(u0 + a * du, v0 + b * dv) for b in (-1, 1) for a in (-1, 1)]
    if "polar" in shape:
        count, circle, start = (q.value for q in shape["polar"])
        return [(u0 + circle / 2 * math.cos(math.radians(start + 360.0 * i / count)),
                 v0 + circle / 2 * math.sin(math.radians(start + 360.0 * i / count))) for i in range(int(count))]
    return [(u0, v0)]


def _outlines(shape, plane, w):
    """[(wire, sample polygon in u, v)] of one shape."""
    out = []
    P = lambda u, v: to3d(plane, u, v, w)
    normal = _unit(PLANES[plane][2])
    if shape["kind"] == "poly":
        u0, v0 = shape["at"][0].value, shape["at"][1].value
        pts = [(u0 + p[0].value, v0 + p[1].value) for p in shape["points"]]
        out.append((_wire([_line(P(*a), P(*b)) for a, b in zip(pts, pts[1:] + pts[:1])]), pts))
        return out
    for u, v in placements(shape):
        if shape["kind"] == "rect":
            hw, hh = (q.value / 2 for q in shape["size"])
            pts = [(u - hw, v - hh), (u + hw, v - hh), (u + hw, v + hh), (u - hw, v + hh)]
            wire = _wire([_line(P(*a), P(*b)) for a, b in zip(pts, pts[1:] + pts[:1])])
        elif shape["kind"] == "circle":
            r = shape["d"].value / 2
            pts = [(u + r * math.cos(2 * math.pi * i / 48), v + r * math.sin(2 * math.pi * i / 48)) for i in range(48)]
            wire = _wire([_circle(P(u, v), normal, r)])
        else:
            half, r = shape["size"][0].value / 2, shape["size"][1].value / 2
            c, s = (1.0, 0.0) if shape["angle"] == 0 else (0.0, 1.0)
            at = lambda along, across: (u + along * c - across * s, v + along * s + across * c)
            a, b, d, e = at(-half, -r), at(half, -r), at(half, r), at(-half, r)
            wire = _wire([_line(P(*a), P(*b)), _arc(P(*b), P(*at(half + r, 0)), P(*d)), _line(P(*d), P(*e)),
                          _arc(P(*e), P(*at(-half - r, 0)), P(*a))])
            arc = lambda cx, t0: [at(cx + r * math.cos(t0 + math.pi * i / 12), r * math.sin(t0 + math.pi * i / 12)) for i in range(13)]
            pts = arc(half, -math.pi / 2) + arc(-half, math.pi / 2)
        out.append((wire, pts))
    return out


def _inside(point, polygon):
    x, y, hit = point[0], point[1], False
    for (x0, y0), (x1, y1) in zip(polygon, polygon[1:] + polygon[:1]):
        if (y0 > y) != (y1 > y) and x < (x1 - x0) * (y - y0) / (y1 - y0) + x0:
            hit = not hit
    return hit


def _cross(a, b, c, d):
    side = lambda p, q, r: (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    return side(a, b, c) * side(a, b, d) < -1e-9 and side(c, d, a) * side(c, d, b) < -1e-9


def faces_of(shapes, plane, w, label):
    """Planar faces of the shapes of a sketch."""
    return faces_from_loops([item for shape in shapes for item in _outlines(shape, plane, w)], plane, w, label)


def faces_from_loops(loops, plane, w, label):
    """Faces of closed loops [(wire, sample polygon)]. A loop inside another one is a hole, as in SolidWorks;
    crossing loops are refused."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.gp import gp_Pln
    for i, (_, a) in enumerate(loops):
        for _, b in loops[i + 1:]:
            if any(_cross(p, q, r, s) for p, q in zip(a, a[1:] + a[:1]) for r, s in zip(b, b[1:] + b[:1])):
                raise SpecError(f"{label}: two outlines cross each other; use separate features")
    inside = [[j for j, (_, outer) in enumerate(loops) if j != i and _inside(pts[0], outer)] for i, (_, pts) in enumerate(loops)]
    normal, out = _unit(PLANES[plane][2]), []
    for i, (wire, _) in enumerate(loops):
        if len(inside[i]) % 2:
            continue
        maker = BRepBuilderAPI_MakeFace(gp_Pln(_pnt(to3d(plane, 0, 0, w)), _dir(normal)), wire, True)
        for j, (hole, _) in enumerate(loops):
            if i in inside[j] and len(inside[j]) == len(inside[i]) + 1:
                maker.Add(_reversed_to(hole))
        if not maker.IsDone():
            raise SpecError(f"{label}: the outline does not make a face")
        from OCP.ShapeFix import ShapeFix_Face
        fix = ShapeFix_Face(maker.Face())
        fix.FixOrientation()
        out.append(fix.Face())
    return out


def _reversed_to(wire):
    from OCP.TopoDS import TopoDS
    return _static(TopoDS, "Wire")(wire.Reversed())


# ----------------------------------------------------------------------------------------
# features
# ----------------------------------------------------------------------------------------
def _prism(face, vector):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    return BRepPrimAPI_MakePrism(face, _vec(vector)).Shape()


def _join(shapes):
    out = shapes[0]
    for shape in shapes[1:]:
        out = _boolean("fuse", out, shape)
    return out


def _extrusion(feature, body):
    data, normal = feature.data, PLANES[feature.plane][2]
    start = feature.offset.value
    if data["through"]:
        low, high = box(body)
        start, length = low[normal] - 1.0, high[normal] - low[normal] + 2.0
        sign = 1
        if feature.data["dir"] < 0:                          # from the sketch plane through everything on that side
            length = max(feature.offset.value - start, 0.0) + 0.0
            if length <= TOL:
                raise SpecError(f"{feature.id}: nothing to cut on that side of the sketch plane")
            start, sign = feature.offset.value, -1
        elif feature.data["dir"] > 0:
            length = max(high[normal] + 1.0 - feature.offset.value, 0.0)
            if length <= TOL:
                raise SpecError(f"{feature.id}: nothing to cut on that side of the sketch plane")
            start = feature.offset.value
    else:
        length, sign = data["depth"].value, data["dir"]
        if data["mid"]:
            start, sign = start - length / 2, 1
    faces = faces_of(data["shapes"], feature.plane, start, feature.id)
    return _join([_prism(face, _unit(normal, sign * length)) for face in faces])


def tooth_wire(segments, plane, w):
    """Closed wire of a tooth space (gears.geometry) in a sketch plane."""
    P, edges = (lambda p: to3d(plane, p[0], p[1], w)), []
    for s in segments:
        if s["type"] == "arc":
            (cx, cy), r, middle = s["center"], s["radius"], (s["a0"] + s["a1"]) / 2
            edges.append(_arc(P(s["start"]), P((cx + r * math.cos(middle), cy + r * math.sin(middle))), P(s["end"])))
        elif len(s["points"]) > 2:
            edges.append(_spline([P(p) for p in s["points"]]))
        else:
            edges.append(_line(P(s["points"][0]), P(s["points"][1])))
    return _wire(edges)


def _teeth(feature):
    """All tooth spaces of a gear as separate solids."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.gp import gp_Ax1, gp_Trsf
    data, normal = feature.data, PLANES[feature.plane][2]
    face = BRepBuilderAPI_MakeFace(tooth_wire(data["gear"].tooth_space()["segments"], feature.plane, feature.offset.value), True)
    if not face.IsDone():
        raise SpecError(f"{feature.id}: the tooth space does not make a face")
    space, out = _prism(face.Face(), _unit(normal, data["dir"] * data["depth"].value)), []
    if volume(space) < 0:
        space = space.Reversed()
    for i in range(int(data["z"].value)):
        turn = gp_Trsf()
        turn.SetRotation(gp_Ax1(_pnt((0, 0, 0)), _dir(_unit(normal))), 2 * math.pi * i / data["z"].value)
        out.append(_moved(space, turn))
    return out


def _cut_all(body, tools):
    """One boolean for many tools: 80 single cuts would take a minute."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    op = BRepAlgoAPI_Cut()
    op.SetArguments(shape_list([body]))
    op.SetTools(shape_list(tools))
    op.Build()
    if not op.IsDone():
        raise SpecError("the teeth could not be cut in the geometry kernel")
    return op.Shape()


def _revolution(feature):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeRevol
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.gp import gp_Ax1
    data, axis = feature.data, AXES[feature.data["axis"]]
    radial = 0 if axis != 0 else 2                            # the profile plane: X outward (Z outward for the X axis)

    def point(r, h):
        out = [0.0, 0.0, 0.0]
        out[radial], out[axis] = r, h
        return tuple(out)
    pts = [point(p[0].value, p[1].value) for p in data["points"]]
    wire = _wire([_line(a, b) for a, b in zip(pts, pts[1:] + pts[:1]) if math.dist(a, b) > TOL])
    face = BRepBuilderAPI_MakeFace(wire, True)
    if not face.IsDone():
        raise SpecError(f"{feature.id}: the profile does not make a face")
    turn = gp_Ax1(_pnt((0, 0, 0)), _dir(_unit(axis)))
    angle = data["angle"].value
    maker = BRepPrimAPI_MakeRevol(face.Face(), turn) if angle >= 360 else BRepPrimAPI_MakeRevol(face.Face(), turn, math.radians(angle))
    shape = maker.Shape()
    if volume(shape) < 0:
        shape = shape.Reversed()
    return shape


def edge_info(edge):
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.GCPnts import GCPnts_AbscissaPoint
    from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Line
    curve = BRepAdaptor_Curve(edge)
    a, b = curve.FirstParameter(), curve.LastParameter()
    xyz = lambda p: (p.X(), p.Y(), p.Z())
    start, end, middle = (xyz(curve.Value(t)) for t in (a, b, (a + b) / 2))
    length = _static(GCPnts_AbscissaPoint, "Length")(curve)
    if curve.GetType() == GeomAbs_Line:
        d = [q - p for p, q in zip(start, end)]
        n = math.sqrt(sum(c * c for c in d)) or 1.0
        return EdgeInfo(edge, "line", start, end, middle, length, tuple(c / n for c in d))
    if curve.GetType() == GeomAbs_Circle:
        circle = curve.Circle()
        axis = circle.Axis().Direction()
        return EdgeInfo(edge, "circle", start, end, middle, length, xyz(axis), 2 * circle.Radius(), xyz(circle.Location()))
    return EdgeInfo(edge, "other", start, end, middle, length)


def _distance(point, shape):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    probe = BRepExtrema_DistShapeShape(BRepBuilderAPI_MakeVertex(_pnt(point)).Vertex(), shape)
    return probe.Value() if probe.IsDone() else math.inf


def _is_outer(body, edge):
    """True when the material makes a corner that sticks out (an edge break), False for an inside corner."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier
    from OCP.GeomAPI import GeomAPI_ProjectPointOnSurf
    from OCP.gp import gp_Pnt, gp_Vec
    from OCP.TopAbs import TopAbs_IN, TopAbs_REVERSED
    curve = BRepAdaptor_Curve(edge)
    middle = curve.Value((curve.FirstParameter() + curve.LastParameter()) / 2)
    normals = []
    for face in _explore(body, "face"):
        if not any(e.IsSame(edge) for e in _explore(face, "edge")):
            continue
        near = GeomAPI_ProjectPointOnSurf(middle, _static(BRep_Tool, "Surface")(face))
        u, v = near.LowerDistanceParameters()
        at, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
        BRepAdaptor_Surface(face).D1(u, v, at, du, dv)
        normal = du.Crossed(dv)
        if normal.Magnitude() < 1e-12:
            return True
        normals.append(normal.Normalized().Multiplied(-1.0 if face.Orientation() == TopAbs_REVERSED else 1.0))
    if len(normals) != 2:
        return True
    step = normals[0].Subtracted(normals[1]).Multiplied(1e-3)
    probe = BRepClass3d_SolidClassifier(body, middle.Translated(step), 1e-7)
    return probe.State() != TopAbs_IN


def _skin(shape):
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound
    builder, out = BRep_Builder(), TopoDS_Compound()
    builder.MakeCompound(out)
    for face in _explore(shape, "face"):
        builder.Add(out, face)
    return out


def select_edges(body, rules, tools, label):
    """Edges of the body that satisfy any of the rules; the model decides, so a moved face still matches."""
    infos, skins, chosen = [edge_info(e) for e in _explore(body, "edge")], {}, []
    for info in infos:
        for rule in rules:
            if "parallel" in rule:
                axis = AXES[rule["parallel"]]
                if info.kind != "line" or abs(abs(info.direction[axis]) - 1) > 1e-6:
                    continue
            if "circle" in rule and (info.kind != "circle" or abs(info.diameter - rule["circle"]) > 1e-4):
                continue
            if "on" in rule:
                axis, level = PLANES[rule["on"][0]][2], rule["on"][1]
                if any(abs(p[axis] - level) > 1e-5 for p in (info.start, info.middle, info.end)):
                    continue
            if "of" in rule:
                skin = skins.setdefault(rule["of"], _skin(tools[rule["of"]]))
                if any(_distance(p, skin) > 1e-4 for p in (info.start, info.middle, info.end)):
                    continue
            if "only" in rule and _is_outer(body, info.shape) != (rule["only"] == "outer"):
                continue
            chosen.append(info)
            break
    if not chosen:
        raise SpecError(f"{label}: no edge matches {rules}")
    return chosen


def _round(body, feature, tools):
    from OCP.BRepFilletAPI import BRepFilletAPI_MakeChamfer, BRepFilletAPI_MakeFillet
    from OCP.ChFi3d import ChFi3d_Rational
    chosen = select_edges(body, feature.data["edges"], tools, feature.id)
    size = feature.data["size"].value
    maker = BRepFilletAPI_MakeFillet(body, ChFi3d_Rational) if feature.op == "fillet" else BRepFilletAPI_MakeChamfer(body)
    for info in chosen:
        maker.Add(size, info.shape)
    try:
        maker.Build()
        done = maker.IsDone()
    except Exception:
        done = False
    if not done:
        raise SpecError(f"{feature.id}: {feature.op} {size:g} does not fit on {len(chosen)} edge(s); make it smaller or pick fewer edges")
    return maker.Shape(), chosen


def _shell(body, feature):
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeThickSolid
    from OCP.GeomAbs import GeomAbs_Plane
    axis, level = PLANES[feature.plane][2], feature.offset.value
    opened, best = None, 0.0
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    for face in _explore(body, "face"):
        surface = BRepAdaptor_Surface(face)
        if surface.GetType() != GeomAbs_Plane:
            continue
        plane = surface.Plane()
        normal, at = plane.Axis().Direction(), plane.Location()
        if abs(abs((normal.X(), normal.Y(), normal.Z())[axis]) - 1) > 1e-6 or abs((at.X(), at.Y(), at.Z())[axis] - level) > 1e-5:
            continue
        props = GProp_GProps()
        _static(BRepGProp, "SurfaceProperties")(face, props)
        if props.Mass() > best:
            opened, best = face, props.Mass()
    if opened is None:
        raise SpecError(f"{feature.id}: no flat face at the open side")
    maker = BRepOffsetAPI_MakeThickSolid()
    maker.MakeThickSolidByJoin(body, shape_list([opened]), -feature.data["size"].value, 1e-4)
    maker.Build()
    if not maker.IsDone():
        raise SpecError(f"{feature.id}: the walls do not fit; make t smaller")
    return maker.Shape(), _point_on(opened)


def _point_on(face):
    """A point inside a planar face (the middle of one of its triangles)."""
    points, triangles = _face_mesh(face, 0.5)
    a, b, c = (points[i] for i in max(triangles, key=lambda t: _area(*(points[i] for i in t))))
    return tuple((x + y + z) / 3 for x, y, z in zip(a, b, c))


def _area(a, b, c):
    u, v = [q - p for p, q in zip(a, b)], [q - p for p, q in zip(a, c)]
    n = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
    return math.sqrt(sum(x * x for x in n)) / 2


def repeats(feature):
    """Kernel transforms of a polar, linear or mirror feature (without the original)."""
    from OCP.gp import gp_Ax1, gp_Ax2, gp_Trsf
    data, out = feature.data, []
    if feature.op == "mirror":
        move = gp_Trsf()
        move.SetMirror(gp_Ax2(_pnt((0, 0, 0)), _dir(_unit(PLANES[feature.plane][2]))))
        return [move]
    for i in range(1, int(data["count"].value)):
        move = gp_Trsf()
        if feature.op == "polar":
            move.SetRotation(gp_Ax1(_pnt((0, 0, 0)), _dir(_unit(data["axis"]))), 2 * math.pi * i / data["count"].value)
        else:
            move.SetTranslation(_vec(_unit(data["axis"], data["sign"] * i * data["pitch"].value)))
        out.append(move)
    return out


def build(design):
    """Build the whole design; raises SpecError naming the feature that failed."""
    if not available():
        raise RuntimeError(f"the pre-design kernel is not installed; run: {INSTALL}")
    body, tools, edges, faces, steps = None, {}, {}, {}, []
    for feature in design.features:
        before = steps[-1]["volume_mm3"] if steps else 0.0
        if feature.op in ("fillet", "chamfer"):
            body, edges[feature.id] = _round(body, feature, tools)
        elif feature.op == "shell":
            body, faces[feature.id] = _shell(body, feature)
        elif feature.op in ("polar", "linear", "mirror"):
            made = []
            for name in feature.data["of"]:
                source = design.feature(name)
                kind = "fuse" if source.op in ("extrude", "revolve") else "cut"
                for move in repeats(feature):
                    copy = _moved(tools[name], move)
                    body = _boolean(kind, body, copy)
                    made.append(copy)
            tools[feature.id] = _join(made) if len(made) == 1 else _compound(made)
        elif feature.op == "teeth":
            spaces = _teeth(feature)
            tools[feature.id], body = _compound(spaces), _cut_all(body, spaces)
        else:
            tool = _revolution(feature) if feature.op.startswith("revolve") else _extrusion(feature, body)
            tools[feature.id] = tool
            if body is None:
                body = tool
            else:
                body = _boolean("fuse" if feature.op in ("extrude", "revolve") else "cut", body, tool)
        now = properties(body)
        after = now["volume_mm3"]
        if after <= 0:
            raise SpecError(f"{feature.id}: nothing is left of the part")
        if feature.op != "mirror" and abs(after - before) < 1e-6:
            raise SpecError(f"{feature.id}: changes nothing; check its position and direction")
        steps.append({"id": feature.id, "volume_mm3": after, "center_mm": now["center_mm"]})
    return Built(body, tools, edges, faces, steps)


def _compound(shapes):
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound
    builder, out = BRep_Builder(), TopoDS_Compound()
    builder.MakeCompound(out)
    for shape in shapes:
        builder.Add(out, shape)
    return out


def is_valid(shape):
    from OCP.BRepCheck import BRepCheck_Analyzer
    return bool(BRepCheck_Analyzer(shape).IsValid())


# ----------------------------------------------------------------------------------------
# mesh and files
# ----------------------------------------------------------------------------------------
def _face_mesh(face, deflection):
    from OCP.BRep import BRep_Tool
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.TopAbs import TopAbs_REVERSED
    from OCP.TopLoc import TopLoc_Location
    where = TopLoc_Location()
    mesh = _static(BRep_Tool, "Triangulation")(face, where)
    if mesh is None:
        BRepMesh_IncrementalMesh(face, deflection, False, 0.3, False)
        mesh = _static(BRep_Tool, "Triangulation")(face, where)
    move = where.Transformation()
    points = []
    for i in range(1, mesh.NbNodes() + 1):
        p = mesh.Node(i).Transformed(move)
        points.append((p.X(), p.Y(), p.Z()))
    flip, triangles = face.Orientation() == TopAbs_REVERSED, []
    for i in range(1, mesh.NbTriangles() + 1):
        a, b, c = mesh.Triangle(i).Get()
        triangles.append((a - 1, c - 1, b - 1) if flip else (a - 1, b - 1, c - 1))
    return points, triangles


def mesh(shape, deflection=0.05):
    """Triangles of the solid and polylines of its edges: (points, triangles, [[point, ...], ...])."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.GCPnts import GCPnts_QuasiUniformDeflection
    BRepMesh_IncrementalMesh(shape, deflection, False, 0.25, True)
    points, triangles, lines, seams = [], [], [], []
    for face in _explore(shape, "face"):
        p, t = _face_mesh(face, deflection)
        base = len(points)
        points += p
        triangles += [(a + base, b + base, c + base) for a, b, c in t]
        seams += [e for e in _explore(face, "edge") if _static(BRep_Tool, "IsClosed")(e, face)]
    for edge in _explore(shape, "edge"):
        if any(edge.IsSame(s) for s in seams):
            continue                                          # the closing line of a cylinder is not a real edge
        try:
            sampler = GCPnts_QuasiUniformDeflection(BRepAdaptor_Curve(edge), deflection)
            line = [sampler.Value(i) for i in range(1, sampler.NbPoints() + 1)]
            lines.append([(p.X(), p.Y(), p.Z()) for p in line])
        except Exception:
            continue                                          # degenerated edges (sphere poles) have no length
    return points, triangles, lines


def write_step(shape, path):
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.Interface import Interface_Static
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
    writer = STEPControl_Writer()
    _static(Interface_Static, "SetCVal")("write.step.unit", "MM")
    writer.Transfer(shape, STEPControl_AsIs)
    if writer.Write(str(path)) != IFSelect_RetDone:
        raise RuntimeError(f"could not write {path}")


def read_step(path):
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_Reader
    reader = STEPControl_Reader()
    if reader.ReadFile(str(path)) != IFSelect_RetDone:
        raise SpecError(f"cannot read {path} as STEP")
    reader.TransferRoots()
    return reader.OneShape()
