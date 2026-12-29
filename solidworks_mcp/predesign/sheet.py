"""Draft drawing of a pre-design: exact hidden-line views, dimensions, numbered tolerances, reason table.

It shows the tolerance plan on the part before SolidWorks is opened. It is a draft for the discussion, not a
manufacturing drawing, and says so in the title block. Third-angle layout: top above front, right beside it.
"""
from __future__ import annotations

import io
import math
import os
from dataclasses import dataclass, field
from datetime import date

from . import render, solid
from .dims import named
from .spec import PLANES

VIEW_OF = {"XY": "top", "XZ": "front", "YZ": "right"}            # plane coordinates are picture coordinates there
SHEETS = {"A4": (297.0, 210.0), "A3": (420.0, 297.0), "A2": (594.0, 420.0)}
SCALES = ((10, 1), (5, 1), (2, 1), (1, 1), (1, 2), (1, 5), (1, 10), (1, 20), (1, 50))      # ISO 5455
INK, THIN, FLAG = (20, 24, 30), (95, 104, 114), (0, 92, 185)
LANE, MARGIN, TITLE = 8.0, 10.0, 46.0                             # mm on paper
FONTS = ("C:/Windows/Fonts/malgun.ttf", "/System/Library/Fonts/AppleSDGothicNeo.ttc",
         "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", "/usr/share/fonts/truetype/nanum/NanumGothic.ttf")


@dataclass
class Line:
    """A linear dimension between two picture points (mm of the part)."""
    axis: str                         # h or v
    a: tuple
    b: tuple
    text: str
    names: list
    lane: int = 0


@dataclass
class Leader:
    """A note with an arrow: diameters, radii, chamfers."""
    at: tuple
    text: str
    names: list
    y: float = 0.0


@dataclass
class Sheet:
    views: dict = field(default_factory=lambda: {v: {"lines": [], "leaders": [], "centres": [], "rings": []} for v in ("top", "front", "right")})
    notes: list = field(default_factory=list)


# ----------------------------------------------------------------------------------------
# geometry of the views
# ----------------------------------------------------------------------------------------
def outline(shape, view):
    """(visible polylines, hidden polylines) of the exact projection; smooth edges are left out."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.BRepLib import BRepLib
    from OCP.GCPnts import GCPnts_QuasiUniformDeflection
    from OCP.gp import gp_Ax2
    from OCP.HLRAlgo import HLRAlgo_Projector
    from OCP.HLRBRep import HLRBRep_Algo, HLRBRep_HLRToShape
    import numpy as np
    right, up, _ = render.VIEWS[view]
    algo = HLRBRep_Algo()
    algo.Add(shape)
    algo.Projector(HLRAlgo_Projector(gp_Ax2(solid._pnt((0, 0, 0)), solid._dir(np.cross(right, up)), solid._dir(right))))
    algo.Update()
    algo.Hide()
    found = HLRBRep_HLRToShape(algo)
    out = []
    for names in (("VCompound", "OutLineVCompound"), ("HCompound", "OutLineHCompound")):
        lines = []
        for name in names:
            compound = getattr(found, name)()
            if compound is None or compound.IsNull():
                continue
            solid._static(BRepLib, "BuildCurves3d")(compound)
            for edge in solid._explore(compound, "edge"):
                points = GCPnts_QuasiUniformDeflection(BRepAdaptor_Curve(edge), 0.004)
                lines.append([(points.Value(i).X(), points.Value(i).Y()) for i in range(1, points.NbPoints() + 1)])
        out.append(lines)
    return out


def _num(value):
    return f"{value:.4f}".rstrip("0").rstrip(".") if value % 1 else f"{value:.0f}"


def _extent(shape):
    """(low, high) of the outlines of a sketch shape in plane coordinates."""
    if shape["kind"] == "poly":
        pts = [(p[0].value + shape["at"][0].value, p[1].value + shape["at"][1].value) for p in shape["points"]]
    else:
        if shape["kind"] == "circle":
            half = (shape["d"].value / 2,) * 2
        elif shape["kind"] == "rect":
            half = (shape["size"][0].value / 2, shape["size"][1].value / 2)
        else:
            along, across = (shape["size"][0].value + shape["size"][1].value) / 2, shape["size"][1].value / 2
            half = (along, across) if shape["angle"] == 0 else (across, along)
        pts = [(u + s * half[0], v + t * half[1]) for u, v in solid.placements(shape) for s in (-1, 1) for t in (-1, 1)]
    return tuple(min(p[i] for p in pts) for i in (0, 1)), tuple(max(p[i] for p in pts) for i in (0, 1))


def collect(design, result):
    """Dimensions and notes of a design, placed on the views."""
    out = Sheet()
    line = lambda view, axis, a, b, value, name: abs(value) > 1e-9 and out.views[view]["lines"].append(Line(axis, a, b, _num(abs(value)), [name]))
    for f in design.features:
        data, key = f.data, f.id
        if f.op in ("extrude", "cut"):
            _sketch(out, design, f, line)
            if data["depth"] is not None:
                _depth(out, f, line)
        elif f.op.startswith("revolve"):
            swap = data["axis"] == "X"
            view = VIEW_OF[f.plane]
            seen = set()
            for r, h in ((p[0].value, p[1].value) for p in data["points"]):
                if r and ("r", r) not in seen:
                    line(view, "v" if swap else "h", (h, 0) if swap else (0, h), (h, r) if swap else (r, h), r, f"r@{key}")
                if h and ("h", h) not in seen:
                    line(view, "h" if swap else "v", (0, r) if swap else (r, 0), (h, r) if swap else (r, h), h, f"h@{key}")
                seen |= {("r", r), ("h", h)}
            if data["angle"].value < 360:
                out.notes.append(f"{key}: {_num(data['angle'].value)}° 회전")
        elif f.op in ("fillet", "chamfer"):
            edges = result["edges"][key]
            size, mark = _num(data["size"].value), "R" if f.op == "fillet" else "C"
            edge = max(edges, key=lambda e: (e["middle"][0] + e["middle"][1], e["length"]))
            along = [abs(b - a) for a, b in zip(edge["start"], edge["end"])]
            view = "top" if edge["kind"] == "circle" else {0: "right", 1: "front", 2: "top"}[along.index(max(along))]
            i, j, _ = {"top": (0, 1, 2), "front": (0, 2, 1), "right": (1, 2, 0)}[view]
            at = (edge["middle"][i], edge["middle"][j])
            inward = data["size"].value * (1 - math.sqrt(0.5)) if edge["kind"] == "line" and f.op == "fillet" else 0.0
            at = tuple(c - math.copysign(inward, c) for c in at)
            out.views[view]["leaders"].append(Leader(at, f"{len(edges)}× {mark}{size}" if len(edges) > 1 else mark + size, [f"{mark.lower()}@{key}"]))
        elif f.op == "shell":
            out.notes.append(f"{key}: 벽 두께 {_num(data['size'].value)}")
        elif f.op == "teeth":
            out.notes.append(f"{key}: {f.note}")
        elif f.op == "mirror":
            out.notes.append(f"{_sources(data)}: {f.plane} 평면 대칭")
        else:
            step = f"간격 {_num(data['pitch'].value)}, {data['axis']} 방향" if f.op == "linear" else f"{data['axis']}축 둘레 등간격"
            out.notes.append(f"{_sources(data)}: {int(data['count'].value)}개, {step}")
    return out


def _sources(data):
    return ", ".join(name for name in data["of"] if not name.endswith("_cbore"))


def _sketch(out, design, f, line):
    view, key = VIEW_OF[f.plane], f.id
    seat = next((g for g in design.features if g.id == f"{key}_cbore"), None)
    for shape in f.data["shapes"]:
        spots = solid.placements(shape) if shape["kind"] != "poly" else []
        u, v = shape["at"][0].value, shape["at"][1].value
        low, high = _extent(shape)
        if "grid" in shape:
            gu, gv = (q.value / 2 for q in shape["grid"])
            line(view, "h", (u - gu, v - gv), (u + gu, v - gv), 2 * gu, f"pitch_x@{key}")
            line(view, "v", (u - gu, v - gv), (u - gu, v + gv), 2 * gv, f"pitch_y@{key}")
        if shape["kind"] != "poly":
            line(view, "h", (0, v), (u, v), u, f"x@{key}")
            line(view, "v", (u, 0), (u, v), v, f"y@{key}")
        if "polar" in shape:
            circle, start = shape["polar"][1].value, shape["polar"][2].value
            first = f", 첫 구멍 {_num(start)}°" if start % 90 else ""               # on an axis the centre lines show it
            out.views[view]["leaders"].append(Leader((u + circle / 2 * math.cos(1.0), v + circle / 2 * math.sin(1.0)), f"PCD Ø{_num(circle)}{first}",
                                                     [f"pcd@{key}"] + ([f"angle@{key}"] if first else [])))
            out.views[view]["rings"].append((u, v, circle / 2))
        if shape["kind"] == "rect":
            line(view, "h", low, (high[0], low[1]), shape["size"][0].value, f"width@{key}") if len(spots) == 1 else None
            line(view, "v", low, (low[0], high[1]), shape["size"][1].value, f"height@{key}") if len(spots) == 1 else None
        elif shape["kind"] == "slot":
            half, width = shape["size"][0].value / 2, shape["size"][1].value
            a, b = ((u - half, v), (u + half, v)) if shape["angle"] == 0 else ((u, v - half), (u, v + half))
            line(view, "h" if shape["angle"] == 0 else "v", a, b, 2 * half, f"length@{key}")
            out.views[view]["leaders"].append(Leader(b, f"{len(spots)}× 폭 {_num(width)}" if len(spots) > 1 else f"폭 {_num(width)}", [f"slot_width@{key}"]))
        elif shape["kind"] == "circle":
            _circle(out, f, seat, shape, spots, view)
        else:
            done = set()
            for p in shape["points"]:
                pu, pv = p[0].value + u, p[1].value + v
                if ("u", pu) not in done:
                    line(view, "h", (0, pv), (pu, pv), pu, f"x@{key}")
                if ("v", pv) not in done:
                    line(view, "v", (pu, 0), (pu, pv), pv, f"y@{key}")
                done |= {("u", pu), ("v", pv)}


def _circle(out, f, seat, shape, spots, view):
    if f.id.endswith("_cbore"):
        return                                                 # written with its hole
    hole, d = f.data.get("hole") or {}, shape["d"].value
    count = f"{len(spots)}× " if len(spots) > 1 else ""
    text = f"{count}{hole['thread']} 탭" if hole.get("type") == "tap" else f"{count}Ø{_num(d)}"
    if f.op == "cut":
        text += " 관통" if f.data["through"] else f" 깊이 {_num(f.data['depth'].value)}"
    if seat is not None:
        text += f", 자리 Ø{_num(seat.data['shapes'][0]['d'].value)} 깊이 {_num(seat.data['depth'].value)}"
    u, v = max(spots, key=lambda p: (p[0] + p[1], p[0]))
    reach = (seat.data["shapes"][0]["d"].value if seat is not None else d) / 2
    out.views[view]["leaders"].append(Leader((u + reach * math.cos(math.pi / 4), v + reach * math.sin(math.pi / 4)), text, [f"d@{f.id}", f"depth@{f.id}"]))
    out.views[view]["centres"] += [(x, y, reach) for x, y in spots]


def _depth(out, f, line):
    """Depth along the sketch normal, shown where the normal lies in the picture."""
    if (f.data.get("hole") or f.op == "cut" and f.data["shapes"][0]["kind"] == "circle") and f.data["shapes"]:
        return                                                 # part of the hole note
    axis, depth = PLANES[f.plane][2], f.data["depth"].value
    start = f.offset.value - (depth / 2 if f.data["mid"] else 0)
    ends = sorted((start, start + (1 if f.data["mid"] else f.data["dir"]) * depth))
    low, _ = _extent(f.data["shapes"][0])
    if axis == 2:
        line("front", "v", (low[0], ends[0]), (low[0], ends[1]), depth, f"depth@{f.id}")
    elif axis == 1:
        line("top", "v", (low[0], ends[0]), (low[0], ends[1]), depth, f"depth@{f.id}")
    else:
        line("top", "h", (ends[0], low[0]), (ends[1], low[0]), depth, f"depth@{f.id}")


# ----------------------------------------------------------------------------------------
# layout
# ----------------------------------------------------------------------------------------
def _tidy(sheet, planned):
    """One dimension per distance, tolerances and their numbers in the text, lanes that do not overlap."""
    marks = {}
    for row in planned["rows"] if planned else ():
        if row["kind"] == "size":
            tail = f" {row['fit']} ({row['text'].split('(')[1]}" if row["fit"] else f" {row['text']}"
            marks[row["dim"]] = (row["no"], tail)
    for view in sheet.views.values():
        kept = {}
        for item in view["lines"]:
            i = 0 if item.axis == "h" else 1
            key = (item.axis, *sorted((round(item.a[i], 3), round(item.b[i], 3))))
            if key in kept:
                kept[key].names += item.names
            else:
                kept[key] = item
        view["lines"] = sorted(kept.values(), key=lambda d: abs(d.a[0] - d.b[0]) + abs(d.a[1] - d.b[1]))
        for item in view["lines"] + view["leaders"]:
            item.flags = [marks[n] for n in item.names if n in marks]


def _layout(sheet, size, paper):
    """(scale, {view: origin of its picture centre on paper}, room) for the largest scale that fits."""
    x, y, z = size
    lanes = {v: {a: max([d.lane + 1 for d in view["lines"] if d.axis == a] or [0]) for a in "hv"} for v, view in sheet.views.items()}
    notes = {v: max([len(d.text) + 14 * bool(d.flags) for d in view["leaders"]] or [0]) for v, view in sheet.views.items()}
    for up, down in SCALES:
        k = up / down
        left = 6 + LANE * max(lanes["top"]["v"], lanes["front"]["v"])
        middle = 8 + 2.1 * max(notes["top"], notes["front"]) + LANE * lanes["right"]["v"]
        wide = left + x * k + middle + y * k + 4 + 2.1 * notes["right"]
        high = 8 + z * k + LANE * lanes["front"]["h"] + 6 + LANE * max(lanes["top"]["h"], 1) + y * k
        if wide <= paper[0] - 2 * MARGIN - 6 and high <= paper[1] - 2 * MARGIN - TITLE - 6:
            break
    spare = [max(0.0, free) / 2 for free in (paper[0] - 2 * MARGIN - 6 - wide, paper[1] - 2 * MARGIN - TITLE - 6 - high)]
    front = (MARGIN + left + 6 + x * k / 2 + 0.6 * spare[0], MARGIN + TITLE + 6 + LANE * lanes["front"]["h"] + z * k / 2 + spare[1])
    top = (front[0], front[1] + z * k / 2 + 10 + LANE * max(lanes["top"]["h"], 1) + y * k / 2)
    right = (front[0] + x * k / 2 + middle + y * k / 2, front[1])
    return (up, down), {"front": front, "top": top, "right": right}


def _lanes(items, k, width):
    """Lane numbers so that dimensions with their texts do not overlap."""
    taken = {"h": [], "v": []}
    for item in items:
        i = 0 if item.axis == "h" else 1
        low, high = sorted((item.a[i] * k, item.b[i] * k))
        text = max(width(item), high - low) + 3
        middle = (low + high) / 2
        span = (middle - text / 2, middle + text / 2)
        lanes = taken[item.axis]
        for n, spans in enumerate(lanes):
            if all(span[1] < s[0] or span[0] > s[1] for s in spans):
                spans.append(span)
                item.lane = n
                break
        else:
            lanes.append([span])
            item.lane = len(lanes) - 1


# ----------------------------------------------------------------------------------------
# drawing on paper
# ----------------------------------------------------------------------------------------
class Paper:
    """Sheet in millimetres with the origin at the lower left, drawn with Pillow."""

    def __init__(self, size, dots):
        from PIL import Image, ImageDraw
        self.size, self.dots = size, dots
        self.image = Image.new("RGB", (round(size[0] * dots), round(size[1] * dots)), "white")
        self.draw, self._fonts = ImageDraw.Draw(self.image), {}

    def font(self, mm):
        from PIL import ImageFont
        if mm not in self._fonts:
            path = next((p for p in (os.environ.get("SOLIDWORKS_MCP_FONT"), *FONTS) if p and os.path.isfile(p)), None)
            self._fonts[mm] = ImageFont.truetype(path, round(mm * self.dots)) if path else render._font(round(mm * self.dots))
        return self._fonts[mm]

    def px(self, p):
        return p[0] * self.dots, (self.size[1] - p[1]) * self.dots

    def line(self, points, colour=INK, width=0.35, dash=None):
        pts = [self.px(p) for p in points]
        w = max(1, round(width * self.dots))
        if not dash:
            self.draw.line(pts, fill=colour, width=w, joint="curve")
            return
        on, off = (d * self.dots for d in dash)
        travelled = 0.0                                        # the pattern runs on across short segments
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            length = math.hypot(x1 - x0, y1 - y0)
            if length < 1e-6:
                continue
            n = int(travelled // (on + off))
            while n * (on + off) < travelled + length:
                a, b = max(n * (on + off) - travelled, 0.0) / length, min(n * (on + off) + on - travelled, length) / length
                if b > a:
                    self.draw.line([(x0 + (x1 - x0) * a, y0 + (y1 - y0) * a), (x0 + (x1 - x0) * b, y0 + (y1 - y0) * b)], fill=colour, width=w)
                n += 1
            travelled += length

    def arrow(self, tip, angle, colour=THIN):
        c, s, long, half = math.cos(angle), math.sin(angle), 2.4, 0.42
        self.draw.polygon([self.px(tip), self.px((tip[0] - long * c - half * s, tip[1] - long * s + half * c)),
                           self.px((tip[0] - long * c + half * s, tip[1] - long * s - half * c))], fill=colour)

    def width(self, text, mm):
        return self.draw.textlength(text, font=self.font(mm)) / self.dots

    def text(self, p, text, mm=3.2, colour=INK, anchor="lm", turn=False, back=False):
        if turn:
            from PIL import Image, ImageDraw
            w, h = round((self.width(text, mm) + 0.6) * self.dots), round(mm * 1.4 * self.dots)
            patch = Image.new("RGB", (max(w, 1), h), "white")
            ImageDraw.Draw(patch).text((w / 2, h / 2), text, font=self.font(mm), fill=colour, anchor="mm")
            x, y = self.px(p)
            self.image.paste(patch.rotate(90, expand=True), (round(x - h / 2), round(y - w / 2)))
            return
        x, y = self.px(p)
        if back:
            box = self.draw.textbbox((x, y), text, font=self.font(mm), anchor=anchor)
            self.draw.rectangle((box[0] - 0.4 * self.dots, box[1] - 0.2 * self.dots, box[2] + 0.4 * self.dots, box[3] + 0.2 * self.dots), fill="white")
        self.draw.text((x, y), text, font=self.font(mm), fill=colour, anchor=anchor)

    def flag(self, p, label):
        """Tolerance number in a circle; returns the width used."""
        w = self.width(label, 2.6) + 2.4
        x, y = self.px((p[0], p[1]))
        r = 2.1 * self.dots
        self.draw.rounded_rectangle((x, y - r, x + w * self.dots, y + r), radius=r, fill="white", outline=FLAG, width=max(1, round(0.25 * self.dots)))
        self.draw.text((x + w * self.dots / 2, y), label, font=self.font(2.6), fill=FLAG, anchor="mm")
        return w


def _content(item):
    """Text of a dimension with its tolerance, and the tolerance numbers."""
    return item.text + "".join(tail for _, tail in item.flags[:1]), [number for number, _ in item.flags]


def _views(paper, sheet, shape, k, places, centre):
    ij = {"top": (0, 1), "front": (0, 2), "right": (1, 2)}
    for view, place in places.items():
        mid = tuple(centre[i] for i in ij[view])
        at = lambda p, m=mid, o=place: (o[0] + (p[0] - m[0]) * k, o[1] + (p[1] - m[1]) * k)
        visible, hidden = outline(shape, view)
        for points in hidden:
            paper.line([at(p) for p in points], THIN, 0.18, (1.6, 0.9))
        for points in visible:
            paper.line([at(p) for p in points], INK, 0.42)
        for u, v, reach in sheet.views[view]["centres"]:
            r = reach + 2.0 / k
            paper.line([at((u - r, v)), at((u + r, v))], THIN, 0.13, (3.0, 0.8))
            paper.line([at((u, v - r)), at((u, v + r))], THIN, 0.13, (3.0, 0.8))
        for u, v, r in sheet.views[view]["rings"]:             # pitch circles
            paper.line([at((u + r * math.cos(t * math.pi / 60), v + r * math.sin(t * math.pi / 60))) for t in range(121)], THIN, 0.13, (3.0, 0.8))
        everything = [at(p) for points in visible for p in points]
        low, high = [min(p[i] for p in everything) for i in (0, 1)], [max(p[i] for p in everything) for i in (0, 1)]
        for item in sheet.views[view]["lines"]:
            _linear(paper, item, at, low)
        _leaders(paper, sheet.views[view]["leaders"], at, low, high)
        paper.text(((low[0] + high[0]) / 2, high[1] + 4), {"top": "평면도", "front": "정면도", "right": "우측면도"}[view], 3.0, THIN, "mm")


def _linear(paper, item, at, low):
    a, b = at(item.a), at(item.b)
    text, numbers = _content(item)
    if item.axis == "h":
        y = low[1] - LANE * (item.lane + 1)
        for p in (a, b):
            paper.line([(p[0], min(p[1], low[1]) - 1), (p[0], y - 1.2)], THIN, 0.13)
        paper.line([(a[0], y), (b[0], y)], THIN, 0.18)
        paper.arrow((max(a[0], b[0]), y), 0)
        paper.arrow((min(a[0], b[0]), y), math.pi)
        x, w = (a[0] + b[0]) / 2, paper.width(text, 3.2)
        paper.text((x, y + 2.0), text, back=True, anchor="mm")
        for number in numbers:
            w += 2 * paper.flag((x + w / 2 + 1, y + 2.0), number)
    else:
        x = low[0] - LANE * (item.lane + 1)
        for p in (a, b):
            paper.line([(min(p[0], low[0]) - 1, p[1]), (x - 1.2, p[1])], THIN, 0.13)
        paper.line([(x, a[1]), (x, b[1])], THIN, 0.18)
        paper.arrow((x, max(a[1], b[1])), math.pi / 2)
        paper.arrow((x, min(a[1], b[1])), -math.pi / 2)
        y = (a[1] + b[1]) / 2
        paper.text((x - 2.2, y), text, turn=True)
        for i, number in enumerate(numbers):
            paper.flag((x - 5.0, y + paper.width(text, 3.2) / 2 + 3 + 5 * i), number)


def _leaders(paper, leaders, at, low, high):
    if not leaders:
        return
    leaders = sorted(leaders, key=lambda n: -at(n.at)[1])
    y, spots = high[1] + 1.0, []
    for note in leaders:                                       # one text line each, from top to bottom
        y = min(y - 6.0, at(note.at)[1] + 4.0)
        spots.append(y)
    lift = max(0.0, low[1] + 1.0 - spots[-1])                  # keep the column beside the view
    x = high[0] + 7.0
    for note, y in zip(leaders, spots):
        y, tip = y + lift, at(note.at)
        paper.line([tip, (x - 2, y), (x, y)], THIN, 0.18)
        paper.arrow(tip, math.atan2(tip[1] - y, tip[0] - x + 2))
        text, numbers = _content(note)
        paper.text((x + 0.8, y), text, 3.0)
        w = paper.width(text, 3.0) + 2
        for number in numbers:
            w += paper.flag((x + w, y), number) + 0.8


def _frame(paper, rows, notes):
    w, h = paper.size
    corner = [(MARGIN, MARGIN), (w - MARGIN, MARGIN), (w - MARGIN, h - MARGIN), (MARGIN, h - MARGIN), (MARGIN, MARGIN)]
    paper.line(corner, INK, 0.5)
    left, top, step = w - MARGIN - 118, MARGIN + 7.0 * math.ceil(len(rows) / 2), 7.0
    for i in range(math.ceil(len(rows) / 2) + 1):
        paper.line([(left, MARGIN + i * step), (w - MARGIN, MARGIN + i * step)], INK, 0.25)
    for x in (left, left + 17, left + 59, left + 76):
        paper.line([(x, MARGIN), (x, top)], INK, 0.25)
    for i, (label, value) in enumerate(rows):
        x, y = left + 59 * (i % 2), top - step * (i // 2) - step / 2
        paper.text((x + 1.5, y), label, 2.6, THIN)
        paper.text((x + 18.5, y), value, 3.0)
    for i, note in enumerate(notes):
        paper.text((MARGIN + 4, MARGIN + 4 + 5.0 * (len(notes) - 1 - i)), note, 2.9)


def _wrap(paper, text, width, mm):
    lines, line = [], ""
    for word in str(text).split(" "):
        trial = f"{line} {word}".strip()
        if paper.width(trial, mm) <= width or not line:
            line = trial
        else:
            lines.append(line)
            line = word
    return lines + [line]


def _reasons(paper, table):
    """Second page: the reason table."""
    w, h = paper.size
    paper.line([(MARGIN, MARGIN), (w - MARGIN, MARGIN), (w - MARGIN, h - MARGIN), (MARGIN, h - MARGIN), (MARGIN, MARGIN)], INK, 0.5)
    paper.text((MARGIN + 6, h - MARGIN - 9), "공차 근거표", 5.0)
    shares, room, mm = (0.06, 0.16, 0.16, 0.30, 0.20, 0.12), w - 2 * MARGIN - 12, 3.0
    x0, y = MARGIN + 6, h - MARGIN - 17
    for r, row in enumerate(table):
        cells = [_wrap(paper, cell, share * room - 3, mm) for cell, share in zip(row, shares)]
        height = 4.6 * max(map(len, cells)) + 2.6
        x = x0
        for c, (cell, share) in enumerate(zip(cells, shares)):
            for i, line in enumerate(cell):
                paper.text((x + 1.5, y - 3.6 - 4.6 * i), line, mm, THIN if r == 0 else FLAG if c == 0 and line.startswith("T") else INK)
            x += share * room
        y -= height
        paper.line([(x0, y), (x0 + room, y)], INK if r == 0 else (205, 210, 216), 0.35 if r == 0 else 0.18)


def draft(design, result, planned=None, paper="A3", dots=8.0):
    """[page 1, page 2] as Pillow images. planned: tolerance plan of drawing.make_plan(); without it there is one page."""
    from ..tolerances import reason_table
    from ..drawing import notes as plan_notes
    shape = solid.build(design).shape
    sheet = collect(design, result)
    known = {d["name"] for d in named(design)}
    _tidy(sheet, planned)
    size = [result["metrics"]["extent_" + a] for a in "xyz"]
    centre = [(a + b) / 2 for a, b in zip(result["box_min_mm"], result["box_max_mm"])]
    page = Paper(SHEETS[paper], dots)
    width = lambda item: page.width(_content(item)[0], 3.2) + 8 * len(item.flags)
    scale = (1, 1)
    for _ in range(3):                                         # lanes depend on the scale and the scale on the lanes
        k = scale[0] / scale[1]
        for view in sheet.views.values():
            _lanes(view["lines"], k, width)
        scale, places = _layout(sheet, size, SHEETS[paper])
    k = scale[0] / scale[1]
    _views(page, sheet, shape, k, places, centre)
    mesh = solid.mesh(shape, max(size) / 800)
    from PIL import Image
    above = SHEETS[paper][1] - MARGIN - places["right"][1] - size[2] * k / 2 - 14      # free height over the right view
    side = max(30.0, min(SHEETS[paper][0] - MARGIN - places["right"][0] + size[1] * k / 2 - 4, above / 0.8, 110.0))
    picture = Image.fromarray(render.picture(mesh, "iso", round(side * dots), round(side * 0.8 * dots))[0])
    x, y = page.px((SHEETS[paper][0] - MARGIN - side - 3, SHEETS[paper][1] - MARGIN - 3))
    page.image.paste(picture, (round(x), round(y)))
    shown = {n for view in sheet.views.values() for item in view["lines"] + view["leaders"] for n in item.names}
    missing = [r for r in (planned["rows"] if planned else ()) if r["kind"] == "size" and r["dim"] not in shown]
    lines = (plan_notes(planned) if planned else ["공차 계획 없음"]) + sheet.notes
    lines += [f"{r['no']}  {r['dim']} {_num(r['size'])}  {r['text']}" for r in missing if r["dim"] in known]
    _frame(page, [("품명", design.name), ("재질", design.material), ("척도", f"{scale[0]}:{scale[1]}  ({paper})"), ("질량", f"{result['metrics']['mass_kg']:.4g} kg"),
                  ("각법", "제3각법, 단위 mm"), ("날짜", date.today().isoformat()), ("상태", "가설계 초안"), ("용도", "검토용, 제작용 아님")], lines)
    pages = [page.image]
    if planned and planned["rows"]:
        second = Paper(SHEETS[paper], dots)
        _reasons(second, reason_table(planned))
        pages.append(second.image)
    return pages


def save(pages, folder, dots=8.0):
    """drawing.png (page 1) and drawing.pdf (all pages, true size) in a folder; returns the paths."""
    from pathlib import Path
    folder = Path(folder)
    pages[0].save(folder / "drawing.png")
    pages[0].save(folder / "drawing.pdf", save_all=True, append_images=pages[1:], resolution=dots * 25.4)
    return [str(folder / "drawing.png"), str(folder / "drawing.pdf")]


def thumbnail(page, width=1400):
    """PNG bytes small enough for a chat."""
    small = page.resize((width, round(page.height * width / page.width)))
    out = io.BytesIO()
    small.save(out, "PNG")
    return out.getvalue()
