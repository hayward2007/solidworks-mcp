"""Names of the dimensions that the native build creates, known before SolidWorks is opened.

A tolerance plan can therefore be written and checked against the pre-design: 'pitch_x@bolts' in the plan
is the dimension pitch_x of the sketch 'bolts sketch' in the part.
"""
from __future__ import annotations

import re

from .spec import Design, spokes


def _coordinates(points, at, roles):
    """Roles and values of an outline's coordinate dimensions: one per distinct u, one per distinct v."""
    pts = [(p[0].value + at[0].value, p[1].value + at[1].value) for p in points]
    n, out = len(pts), []
    for axis in (0, 1):
        group = list(range(n))

        def root(i):
            while group[i] != i:
                i = group[i]
            return i
        for i in range(n):
            j = (i + 1) % n
            same = [abs(pts[i][a] - pts[j][a]) < 1e-9 for a in (0, 1)]
            if same[axis] and not (axis == 1 and same[0]):      # a segment is tied on the first constant axis
                group[root(j)] = root(i)
        for i in range(n):
            if root(i) == i:
                k = min((k for k in range(n) if root(k) == i), key=lambda m: abs(pts[m][1 - axis]))
                if abs(pts[k][axis]) > 1e-9:
                    expr = points[k][axis].expr + (f"+{at[axis].expr}" if at[axis].value else "")
                    out.append((roles[axis], pts[k][axis], expr, False))
    return out


def _shape(shape):
    """(role, value, expression, is a diameter) for one sketch shape, in the order they are drawn."""
    kind, at, out = shape["kind"], shape["at"], []
    place = [(role, q.value, q.expr, False) for role, q in zip(("x", "y"), at) if abs(q.value) > 1e-9]
    if kind == "poly":
        return _coordinates(shape["points"], at, ("x", "y"))
    if "grid" in shape:
        out += place + [("pitch_x", shape["grid"][0].value, shape["grid"][0].expr, False),
                        ("pitch_y", shape["grid"][1].value, shape["grid"][1].expr, False)]
    elif "polar" in shape:
        count, circle, start = shape["polar"]
        out += place + [("pcd", circle.value, circle.expr, True)]
        for i, turn in enumerate(spokes(start, count)):
            if turn is not None and turn != 180.0:
                out.append(("angle", turn, start.expr if not i and turn == start.value else f"{abs(turn):.10g}", False))
    elif kind != "circle":
        out += place
    if kind == "circle":
        out += ([] if "grid" in shape or "polar" in shape else place) + [("d", shape["d"].value, shape["d"].expr, True)]
    elif kind == "rect":
        out += [("width", shape["size"][0].value, shape["size"][0].expr, False), ("height", shape["size"][1].value, shape["size"][1].expr, False)]
    else:
        out += [("length", shape["size"][0].value, shape["size"][0].expr, False), ("slot_width", shape["size"][1].value, shape["size"][1].expr, True)]
    return out


def named(design: Design):
    """[{name: 'width@plate', native: 'width@plate sketch', value, kind, diameter, expr, feature}] of a design."""
    out = []

    def add(feature, owner, role, value, expr, diameter=False, kind="length"):
        out.append({"name": f"{role}@{feature.id}", "native": f"{role}@{owner}", "value": round(value, 6), "kind": kind,
                    "diameter": diameter, "expr": expr, "feature": feature.id})
    for f in design.features:
        data, sketch, seen = f.data, f"{f.id} sketch", {}
        items = [i for shape in data.get("shapes", ()) for i in _shape(shape)]
        if "points" in data:
            swap = data["axis"] == "X"                            # the profile lies along the sketch's u there
            outline = [(p[1], p[0]) if swap else (p[0], p[1]) for p in data["points"]]
            zero = type(outline[0][0])(0.0, "0")
            items = _coordinates(outline, (zero, zero), ("h", "r") if swap else ("r", "h"))
        for role, value, expr, diameter in items:
            seen[role] = seen.get(role, 0) + 1
            label = role if seen[role] == 1 else f"{role}{seen[role]}"
            add(f, sketch, label, abs(value), expr, diameter, "angle" if role == "angle" else "length")
        for key, role in (("depth", "depth"), ("size", {"fillet": "r", "chamfer": "c", "shell": "t"}.get(f.op)), ("pitch", "pitch")):
            if data.get(key) is not None:
                add(f, f.id, role, data[key].value, data[key].expr)
        if data.get("angle") is not None:
            add(f, f.id, "angle", data["angle"].value, data["angle"].expr, kind="angle")
        if data.get("count") is not None:
            add(f, f.id, "count", data["count"].value, data["count"].expr, kind="count")
    return out


def find(design, name):
    """Dimension by full name (pitch_x@bolts) or by the parameter that alone sets one dimension (bore)."""
    dims = named(design)
    exact = [d for d in dims if name in (d["name"], d["native"])]
    if exact:
        return exact[0]
    by_parameter = [d for d in dims if d["expr"] == name]
    if len(by_parameter) == 1:
        return by_parameter[0]
    if by_parameter:
        raise ValueError(f"'{name}' sets several dimensions; name one: {', '.join(d['name'] for d in by_parameter)}")
    raise ValueError(f"unknown dimension '{name}'; known: {', '.join(d['name'] for d in dims)}")


def drawing_text(design: Design):
    """What a drawing says besides the numbers, by native dimension name: {name: (before, after)} and the names to
    leave out, because another dimension already says it (hole spacing, seats of the same holes, 45 degrees)."""
    texts, left_out = {}, set()
    for f in design.features:
        data, sketch, circles, polar = f.data, f"{f.id} sketch", 0, 0
        seat, through = f.id.endswith("_cbore"), data.get("through")
        for shape in data.get("shapes", ()):
            if shape["kind"] != "circle":
                continue
            circles += 1
            around = shape.get("polar")
            n = 4 if "grid" in shape else int(around[0].value) if around else 1
            if n > 1 or through:
                texts[f"d{'' if circles == 1 else circles}@{sketch}"] = (f"{n}× <MOD-DIAM>" if n > 1 else "", (" 관통" if through else "") + (" 등간격" if around and not seat else ""))
            if around:
                polar += 1
                texts[f"pcd{'' if polar == 1 else polar}@{sketch}"] = ("PCD <MOD-DIAM>", "")
                turns = [t for t in spokes(around[2], around[0]) if t is not None and t != 180.0]
                keep_first = around[2].value % 90 != 0                           # the first hole's own angle
                if polar == 1:
                    left_out |= {f"angle{'' if i == 0 else i + 1}@{sketch}" for i in range(len(turns)) if i or not keep_first}
        if seat:
            left_out |= {d["native"] for d in named(design) if d["feature"] == f.id and re.match(r"(pitch_[xy]|pcd|x|y|angle)\d*@", d["name"])}
        if f.op == "teeth":
            left_out.add(f"depth@{f.id}")                                        # the face width of the blank says it
        if f.op == "chamfer":
            texts[f"c@{f.id}"] = ("C", "")
            left_out.add(f"D2@{f.id}")
    return texts, left_out
