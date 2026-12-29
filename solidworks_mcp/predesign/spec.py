"""Shape spec shared by the Python preview and the native SolidWorks builder.

    {"name": "motor-plate", "material": "AL6061",
     "params": {"W": 80, "T": 10,
                "bore": {"v": 22, "basis": "cat", "why": "608 bearing outside diameter"}},
     "features": [
       {"id": "plate", "op": "extrude", "on": "XY", "sketch": [{"rect": ["W", "W"]}], "depth": "T"},
       {"id": "seat", "op": "cut", "on": "plate.top", "sketch": [{"circle": "bore"}], "depth": "through"},
       {"id": "bolts", "op": "hole", "on": "plate.top", "clear": "M6", "grid": ["W-20", "W-20"]},
       {"id": "corners", "op": "fillet", "r": 10, "edges": {"parallel": "Z", "of": "plate"}}]}

Lengths are mm, angles degrees. The frame is X forward, Y left, Z up. A sketch plane uses the model
axes as its coordinates: XY -> (x, y), XZ -> (x, z), YZ -> (y, z); offsets and '+' point along the
remaining axis. Every number may be an expression of the parameters.
"""
from __future__ import annotations

import ast
import json
import math
import re
from dataclasses import dataclass, field

from .. import sizes as grid

PLANES = {"XY": (0, 1, 2), "XZ": (0, 2, 1), "YZ": (1, 2, 0)}        # plane -> (u axis, v axis, normal axis)
AXES = {"X": 0, "Y": 1, "Z": 2}
OPS = ("extrude", "cut", "hole", "teeth", "revolve", "revolve_cut", "fillet", "chamfer", "shell", "polar", "linear", "mirror")
MATERIALS = {"AL6061": 2700.0, "AL7075": 2810.0, "AL5052": 2680.0, "S45C": 7850.0, "SS400": 7850.0, "SUS304": 7930.0,
             "POM": 1410.0, "PLA": 1240.0, "PETG": 1270.0, "ABS": 1040.0, "PA-CF": 1200.0, "TI64": 4430.0, "BRASS": 8500.0}
_ID = re.compile(r"[A-Za-z가-힣_][0-9A-Za-z가-힣_\-]{0,39}")
_PARAM = re.compile(r"[A-Za-z_][0-9A-Za-z_]{0,29}")
_FUNCTIONS = {"min": min, "max": max, "abs": abs, "sqrt": math.sqrt,
              "sin": lambda d: math.sin(math.radians(d)), "cos": lambda d: math.cos(math.radians(d)),
              "tan": lambda d: math.tan(math.radians(d))}


class SpecError(ValueError):
    """The spec cannot be built; the message names the feature and the fix."""


@dataclass(frozen=True)
class Q:
    """A resolved number that remembers how it was written: Q(60, 'W-20')."""
    value: float
    expr: str

    @property
    def param(self):
        """Parameter name when the expression is a bare parameter, else None."""
        return self.expr if _PARAM.fullmatch(self.expr) and self.expr not in _FUNCTIONS else None

    @property
    def names(self):
        return [n for n in dict.fromkeys(re.findall(r"[A-Za-z_][0-9A-Za-z_]*", self.expr)) if n not in _FUNCTIONS]


def spokes(start, count):
    """How a sketch fixes each hole of a pitch circle: None for a hole on the u or v axis, else the angle in degrees
    from the hole before (for the first one: from the u axis). 180 means opposite, on one line.

    Axes serve only when the first hole lies on one; otherwise the whole circle has to turn with the first hole."""
    n, out = int(count.value), []
    on_axis = lambda angle: min(angle % 90, 90 - angle % 90) < 1e-9
    for i in range(n):
        angle, before = start.value + 360.0 * i / n, start.value + 360.0 * (i - 1) / n if i else 0.0
        turn = (angle - before + 180.0) % 360.0 - 180.0
        out.append(None if on_axis(start.value) and on_axis(angle) else 180.0 if abs(turn) > 180.0 - 1e-9 else turn)
    return out


def evaluate(expression, values):
    """Arithmetic on parameters: + - * / ( ), min, max, abs, sqrt, sin, cos, tan (degrees). Nothing else runs."""
    if isinstance(expression, bool):
        raise SpecError("a number is expected, not true/false")
    if isinstance(expression, (int, float)):
        if not math.isfinite(expression):
            raise SpecError("numbers must be finite")
        return float(expression)
    text = str(expression).strip()
    try:
        tree = ast.parse(text, mode="eval").body
    except SyntaxError:
        raise SpecError(f"cannot read the expression '{text}'") from None

    def walk(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return float(node.value)
        if isinstance(node, ast.Name):
            if node.id not in values:
                raise SpecError(f"unknown parameter '{node.id}' in '{text}'; known: {', '.join(values) or 'none'}")
            return float(values[node.id])
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            return -walk(node.operand) if isinstance(node.op, ast.USub) else walk(node.operand)
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
            a, b = walk(node.left), walk(node.right)
            if isinstance(node.op, ast.Div) and b == 0:
                raise SpecError(f"division by zero in '{text}'")
            return {ast.Add: a + b, ast.Sub: a - b, ast.Mult: a * b}.get(type(node.op)) if not isinstance(node.op, ast.Div) else a / b
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCTIONS and not node.keywords:
            return float(_FUNCTIONS[node.func.id](*[walk(a) for a in node.args]))
        raise SpecError(f"'{text}' may only use + - * / ( ), parameters and {', '.join(_FUNCTIONS)}")

    value = walk(tree)
    if not math.isfinite(value):
        raise SpecError(f"'{text}' is not finite")
    return value


@dataclass
class Param:
    name: str
    value: float
    basis: str = "neutral"
    why: str = ""
    kind: str = "length"
    tagged: bool = False


@dataclass
class Feature:
    """One resolved feature. 'data' depends on op; sketches hold shapes with resolved numbers."""
    id: str
    op: str
    plane: str = "XY"
    offset: Q = field(default_factory=lambda: Q(0.0, "0"))
    data: dict = field(default_factory=dict)
    note: str = ""
    where: str = ""                   # 'plate.top' when the sketch sits on another feature


@dataclass
class Design:
    name: str
    material: str
    density: float
    params: dict
    features: list
    bodies: int
    targets: dict
    source: dict

    def feature(self, fid):
        return next(f for f in self.features if f.id == fid)

    @property
    def values(self):
        return {n: p.value for n, p in self.params.items()}


# ----------------------------------------------------------------------------------------
# loading
# ----------------------------------------------------------------------------------------
def _params(raw):
    out, values = {}, {}
    for name, item in (raw or {}).items():
        if not _PARAM.fullmatch(name) or name in _FUNCTIONS:
            raise SpecError(f"parameter name '{name}' must be letters, digits or _ (ASCII) and not a function name")
        if not isinstance(item, dict):
            item = {"v": item}
        unknown = set(item) - {"v", "value", "basis", "why", "kind"}
        if unknown:
            raise SpecError(f"parameter {name}: unknown key {', '.join(sorted(unknown))}")
        raw_value = item.get("v", item.get("value"))
        if raw_value is None:
            raise SpecError(f"parameter {name} has no value (v)")
        derived = isinstance(raw_value, str) and not re.fullmatch(r"[-+0-9. eE]+", raw_value)
        value = evaluate(raw_value, values)
        basis = item.get("basis", "calc" if derived else "neutral")
        if basis not in grid.BASES:
            raise SpecError(f"parameter {name}: basis must be one of {', '.join(grid.BASES)}")
        kind = item.get("kind", "length")
        if kind not in ("length", "angle", "count"):
            raise SpecError(f"parameter {name}: kind must be length, angle or count")
        why = str(item.get("why", "")) or (f"= {raw_value}" if derived else "")
        out[name] = Param(name, value, basis, why, kind, "basis" in item or derived)
        values[name] = value
    return out, values


class _Loader:
    def __init__(self, spec):
        self.params, self.values = _params(spec.get("params"))
        self.features, self.by_id = [], {}

    def q(self, value, where, positive=False):
        try:
            number = evaluate(value, self.values)
        except SpecError as exc:
            raise SpecError(f"{where}: {exc}") from None
        if positive and number <= 0:
            raise SpecError(f"{where}: must be above 0, got {number:g}")
        return Q(round(number, 9), str(value).strip() if isinstance(value, str) else f"{number:g}")

    def pair(self, value, where, positive=False):
        if not isinstance(value, (list, tuple)) or len(value) != 2:
            raise SpecError(f"{where}: give two numbers")
        return [self.q(v, where, positive) for v in value]

    def place(self, on, where):
        """'XY' | 'XY@10' | {'plane', 'offset'} | 'plate.top' -> (plane, offset, inward sign or None)."""
        if isinstance(on, dict):
            plane, offset = str(on.get("plane", "")).upper(), self.q(on.get("offset", 0), where)
        else:
            text = str(on or "XY").strip()
            match = re.fullmatch(r"(.+)\.(top|bottom)", text)
            if match:
                return self.face(match.group(1), match.group(2), where)
            plane, _, tail = text.partition("@")
            plane, offset = plane.strip().upper(), self.q(tail.strip() or 0, where)
        if plane not in PLANES:
            raise SpecError(f"{where}: 'on' must be XY, XZ, YZ (optionally XY@10) or <feature>.top / .bottom")
        return plane, offset, None

    def face(self, fid, side, where):
        base = self.by_id.get(fid)
        if base is None or base.op not in ("extrude", "cut") or base.data.get("depth") is None:
            raise SpecError(f"{where}: '{fid}' is not an extrude with a depth")
        start, depth, sign = base.offset, base.data["depth"], base.data["dir"]
        if base.data["mid"]:
            half = Q(depth.value / 2, f"({depth.expr})/2")
            end = Q(start.value + half.value, _sum(start, half)) if side == "top" else Q(start.value - half.value, _sum(start, half, -1))
            return base.plane, end, -1 if side == "top" else 1
        if side == "bottom":
            return base.plane, start, sign
        return base.plane, Q(start.value + sign * depth.value, _sum(start, depth, sign)), -sign

    # --- shapes ------------------------------------------------------------------------------------------
    def shapes(self, raw, where):
        if isinstance(raw, dict):
            raw = [raw]
        if not isinstance(raw, list) or not raw:
            raise SpecError(f"{where}: sketch needs at least one shape")
        out = []
        for i, item in enumerate(raw, 1):
            label = f"{where} shape {i}"
            kinds = [k for k in ("rect", "circle", "slot", "poly") if k in item]
            if len(kinds) != 1:
                raise SpecError(f"{label}: use exactly one of rect, circle, slot, poly")
            unknown = set(item) - {kinds[0], "at", "grid", "polar", "angle"}
            if unknown:
                raise SpecError(f"{label}: unknown key {', '.join(sorted(unknown))}")
            kind, at = kinds[0], self.pair(item.get("at", [0, 0]), label + " at")
            shape = {"kind": kind, "at": at}
            if kind == "rect":
                shape["size"] = self.pair(item["rect"], label, True)
            elif kind == "circle":
                shape["d"] = self.q(item["circle"], label, True)
            elif kind == "slot":
                shape["size"] = self.pair(item["slot"], label, True)       # centre distance, width
                angle = float(item.get("angle", 0))
                if angle not in (0.0, 90.0):
                    raise SpecError(f"{label}: slot angle is 0 or 90")
                shape["angle"] = angle
            else:
                points = [self.pair(p, label) for p in item["poly"]]
                if len(points) < 3:
                    raise SpecError(f"{label}: poly needs at least 3 points")
                shape["points"] = points
            if "grid" in item or "polar" in item:
                if kind == "poly" or ("grid" in item and "polar" in item):
                    raise SpecError(f"{label}: grid or polar goes with rect, circle or slot, one at a time")
                if "grid" in item:
                    shape["grid"] = self.pair(item["grid"], label + " grid", True)
                else:
                    polar = item["polar"]
                    if not isinstance(polar, (list, tuple)) or not 2 <= len(polar) <= 3:
                        raise SpecError(f"{label}: polar is [count, pitch circle diameter, start angle]")
                    count = self.q(polar[0], label + " polar", True)
                    if count.value != int(count.value) or not 2 <= count.value <= 200:
                        raise SpecError(f"{label}: polar count must be a whole number from 2 to 200")
                    shape["polar"] = [count, self.q(polar[1], label + " polar", True), self.q(polar[2] if len(polar) > 2 else 0, label)]
            out.append(shape)
        return out

    # --- features ----------------------------------------------------------------------------------------
    def add(self, feature):
        if feature.id in self.by_id:
            raise SpecError(f"feature id '{feature.id}' is used twice")
        self.features.append(feature)
        self.by_id[feature.id] = feature

    def load(self, raw):
        fid = str(raw.get("id") or f"f{len(self.features) + 1}")
        if not _ID.fullmatch(fid):
            raise SpecError(f"feature id '{fid}': letters, digits, _ and - only, starting with a letter")
        op = raw.get("op")
        if op not in OPS:
            raise SpecError(f"{fid}: op must be one of {', '.join(OPS)}")
        note = str(raw.get("note", ""))
        keys = {"extrude": {"on", "sketch", "depth", "dir"}, "cut": {"on", "sketch", "depth", "dir"},
                "hole": {"on", "at", "grid", "polar", "d", "clear", "tap", "depth", "cbore", "dir"},
                "teeth": {"of", "module", "z", "x", "backlash", "pressure_angle"},
                "revolve": {"axis", "profile", "angle"}, "revolve_cut": {"axis", "profile", "angle"},
                "fillet": {"r", "edges"}, "chamfer": {"c", "edges"}, "shell": {"t", "open"},
                "polar": {"of", "count", "axis"}, "linear": {"of", "count", "pitch", "dir"}, "mirror": {"of", "plane"}}[op]
        unknown = set(raw) - keys - {"id", "op", "note"}
        if unknown:
            raise SpecError(f"{fid}: unknown key {', '.join(sorted(unknown))}; {op} takes {', '.join(sorted(keys))}")
        getattr(self, "_" + op)(fid, raw, note)

    def _extrude(self, fid, raw, note, op="extrude"):
        plane, offset, inward = self.place(raw.get("on", "XY"), f"{fid} on")
        direction = str(raw.get("dir", "" if inward else "+"))
        if direction not in ("", "+", "-", "mid"):
            raise SpecError(f"{fid}: dir is +, - or mid")
        through = raw.get("depth") == "through"
        if raw.get("depth") is None or (through and op == "extrude"):
            raise SpecError(f"{fid}: give depth{' (a number)' if op == 'extrude' else ' (a number or through)'}")
        if direction:
            sign = -1 if direction == "-" else 1
        else:                                       # on a face: material grows outward, a cut goes inward
            sign = -inward if op == "extrude" else inward
        self.add(Feature(fid, op, plane, offset, {
            "shapes": self.shapes(raw.get("sketch"), fid), "depth": None if through else self.q(raw["depth"], f"{fid} depth", True),
            "dir": sign, "mid": direction == "mid", "through": through}, note, str(raw["on"]) if inward else ""))

    def _cut(self, fid, raw, note):
        self._extrude(fid, raw, note, "cut")

    def _hole(self, fid, raw, note):
        given = [k for k in ("d", "clear", "tap") if raw.get(k) is not None]
        if len(given) != 1:
            raise SpecError(f"{fid}: give exactly one of d (mm), clear (M6) or tap (M6)")
        thread = None
        if given[0] == "d":
            d, text = raw["d"], ""
        else:
            thread = str(raw[given[0]]).upper().strip()
            table = grid.CLEARANCE_HOLES if given[0] == "clear" else grid.TAP_DRILLS
            if thread not in table:
                raise SpecError(f"{fid}: thread {thread} is not in the table ({', '.join(table)})")
            d = table[thread][1] if given[0] == "clear" else table[thread]
            text = f"{thread} {'관통 (ISO 273 보통급)' if given[0] == 'clear' else '탭'}"
        shape = {"circle": d, **{k: raw[k] for k in ("grid", "polar") if k in raw}}
        at = raw.get("at", [0, 0])
        many = isinstance(at, list) and at and isinstance(at[0], (list, tuple))
        sketch = [dict(shape, at=p) for p in at] if many else [dict(shape, at=at)]
        depth = raw.get("depth", "through")
        self._extrude(fid, {"on": raw.get("on", "XY"), "sketch": sketch, "depth": depth, **({"dir": raw["dir"]} if "dir" in raw else {})},
                      note or text, "cut")
        made = self.by_id[fid]
        made.data["hole"] = {"thread": thread, "type": given[0]}
        if raw.get("cbore"):
            size = raw["cbore"]
            if size is True:
                if given[0] != "clear" or thread not in grid.COUNTERBORES:
                    raise SpecError(f"{fid}: cbore true goes with clear {', '.join(grid.COUNTERBORES)}; else give [diameter, depth]")
                size = list(grid.COUNTERBORES[thread])
            wide, deep = self.pair(size, f"{fid} cbore", True)
            if wide.value <= made.data["shapes"][0]["d"].value:
                raise SpecError(f"{fid}: the counterbore must be wider than the hole")
            shapes = [dict(s, d=wide) for s in made.data["shapes"]]
            self.add(Feature(f"{fid}_cbore", "cut", made.plane, made.offset,
                             {"shapes": shapes, "depth": deep, "dir": made.data["dir"], "mid": False, "through": False,
                              "hole": {"thread": thread, "type": "cbore", "standard": raw["cbore"] is True}},
                             f"{thread} 볼트 머리 자리" if thread else "카운터보어", made.where))

    def _teeth(self, fid, raw, note):
        """Spur teeth (ISO 21771, basic rack ISO 53 A) cut into a round boss, or into a round hole for a ring gear.

        'of' is the extrude or cut whose circle around the axis is the tip circle; the teeth run over its depth and one
        tooth space is centred on the first axis of the plane, as in create_gear."""
        from ..gears.geometry import Gear, nearest_module
        name = raw.get("of")
        base = self.by_id.get(name)
        if base is None or base.op not in ("extrude", "cut") or base.data.get("depth") is None or base.data["mid"]:
            raise SpecError(f"{fid}: 'of' names a round extrude (or a round cut for a ring gear) with a depth")
        round_ones = [s for s in base.data["shapes"] if s["kind"] == "circle" and "grid" not in s and "polar" not in s
                      and all(abs(q.value) < 1e-9 for q in s["at"])]
        if not round_ones or (base.op == "cut" and len(base.data["shapes"]) > 1):
            raise SpecError(f"{fid}: '{name}' needs a circle around the axis: the tip circle of the teeth")
        module, z = self.q(raw.get("module", 0), f"{fid} module", True), self.q(raw.get("z", 0), f"{fid} z", True)
        if z.value != int(z.value) or not 6 <= z.value <= 400:
            raise SpecError(f"{fid}: z is a whole number of teeth from 6 to 400")
        shift, backlash = self.q(raw.get("x", 0), f"{fid} x"), self.q(raw.get("backlash", 0.04 * module.value), f"{fid} backlash")
        pressure = self.q(raw.get("pressure_angle", 20), f"{fid} pressure_angle", True)
        gear = Gear(module.value, int(z.value), pressure.value, profile_shift=shift.value, backlash=backlash.value, internal=base.op == "cut")
        tip = max((s["d"] for s in round_ones), key=lambda q: q.value)
        if abs(tip.value - gear.da) > 1e-6:
            raise SpecError(f"{fid}: {int(z.value)} teeth of module {module.value:g} have a tip circle of {gear.da:.6g} mm, "
                            f"but '{name}' has {tip.value:g} mm")
        if gear.checks():
            raise SpecError(f"{fid}: {'; '.join(gear.checks())}")
        off = "" if nearest_module(module.value) == module.value else f", 모듈 {module.value:g}은 ISO 54 우선 모듈이 아님"
        kind = "내접기어" if gear.internal else "평기어"
        self.add(Feature(fid, "teeth", base.plane, base.offset, {
            "of": name, "gear": gear, "module": module, "z": z, "backlash": backlash, "depth": base.data["depth"], "dir": base.data["dir"],
            "mid": False, "through": False}, note or f"{kind} 모듈 {module.value:g}, 잇수 {int(z.value)}, 압력각 {pressure.value:g}°, 치형 ISO 53 A{off}", name))

    def _revolve(self, fid, raw, note, op="revolve"):
        axis = str(raw.get("axis", "Z")).upper()
        if axis not in AXES:
            raise SpecError(f"{fid}: axis is X, Y or Z")
        points = [self.pair(p, f"{fid} profile") for p in raw.get("profile") or []]
        if len(points) < 3:
            raise SpecError(f"{fid}: profile needs at least 3 points [radius, height along the axis]")
        if any(p[0].value < -1e-9 for p in points):
            raise SpecError(f"{fid}: a profile radius cannot be negative")
        angle = self.q(raw.get("angle", 360), f"{fid} angle", True)
        if angle.value > 360:
            raise SpecError(f"{fid}: angle is at most 360")
        self.add(Feature(fid, op, {"Z": "XZ", "X": "XZ", "Y": "XY"}[axis], Q(0.0, "0"),
                         {"axis": axis, "points": points, "angle": angle}, note))

    def _revolve_cut(self, fid, raw, note):
        self._revolve(fid, raw, note, "revolve_cut")

    def _edges(self, raw, fid):
        """Edge selectors: {'parallel': 'Z', 'of': 'plate', 'on': 'plate.top', 'circle': 22, 'only': 'outer'}; every key of
        one selector must hold, and a list of selectors means any of them."""
        items = raw if isinstance(raw, list) else [raw]
        out = []
        for item in items:
            if not isinstance(item, dict) or not set(item) - {"only"} or set(item) - {"parallel", "of", "on", "circle", "only"}:
                raise SpecError(f"{fid}: edges take parallel, of, on, circle (plus only: outer|inner); e.g. {{'parallel': 'Z', 'of': 'plate'}}")
            rule = {}
            if "parallel" in item:
                rule["parallel"] = str(item["parallel"]).upper()
                if rule["parallel"] not in AXES:
                    raise SpecError(f"{fid}: parallel is X, Y or Z")
            if "of" in item:
                if item["of"] not in self.by_id:
                    raise SpecError(f"{fid}: unknown feature '{item['of']}' in edges")
                rule["of"] = item["of"]
            if "on" in item:
                plane, offset, _ = self.place(item["on"], f"{fid} edges")
                rule["on"] = (plane, offset.value)
            if "circle" in item:
                rule["circle"] = self.q(item["circle"], f"{fid} edges", True).value
            if "only" in item:
                if item["only"] not in ("outer", "inner"):
                    raise SpecError(f"{fid}: only is outer (corners that stick out) or inner")
                rule["only"] = item["only"]
            out.append(rule)
        return out

    def _fillet(self, fid, raw, note):
        self.add(Feature(fid, "fillet", data={"size": self.q(raw.get("r", 0), f"{fid} r", True), "edges": self._edges(raw.get("edges"), fid)}, note=note))

    def _chamfer(self, fid, raw, note):
        self.add(Feature(fid, "chamfer", data={"size": self.q(raw.get("c", 0), f"{fid} c", True), "edges": self._edges(raw.get("edges"), fid)}, note=note))

    def _shell(self, fid, raw, note):
        plane, offset, _ = self.place(raw.get("open"), f"{fid} open")
        self.add(Feature(fid, "shell", plane, offset, {"size": self.q(raw.get("t", 0), f"{fid} t", True)}, note))

    def _sources(self, raw, fid):
        names = [raw.get("of")] if isinstance(raw.get("of"), str) else list(raw.get("of") or ())
        names = [n for name in names for n in (name, f"{name}_cbore") if n == name or n in self.by_id]    # a hole with its seat
        for name in names:
            if name not in self.by_id or self.by_id[name].op not in ("extrude", "cut", "revolve", "revolve_cut"):
                raise SpecError(f"{fid}: 'of' must name extrude, cut, hole or revolve features above it")
        if not names:
            raise SpecError(f"{fid}: say which feature to repeat (of)")
        return names

    def _count(self, raw, fid):
        count = self.q(raw.get("count", 0), f"{fid} count", True)
        if count.value != int(count.value) or not 2 <= count.value <= 200:
            raise SpecError(f"{fid}: count must be a whole number from 2 to 200")
        return count

    def _polar(self, fid, raw, note):
        axis = str(raw.get("axis", "Z")).upper()
        if axis not in AXES:
            raise SpecError(f"{fid}: axis is X, Y or Z")
        self.add(Feature(fid, "polar", data={"of": self._sources(raw, fid), "count": self._count(raw, fid), "axis": axis}, note=note))

    def _linear(self, fid, raw, note):
        direction = str(raw.get("dir", "X")).upper()
        sign, axis = (-1, direction[1:]) if direction.startswith("-") else (1, direction.lstrip("+"))
        if axis not in AXES:
            raise SpecError(f"{fid}: dir is X, Y, Z or -X, -Y, -Z")
        self.add(Feature(fid, "linear", data={"of": self._sources(raw, fid), "count": self._count(raw, fid), "axis": axis,
                                              "sign": sign, "pitch": self.q(raw.get("pitch", 0), f"{fid} pitch", True)}, note=note))

    def _mirror(self, fid, raw, note):
        plane = str(raw.get("plane", "YZ")).upper()
        if plane not in PLANES:
            raise SpecError(f"{fid}: plane is XY, XZ or YZ")
        self.add(Feature(fid, "mirror", plane, data={"of": self._sources(raw, fid)}, note=note))


def _sum(a, b, sign=1):
    if a.value == 0 and a.expr in ("0", "0.0"):
        return b.expr if sign > 0 else f"-({b.expr})"
    return f"{a.expr}{'+' if sign > 0 else '-'}({b.expr})"


def load(spec):
    """Validate a spec and resolve every number. Raises SpecError with the feature and the fix."""
    if isinstance(spec, str):
        try:
            spec = json.loads(spec)
        except ValueError as exc:
            raise SpecError(f"the spec is not valid JSON: {exc}") from None
    if not isinstance(spec, dict):
        raise SpecError("the spec is an object with name, params and features")
    unknown = set(spec) - {"name", "material", "params", "features", "bodies", "targets", "purpose"}
    if unknown:
        raise SpecError(f"unknown key {', '.join(sorted(unknown))}; use name, material, params, features, bodies, targets, purpose")
    name = str(spec.get("name") or "").strip()
    if not re.fullmatch(r"[0-9A-Za-z가-힣][0-9A-Za-z가-힣._\- ]{0,59}", name):
        raise SpecError("name: 1 to 60 letters, digits, spaces, . _ or -")
    material = spec.get("material", "AL6061")
    if isinstance(material, dict):
        label, density = str(material.get("name", "custom")), float(material.get("density") or 0)
        if density <= 0:
            raise SpecError("material needs density in kg/m3")
    else:
        label = str(material)
        if label not in MATERIALS:
            raise SpecError(f"material '{label}' is unknown; use one of {', '.join(MATERIALS)} or {{name, density}}")
        density = MATERIALS[label]
    loader = _Loader(spec)
    if not isinstance(spec.get("features"), list) or not spec["features"]:
        raise SpecError("features: give at least one")
    for raw in spec["features"]:
        if not isinstance(raw, dict):
            raise SpecError("each feature is an object")
        loader.load(raw)
    if loader.features[0].op not in ("extrude", "revolve"):
        raise SpecError("the first feature must add material (extrude or revolve)")
    from ..design.battery import parse_targets
    return Design(name, label, density, loader.params, loader.features, int(spec.get("bodies", 1)),
                  parse_targets(spec.get("targets")), spec)


def number_issues(design):
    """Numbers that break the 0/5 rule: loose parameters, and off-grid literals typed inside features."""
    issues = []
    for p in design.params.values():
        verdict = grid.judge(p.value, p.kind, p.basis, p.why)
        standard = grid.recognise(p.value) if p.kind == "length" else None
        if not verdict["ok"] and not (standard and p.basis == "std"):
            issues.append({"where": p.name, "value": p.value, "problem": verdict["reason"], "suggest": verdict["suggest"]})
    for f in design.features:
        hole = f.data.get("hole", {})                                            # sizes read from a standard table
        table = {"d"} if hole.get("type") in ("clear", "tap") else {"d", "depth"} if hole.get("standard") else set()
        for key, q, kind in _literals(f):
            if q.names or key in table:
                continue
            verdict = grid.judge(q.value, kind)
            if not verdict["ok"]:
                issues.append({"where": f"{f.id} {key}", "value": q.value, "suggest": verdict["suggest"],
                               "problem": "number typed into the feature is off the 0/5 grid: make it a parameter with a basis, or round it"})
    return issues


def _literals(feature):
    data = feature.data
    if feature.op == "teeth":                                    # everything else belongs to the feature that it cuts
        yield "backlash", data["backlash"], "length"
        return
    if feature.offset.value:
        yield "offset", feature.offset, "length"
    for key in ("depth", "size", "pitch"):
        if data.get(key) is not None:
            yield key, data[key], "length"
    if data.get("angle") is not None:
        yield "angle", data["angle"], "angle"
    for q in (c for p in data.get("points", ()) for c in p):
        yield "profile", q, "length"
    for shape in data.get("shapes", ()):
        if "d" in shape:
            yield "d", shape["d"], "length"
        for q in list(shape.get("size", ())) + list(shape["at"]) + list(shape.get("grid", ())) + [c for p in shape.get("points", ()) for c in p]:
            yield "sketch", q, "length"
        if "polar" in shape:
            yield "pitch circle", shape["polar"][1], "length"
            yield "start angle", shape["polar"][2], "angle"
