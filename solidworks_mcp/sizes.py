"""Quantitative number policy: a freely chosen dimension ends in 0 or 5.

The last digit is judged at the resolution that fits the size:

    size            step      examples
    below 1 mm      0.05      0.25, 0.5
    1 to 10 mm      0.5       2.5, 6, 8.5
    10 mm and up    5         10, 45, 120
    angles          5 deg     15, 45, 90

A value may leave the grid only when something outside the designer's choice fixes it. It then
carries a basis (req, measured, std, cat, calc) and a reason. Pure Python, no COM.
"""
from __future__ import annotations

import math

# Who decides the value: outside facts keep their own number, free choices go on the grid.
FIXED_BASIS = ("req", "measured", "std", "cat", "calc")
FREE_BASIS = ("dfm", "heur", "neutral", "assume")
BASES = FIXED_BASIS + FREE_BASIS
EPS = 1e-6

# Diameters (mm) that come from fastener standards, so an audit can name them instead of flagging them.
CLEARANCE_HOLES = {  # ISO 273: thread -> (fine, medium, coarse)
    "M2": (2.2, 2.4, 2.6), "M2.5": (2.7, 2.9, 3.1), "M3": (3.2, 3.4, 3.6), "M4": (4.3, 4.5, 4.8),
    "M5": (5.3, 5.5, 5.8), "M6": (6.4, 6.6, 7.0), "M8": (8.4, 9.0, 10.0), "M10": (10.5, 11.0, 12.0),
    "M12": (13.0, 13.5, 14.5), "M16": (17.0, 17.5, 18.5), "M20": (21.0, 22.0, 24.0),
}
TAP_DRILLS = {  # coarse thread: nominal minus pitch
    "M2": 1.6, "M2.5": 2.05, "M3": 2.5, "M4": 3.3, "M5": 4.2, "M6": 5.0, "M8": 6.8, "M10": 8.5, "M12": 10.2,
    "M16": 14.0, "M20": 17.5,
}

# Socket head cap screw counterbore (diameter, depth): the KS/JIS B 1176 reference values shops use.
COUNTERBORES = {"M3": (6.5, 3.3), "M4": (8.0, 4.4), "M5": (9.5, 5.4), "M6": (11.0, 6.5), "M8": (14.0, 8.6),
                "M10": (17.5, 10.8), "M12": (20.0, 13.0), "M16": (26.0, 17.5)}


def step_for(value, kind="length"):
    """Grid step for a value: mm for lengths, degrees for angles, 1 for counts."""
    if kind == "count":
        return 1.0
    if kind == "angle":
        return 5.0
    size = abs(float(value))
    if size < 1.0 - EPS:
        return 0.05
    if size < 10.0 - EPS:
        return 0.5
    return 5.0


def on_grid(value, kind="length"):
    """True when the value is a whole number of steps (0 is always on the grid)."""
    value = float(value)
    if not math.isfinite(value):
        return False
    ratio = value / step_for(value, kind)
    return abs(ratio - round(ratio)) <= 1e-4


def _clean(value):
    value = round(value, 4)
    return int(value) if value == int(value) else value


def neighbours(value, kind="length"):
    """The grid values just below and just above: 12 -> (10, 15), 6.3 -> (6, 6.5)."""
    value = float(value)
    step = step_for(value, kind)
    down = math.floor(value / step + 1e-9) * step
    up = down if on_grid(value, kind) else down + step
    return _clean(down), _clean(up)


def snap(value, kind="length"):
    """Nearest grid value; a tie goes up (the stronger, larger choice)."""
    down, up = neighbours(value, kind)
    return down if float(value) - down < up - float(value) - EPS else up


def recognise(value):
    """Name a common fastener diameter, e.g. 6.6 -> 'M6 clearance hole, medium (ISO 273)'; else None."""
    value = float(value)
    for thread, sizes in CLEARANCE_HOLES.items():
        for grade, size in zip(("fine", "medium", "coarse"), sizes):
            if abs(value - size) < 1e-4:
                return f"{thread} clearance hole, {grade} (ISO 273)"
    for thread, size in TAP_DRILLS.items():
        if abs(value - size) < 1e-4:
            return f"{thread} tap drill (nominal minus pitch)"
    for thread, (wide, _) in COUNTERBORES.items():
        if abs(value - wide) < 1e-4:
            return f"{thread} socket head counterbore"
    return None


def judge(value, kind="length", basis="neutral", why=""):
    """Policy verdict for one value: {ok, reason, suggest?}."""
    if basis not in BASES:
        raise ValueError(f"basis must be one of {', '.join(BASES)}")
    if on_grid(value, kind):
        return {"ok": True, "reason": "on the 0/5 grid"}
    down, up = neighbours(value, kind)
    if basis in FIXED_BASIS:
        if str(why).strip():
            return {"ok": True, "reason": f"fixed by [{basis}]: {str(why).strip()}"}
        return {"ok": False, "reason": f"[{basis}] value off the 0/5 grid needs a reason (why)", "suggest": [down, up]}
    return {"ok": False, "reason": f"free choice off the 0/5 grid: use {down} or {up}, or state what fixes it",
            "suggest": [down, up]}


def audit(dimensions, basis=None):
    """Check native dimensions [{name, value, kind}] (mm, deg). basis: {name: {basis, why}}.

    Returns {checked, on_grid, justified, off_grid: [...]}; off_grid lists only what needs a decision.
    """
    basis = basis or {}
    good, justified, bad = 0, [], []
    for dim in dimensions:
        kind = dim.get("kind", "length")
        value = dim["value"]
        if on_grid(value, kind):
            good += 1
            continue
        known = basis.get(dim["name"]) or basis.get(dim["name"].split("@", 1)[0]) or {}
        verdict = judge(value, kind, known.get("basis", "neutral"), known.get("why", ""))
        standard = recognise(value) if kind == "length" else None
        if verdict["ok"]:
            justified.append({"name": dim["name"], "value": _clean(value), "reason": verdict["reason"]})
        elif standard:
            justified.append({"name": dim["name"], "value": _clean(value), "reason": standard + ", by value"})
        else:
            bad.append({"name": dim["name"], "value": _clean(value), "suggest": verdict["suggest"]})
    return {"checked": good + len(justified) + len(bad), "on_grid": good, "justified": justified, "off_grid": bad}
