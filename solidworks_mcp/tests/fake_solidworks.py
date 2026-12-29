"""A small stand-in for SolidWorks, for tests on machines without it.

It understands the calls that this package makes: sketches with relations and dimensions, extrudes, cuts,
revolves, fillets, chamfers, shells, patterns and mirrors, equations, and the read-only queries. Geometry is
computed with Open CASCADE. The sketch status is not faked: it is the rank of the constraint equations, so a
sketch is "fully defined" only when the relations and dimensions really fix every point and nothing twice.

Argument counts follow the published API signatures, and plane axes follow what was measured on SolidWorks
2025 (knowledge/solidworks-api.md). Passing here is not a substitute for a run on SolidWorks itself.
"""
import functools
import importlib.machinery
import itertools
import math
import sys
import types

MM = 1e-3
ARGUMENTS = {  # method -> number of arguments in the SolidWorks 2025 API
    "FeatureExtrusion3": 23, "FeatureCut4": 27, "FeatureRevolve2": 20, "FeatureFillet3": 14, "InsertFeatureChamfer": 8,
    "InsertRefPlane": 6, "FeatureCircularPattern5": 14, "FeatureLinearPattern5": 22, "InsertMirrorFeature2": 5,
    "SelectByID2": 9, "FullyDefineSketch": 10, "CreateLine": 6, "CreateArc": 10, "CreateCircleByRadius": 4, "SaveAs3": 3,
    "OpenDoc6": 6, "ActivateDoc3": 4, "EditRollback": 2, "NewDocument": 4, "AddDimension2": 3, "CreateDrawViewFromModelView3": 5, "Create3rdAngleViews2": 1, "CreateUnfoldedViewAt3": 4,
    "InsertModelAnnotations3": 6, "NewSheet3": 10, "InsertTableAnnotation2": 7, "SetColumnWidth": 3, "SetRowHeight": 3, "SetProperties2": 8,
    "SetPrecision3": 4, "SetDisplayMode3": 4, "SetUserPreferenceTextFormat": 3, "AlignDimensions": 2,
}


def install_stubs():
    """Put minimal pythoncom / win32com modules in place, also where pywin32 exists: unit tests must never reach
    the SolidWorks that the user has open."""
    if getattr(sys.modules.get("pythoncom"), "stub", False):
        return

    class VARIANT:
        def __init__(self, kind, value):
            self.varianttype, self.value = kind, value

    pythoncom = types.ModuleType("pythoncom")
    for i, name in enumerate(("VT_DISPATCH", "VT_ARRAY", "VT_R8", "VT_BSTR", "VT_BYREF", "VT_I4", "VT_BOOL", "VT_EMPTY", "TKIND_ENUM")):
        setattr(pythoncom, name, 1 << (i + 4))
    pythoncom.DISPATCH_PROPERTYPUT, pythoncom.stub = 4, True
    pythoncom.Nothing, pythoncom.com_error = None, type("com_error", (Exception,), {})
    pythoncom.CoInitialize = pythoncom.CoUninitialize = lambda *a: None

    def load(path):
        raise pythoncom.com_error("no type library here")
    pythoncom.LoadTypeLib = load
    win32com, client = types.ModuleType("win32com"), types.ModuleType("win32com.client")
    client.VARIANT, win32com.client = VARIANT, client

    def missing(*_):
        raise pythoncom.com_error("SolidWorks is not installed")
    client.Dispatch = client.GetActiveObject = missing
    for module in (pythoncom, win32com, client):                # find_spec() of other tests expects one
        module.__spec__ = importlib.machinery.ModuleSpec(module.__name__, None)
    sys.modules.update({"pythoncom": pythoncom, "win32com": win32com, "win32com.client": client})


class Com:
    """Base of every fake object: records calls and checks argument counts."""

    def _FlagAsMethod(self, name):
        pass

    @property
    def _oleobj_(self):
        """Properties with arguments: put(obj, "Text", ...) ends in obj.Put_Text(...)."""
        return types.SimpleNamespace(GetIDsOfNames=lambda name: name, Invoke=lambda name, lcid, flags, result, *args: getattr(self, "Put_" + name)(*args))

    def __getattribute__(self, name):
        member = object.__getattribute__(self, name)
        if name in ARGUMENTS and callable(member):
            def checked(*args):
                assert len(args) == ARGUMENTS[name], f"{name} takes {ARGUMENTS[name]} arguments, got {len(args)}"
                return member(*args)
            return _drawn(self, name, checked)
        return _drawn(self, name, member)


def _drawn(owner, name, member):
    """What com.draw_exactly() does to the objects of pywin32."""
    from solidworks_mcp import com
    return functools.partial(com._exactly, member, owner, name) if name in com.DRAWN and callable(member) else member


def _plain(value):
    return getattr(value, "value", value)


# ----------------------------------------------------------------------------------------
# sketches: entities, relations, status from the constraint rank
# ----------------------------------------------------------------------------------------
class Point(Com):
    numbers = itertools.count(1)

    def __init__(self, sketch, x, y):
        self.sketch, self.X, self.Y, self.Z, self.id = sketch, x, y, 0.0, next(Point.numbers)
        sketch.points.append(self)

    def GetID(self):
        return (0, self.sketch.root(self).id)

    def Select4(self, append, data):
        return self.sketch.doc.pick(self, append, 0)


class Segment(Com):
    def __init__(self, sketch, kind, points, sense=1):
        self.sketch, self.kind, self.points, self.sense, self.ConstructionGeometry = sketch, kind, points, sense, False
        self.radius = math.dist(*[(p.X, p.Y) for p in points[:2]]) if kind in ("circle", "arc") else 0.0
        sketch.segments.append(self)

    def Select4(self, append, data):
        return self.sketch.doc.pick(self, append, 0)

    def GetStartPoint2(self):
        return self.points[1 if self.kind == "arc" else 0]

    def GetEndPoint2(self):
        return self.points[2 if self.kind == "arc" else -1]

    def GetCenterPoint2(self):
        return self.points[0]


class Sketch(Com):
    def __init__(self, doc, plane):
        self.doc, self.plane = doc, plane
        self.points, self.segments, self.relations, self.dims, self.joined, self.forced = [], [], [], [], {}, False

    @property
    def ModelToSketchTransform(self):
        sketch = self

        class Transform(Com):
            def apply(self, x, y, z):
                return {"front": (x, y, z), "top": (x, -z, y), "right": (-z, y, x)}[sketch.plane.base]
        return Transform()

    Is3D = False

    @property
    def RelationManager(self):
        sketch = self

        class Relations(Com):
            def AddRelation(self, entities, kind):
                sketch.relations.append(({4: "sgHORIZONTAL2D", 5: "sgVERTICAL2D"}[kind], list(_plain(entities))))
                return sketch.relations[-1]

            def DeleteRelation(self, relation):
                sketch.relations.remove(relation)
        return Relations()

    def model(self, x, y):
        """Model point (mm) of sketch coordinates (metres)."""
        x, y, w = x * 1000, y * 1000, self.plane.offset
        return {"front": (x, y, w), "top": (x, w, -y), "right": (w, y, -x)}[self.plane.base]

    def root(self, point):
        while point.id in self.joined:
            point = self.joined[point.id]
        return point

    def equations(self):
        """Residual functions over {point id: [x, y]} and {segment index: radius}."""
        out, done = [], set()
        fixed = {self.root(p).id for name, items in self.relations if name == "sgFIXED" for e in items for p in ([e] if isinstance(e, Point) else e.points)}
        for s_index, seg in enumerate(self.segments):
            if seg.kind == "arc":                                # between fixed points one of the two says it all
                for end in seg.points[1:2 if all(self.root(p).id in fixed for p in seg.points) else 3]:
                    out.append(("arc", lambda P, R, c=seg.points[0], e=end, k=s_index: math.dist(P(c), P(e)) - R(k)))
        index = {id(s): i for i, s in enumerate(self.segments)}
        zero = (0.0, 0.0)
        for name, items in self.relations:
            at = lambda P, e: zero if e == "origin" else P(e)
            pts = [e for e in items if e == "origin" or isinstance(e, Point)]
            segs = [e for e in items if isinstance(e, Segment)]
            if name == "sgCOINCIDENT" and len(pts) == 2:
                out += [(name, lambda P, R, a=pts[0], b=pts[1], i=i: at(P, a)[i] - at(P, b)[i]) for i in (0, 1)]
            elif name == "sgCOINCIDENT":
                out.append((name, lambda P, R, a=pts[0], s=segs[0]: math.dist(at(P, a), P(s.points[0])) - R(index[id(s)])))
            elif name in ("sgVERTPOINTS2D", "sgHORIZPOINTS2D"):
                i = 0 if "VERT" in name else 1
                out.append((name, lambda P, R, a=pts[0], b=pts[1], i=i: at(P, a)[i] - at(P, b)[i]))
            elif name in ("sgVERTICAL2D", "sgHORIZONTAL2D"):
                i = 0 if "VERT" in name else 1
                out.append((name, lambda P, R, s=segs[0], i=i: P(s.points[0])[i] - P(s.points[1])[i]))
            elif name == "sgATMIDDLE":
                out += [(name, lambda P, R, a=pts[0], s=segs[0], i=i: at(P, a)[i] - (P(s.points[0])[i] + P(s.points[1])[i]) / 2) for i in (0, 1)]
            elif name == "sgSAMELENGTH" and segs[0].kind == "line":
                out.append((name, lambda P, R, a=segs[0], b=segs[1]: math.dist(*map(P, a.points)) - math.dist(*map(P, b.points))))
            elif name == "sgSAMELENGTH":
                out.append((name, lambda P, R, a=segs[0], b=segs[1]: R(index[id(a)]) - R(index[id(b)])))
            elif name == "sgFIXED":
                for e in items:
                    for p in (p for p in ([e] if isinstance(e, Point) else e.points) if self.root(p).id not in done):
                        done.add(self.root(p).id)                # a shared end point is fixed once
                        out += [(name, lambda P, R, p=p, i=i, v=(p.X, p.Y)[i] * 1000: P(p)[i] - v) for i in (0, 1)]
            elif name == "sgPARALLEL":
                out.append((name, lambda P, R, a=segs[0], b=segs[1]: _turn(P, a, b)))
            elif name == "sgTANGENT":
                line, arc = (segs if segs[0].kind == "line" else segs[::-1])
                shared = next(p for p in line.points if self.root(p) in [self.root(q) for q in arc.points[1:]])
                out.append((name, lambda P, R, l=line, c=arc, p=shared: _along(P, l, P(c.points[0]), P(p))))   # radius at right angles
            else:
                raise AssertionError(f"unknown relation {name} on {items}")
        for dim in self.dims:
            out.append(("dimension " + dim.Name, dim.residual(index)))
        return out

    def system(self):
        """Unknowns now (mm), residuals(x), jacobian(x), and store(x) that moves the drawing."""
        import numpy as np
        free = [p for p in self.points if self.root(p) is p]
        slot = {p.id: 2 * i for i, p in enumerate(free)}
        rounds = {i: 2 * len(free) + k for k, i in enumerate(i for i, s in enumerate(self.segments) if s.kind in ("circle", "arc"))}
        start = np.zeros(2 * len(free) + len(rounds))
        for p in free:
            start[slot[p.id]:slot[p.id] + 2] = p.X * 1000, p.Y * 1000
        for i, k in rounds.items():
            start[k] = self.segments[i].radius * 1000
        rows = self.equations()

        def residuals(x):
            P = lambda p: (x[slot[self.root(p).id]], x[slot[self.root(p).id] + 1])
            R = lambda i: x[rounds[i]]
            return np.array([f(P, R) for _, f in rows])

        def jacobian(x):
            base, out = residuals(x), np.zeros((len(rows), len(x)))
            for j in range(len(x)):
                step = x.copy()
                step[j] += 1e-5
                out[:, j] = (residuals(step) - base) / 1e-5
            return out

        def store(x):
            for p in self.points:
                k = slot[self.root(p).id]
                p.X, p.Y = x[k] / 1000, x[k + 1] / 1000
            for i, k in rounds.items():
                self.segments[i].radius = x[k] / 1000
        return start, residuals, jacobian, store, [n for n, _ in rows]

    def analyse(self):
        """(unknowns, rank, equations)."""
        import numpy as np
        start, residuals, jacobian, _, names = self.system()
        off = [n for n, v in zip(names, residuals(start)) if abs(v) > 1e-6]
        assert not off, f"relation or dimension does not fit the drawing: {off}"
        rank = int(np.linalg.matrix_rank(jacobian(start), tol=1e-3)) if names else 0
        return len(start), rank, len(names)

    def solve(self):
        """Move the drawing until it fits its dimensions again (Gauss-Newton from where it is)."""
        import numpy as np
        start, residuals, jacobian, store, names = self.system()
        negative = [d.Name for d in self.dims if d.SystemValue < 0]
        assert not negative, f"negative dimensions: {negative}"
        x = start
        for _ in range(30):
            off = residuals(x)
            if not names or np.abs(off).max() < 1e-9:
                break
            x = x - np.linalg.lstsq(jacobian(x), off, rcond=1e-6)[0]
        else:
            raise AssertionError(f"the sketch of {self.feature.Name} cannot follow its dimensions")
        store(x)

    def GetConstrainedStatus(self):
        if self.forced:
            return 3
        unknowns, rank, count = self.analyse()
        return 4 if count > rank else 3 if rank == unknowns else 2

    def GetSketchContours(self):
        return self.loops()

    def GetSketchPoints2(self):
        return tuple(self.points) or None

    def loops(self):
        """Closed outlines as lists of non-construction segments in order."""
        left, out = [s for s in self.segments if not s.ConstructionGeometry], []
        out += [[s] for s in left if s.kind == "circle"]
        left = [s for s in left if s.kind != "circle"]
        ends = lambda s: (self.root(s.GetStartPoint2()).id, self.root(s.GetEndPoint2()).id)
        while left:
            chain = [left.pop(0)]
            first, tip = ends(chain[0])
            while tip != first:
                follow = next((s for s in left if tip in ends(s)), None)
                assert follow is not None, "open outline: end points are not merged"
                left.remove(follow)
                a, b = ends(follow)
                chain.append(follow)
                tip = b if a == tip else a
            out.append(chain)
        return out


def _offset(P, line, point):
    (x0, y0), (x1, y1) = P(line.points[0]), P(line.points[1])
    return ((x1 - x0) * (point[1] - y0) - (y1 - y0) * (point[0] - x0)) / math.dist((x0, y0), (x1, y1))


def _turn(P, a, b):
    """Offset of the far end of line b from the direction of line a (mm)."""
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = (P(p) for line in (a, b) for p in line.points)
    return ((x1 - x0) * (y3 - y2) - (y1 - y0) * (x3 - x2)) / math.dist((x0, y0), (x1, y1))


def _along(P, line, centre, point):
    (x0, y0), (x1, y1) = P(line.points[0]), P(line.points[1])
    return ((x1 - x0) * (point[0] - centre[0]) + (y1 - y0) * (point[1] - centre[1])) / math.dist((x0, y0), (x1, y1))


class Tolerance(Com):
    def __init__(self, doc):
        self.doc, self.Type, self.fit, self.low, self.high = doc, 0, None, 0.0, 0.0

    def SetFitValues(self, hole, shaft):
        assert self.Type in (7, 8, 9) and bool(hole) != bool(shaft)
        self.fit, self.doc.dirty = hole or shaft, True

    def SetValues(self, low, high):
        assert self.Type, "values are not taken while the tolerance type is none"
        self.low, self.high, self.doc.dirty = low, high, True

    def GetMaxValue(self):
        return self.high


class Dimension(Com):
    def __init__(self, owner, name, value, kind=0):
        self.owner, self._name, self.SystemValue, self.kind, self.DrivenState = owner, name, value, kind, 2
        self.Type2, self.Tolerance, self.texts = 2, Tolerance(owner.doc), {}

    @property
    def Name(self):
        return self._name

    @Name.setter
    def Name(self, name):
        others = [d.Name for d in self.owner.dims if d is not self]
        assert name not in others, f"dimension name {name} is used twice"
        self._name = name

    @property
    def FullName(self):
        return f"{self._name}@{self.owner.feature.Name}@{self.owner.doc.title}.Part"

    def GetDimension2(self, index):
        return self

    def GetType(self):
        return self.kind

    def SetText(self, part, text):
        self.texts[part] = text

    def residual(self, index):
        how, items = self.how, self.items
        at = lambda P, e: (0.0, 0.0) if e == "origin" else P(e)
        value = self.SystemValue * 1000 if self.kind == 0 else self.SystemValue
        if how == "diameter":
            return lambda P, R: 2 * R(index[id(items[0])]) - value
        if how in ("h", "v"):
            i = 0 if how == "h" else 1
            return lambda P, R: abs(at(P, items[0])[i] - at(P, items[1])[i]) - value
        if how == "length":
            return lambda P, R: math.dist(*map(P, items[0].points)) - value
        if how == "gap":
            return lambda P, R: abs(_offset(P, items[0], P(items[1].points[0]))) - value

        def angle(P, R):
            a, b = ([q - p for p, q in zip(P(s.points[0]), P(s.points[1]))] for s in items)
            return math.degrees(abs(math.atan2(a[0] * b[1] - a[1] * b[0], a[0] * b[0] + a[1] * b[1]))) - math.degrees(value)
        return angle


# ----------------------------------------------------------------------------------------
# bodies
# ----------------------------------------------------------------------------------------
def _near(shape, x, y, z):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    from OCP.gp import gp_Pnt
    p = BRepExtrema_DistShapeShape(BRepBuilderAPI_MakeVertex(gp_Pnt(x * 1000, y * 1000, z * 1000)).Vertex(), shape).PointOnShape2(1)
    return (p.X() * MM, p.Y() * MM, p.Z() * MM, 0.0, 0.0)


class Entity(Com):
    def __init__(self, doc, shape):
        self.doc, self.shape = doc, shape

    def GetClosestPointOn(self, x, y, z):
        self.doc.calls += 1
        return _near(self.shape, x, y, z)



class Body(Com):
    Name = "Body"

    def __init__(self, doc, shape):
        self.doc, self.shape = doc, shape

    def GetEdges(self):
        from solidworks_mcp.predesign import solid
        return [Entity(self.doc, e) for e in solid._explore(self.shape, "edge")]

    def GetFaces(self):
        from solidworks_mcp.predesign import solid
        return [Entity(self.doc, f) for f in solid._explore(self.shape, "face")]

    def GetFaceCount(self):
        return len(self.GetFaces())

    def GetEdgeCount(self):
        return 10 ** 6                                          # skips the per-face classification

    def GetBodyBox(self):
        from solidworks_mcp.predesign import solid
        low, high = solid.box(self.shape)
        return [c * MM for c in (*low, *high)]

    def GetExtremePoint(self, dx, dy, dz, x, y, z):
        from solidworks_mcp.predesign import solid
        low, high = solid.box(self.shape)
        for d, a, b, out in zip((dx, dy, dz), low, high, (x, y, z)):
            out.value = (b if d > 0 else a) * MM
        return True


# ----------------------------------------------------------------------------------------
# features and documents
# ----------------------------------------------------------------------------------------
class Feature(Com):
    def __init__(self, doc, name, kind, **data):
        self.doc, self._name, self.kind, self.suppressed, self.dims = doc, name, kind, False, []
        self.feature, self.sketch, self.tool, self.adds, self.base, self.offset = self, None, None, True, None, 0.0
        self.follow = None                                      # follow(self) computes the feature again from its dimensions
        self.__dict__.update(data)

    @property
    def Name(self):
        return self._name

    @Name.setter
    def Name(self, name):
        assert all(f.Name != name for f in self.doc.tree if f is not self), f"feature name {name} is used twice"
        self._name = name

    def GetTypeName2(self):
        return self.kind

    def GetNextFeature(self):
        i = self.doc.tree.index(self) + 1
        return self.doc.tree[i] if i < len(self.doc.tree) else None

    def GetFirstSubFeature(self):
        return None

    def GetNextSubFeature(self):
        return None

    def IsSuppressed(self):
        return self.suppressed

    def SetSuppression2(self, state, option, names):
        self.suppressed = state == 0
        return True

    def GetErrorCode2(self, warning):
        return 0

    def GetFirstDisplayDimension(self):
        dims = self.sketch.dims if self.sketch and self.kind == "ProfileFeature" else self.dims
        return dims[0] if dims else None

    def GetNextDisplayDimension(self, current):
        dims = self.sketch.dims if self.sketch and self.kind == "ProfileFeature" else self.dims
        i = dims.index(current) + 1
        return dims[i] if i < len(dims) else None

    def Select2(self, append, mark):
        return self.doc.pick(self, append, mark)

    def GetSpecificFeature2(self):
        if self.kind == "ProfileFeature":
            return self.sketch
        feature = self

        class Plane(Com):
            @property
            def Transform(self):
                at = {"front": (0, 0, 1), "top": (0, 1, 0), "right": (1, 0, 0)}[feature.base]
                return types.SimpleNamespace(ArrayData=[1.0, 0, 0, 0, 1, 0, 0, 0, 1] + [c * feature.offset * MM for c in at] + [1, 0, 0, 0])
        return Plane()


class Equations(Com):
    def __init__(self, doc):
        self.doc, self.items = doc, []

    def GetCount(self):
        return len(self.items)

    def Equation(self, index):
        return self.items[index]

    def Add2(self, index, text, solve):
        assert text.count('"') % 2 == 0 and "=" in text, text
        self.items.append(text)
        return len(self.items) - 1

    def Put_Equation(self, index, text):
        self.items[index], self.doc.dirty = text, True

    def Delete(self, index):
        del self.items[index]
        return 0

    def solve(self):
        """Global variables and the dimensions they drive."""
        known = {}
        for text in self.items:
            left, _, right = text.partition("=")
            name = left.strip().strip('"')
            for other, value in known.items():
                right = right.replace(f'"{other}"', repr(value))
            value = eval(right, {"__builtins__": {}})           # arithmetic written by the test itself
            if "@" in name:
                dim = self.doc.Parameter(name)
                assert dim is not None, f"equation for an unknown dimension {name}"
                dim.SystemValue = value * MM if dim.kind == 0 else math.radians(value) if dim.kind == 1 else value
            else:
                known[name] = value


class Properties(Com):
    def __init__(self):
        self.items = {}

    def Add3(self, name, kind, text, option):
        self.items[name] = text
        return 0

    def GetNames(self):
        return tuple(self.items) or None

    def Get(self, name):
        return self.items[name]


class Extension(Com):
    def __init__(self, doc):
        self.doc, self.properties, self.preferences = doc, Properties(), {}

    def SelectByID2(self, name, kind, x, y, z, append, mark, callout, option):
        doc = self.doc
        if kind == "EXTSKETCHPOINT":
            return doc.pick("origin", append, mark) if name == "Point1@원점" else False
        found = next((f for f in doc.tree if f.Name == name), None)
        return found is not None and doc.pick(found, append, mark)

    def DeleteSelection2(self, option):
        for item, _ in self.doc.selection:
            self.doc.tree.remove(item)
        self.doc.rebuild()
        return True

    def CustomPropertyManager(self, configuration):
        return self.properties

    def SetUserPreferenceDouble(self, key, option, value):
        self.doc.density = value
        return True

    def GetWhatsWrongCount(self):
        return 0

    def CreateMassProperty(self):
        from solidworks_mcp.predesign import solid
        p = solid.properties(self.doc.shape)
        density = self.doc.density
        return types.SimpleNamespace(Volume=p["volume_mm3"] * 1e-9, SurfaceArea=p["area_mm2"] * 1e-6, Density=density,
                                     Mass=p["volume_mm3"] * 1e-9 * density, CenterOfMass=[c * MM for c in p["center_mm"]])


class SelectionManager(Com):
    """Edges and faces have no Select methods of their own here, the harder of the two cases on SolidWorks."""

    def __init__(self, doc):
        self.doc = doc

    def GetSelectedObjectCount2(self, mark):
        return len(self.doc.selection)

    def CreateSelectData(self):
        return types.SimpleNamespace(Mark=0)

    def AddSelectionListObject(self, item, data):
        return self.doc.pick(item, True, data.Mark)


class SketchManager(Com):
    def __init__(self, doc):
        self.doc, self.ActiveSketch, self.AddToDB = doc, None, False

    def InsertSketch(self, rebuild):
        doc = self.doc
        if self.ActiveSketch is None:
            plane = next((f for f, _ in doc.selection if f.kind == "RefPlane"), None)
            assert plane is not None, "no plane selected for the sketch"
            feature = Feature(doc, doc.unique("스케치"), "ProfileFeature")
            feature.sketch = self.ActiveSketch = Sketch(doc, plane)
            feature.sketch.feature = feature
        else:
            sketch, self.ActiveSketch = self.ActiveSketch, None
            if sketch.segments and sketch.feature not in doc.tree:
                doc.tree.append(sketch.feature)
        doc.selection = []

    def _exact(self):
        assert self.AddToDB, "entities must go straight to the database, or they snap"
        return self.ActiveSketch

    def CreateLine(self, x0, y0, z0, x1, y1, z1):
        s = self._exact()
        return self._weld(Segment(s, "line", [Point(s, x0, y0), Point(s, x1, y1)]))

    CreateCenterLine = CreateLine

    def CreateCornerRectangle(self, x0, y0, z0, x1, y1, z1):
        corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        return tuple(self.CreateLine(*a, 0.0, *b, 0.0) for a, b in zip(corners, corners[1:] + corners[:1]))

    def CreateCircle(self, x, y, z, xr, yr, zr):
        return self.CreateCircleByRadius(x, y, z, math.dist((x, y), (xr, yr)))

    def CreateCircleByRadius(self, x, y, z, r):
        s = self._exact()
        seg = Segment(s, "circle", [Point(s, x, y), Point(s, x + r, y)])
        s.points.pop()                                          # the rim point is no free point of a circle
        seg.points = seg.points[:1]
        return seg

    def CreateArc(self, xc, yc, zc, x0, y0, z0, x1, y1, z1, sense):
        s = self._exact()
        return self._weld(Segment(s, "arc", [Point(s, xc, yc), Point(s, x0, y0), Point(s, x1, y1)], sense))

    def CreateSpline2(self, coordinates, simulate):
        s, flat = self._exact(), _plain(coordinates)
        return self._weld(Segment(s, "spline", [Point(s, *flat[i:i + 2]) for i in range(0, len(flat), 3)]))

    def _weld(self, made):
        """Equal end points become one point with an end that is there already."""
        sketch, ends = self.ActiveSketch, lambda s: {"arc": s.points[1:], "circle": []}.get(s.kind, [s.points[0], s.points[-1]])
        for end in ends(made):
            for other in (p for s in sketch.segments if s is not made and (s.kind, made.kind) != ("line", "line") for p in ends(s)):
                if sketch.root(other) is not sketch.root(end) and math.dist((end.X, end.Y), (other.X, other.Y)) < 1e-9:
                    sketch.joined[sketch.root(end).id] = sketch.root(other)
        return made

    def CreatePoint(self, x, y, z):
        return Point(self._exact(), x, y)

    def FullyDefineSketch(self, *args):
        self.ActiveSketch.forced = True
        self.doc.forced += 1
        return 0


class FeatureManager(Com):
    def __init__(self, doc):
        self.doc, self.EnableFeatureTree = doc, True

    def EditRollback(self, where, name):
        self.doc.rolled_to = name if where == 4 else None
        return where == 1 or any(f.Name == name for f in self.doc.tree)

    def _sketch(self):
        return next(f.sketch for f, _ in self.doc.selection if f.kind == "ProfileFeature")

    def _add(self, name, kind, dims=(), **data):
        doc = self.doc
        feature = Feature(doc, doc.unique(name), kind, **data)
        feature.dims = [Dimension(feature, f"D{i + 1}", v, k) for i, (v, k) in enumerate(dims)]
        doc.tree.append(feature)
        doc.rebuild()
        doc.selection = []
        return feature

    def _faces(self, sketch):
        from solidworks_mcp.predesign import solid
        plane, w = {"front": "XY", "top": "XZ", "right": "YZ"}[sketch.plane.base], sketch.plane.offset
        loops = []
        for chain in sketch.loops():
            if chain[0].kind == "circle":
                c, r = chain[0].points[0], chain[0].radius
                normal = solid._unit({"front": 2, "top": 1, "right": 0}[sketch.plane.base])
                edges = [solid._circle(sketch.model(c.X, c.Y), normal, r * 1000)]
                polygon = [(c.X + r * math.cos(t / 24 * math.pi), c.Y + r * math.sin(t / 24 * math.pi)) for t in range(48)]
            else:
                edges, polygon = [], []
                for s in chain:
                    a, b = s.GetStartPoint2(), s.GetEndPoint2()
                    if s.kind == "line":
                        edges.append(solid._line(sketch.model(a.X, a.Y), sketch.model(b.X, b.Y)))
                    elif s.kind == "spline":
                        edges.append(solid._spline([sketch.model(p.X, p.Y) for p in s.points]))
                    else:
                        c = s.points[0]
                        t0, t1 = math.atan2(a.Y - c.Y, a.X - c.X), math.atan2(b.Y - c.Y, b.X - c.X)
                        if s.sense > 0 and t1 <= t0:
                            t1 += 2 * math.pi
                        if s.sense < 0 and t1 >= t0:
                            t1 -= 2 * math.pi
                        mid = (t0 + t1) / 2
                        edges.append(solid._arc(sketch.model(a.X, a.Y), sketch.model(c.X + s.radius * math.cos(mid), c.Y + s.radius * math.sin(mid)),
                                                sketch.model(b.X, b.Y)))
                    polygon.append((a.X, a.Y))
            loops.append((solid._wire(edges), polygon))
        return solid.faces_from_loops(loops, plane, w, "fake")

    def _prism(self, sketch, depth, forward, end):
        from solidworks_mcp.predesign import solid
        axis = {"front": 2, "top": 1, "right": 0}[sketch.plane.base]
        length = {0: depth * 1000, 1: 1e4, 6: depth * 1000}[end]
        faces = self._faces(sketch)
        if end == 6:
            tools = [solid._join([solid._prism(f, solid._unit(axis, s * length / 2)) for s in (1, -1)]) for f in faces]
        else:
            tools = [solid._prism(f, solid._unit(axis, length if forward else -length)) for f in faces]
        return solid._join(tools)

    def FeatureExtrusion3(self, sd, flip, reverse, t1, t2, d1, *rest):
        sketch = self._sketch()

        def follow(f):
            f.tool = self._prism(sketch, f.dims[0].SystemValue, not reverse, t1)
        return self._add("보스-돌출", "Extrusion", [(d1, 0)], tool=self._prism(sketch, d1, not reverse, t1), follow=follow)

    def FeatureCut4(self, sd, flip, reverse, t1, t2, d1, *rest):
        assert not flip, "Flip turns the side to cut inside out"
        sketch = self._sketch()

        def follow(f):
            f.tool = self._prism(sketch, f.dims[0].SystemValue if f.dims else d1, reverse, t1)
        return self._add("컷-돌출", "Cut", [] if t1 == 1 else [(d1, 0)], tool=self._prism(sketch, d1, reverse, t1), adds=False, follow=follow)

    def FeatureRevolve2(self, sd, solid_body, thin, is_cut, reverse, both, t1, t2, angle, *rest):
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeRevol
        from OCP.gp import gp_Ax1
        from solidworks_mcp.predesign import solid
        sketch = self._sketch()

        def turned(angle):
            line = [s for s in sketch.segments if s.ConstructionGeometry]
            assert len(line) == 1, "the profile needs one centreline"
            a, b = (sketch.model(p.X, p.Y) for p in line[0].points)
            n = math.dist(a, b)
            turn = gp_Ax1(solid._pnt(a), solid._dir([(q - p) / n * (-1 if reverse else 1) for p, q in zip(a, b)]))
            face = self._faces(sketch)[0]
            shape = BRepPrimAPI_MakeRevol(face, turn, angle).Shape() if angle < 6.28 else BRepPrimAPI_MakeRevol(face, turn).Shape()
            return shape.Reversed() if solid.volume(shape) < 0 else shape

        def follow(f):
            f.tool = turned(f.dims[0].SystemValue)
        return self._add("회전", "RevCut" if is_cut else "Revolution", [(angle, 1)], tool=turned(angle), adds=not is_cut, follow=follow)

    def _edges(self):
        return [e.shape for e, mark in self.doc.selection if mark == 1]

    def FeatureFillet3(self, options, r1, *rest):
        from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
        maker = BRepFilletAPI_MakeFillet(self.doc.shape)
        for edge in self._edges():
            maker.Add(r1 * 1000, edge)
        maker.Build()
        return self._add("필렛", "Fillet", [(r1, 0)], result=maker.Shape())

    def InsertFeatureChamfer(self, options, kind, width, angle, *rest):
        from OCP.BRepFilletAPI import BRepFilletAPI_MakeChamfer
        assert abs(angle - math.pi / 4) < 1e-9
        maker = BRepFilletAPI_MakeChamfer(self.doc.shape)
        for edge in self._edges():
            maker.Add(width * 1000, edge)
        maker.Build()
        return self._add("모따기", "Chamfer", [(width, 0), (angle, 1)], result=maker.Shape())

    def InsertRefPlane(self, first, distance, *rest):
        base = next(f for f, _ in self.doc.selection if f.kind == "RefPlane")
        assert first in (8, 264)
        sign = -1 if first == 264 else 1

        def follow(f):
            f.offset = sign * f.dims[0].SystemValue * 1000
        self._add("평면", "RefPlane", [(distance, 0)], base=base.base, offset=sign * distance * 1000, follow=follow)
        return types.SimpleNamespace()                          # a RefPlane object without a Name

    def _repeat(self, moves, name, kind, dims):
        """moves(values of the feature's dimensions) -> transformations of the copies"""
        from solidworks_mcp.predesign import solid
        feats = [f for f, mark in self.doc.selection if mark == (1 if kind == "MirrorPattern" else 4)]
        assert feats and all(f.tool is not None for f in feats)
        made = lambda values: [(solid._moved(f.tool, move), f.adds) for f in feats for move in moves(values)]

        def follow(f):
            f.copies = made([d.SystemValue for d in f.dims])
        return self._add(name, kind, dims, copies=made([v for v, _ in dims]), follow=follow)

    def _axis(self):
        return next(f.base for f, mark in self.doc.selection if f.kind == "RefAxis" and mark == 1)

    def FeatureCircularPattern5(self, count, *rest):
        from OCP.gp import gp_Ax1, gp_Trsf
        from solidworks_mcp.predesign import solid
        axis = gp_Ax1(solid._pnt((0, 0, 0)), solid._dir(solid._unit(self._axis())))

        def moves(values):
            out = [gp_Trsf() for _ in range(1, round(values[0]))]
            for i, move in enumerate(out, 1):
                move.SetRotation(axis, 2 * math.pi * i / (len(out) + 1))
            return out
        return self._repeat(moves, "원형 패턴", "CirPattern", [(count, 2), (2 * math.pi, 1)])

    def FeatureLinearPattern5(self, count, spacing, count2, spacing2, reverse, *rest):
        from OCP.gp import gp_Trsf
        from solidworks_mcp.predesign import solid
        axis = self._axis()

        def moves(values):
            out = [gp_Trsf() for _ in range(1, round(values[0]))]
            for i, move in enumerate(out, 1):                   # the first direction tried is the wrong one
                move.SetTranslation(solid._vec(solid._unit(axis, (1 if reverse else -1) * i * values[2] * 1000)))
            return out
        return self._repeat(moves, "선형 패턴", "LPattern", [(count, 2), (0.05, 0), (spacing, 0)])

    def InsertMirrorFeature2(self, *flags):
        from OCP.gp import gp_Ax2, gp_Trsf
        from solidworks_mcp.predesign import solid
        plane = next(f for f, mark in self.doc.selection if mark == 2)
        move = gp_Trsf()
        move.SetMirror(gp_Ax2(solid._pnt((0, 0, 0)), solid._dir(solid._unit({"front": 2, "top": 1, "right": 0}[plane.base]))))
        return self._repeat(lambda values: [move], "대칭 복사", "MirrorPattern", [])


class Part(Com):
    def __init__(self, app, title):
        self.app, self.title, self.path, self.tree, self.selection, self.shape = app, title, "", [], [], None
        self.density, self.LengthUnit, self.dirty, self.calls, self.forced, self.MaterialIdName = 1000.0, 0, True, 0, 0, ""
        for name, base in (("정면", "front"), ("윗면", "top"), ("우측면", "right")):
            self.tree.append(Feature(self, name, "RefPlane", base=base))
        self.tree.append(Feature(self, "원점", "OriginProfileFeature"))
        self.Extension, self.SketchManager, self.FeatureManager = Extension(self), SketchManager(self), FeatureManager(self)
        self.equations = Equations(self)
        self.ConfigurationManager = types.SimpleNamespace(ActiveConfiguration=types.SimpleNamespace(Name="기본"))
        self.SelectionManager, self.ActiveView = SelectionManager(self), types.SimpleNamespace(EnableGraphicsUpdate=True)

    # --- selection and tree ---
    def pick(self, item, append, mark):
        self.selection = (self.selection if append else []) + [(item, mark)]
        return True

    def ClearSelection2(self, everything):
        self.selection = []

    def unique(self, stem):
        names = {f.Name for f in self.tree}
        return next(f"{stem}{i}" for i in itertools.count(1) if f"{stem}{i}" not in names)

    def FirstFeature(self):
        return self.tree[0]

    def FeatureByPositionReverse(self, index):
        return self.tree[-1 - index]

    def rebuild(self):
        from solidworks_mcp.predesign import solid
        shape = None
        for f in self.tree:
            if f.suppressed:
                continue
            if f.tool is not None:
                shape = f.tool if shape is None else solid._boolean("fuse" if f.adds else "cut", shape, f.tool)
            for tool, adds in getattr(f, "copies", ()):
                shape = solid._boolean("fuse" if adds else "cut", shape, tool)
            if getattr(f, "result", None) is not None:
                shape = f.result
        self.shape, self.dirty = shape, True

    def EditRebuild3(self):
        """Variables, dimensions, sketches and features in tree order. Fillets and shells keep the faces they were
        made with, so a part that has them only gets its numbers and sketches renewed."""
        self.equations.solve()
        fixed = any(getattr(f, "result", None) is not None for f in self.tree)
        for f in self.tree:
            if f.sketch is not None and f.kind == "ProfileFeature" and not f.sketch.forced:
                f.sketch.solve()
            elif f.follow is not None and not fixed:
                f.follow(f)
        if not fixed:
            dirty = self.dirty
            self.rebuild()
            self.dirty = dirty
        return True

    def EditSketch(self):
        self.SketchManager.ActiveSketch = self.selection[0][0].sketch

    # --- sketch relations and dimensions ---
    def SketchAddConstraints(self, name):
        sketch, items = self.SketchManager.ActiveSketch, [i for i, _ in self.selection]
        if name == "sgMERGEPOINTS":
            a, b = (sketch.root(i) for i in items)
            assert math.dist((a.X, a.Y), (b.X, b.Y)) < 1e-9, "merging points that are apart"
            if a is not b:
                sketch.joined[b.id] = a
            return
        sketch.relations.append((name, items))

    def _dimension(self, how, value, kind=0):
        sketch = self.SketchManager.ActiveSketch
        dim = Dimension(sketch, f"D{len(sketch.dims) + 1}", value, kind)
        dim.how, dim.items = how, [i for i, _ in self.selection]
        if how == "diameter":
            dim.Type2 = 6
        sketch.dims.append(dim)
        return dim

    def _apart(self, axis):
        a, b = ((0.0, 0.0) if i == "origin" else (i.X, i.Y) for i, _ in self.selection)
        return abs(a[axis] - b[axis])

    def AddHorizontalDimension2(self, x, y, z):
        return self._dimension("h", self._apart(0))

    def AddVerticalDimension2(self, x, y, z):
        return self._dimension("v", self._apart(1))

    def AddDiameterDimension2(self, x, y, z):
        return self._dimension("diameter", 2 * self.selection[0][0].radius)

    def AddDimension2(self, x, y, z):
        lines = [i for i, _ in self.selection]
        P = lambda p: (p.X, p.Y)
        if len(lines) == 1:
            return self._dimension("length", math.dist(*map(P, lines[0].points)))
        a, b = ([q - p for p, q in zip(P(s.points[0]), P(s.points[1]))] for s in lines)
        turn = a[0] * b[1] - a[1] * b[0]
        if abs(turn) < 1e-12:
            return self._dimension("gap", abs(_offset(P, lines[0], P(lines[1].points[0]))))
        return self._dimension("angle", abs(math.atan2(turn, a[0] * b[0] + a[1] * b[1])), 1)

    def Parameter(self, name):
        dim, _, owner = name.partition("@")
        for f in self.tree:
            if f.Name == owner:
                dims = f.sketch.dims if f.sketch else f.dims
                return next((d for d in dims if d.Name == dim), None)
        return None

    # --- features outside the feature manager ---
    def InsertAxis2(self, auto):
        bases = {f.base for f, _ in self.selection}
        axis = {frozenset(("front", "top")): "X", frozenset(("front", "right")): "Y", frozenset(("top", "right")): "Z"}[frozenset(bases)]
        self.tree.append(Feature(self, self.unique("축"), "RefAxis", base=axis))
        return True

    def InsertFeatureShell(self, thickness, outward):
        from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeThickSolid
        from solidworks_mcp.predesign.solid import shape_list
        maker = BRepOffsetAPI_MakeThickSolid()
        maker.MakeThickSolidByJoin(self.shape, shape_list([self.selection[0][0].shape]), -thickness * 1000, 1e-4)
        maker.Build()
        self.FeatureManager._add("쉘", "Shell", [(thickness, 0)], result=maker.Shape())

    # --- document queries ---
    def GetType(self):
        return 1

    def GetTitle(self):
        return self.title

    def GetPathName(self):
        return self.path

    def GetSaveFlag(self):
        return self.dirty

    def GetEquationMgr(self):
        return self.equations

    def GetModelViewNames(self):
        return ("*정면", "*후면", "*좌측면", "*우측면", "*윗면", "*아랫면", "*등각투상", "*부등각투상", "*이등각투상")

    def ShowNamedView2(self, name, number):
        pass

    def ViewZoomtofit2(self):
        pass

    def GraphicsRedraw2(self):
        assert self.ActiveView.EnableGraphicsUpdate and self.FeatureManager.EnableFeatureTree

    def GetBodies2(self, kind, visible):
        from solidworks_mcp.predesign import solid
        return [Body(self, s) for s in solid.solids(self.shape)] if self.shape is not None else None

    def GetPartBox(self, exact):
        return Body(self, self.shape).GetBodyBox()

    def SetMaterialPropertyName2(self, configuration, database, name):
        if name == "6061 합금":
            self.MaterialIdName, self.density = f"db|{name}|1", 2700.0

    def SaveAs(self, path):
        return self.SaveAs3(path, 0, 0) == 0

    def Save3(self, options, errors, warnings):
        assert hasattr(errors, "value") and hasattr(warnings, "value"), "type mismatch: the codes are output arguments"
        errors.value = 0 if self.path else 2
        self.dirty = self.dirty and not self.path
        return bool(self.path)

    def SetSaveFlag(self):
        self.dirty = True

    def SaveAs3(self, path, version, options):
        from pathlib import Path
        if path.lower().endswith(".png"):                       # blank while the view is not drawn
            from PIL import Image
            drawn = self.ActiveView.EnableGraphicsUpdate and self.shape is not None
            (Image.linear_gradient("L") if drawn else Image.new("L", (256, 256), 255)).convert("RGB").save(path)
            return 0
        dims = [(f.Name, d.Name, d.SystemValue) for f in self.tree for d in (f.sketch.dims if f.sketch else f.dims)]
        Path(path).write_bytes(repr((dims, [(f.Name, f.suppressed) for f in self.tree], self.equations.items)).encode())
        if not options & 2:
            self.path, self.dirty = path, False
        return 0


class Sheet(Com):
    def __init__(self, name, width, height):
        self.name, self.properties, self.tables = name, [12, 13, 1.0, 1.0, True, width, height, True], []

    def GetName(self):
        return self.name

    def GetProperties2(self):
        return tuple(self.properties)

    def SetProperties2(self, *values):
        self.properties = list(values)
        return True


class View(Com):
    def __init__(self, drawing, name, at=None):
        self.drawing, self.name, self.shown, self.Position, self.mode = drawing, name, [], at or (0.1, 0.1), 2

    @property
    def Position(self):
        return self.at

    @Position.setter
    def Position(self, spot):
        self.at = tuple(_plain(spot))                           # written as a variant array, read as a tuple

    def GetName2(self):
        return f"도면뷰{self.drawing.views.index(self)}"

    def GetNextView(self):
        i = self.drawing.views.index(self) + 1
        return self.drawing.views[i] if i < len(self.drawing.views) else None

    def GetFirstDisplayDimension5(self):
        return self.shown[0] if self.shown else None

    def SetDisplayMode3(self, use_parent, mode, facetted, edges):
        self.mode = mode
        return True


class Shown(Com):
    """A model dimension on a drawing view, and its annotation. Its texts belong to the model."""

    def __init__(self, view, dim):
        self.view, self.dim, self.precision = view, dim, None

    @property
    def texts(self):
        return self.dim.texts

    def GetText(self, part):
        return self.texts.get(part, "")

    def GetDimension2(self, index):
        return self.dim

    def GetAnnotation(self):
        return self

    def Select3(self, append, data):
        return False                                            # what SolidWorks 2025 answers through late binding

    def Select2(self, append, mark):
        drawing = self.view.drawing
        drawing.selection = (drawing.selection if append else []) + [self]
        return True

    def SetText(self, part, text):
        self.texts[part] = text

    def SetPrecision3(self, *places):
        self.precision = places
        return 0

    def GetNext5(self):
        i = self.view.shown.index(self) + 1
        return self.view.shown[i] if i < len(self.view.shown) else None


class Table(Com):
    def __init__(self, rows, columns):
        self.cells, self.widths, self.heights = [[""] * columns for _ in range(rows)], {}, {}

    def SetColumnWidth(self, column, width, option):
        self.widths[column] = width

    def SetRowHeight(self, row, height, option):
        self.heights[row] = height

    def Put_Text(self, row, column, text):
        self.cells[row][column] = text


class Note(Com):
    def GetAnnotation(self):
        return self

    def SetPosition2(self, x, y, z):
        return True


class Drawing(Com):
    def __init__(self, app, title, width, height):
        self.app, self.title, self.path, self.dirty = app, title, "", True
        self.sheets, self.active, self.notes, self.picked, self.selection = [Sheet("시트1", width, height)], 0, [], None, []
        self.views, self.Extension, self.fonts, self.arranged = [View(self, "시트1")], self, {}, []

    def SelectByID2(self, name, kind, x, y, z, append, mark, callout, option):
        self.picked = next((v for v in self.views if kind == "DRAWINGVIEW" and v.GetName2() == name), None)
        return self.picked is not None

    def GetUserPreferenceTextFormat(self, index, option):
        return self.fonts.get(index) or types.SimpleNamespace(TypeFaceName="Century Gothic", CharHeight=0.0035)

    def SetUserPreferenceTextFormat(self, index, option, value):
        self.fonts[index] = value
        return True

    def DeleteSelection2(self, option):
        for item in self.selection:
            item.view.shown.remove(item)
        self.selection = []
        return True

    def AlignDimensions(self, kind, value):
        assert len({item.view.name for item in self.selection}) == 1, "select the dimensions of one view"
        self.arranged.append(self.selection[0].view.name)
        return True

    def ActivateView(self, name):
        return any(v.GetName2() == name for v in self.views)

    def CreateUnfoldedViewAt3(self, x, y, z, not_aligned):
        assert self.picked is not None, "select the view to project from"
        (u, v), base = self.picked.Position, self.picked.name
        assert not self.sheets[0].properties[4] and (abs(u - x) < 1e-9) != (abs(v - y) < 1e-9)
        side = "위" if y > v else "아래" if y < v else "오른쪽" if x > u else "왼쪽"
        self.views.append(View(self, f"{base} {side}", (x, y)))
        return self.views[-1]

    def GetType(self):
        return 3

    def GetTitle(self):
        return self.title

    def GetPathName(self):
        return self.path

    def GetSaveFlag(self):
        return self.dirty

    def GetCurrentSheet(self):
        return self.sheets[self.active]

    def GetFirstView(self):
        return self.views[0]

    def _model(self, path):
        return next((d for d in self.app.documents if d.path == path), None)

    def Create3rdAngleViews2(self, path):
        self.model = self._model(path)
        if self.model is None:
            return False
        self._scale_for_first_view()
        self.views += [View(self, n) for n in ("정면도", "평면도", "우측면도")]
        return True

    def CreateDrawViewFromModelView3(self, path, name, x, y, z):
        self.model = self._model(path)
        if name not in self.model.GetModelViewNames():
            return None
        self._scale_for_first_view()
        self.views.append(View(self, name, (x, y)))
        return self.views[-1]

    def _scale_for_first_view(self):
        """Option "automatically scale new drawing views": the first view changes the scale of the sheet."""
        if len(self.views) == 1 and self.app.toggles.get(86):
            self.sheets[0].properties[2:4] = [4.0, 1.0]

    def ClearSelection2(self, everything):
        self.picked, self.selection = None, []

    def InsertModelAnnotations3(self, option, types, all_views, once, hidden, placement):
        """Into the selected view: sketch dimensions in the first one, those of features in the next."""
        assert self.picked is not None and not all_views and once
        there = {id(s.dim) for v in self.views for s in v.shown}
        flat = not there
        self.picked.shown += [Shown(self.picked, d) for f in self.model.tree for d in (f.sketch.dims if f.sketch else f.dims)
                              if id(d) not in there and bool(f.sketch) == flat]

    def InsertNote(self, text):
        self.notes.append(text)
        return Note()

    def NewSheet3(self, name, paper, template, up, down, first_angle, file, width, height, view):
        self.sheets.append(Sheet(name, width, height))
        self.active = len(self.sheets) - 1
        return True

    def ActivateSheet(self, name):
        self.active = [s.name for s in self.sheets].index(name)
        return True

    def InsertTableAnnotation2(self, anchored, x, y, anchor, template, rows, columns):
        self.sheets[self.active].tables.append(Table(rows, columns))
        return self.sheets[self.active].tables[-1]

    def EditRebuild3(self):
        return True

    def SaveAs3(self, path, version, options):
        """The PDF export of SolidWorks 2025 answers 1 on Korean text in its default font: a file without model edges."""
        from pathlib import Path
        texts = self.notes + [c for s in self.sheets for t in s.tables for row in t.cells for c in row]
        korean = any(ord(c) > 0x1100 for text in texts for c in text)
        bad = path.lower().endswith(".pdf") and korean and any(self.GetUserPreferenceTextFormat(i, 0).TypeFaceName != "굴림" for i in (0, 7))
        Path(path).write_text(self.title, encoding="utf-8")
        if not options & 2:
            self.path, self.dirty = path, False
        return int(bad)


class App(Com):
    """The SldWorks.Application object."""

    def __init__(self, template):
        self.template, self.documents, self.toggles, self.ActiveDoc = str(template), [], {10: True, 86: True}, None
        self.commands, self.numbers, self.closed = 0, {38: 0.5}, {}

    @property
    def CommandInProgress(self):
        return self.commands > 0

    @CommandInProgress.setter
    def CommandInProgress(self, on):
        """SolidWorks counts: every True needs its own False."""
        self.commands = max(0, self.commands + (1 if on else -1))

    StartupProcessCompleted = True

    def GetCurrentLicenseType(self):
        return 7                                                # swLicenseType_Full_Premium

    def RevisionNumber(self):
        return "33.1.0"

    def GetExecutablePath(self):
        return "C:\\SolidWorks"

    def GetUserPreferenceStringValue(self, key):
        from pathlib import Path
        return self.template if key == 8 else str(Path(self.template).with_suffix({9: ".asmdot", 10: ".drwdot"}[key]))

    def GetUserPreferenceToggle(self, key):
        return self.toggles.get(key, False)

    def SetUserPreferenceToggle(self, key, state):
        self.toggles[key] = state

    def GetUserPreferenceDoubleValue(self, key):
        return self.numbers[key]

    def SetUserPreferenceDoubleValue(self, key, value):
        self.numbers[key] = value
        return True

    def NewDocument(self, template, paper, width, height):
        if template.endswith(".drwdot"):
            doc = Drawing(self, f"도면{len(self.documents) + 1}", width, height)
        else:
            doc = Part(self, f"파트{len(self.documents) + 1}")
        self.ActiveDoc = doc
        self.documents.append(doc)
        return doc

    def GetDocuments(self):
        return tuple(self.documents)

    def ActivateDoc3(self, title, silent, option, errors):
        self.ActiveDoc = next(d for d in self.documents if d.GetTitle() == title)
        return self.ActiveDoc

    def CloseDoc(self, title):
        for doc in self.documents:
            if doc.GetTitle() == title and doc.path:
                self.closed[doc.path] = doc
                for dim in [d for f in doc.tree for d in (f.sketch.dims if f.sketch else f.dims)] if isinstance(doc, Part) and doc.dirty else ():
                    dim.Tolerance, dim.texts = Tolerance(doc), {}               # never saved, so never there again
                doc.dirty = False
        self.documents = [d for d in self.documents if d.GetTitle() != title]
        self.ActiveDoc = self.documents[-1] if self.documents else None

    def OpenDoc6(self, path, kind, options, configuration, errors, warnings):
        self.ActiveDoc = self.closed.pop(path)
        self.documents.append(self.ActiveDoc)
        return self.ActiveDoc

    def GetMathUtility(self):
        class Utility(Com):
            def CreatePoint(self, values):
                x, y, z = _plain(values)

                class MathPoint(Com):
                    def MultiplyTransform(self, transform):
                        return types.SimpleNamespace(ArrayData=transform.apply(x, y, z))
                return MathPoint()
        return Utility()
