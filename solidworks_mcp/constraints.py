"""Fully defined sketches: find the ones that are not, define them, and draw new ones that are.

A sketch counts as finished only when SolidWorks itself reports "fully defined". New sketches (class
Sketch) get relations and named dimensions tied to the origin, so every size can be read, changed and
compared by name (width@plate, pitch_x@bolts).
"""
from __future__ import annotations

import math
import re

from . import sizes
from .com import NOCALL, arr, as_interface, call, const, default_plane_name, enums, origin_name, pick, select, select_origin, selected_count, snapped, switched, val
from .predesign.spec import Q, spokes

UNDER, FULLY, OVER = 2, 3, 4                                  # swConstrainedStatus_e
STATUS = {1: "unknown", UNDER: "under", FULLY: "fully", OVER: "over", 5: "no solution", 6: "invalid", 7: "autosolve off"}
MM = 1e-3


class SketchError(RuntimeError):
    """A sketch could not be fully defined."""


# ----------------------------------------------------------------------------------------
# existing sketches
# ----------------------------------------------------------------------------------------
def audit(doc, basis=None):
    """Sketch status and 0/5 numbers of the active document (read only).

    {sketches, fully, open: [{sketch, status}], dimensions, on_grid, justified, off_grid: [{name, value, suggest}]}
    """
    from .revision.capture import SKETCH_TYPES, dimensions_of, sketch_status, walk
    states, dims, seen = {}, [], set()
    for feat, kind in walk(doc):
        if kind in SKETCH_TYPES:
            states[feat.Name] = sketch_status(feat) or "unknown"
        try:
            found = dimensions_of(feat)
        except Exception:
            continue
        for dim in found:
            if dim["name"] not in seen and not dim.get("driven"):
                seen.add(dim["name"])
                dims.append(dim)
    result = sizes.audit(dims, basis)
    return {"sketches": len(states), "fully": sum(s == "fully" for s in states.values()),
            "open": [{"sketch": n, "status": s} for n, s in states.items() if s != "fully"],
            "dimensions": result["checked"], "on_grid": result["on_grid"], "justified": result["justified"],
            "off_grid": result["off_grid"]}


def _relation_mask(sw):
    """Horizontal and vertical relations only; equal or parallel guesses would hide the real intent."""
    return const(sw, "swSketchFullyDefineRelationType_Horizontal", 2) | const(sw, "swSketchFullyDefineRelationType_Vertical", 1)


def define_open_sketch(sw, doc):
    """Add the missing relations and dimensions to the sketch being edited; returns the new status."""
    sketch = val(doc.SketchManager, "ActiveSketch")
    if int(val(sketch, "GetConstrainedStatus")) != UNDER:
        return STATUS.get(int(val(sketch, "GetConstrainedStatus")), "unknown")
    call(doc, "ClearSelection2", True)
    select_origin(doc, mark=6)                                # 2 = horizontal datum, 4 = vertical datum
    call(doc.SketchManager, "FullyDefineSketch", True, True, _relation_mask(sw), True, 1, NOCALL, 1, NOCALL, 1, 1)
    call(doc, "ClearSelection2", True)
    return STATUS.get(int(val(sketch, "GetConstrainedStatus")), "unknown")


def define(sw, doc, names=None):
    """Fully define existing sketches (all open ones, or the named ones). Returns [{sketch, before, after}]."""
    from .revision.capture import SKETCH_TYPES, sketch_status, walk
    targets = [(f, sketch_status(f)) for f, kind in walk(doc) if kind == SKETCH_TYPES[0]]
    out = []
    with quiet_dimensions(sw):
        for feat, before in targets:
            if (names and feat.Name not in names) or (not names and before != "under"):
                continue
            entry = {"sketch": feat.Name, "before": before}
            if before == "under":
                call(doc, "ClearSelection2", True)
                pick(feat)
                val(doc, "EditSketch")
                try:
                    entry["after"] = define_open_sketch(sw, doc)
                finally:
                    call(doc.SketchManager, "InsertSketch", True)
            else:
                entry["after"] = before
            out.append(entry)
    return out


def fix(doc, entities):
    """The Fix relation for sketch entities that were drawn from computed points."""
    call(doc, "ClearSelection2", True)
    for entity in entities:
        if not pick(entity, True):
            raise SketchError("cannot select a sketch entity to fix it")
    call(doc, "SketchAddConstraints", "sgFIXED")
    call(doc, "ClearSelection2", True)


def quiet_dimensions(sw):
    """No dialogs while dimensions are added; the user's options come back afterwards."""
    wanted = {const(sw, "swInputDimValOnCreate", 10): False}
    try:
        for name, value in enums(sw).items():                 # "over defining dimension" prompt, named differently per release
            low = name.lower()
            if "overdefin" in low and "prompt" in low:
                wanted[int(value)] = False
    except Exception:
        pass
    return switched(sw, wanted)


# ----------------------------------------------------------------------------------------
# new sketches
# ----------------------------------------------------------------------------------------
def _q(value):
    """Plain numbers become sizes with their own text; sizes of a spec pass through."""
    return value if isinstance(value, Q) else Q(float(value), f"{float(value):.10g}")


def _pair(values):
    return tuple(_q(v) for v in values)


def _length(q):
    """Expression of a distance. A dimension is never negative: the side is in the drawing, so the sign goes."""
    text = q.expr.strip()
    if q.value >= 0:
        return text
    return text[1:].strip() if text[0] == "-" and not re.search(r"[-+]", text[1:]) else f"0-({text})"


def _sum(a, b):
    """Coordinate a shifted by b, as value and expression."""
    return a if not b.value else type(a)(a.value + b.value, f"({a.expr})+({b.expr})")


_FRAMES = {"front": lambda u, v: (u, v, 0.0), "top": lambda u, v: (u, 0.0, v), "right": lambda u, v: (0.0, u, v)}


class Sketch:
    """One new 2D sketch in plane coordinates (mm) that ends fully defined.

        with Sketch(sw, doc, "front", "plate sketch") as s:
            s.rectangle((0, 0), (80, 60))
            s.circle((0, 0), 22)
        s.feature, s.status

    plane is "front" (x, y), "top" (x, z) or "right" (y, z), or the name of another plane together with
    to_model(u, v) -> model point in mm. The sketch axes of the Top and Right planes run differently from the
    model axes; the caller never has to care.
    """

    def __init__(self, sw, doc, plane, name, to_model=None):
        if to_model is None:
            if plane not in _FRAMES:
                raise SketchError(f"plane is front, top or right; for '{plane}' give to_model as well")
            plane, to_model = default_plane_name(doc, plane), _FRAMES[plane]
        self.sw, self.doc, self.plane, self.name, self.to_model = sw, doc, plane, name, to_model
        self.sm, self.names, self.feature, self.status, self.expressions = doc.SketchManager, {}, None, None, {}

    # --- open and close ----------------------------------------------------------------------------------
    def __enter__(self):
        call(self.doc, "ClearSelection2", True)
        if not select(self.doc, self.plane, "PLANE"):
            raise SketchError(f"cannot select the plane {self.plane}")
        self._quiet, self._origin_name = quiet_dimensions(self.sw).__enter__(), origin_name(self.doc)
        call(self.sm, "InsertSketch", True)
        self.sketch = val(self.sm, "ActiveSketch")
        if self.sketch is None:
            raise SketchError(f"{self.name}: the sketch did not open")
        mathutil, transform = val(self.sw, "GetMathUtility"), val(self.sketch, "ModelToSketchTransform")

        def image(u, v):
            from .com import arr
            point = call(mathutil, "CreatePoint", arr([c * MM for c in self.to_model(u, v)]))
            return tuple(call(point, "MultiplyTransform", transform).ArrayData)[:2]
        origin, along_u, along_v = image(0, 0), image(1000, 0), image(0, 1000)
        self._origin = origin
        self._u = tuple(round(b - a, 9) for a, b in zip(origin, along_u))       # metres of sketch per metre of model
        self._v = tuple(round(b - a, 9) for a, b in zip(origin, along_v))
        self.u_is_horizontal = abs(self._u[0]) > abs(self._u[1])
        self.sm.AddToDB = True                                                   # exact coordinates, no snapping
        self._outer = 0.0
        return self

    def __exit__(self, kind, exc, tb):
        try:
            self.sm.AddToDB = False
            if kind is None:
                state = int(val(self.sketch, "GetConstrainedStatus"))
                self.status = STATUS.get(state, "unknown") if state != UNDER else define_open_sketch(self.sw, self.doc)
        finally:
            call(self.sm, "InsertSketch", True)
            self._quiet.__exit__()
        if kind is None:
            self.feature = call(self.doc, "FeatureByPositionReverse", 0)
            self.feature.Name = self.name
            if self.status != "fully":
                raise SketchError(f"{self.name}: the sketch is {self.status} defined, not fully defined")
        return False

    # --- drawing -----------------------------------------------------------------------------------------
    def xy(self, p):
        u, v = p[0] * MM, p[1] * MM
        return (self._origin[0] + u * self._u[0] + v * self._v[0], self._origin[1] + u * self._u[1] + v * self._v[1])

    def _create(self, method, *args):
        seg = call(self.sm, method, *args)
        if seg is None:                                                          # seen on SolidWorks 2025: nothing appears in this mode
            seg = snapped(self.sm, method, *args)
        if seg is None:
            raise SketchError(f"{self.name}: SolidWorks did not draw anything for {method}")
        return seg

    def line(self, a, b, construction=False):
        self._reach(a, b)
        seg = self._create("CreateLine", *self.xy(a), 0.0, *self.xy(b), 0.0)
        if construction:
            seg.ConstructionGeometry = True
        return seg

    def round(self, centre, diameter, construction=False):
        r = diameter / 2
        self._reach((centre[0] - r, centre[1] - r), (centre[0] + r, centre[1] + r))
        seg = self._create("CreateCircleByRadius", *self.xy(centre), 0.0, r * MM)
        if construction:
            seg.ConstructionGeometry = True
        return seg

    def arc(self, centre, a, b):
        """Half circle from a to b, counter-clockwise in plane coordinates."""
        turn = self._u[0] * self._v[1] - self._u[1] * self._v[0]                 # the sketch may be mirrored
        return self._create("CreateArc", *self.xy(centre), 0.0, *self.xy(a), 0.0, *self.xy(b), 0.0, 1 if turn > 0 else -1)

    def point(self, p):
        return self._create("CreatePoint", *self.xy(p), 0.0)

    def _end(self, seg, member, *owners):
        """An end or centre point. Lines and arcs come back as general segments; when late binding stops there, the
        point is read through the line's or arc's own interface."""
        try:
            return val(seg, member)
        except Exception as error:
            for owner in owners:
                try:
                    return val(as_interface(self.sw, seg, owner), member)
                except Exception:
                    continue
            raise SketchError(f"{self.name}: {member} is not available: {error}") from error

    def start(self, seg):
        return self._end(seg, "GetStartPoint2", "ISketchLine", "ISketchArc")

    def end(self, seg):
        return self._end(seg, "GetEndPoint2", "ISketchLine", "ISketchArc")

    def centre(self, seg):
        return self._end(seg, "GetCenterPoint2", "ISketchArc")

    def _reach(self, *points):
        self._outer = max([self._outer] + [abs(c) for p in points for c in p])

    # --- relations and dimensions ------------------------------------------------------------------------
    def relate(self, relation, *entities):
        """Add a relation; entities are sketch objects or the string "origin"."""
        call(self.doc, "ClearSelection2", True)
        for i, entity in enumerate(entities):
            ok = select_origin(self.doc, bool(i), name=self._origin_name) if isinstance(entity, str) else pick(entity, bool(i))
            if not ok:
                raise SketchError(f"{self.name}: cannot select an entity for {relation}")
        call(self.doc, "SketchAddConstraints", relation)
        call(self.doc, "ClearSelection2", True)

    def merge(self, p, q):
        """Join two sketch points unless SolidWorks already made them one."""
        if tuple(val(p, "GetID")) != tuple(val(q, "GetID")):
            self.relate("sgMERGEPOINTS", p, q)

    def dimension(self, how, role, q, at, *entities):
        """Driving dimension with the value of q. how: size, u, v (distance along that axis), diameter or angle.
        role names it (width -> width@sketch)."""
        call(self.doc, "ClearSelection2", True)
        for i, entity in enumerate(entities):
            ok = select_origin(self.doc, bool(i), name=self._origin_name) if isinstance(entity, str) else pick(entity, bool(i))
            if not ok:
                raise SketchError(f"{self.name}: cannot select an entity for {role}")
        horizontal = (how == "u") == self.u_is_horizontal
        method = {"size": "AddDimension2", "angle": "AddDimension2", "diameter": "AddDiameterDimension2"}.get(
            how, "AddHorizontalDimension2" if horizontal else "AddVerticalDimension2")
        display = call(self.doc, method, *[c * MM for c in self.to_model(*at)])
        call(self.doc, "ClearSelection2", True)
        if display is None:
            raise SketchError(f"{self.name}: the dimension {role} was not created")
        count = self.names[role] = self.names.get(role, 0) + 1
        dim = call(display, "GetDimension2", 0)
        dim.Name = role if count == 1 else f"{role}{count}"
        value = math.radians(abs(q.value)) if how == "angle" else abs(q.value) * MM
        if abs(float(dim.SystemValue) - value) > 1e-12:                          # the exact number, not what was measured
            dim.SystemValue = value
        self.expressions[dim.Name] = _length(q)
        return dim

    def _outside(self):
        """Stack the dimension texts outside the outline."""
        self._outer += max(6.0, 0.06 * self._outer)
        return self._outer

    def place(self, point, at, roles=("x", "y")):
        """Tie a sketch point to the origin: coincident, aligned, or with one dimension per direction."""
        u, v = at
        if abs(u.value) < 1e-9 and abs(v.value) < 1e-9:
            return self.relate("sgCOINCIDENT", point, "origin")
        for axis, q in (("u", u), ("v", v)):
            if abs(q.value) < 1e-9:                                              # same u as the origin: stacked along v
                stacked_vertically = (axis == "u") == self.u_is_horizontal
                self.relate("sgVERTPOINTS2D" if stacked_vertically else "sgHORIZPOINTS2D", point, "origin")
            else:
                out = self._outside()
                text = (u.value / 2, -out) if axis == "u" else (-out, v.value / 2)
                self.dimension(axis, roles[0 if axis == "u" else 1], q, text, point, "origin")

    def align(self, segment, a, b):
        """Horizontal or vertical relation for an axis-parallel segment; True when one was added."""
        for axis in (0, 1):
            if abs(a[axis] - b[axis]) < 1e-9:                                    # constant u: runs along v
                vertical = (axis == 0) == self.u_is_horizontal
                self.relate("sgVERTICAL2D" if vertical else "sgHORIZONTAL2D", segment)
                return True
        return False

    # --- shapes ------------------------------------------------------------------------------------------
    def rectangle(self, centre, size, anchor=None, first=None, construction=False, roles=("width", "height"), place=True):
        """Centre rectangle. anchor: an existing sketch point at the centre; first: an earlier equal rectangle."""
        centre, size = _pair(centre), _pair(size)
        (u, v), (w, h) = (centre[0].value, centre[1].value), (size[0].value, size[1].value)
        corners = [(u - w / 2, v - h / 2), (u + w / 2, v - h / 2), (u + w / 2, v + h / 2), (u - w / 2, v + h / 2)]
        sides = [self.line(a, b, construction) for a, b in zip(corners, corners[1:] + corners[:1])]
        diagonal = self.line(corners[0], corners[2], True)
        for i, side in enumerate(sides):
            self.merge(self.end(side), self.start(sides[(i + 1) % 4]))
            self.align(side, corners[i], corners[(i + 1) % 4])
        self.merge(self.start(diagonal), self.start(sides[0]))
        self.merge(self.end(diagonal), self.start(sides[2]))
        if anchor is None and place:
            if abs(u) < 1e-9 and abs(v) < 1e-9:
                self.relate("sgATMIDDLE", diagonal, "origin")
            else:
                anchor = self.point((u, v))
                self.place(anchor, centre)
        if anchor is not None:
            self.relate("sgATMIDDLE", diagonal, anchor)
        if first:
            self.relate("sgSAMELENGTH", sides[0], first[0])
            self.relate("sgSAMELENGTH", sides[1], first[1])
        else:
            out = self._outside()
            self.dimension("size", roles[0], size[0], (u, v - out), sides[0])
            self.dimension("size", roles[1], size[1], (u + out, v), sides[1])
        return sides

    def circle(self, centre, diameter, anchor=None, first=None, role="d"):
        centre, diameter = _pair(centre), _q(diameter)
        circle = self.round((centre[0].value, centre[1].value), diameter.value)
        middle = self.centre(circle)
        if anchor is not None:
            self.merge(middle, anchor)
        else:
            self.place(middle, centre)
        if first is not None:
            self.relate("sgSAMELENGTH", circle, first)
        else:
            reach = diameter.value * 0.75 + 4
            self.dimension("diameter", role, diameter, (centre[0].value + reach, centre[1].value + reach), circle)
        return circle

    def slot(self, centre, size, angle=0, anchor=None, first=None):
        """Straight slot: size is (distance between the arc centres, width); angle 0 along u, 90 along v."""
        centre, size = _pair(centre), _pair(size)
        u, v, half, r = centre[0].value, centre[1].value, size[0].value / 2, size[1].value / 2
        c, s = (1, 0) if angle == 0 else (0, 1)
        at = lambda along, across: (u + along * c - across * s, v + along * s + across * c)
        low, high = self.line(at(-half, -r), at(half, -r)), self.line(at(half, r), at(-half, r))
        right, left = self.arc(at(half, 0), at(half, -r), at(half, r)), self.arc(at(-half, 0), at(-half, r), at(-half, -r))
        spine = self.line(at(-half, 0), at(half, 0), True)
        for a, b in ((self.end(low), self.start(right)), (self.end(right), self.start(high)),
                     (self.end(high), self.start(left)), (self.end(left), self.start(low)),
                     (self.start(spine), self.centre(left)), (self.end(spine), self.centre(right))):
            self.merge(a, b)
        for side in (low, high):
            self.relate("sgTANGENT", side, right)
            self.relate("sgTANGENT", side, left)
        self.relate("sgSAMELENGTH", left, right)
        self.align(spine, at(-half, 0), at(half, 0))
        if anchor is None and abs(u) < 1e-9 and abs(v) < 1e-9:
            self.relate("sgATMIDDLE", spine, "origin")
        else:
            if anchor is None:
                anchor = self.point((u, v))
                self.place(anchor, centre)
            self.relate("sgATMIDDLE", spine, anchor)
        if first:
            self.relate("sgSAMELENGTH", spine, first[0])
            self.relate("sgSAMELENGTH", right, first[1])
        else:
            out = self._outside()
            self.dimension("size", "length", size[0], at(0, -out), spine)
            self.dimension("diameter", "slot_width", size[1], at(half + out, 0), right)
        return spine, right

    def polygon(self, points, roles=("x", "y"), axis_line=None):
        """Closed outline with coordinate dimensions from the origin: one per distinct u and one per distinct v."""
        points = [_pair(p) for p in points]
        pts = [(p[0].value, p[1].value) for p in points]
        n = len(pts)
        sides = [self.line(pts[i], pts[(i + 1) % n]) for i in range(n)]
        corner = [self.start(side) for side in sides]
        for i, side in enumerate(sides):
            self.merge(self.end(side), corner[(i + 1) % n])
        group = [{i: i for i in range(n)}, {i: i for i in range(n)}]

        def root(axis, i):
            while group[axis][i] != i:
                i = group[axis][i]
            return i
        for i, side in enumerate(sides):
            j = (i + 1) % n
            for axis in (0, 1):
                if abs(pts[i][axis] - pts[j][axis]) < 1e-9:
                    self.align(side, pts[i], pts[j])
                    group[axis][root(axis, j)] = root(axis, i)
                    break
        anchored = set()                                                         # coordinates already fixed at the origin
        zero = next((k for k in range(n) if abs(pts[k][0]) < 1e-9 and abs(pts[k][1]) < 1e-9), None)
        if zero is not None:
            self.relate("sgCOINCIDENT", corner[zero], "origin")
            anchored = {(0, root(0, zero)), (1, root(1, zero))}
        for axis, name in ((0, "u"), (1, "v")):
            for i in (i for i in range(n) if root(axis, i) == i and (axis, i) not in anchored):
                members = [k for k in range(n) if root(axis, k) == i]
                k = min(members, key=lambda m: abs(pts[m][1 - axis]))            # the corner nearest to the origin line
                q = points[k][axis]
                if abs(q.value) < 1e-9:
                    vertical = (axis == 0) == self.u_is_horizontal
                    self.relate("sgVERTPOINTS2D" if vertical else "sgHORIZPOINTS2D", corner[k], "origin")
                    continue
                out = self._outside()
                text = (q.value / 2, -out) if axis == 0 else (-out, q.value / 2)
                self.dimension(name, roles[axis], q, text, corner[k], "origin")
        return sides, corner

    def outline(self, segments):
        """Closed outline from computed points (a tooth space): arcs, lines and splines in plane coordinates, mm.

        The flank is a calculated curve, so there is no handful of sizes to give it: the outline is fixed where it was
        calculated, and nothing can drag it out of shape."""
        turn, made = 1 if self._u[0] * self._v[1] - self._u[1] * self._v[0] > 0 else -1, []
        for s in segments:
            if s["type"] == "arc":
                self._reach(s["start"], s["end"])
                made.append(self._create("CreateArc", *self.xy(s["center"]), 0.0, *self.xy(s["start"]), 0.0, *self.xy(s["end"]), 0.0,
                                         turn if s["ccw"] else -turn))
            elif len(s["points"]) > 2:
                self._reach(*s["points"])
                made.append(self._create("CreateSpline2", arr([c for p in s["points"] for c in (*self.xy(p), 0.0)]), False))
            else:
                made.append(self.line(*s["points"]))
        fix(self.doc, made)
        return made

    def draw(self, shape):
        """A shape of the pre-design spec with its grid or polar repetition."""
        kind = shape["kind"]
        if kind == "poly":
            return self.polygon([tuple(_sum(c, by) for c, by in zip(p, shape["at"])) for p in shape["points"]])

        def one(centre, anchor=None, first=None):
            if kind == "circle":
                return self.circle(centre, shape["d"], anchor, first)
            if kind == "rect":
                return self.rectangle(centre, shape["size"], anchor, first)
            return self.slot(centre, shape["size"], shape["angle"], anchor, first)
        if "grid" in shape:
            frame = self.rectangle(shape["at"], shape["grid"], construction=True, roles=("pitch_x", "pitch_y"))
            anchors = [self.start(side) for side in frame]
            u, v, du, dv = shape["at"][0].value, shape["at"][1].value, shape["grid"][0].value / 2, shape["grid"][1].value / 2
            centres = [(u - du, v - dv), (u + du, v - dv), (u + du, v + dv), (u - du, v + dv)]
        elif "polar" in shape:
            anchors, centres = self._polar(shape["at"], *shape["polar"])
        else:
            return one(shape["at"])
        first = None
        for anchor, centre in zip(anchors, centres):
            made = one(centre, anchor, first)
            first = first or made
        return first

    def _polar(self, at, count, circle, start):
        """Pitch circle with one construction spoke per hole; returns the spoke ends and their coordinates."""
        u, v, r, n = at[0].value, at[1].value, circle.value / 2, int(count.value)
        ring = self.round((u, v), circle.value, True)
        hub = self.centre(ring)
        self.place(hub, at)
        self.dimension("diameter", "pcd", circle, (u + r + 8, v + r + 8), ring)
        angles = [start.value + 360.0 * i / n for i in range(n)]
        ends = [(u + r * math.cos(math.radians(a)), v + r * math.sin(math.radians(a))) for a in angles]
        lines = [self.line((u, v), end, True) for end in ends]
        tips = [self.end(line) for line in lines]
        for line, tip in zip(lines, tips):
            self.merge(self.start(line), hub)
            self.relate("sgCOINCIDENT", tip, ring)
        for i, turn in enumerate(spokes(start, count)):
            if turn is None:
                self.align(lines[i], (u, v), ends[i])
                continue
            if i:
                previous, before = lines[i - 1], angles[i - 1]
            else:                                                                # nothing to measure from yet: a line along u
                previous, before = self.line((u, v), (u + r, v), True), 0.0
                self.merge(self.start(previous), hub)
                self.relate("sgCOINCIDENT", self.end(previous), ring)
                self.align(previous, (u, v), (u + r, v))
            if turn == 180.0:                                                    # one line through the hub: no angle to measure
                self.relate("sgPARALLEL", previous, lines[i])
                continue
            # The number of holes is drawn, not a dimension: the angle between them stays a plain number.
            middle, reach = math.radians(before + turn / 2), r * 0.45
            self.dimension("angle", "angle", start if not i and turn == start.value else _q(abs(turn)),
                           (u + reach * math.cos(middle), v + reach * math.sin(middle)), previous, lines[i])
        return tips, ends


def plane_name(doc, plane):
    return default_plane_name(doc, {"XY": "front", "XZ": "top", "YZ": "right"}[plane])


__all__ = ["Sketch", "SketchError", "audit", "define", "define_open_sketch", "quiet_dimensions", "plane_name", "origin_name", "selected_count"]
