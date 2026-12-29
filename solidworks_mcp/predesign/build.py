"""Build a checked pre-design as native SolidWorks features.

The Python solid is the reference: after every feature the native volume and centre of mass must match
it. A direction that came out the wrong way is turned once; anything else stops the build at the feature
that differs, with both numbers. Every sketch has to be fully defined.
"""
from __future__ import annotations

import math
import re
import time

from .. import native
from ..com import call, const, new_document, pick, still, strings, val
from ..constraints import Sketch, plane_name, quiet_dimensions
from .solid import to3d
from .spec import AXES, PLANES, Q, SpecError

MM = 1e-3
_LIBRARY = {  # spec material -> names in the SolidWorks library (English and Korean installs)
    "AL6061": ("6061 Alloy", "6061 합금"), "AL7075": ("7075-T6 (SN)", "7075-T6(SN)"), "AL5052": ("5052-H32",),
    "SUS304": ("AISI 304",), "SS400": ("ASTM A36 Steel", "ASTM A36 강"), "S45C": ("AISI 1045 Steel, cold drawn", "AISI 1045 강, 냉간 인발"),
    "ABS": ("ABS",), "BRASS": ("Brass", "황동"),
}


class BuildError(RuntimeError):
    """The native model does not follow the pre-design; the message names the feature."""


def _mass(doc):
    """(volume mm3, centre mm); (0, None) while there is no body."""
    if not native.solid_bodies(doc):
        return 0.0, None
    props = val(doc.Extension, "CreateMassProperty")
    return props.Volume * 1e9, [c * 1000.0 for c in props.CenterOfMass]


class _Builder:
    def __init__(self, sw, doc, design, result):
        self.sw, self.doc, self.design, self.result = sw, doc, design, result
        self.expected = {s["id"]: s for s in result["steps"]}
        self.made, self.planes, self.sketches, self.links, self.log = {}, {}, {}, {}, []
        self.before = (0.0, None)

    # --- comparison with the Python solid ----------------------------------------------------------------
    def matches(self, fid):
        want, (volume, centre) = self.expected[fid], _mass(self.doc)
        change = abs(want["volume_mm3"] - self.before[0])
        self.last_error = f"{fid}: SolidWorks volume {volume:.3f} mm3, expected {want['volume_mm3']:.3f}"
        if centre is None or abs(volume - want["volume_mm3"]) > max(0.005 * change, 2e-6 * want["volume_mm3"], 1e-3):
            return False
        if math.dist(centre, want["center_mm"]) > 0.005 + 1e-6 * max(map(abs, want["center_mm"])):
            self.last_error = f"{fid}: centre of mass {[round(c, 3) for c in centre]} mm, expected {[round(c, 3) for c in want['center_mm']]}"
            return False
        return True

    def attempt(self, feature, tries):
        """Run the variants of one feature until the solid matches the pre-design."""
        made = None
        for run in tries:
            made = run()
            if made is None:
                self.last_error = f"{feature.id}: SolidWorks did not create the {feature.op}"
                continue
            if self.matches(feature.id):
                made.Name = feature.id
                self.made[feature.id] = [made]
                self.before = _mass(self.doc)
                return made
            native.delete(self.doc, made)
        raise BuildError(self.last_error)

    # --- sketches ----------------------------------------------------------------------------------------
    def plane(self, plane, offset, where=""):
        """Name of the sketch plane: a default plane, or one parallel plane per height ("plate top")."""
        if abs(offset.value) < 1e-9:
            return plane_name(self.doc, plane)
        key = (plane, round(offset.value, 6))
        if key not in self.planes:
            name = where.replace(".", " ") or f"{plane} {offset.value:g}"
            base, axis = {"XY": "front", "XZ": "top", "YZ": "right"}[plane], PLANES[plane][2]
            for sign in (1, -1):                              # the flip option is checked against the real position
                feat = native.offset_plane(self.doc, base, sign * offset.value, name)
                at = tuple(val(val(feat, "GetSpecificFeature2"), "Transform").ArrayData)[9 + axis]
                if abs(at - offset.value * MM) < 1e-8:
                    break
                native.delete(self.doc, feat)
            else:
                raise BuildError(f"cannot place the plane {name} at {offset.value:g} mm")
            self.link(feat, {"offset": Q(abs(offset.value), offset.expr if offset.value > 0 else f"-({offset.expr})")})
            self.planes[key] = name
        return self.planes[key]

    def sketch(self, feature, draw):
        plane, offset = feature.plane, feature.offset
        name = f"{feature.id} sketch"
        with Sketch(self.sw, self.doc, self.plane(plane, offset, feature.where), name, lambda u, v: to3d(plane, u, v, offset.value)) as s:
            draw(s)
        self.sketches[name] = s.status
        for dim, expr in s.expressions.items():
            self.links[f"{dim}@{name}"] = expr
        return s.feature

    def select(self, feat):
        call(self.doc, "ClearSelection2", True)
        if not pick(feat):
            raise BuildError(f"cannot select {feat.Name}")

    def link(self, feat, roles):
        """Name the feature's own dimensions (depth, r, ...) by value and remember their expressions."""
        angles = {"angle"}
        for role, q in roles.items():
            want = q.value if role == "count" else math.radians(q.value) if role in angles else q.value * MM
            for i in range(1, 7):
                param = call(self.doc, "Parameter", f"D{i}@{feat.Name}")
                if param is not None and abs(float(param.SystemValue) - want) < 1e-9:
                    param.Name = role
                    self.links[f"{role}@{feat.Name}"] = q.expr
                    break

    # --- features ----------------------------------------------------------------------------------------
    def extrude(self, f):
        data = f.data
        sketch = self.sketch(f, lambda s: [s.draw(shape) for shape in data["shapes"]])
        end = native.THROUGH_ALL if data["through"] else native.MID_PLANE if data["mid"] else native.BLIND
        depth = 0.0 if data["through"] else data["depth"].value
        make = native.extrude if f.op == "extrude" else native.cut

        def run(reverse):
            self.select(sketch)
            return make(self.doc, depth, reverse, end)
        normal_first = data["dir"] > 0 if f.op == "extrude" else data["dir"] < 0      # a cut runs against the normal by default
        order = (False, True) if normal_first else (True, False)
        made = self.attempt(f, [lambda r=r: run(r) for r in (order[:1] if data["mid"] else order)])
        if data["depth"] is not None:
            self.link(made, {"depth": data["depth"]})

    def teeth(self, f):
        """One tooth space, then the rest as a pattern around the axis."""
        data, axis = f.data, {"XY": "Z", "XZ": "Y", "YZ": "X"}[f.plane]
        sketch = self.sketch(f, lambda s: s.outline(data["gear"].tooth_space()["segments"]))
        about, made = native.axis(self.doc, axis), {}

        def run(reverse):
            if made.get("space") is not None:
                native.delete(self.doc, made["space"])                    # the pattern of the first try is gone already
            self.select(sketch)
            made["space"] = native.cut(self.doc, data["depth"].value, reverse)
            if made["space"] is None:
                return None
            made["space"].Name = f"{f.id} space"
            return native.circular_pattern(self.doc, about, [made["space"]], data["z"].value, geometry=True)
        order = (False, True) if data["dir"] < 0 else (True, False)
        pattern = self.attempt(f, [lambda r=r: run(r) for r in order])
        pattern.Name = f"{f.id} pattern"
        made["space"].Name = f.id
        self.link(made["space"], {"depth": data["depth"]})

    def revolve(self, f):
        data, axis = f.data, AXES[f.data["axis"]]
        points, u_axis = data["points"], PLANES[f.plane][0]
        # The profile is [radius, height along the axis]; which one runs along the sketch's u depends on the axis.
        swap = u_axis == axis
        outline = [(p[1], p[0]) if swap else (p[0], p[1]) for p in points]
        far = max(range(len(points)), key=lambda i: abs(points[i][1].value))

        def draw(s):
            _, corner = s.polygon(outline, roles=("h", "r") if swap else ("r", "h"))
            top = points[far][1].value
            tip = (top, 0.0) if swap else (0.0, top)
            line = s.line((0, 0), tip, True)
            s.relate("sgCOINCIDENT", s.start(line), "origin")
            s.align(line, (0, 0), tip)
            end = s.end(line)
            if abs(points[far][0].value) < 1e-9:
                s.merge(end, corner[far])
            else:
                across_is_horizontal = s.u_is_horizontal != swap
                s.relate("sgHORIZPOINTS2D" if across_is_horizontal else "sgVERTPOINTS2D", end, corner[far])
        sketch = self.sketch(f, draw)

        def run(reverse):
            self.select(sketch)
            return native.revolve(self.doc, data["angle"].value, f.op == "revolve_cut", reverse)
        full = data["angle"].value >= 360
        made = self.attempt(f, [lambda r=r: run(r) for r in ((False,) if full else (False, True))])
        self.link(made, {"angle": data["angle"]})

    def edges(self, f):
        wanted = [e["middle"] for e in self.result["edges"][f.id]]

        def run():
            found = native.select_edges(self.doc, wanted)
            if found != len(wanted):
                raise BuildError(f"{f.id}: found {found} of {len(wanted)} edges in SolidWorks")
            size = f.data["size"].value
            return native.fillet(self.doc, size) if f.op == "fillet" else native.chamfer(self.doc, size)
        self.link(self.attempt(f, [run]), {"r" if f.op == "fillet" else "c": f.data["size"]})

    def shell(self, f):
        def run():
            if not native.select_face(self.doc, self.result["faces"][f.id]):
                raise BuildError(f"{f.id}: the open face was not found")
            return native.shell(self.doc, f.data["size"].value)
        self.link(self.attempt(f, [run]), {"t": f.data["size"]})

    def repeat(self, f):
        data = f.data
        feats = [x for name in data["of"] for x in self.made[name]]
        if f.op == "mirror":
            plane = {"XY": "front", "XZ": "top", "YZ": "right"}[f.plane]
            self.attempt(f, [lambda: native.mirror(self.doc, plane, feats)])
            return
        about = native.axis(self.doc, data["axis"])
        count = int(data["count"].value)
        if f.op == "polar":
            made = self.attempt(f, [lambda: native.circular_pattern(self.doc, about, feats, count)])
            self.link(made, {"count": data["count"]})
            return
        pitch, order = data["pitch"].value, (False, True) if data["sign"] > 0 else (True, False)
        made = self.attempt(f, [lambda r=r: native.linear_pattern(self.doc, about, feats, count, pitch, r) for r in order])
        self.link(made, {"count": data["count"], "pitch": data["pitch"]})

    def run(self):
        steps = {"extrude": self.extrude, "cut": self.extrude, "teeth": self.teeth, "revolve": self.revolve, "revolve_cut": self.revolve,
                 "fillet": self.edges, "chamfer": self.edges, "shell": self.shell, "polar": self.repeat, "linear": self.repeat,
                 "mirror": self.repeat}
        for f in self.design.features:
            started = time.time()
            steps[f.op](f)
            self.log.append(f"{f.id} {time.time() - started:.1f}s")


# ----------------------------------------------------------------------------------------
# material, global variables
# ----------------------------------------------------------------------------------------
def _material(sw, doc, design):
    """Library material when its name exists here, otherwise the density alone; both leave a property for the title block."""
    configuration = doc.ConfigurationManager.ActiveConfiguration.Name
    label = None
    for database, name in ((d, n) for n in _LIBRARY.get(design.material, ()) for d in ("SOLIDWORKS Materials", "")):
        try:
            call(doc, "SetMaterialPropertyName2", configuration, database, name)
            label = ((val(doc, "MaterialIdName") or "").split("|") + [""])[1] or None
        except Exception:
            label = None
        if label:
            break
    if not label:
        try:
            call(doc.Extension, "SetUserPreferenceDouble", const(sw, "swMaterialPropertyDensity", 7), 0, design.density)
        except Exception:
            pass
    manager = call(doc.Extension, "CustomPropertyManager", "")
    for key, text in (("Material", design.material), ("Description", design.name)):
        try:
            call(manager, "Add3", key, 30, text, 1)                       # text property, replace
        except Exception:
            pass
    return label


_FUNCTION = re.compile(r"\b(min|max|abs|sqrt|sin|cos|tan)\b")


def equation_text(expr, names):
    """Spec expression as SolidWorks equation text, or None when it is a plain number or uses a function."""
    if _FUNCTION.search(expr) or not any(re.search(rf"\b{re.escape(n)}\b", expr) for n in names):
        return None
    return re.sub(r"[A-Za-z_][0-9A-Za-z_]*", lambda m: f'"{m.group(0)}"', expr)


def _link_parameters(doc, design, links):
    """Global variables with the spec's parameter names, driving the named dimensions. All or nothing.

    Returns (number of equations, parameters that drive nothing). A number of holes drawn in a sketch, for example,
    cannot follow a variable; leaving it out is better than a variable without effect."""
    manager = val(doc, "GetEquationMgr")
    volume = _mass(doc)[0]
    raw, variables = design.source.get("params") or {}, {}
    for name, param in design.params.items():
        given = raw[name].get("v", raw[name].get("value")) if isinstance(raw[name], dict) else raw[name]
        formula = equation_text(str(given), [n for n in design.params if n != name]) if isinstance(given, str) else None
        variables[name] = formula or format(param.value, ".10g")
    driven = {target: formula for target, expr in links.items() if (formula := equation_text(expr, design.params))}
    text = " ".join(driven.values())
    for _ in variables:                                                   # variables behind the variables in use
        text += "".join(formula for name, formula in variables.items() if f'"{name}"' in text and formula not in text)
    used = [name for name in variables if f'"{name}"' in text]
    lines = [f'"{name}" = {variables[name]}' for name in used] + [f'"{target}" = {formula}' for target, formula in driven.items()]
    if not lines:
        return 0, []
    added = 0
    for line in lines:
        if int(call(manager, "Add2", -1, line, False)) < 0:
            break
        added += 1
    val(doc, "EditRebuild3")
    from ..verification import feature_errors
    if added == len(lines) and abs(_mass(doc)[0] - volume) <= 1e-6 * volume and not feature_errors(doc):
        return added, [name for name in variables if name not in used]
    for index in range(int(val(manager, "GetCount")) - 1, -1, -1):        # leave the plain, checked model behind
        call(manager, "Delete", index)
    val(doc, "EditRebuild3")
    return 0, list(variables)


# ----------------------------------------------------------------------------------------
# entry
# ----------------------------------------------------------------------------------------
def compare(doc, result):
    """Rows native value | pre-design value | difference for volume, box and body count."""
    from ..design.inspect import _native_metrics
    from ..com import byref_double
    from ..verification import model_report
    metrics, _ = _native_metrics(doc, model_report(doc), [], val, call, byref_double)
    rows, want = [], result["metrics"]
    for name, limit in (("solid_bodies", 0.0), ("extent_x", 0.01), ("extent_y", 0.01), ("extent_z", 0.01), ("volume_mm3", None)):
        value, target = (metrics.get(name) or {}).get("value"), want[name]
        allowed = max(1e-3 * target, 1.0) if limit is None else limit
        difference = None if value is None else round(value - target, 4)
        rows.append({"check": name, "native": value, "preview": round(target, 4), "difference": difference,
                     "pass": difference is not None and abs(difference) <= allowed})
    return rows


def build(sw, design, result, link=True, configured_template=None):
    """New part from the pre-design. Returns the report; the document stays open and unsaved."""
    started = time.time()
    if not result.get("passed"):
        raise SpecError("the pre-design has failed checks; fix them before modelling")
    doc = new_document(sw, "part", configured_template)
    builder, failure = None, None
    try:
        doc.LengthUnit = 0                                                # plain numbers in equations are mm
        builder = _Builder(sw, doc, design, result)
        with quiet_dimensions(sw), still(doc):
            builder.run()
    except Exception as exc:                                              # the part stays open for a look
        failure = f"{type(exc).__name__}: {exc}" if not isinstance(exc, (BuildError, SpecError)) else str(exc)
    title = val(doc, "GetTitle")
    out = {"document": title, "built": [name for name in builder.made] if builder else [],
           "sketches": builder.sketches if builder else {}, "steps": builder.log if builder else []}
    if failure:
        return {**out, "ok": False, "error": failure, "time_s": round(time.time() - started, 1)}
    out["material"] = _material(sw, doc, design)
    out["linked"], out["not_linked"] = _link_parameters(doc, design, builder.links) if link else (0, list(design.params))
    rows = compare(doc, result)
    out.update(ok=all(r["pass"] for r in rows), compare=rows, time_s=round(time.time() - started, 1))
    return out


__all__ = ["BuildError", "build", "compare", "equation_text", "strings"]
