"""Drawings with checked tolerances. Every tolerance carries its reason, in the plan and on the sheet.

make_plan()  works without SolidWorks: sizes come from the pre-design or from a captured part, the limits
             and the numbers behind each reason from tolerances.py
create()     native drawing: third-angle views, model dimensions with the tolerances and their numbers
             (T1, T2, ...), general note, and a second sheet with the reason table
"""
from __future__ import annotations

import math
import os
import re
import time

from . import tolerances

PAPERS = {"A4": (6, 0.297, 0.210), "A3": (8, 0.420, 0.297), "A2": (9, 0.594, 0.420), "A1": (10, 0.841, 0.594)}   # swDwgPaperSizes_e
SCALES = ((10, 1), (5, 1), (2, 1), (1, 1), (1, 2), (1, 5), (1, 10), (1, 20), (1, 50), (1, 100))                   # ISO 5455
NO_FORMAT = 13                                                # swDwgTemplateNone
TOL_FIT, TOL_SYMMETRIC, TOL_BILATERAL = 8, 4, 2               # swTolType_e: fit with tolerance, symmetric, bilateral
PREFIX, SUFFIX, BELOW = 1, 2, 4                               # swDimensionTextParts_e
HIDDEN_LINES = 1                                              # swDisplayMode_e: hidden lines dashed
FONT = "굴림"                                                  # the PDF export fails on Korean text in the default font and in 맑은 고딕


class DrawingError(RuntimeError):
    """The drawing could not be made; the message says what is missing."""


# ----------------------------------------------------------------------------------------
# plan
# ----------------------------------------------------------------------------------------
_HINTS = (("bearing", "베어링", "bearing_housing", "bearing_shaft"), ("dowel", "핀", "pin_press_hole", None),
          ("locat", "위치 결정", "locating_bore", "locating_boss"), ("slid", "미끄", "sliding_bore", "sliding_shaft"),
          ("key", "키홈", "key_slot_hub", "key_slot_shaft"))


def suggest(design):
    """Dimensions that usually need a tolerance, read from the pre-design. Starting points only: the reason (why)
    has to come from what the part does."""
    from .predesign.dims import named
    from . import sizes as grid
    out, dims = [], named(design)
    for f in design.features:
        hole = f.data.get("hole") or {}
        thread = hole.get("thread")
        spread = [d for d in dims if d["feature"] == f.id and re.match(r"(pitch_[xy]|pcd)", d["name"])]
        if thread and hole.get("type") in ("clear", "tap") and spread:
            bolt = float(thread[1:])
            size = grid.CLEARANCE_HOLES[thread][1]
            entry = {"for": "bolt_pattern", "bolt": bolt, "hole": size, **({"fixed": True} if hole["type"] == "tap" else {})}
            out += [{"dim": d["name"], **entry, "because": f"{thread} 볼트가 상대 부품과 한 번에 맞아야 하는 간격"} for d in spread]
    for name, param in design.params.items():
        text = f"{name} {param.why}".lower()
        for english, korean, for_hole, for_shaft in _HINTS:
            if english in text or korean in text:
                for d in (d for d in dims if d["expr"] == name and d["diameter"]):
                    role = for_hole if design.feature(d["feature"]).op in ("cut", "hole", "revolve_cut") else for_shaft
                    if role:
                        out.append({"dim": d["name"], "for": role, "because": f"{tolerances.FUNCTIONS[role]['ko']} ({param.why})"})
                break
    return out


def make_plan(entries, datums=None, design=None, sizes=None, process="cnc", general="m"):
    """Checked tolerance plan. sizes: {name: value or {value, diameter}} when there is no pre-design."""
    native = {}
    if design is not None:
        from .predesign.dims import find, named
        sizes = {d["name"]: {"value": d["value"], "diameter": d["diameter"]} for d in named(design)}
        resolved = []
        for entry in entries or ():
            entry = dict(entry)
            if not entry.get("geo"):
                dim = find(design, str(entry.get("dim") or entry.get("on") or ""))
                entry["dim"] = dim["name"]
                native[dim["name"]] = dim["native"]
            resolved.append(entry)
        entries = resolved
    planned = tolerances.plan(entries or (), sizes, datums, general, process)
    for row in planned["rows"]:
        if row["kind"] == "size":
            row["native"] = native.get(row["dim"], row["dim"])
    if design is not None:
        from .predesign.dims import drawing_text
        planned["texts"], planned["left_out"] = drawing_text(design)
    largest = max([abs(float(v["value"] if isinstance(v, dict) else v)) for v in (sizes or {}).values()] or [400])
    planned["general_note"] = tolerances.general_note(general, largest=max(120, largest))
    return planned


def markdown(planned):
    """The reason table as Markdown, plus the general note and the warnings."""
    rows = tolerances.reason_table(planned)
    clean = lambda cell: str(cell).replace("|", "\\|")
    lines = ["| " + " | ".join(map(clean, rows[0])) + " |", "|" + "---|" * len(rows[0])]
    lines += ["| " + " | ".join(map(clean, row)) + " |" for row in rows[1:]]
    lines += ["", planned["general_note"]]
    if planned["warnings"]:
        lines += [""] + [f"주의: {w}" for w in planned["warnings"]]
    return "\n".join(lines)


def notes(planned):
    """Text lines of the first sheet: general tolerance, datums, geometric tolerances, where the reasons are."""
    lines = [planned["general_note"]]
    lines += [f"데이텀 {d['label']}: {d['on']}" for d in planned["datums"]]
    lines += [f"{r['no']}  {r['text']}  ({r['on']})" for r in planned["rows"] if r["kind"] == "geometric"]
    if planned["rows"]:
        lines.append("T 번호의 공차를 넣은 이유는 2쪽 표에 있음")
    return lines


# ----------------------------------------------------------------------------------------
# native drawing
# ----------------------------------------------------------------------------------------
def pick_scale(box_mm, paper):
    """Largest standard scale at which front (x by y), top (x by z) and right (z by y) views fit with room for dimensions."""
    _, width, height = PAPERS[paper]
    x, y, z = (max(v, 1.0) for v in box_mm)
    for up, down in SCALES:
        k = up / down
        if (x + z) * k <= width * 1000 * 0.46 and (y + z) * k <= height * 1000 * 0.50:
            return up, down
    return SCALES[-1]


def view_spots(x, y, z, width, height):
    """Centres of the front (x by y), top (x by z) and right (z by y) views; metres on the sheet. The space between
    them holds the rows of dimensions: 35 mm at least, more where the sheet has room."""
    up = min(max((height - 0.105 - y - z) / 2, 0.035), 0.065)
    side = min(max((width * 0.64 - 0.03 - x - z) / 2, 0.035), 0.05)
    front = (0.03 + x / 2, 0.07 + y / 2)
    return front, (front[0], front[1] + y / 2 + up + z / 2), (front[0] + x / 2 + side + z / 2, front[1])


_VIEW_NAMES = {"iso": ("isometric", "등각"), "bottom": ("bottom", "아랫", "아래", "밑")}


def _view_name(model, which):
    """Name of a standard view in the language of this installation, or None."""
    from .com import val
    names = [str(n) for n in val(model, "GetModelViewNames") or ()]
    return next((n for n in names if n.lower().lstrip("*").startswith(_VIEW_NAMES[which])), None)


def _views(drawing):
    from .com import val
    view, out = val(drawing, "GetFirstView"), []
    view = val(view, "GetNextView") if view is not None else None                   # the first one is the sheet itself
    while view is not None:
        out.append(view)
        view = val(view, "GetNextView")
    return out


def _views_z_up(drawing, model, path, spots):
    """Front, top and right views of a part whose height runs along Z (the frame of the pre-design).

    SolidWorks calls its XY plane "front"; the front of such a part is what it calls the bottom view, and the other
    two are projected from there. False when this installation has no view of that name."""
    from .com import call, select, val
    name = _view_name(model, "bottom")
    front = call(drawing, "CreateDrawViewFromModelView3", path, name, *spots[0], 0.0) if name else None
    if front is None:
        return False
    for spot in spots[1:]:
        call(drawing, "ClearSelection2", True)
        if not select(drawing, str(val(front, "GetName2")), "DRAWINGVIEW", x=spots[0][0], y=spots[0][1]) \
                or call(drawing, "CreateUnfoldedViewAt3", *spot, 0.0, False) is None:
            raise DrawingError("SolidWorks did not project the top and right views")
    call(drawing, "ClearSelection2", True)
    return True


def _place(sw, drawing, model, path, paper, height_axis="Y"):
    """Three aligned views and an isometric one; returns the scale. Needs automatic scaling of new views off."""
    from .com import arr, call, val
    from .verification import model_report
    size = (model_report(model).get("box_mm") or {}).get("size") or [100.0, 100.0, 100.0]
    if height_axis == "Z":
        size = [size[0], size[2], size[1]]                                          # as seen in the front view: width, height, depth
    up, down = pick_scale(size, paper)
    _, width, height = PAPERS[paper]
    sheet = val(drawing, "GetCurrentSheet")
    present = list(val(sheet, "GetProperties2"))                                    # keep the template's format, set scale and projection
    call(sheet, "SetProperties2", int(present[0]), int(present[1]), float(up), float(down), False, float(present[5]), float(present[6]), True)
    k = up / down / 1000.0
    x, y, z = (max(v, 1.0) * k for v in size)
    spots = view_spots(x, y, z, width, height)
    if height_axis != "Z" or not _views_z_up(drawing, model, path, spots):
        if not call(drawing, "Create3rdAngleViews2", path):
            raise DrawingError("SolidWorks did not create the three views; is the model file still at its saved path?")
        for view, spot in zip(_views(drawing), spots):
            view.Position = arr(spot)
    for i, view in enumerate(_views(drawing)):                                      # holes seen from the side: dashed lines
        if i != (1 if height_axis == "Z" else 0):
            call(view, "SetDisplayMode3", False, HIDDEN_LINES, False, True)
    name = _view_name(model, "iso")
    iso = call(drawing, "CreateDrawViewFromModelView3", path, name, width * 0.78, height * 0.74, 0.0) if name else None
    return (up, down), iso is not None


def _fonts(sw, drawing):
    """Text formats of the drawing: a font with Korean letters, and small table text."""
    from .com import call, const
    for name, fallback, height in (("swDetailingNoteTextFormat", 0, 0.0035), ("swDetailingDimensionTextFormat", 1, 0.0035),
                                   ("swDetailingGeneralTableTextFormat", 7, TABLE_TEXT / 1000), ("swDetailingTableTextFormat", 17, TABLE_TEXT / 1000)):
        index = const(sw, name, fallback)
        text = call(drawing.Extension, "GetUserPreferenceTextFormat", index, 0)
        if text is not None:
            text.TypeFaceName, text.CharHeight = FONT, height
            call(drawing.Extension, "SetUserPreferenceTextFormat", index, 0, text)


def _show_dimensions(sw, drawing, first):
    """Model dimensions, each in one view only: the view that shows the sketches (first) takes what it can."""
    from .com import call, const, select, val
    kinds = const(sw, "swInsertDimensionsMarkedForDrawing", 32768) | const(sw, "swInsertDimensionsNotMarkedForDrawing", 524288)
    views = _views(drawing)[:3]
    for view in [views[first]] + [v for i, v in enumerate(views) if i != first]:
        name = str(val(view, "GetName2"))
        call(drawing, "ActivateView", name)
        call(drawing, "ClearSelection2", True)
        x, y = tuple(view.Position)[:2]
        if select(drawing, name, "DRAWINGVIEW", x=x, y=y):
            call(drawing, "InsertModelAnnotations3", 0, kinds, False, True, True, True)    # also those of hidden edges: hole depths
    call(drawing, "ClearSelection2", True)


def _displayed(drawing):
    """[(view, display dimension, name of the model dimension)] on the active sheet."""
    from .com import call, val
    from .revision.capture import short_name
    out = []
    for view in _views(drawing):
        display = val(view, "GetFirstDisplayDimension5")
        while display is not None:
            out.append((view, display, short_name(call(display, "GetDimension2", 0).FullName)))
            display = val(display, "GetNext5")
    return out


def decimals(value, most=4):
    """Decimal places a value needs: 80 -> 0, 6.6 -> 1, 0.021 -> 3."""
    return next((n for n in range(most) if abs(round(value, n) - value) < 1e-7), most)


def _tidy(drawing, planned):
    """Numbers with the decimals they need, hole counts, nothing said twice, and an even layout."""
    from .com import call, pick, val
    texts, left_out = planned.get("texts") or {}, planned.get("left_out") or ()
    limits = {r["native"]: (r["lower"], r["upper"]) for r in planned["rows"] if r["kind"] == "size"}
    chosen = lambda display, append: pick(val(display, "GetAnnotation"), append)
    for _, display, name in _displayed(drawing):
        if name in left_out or name.startswith("offset@"):                          # offset: height of a sketch plane
            if chosen(display, False):
                call(drawing.Extension, "DeleteSelection2", 0)
            continue
        dim = call(display, "GetDimension2", 0)
        angle = name.startswith("angle")
        value = math.degrees(float(dim.SystemValue)) if angle else float(dim.SystemValue) * 1000.0
        tolerance = max(decimals(abs(v)) for v in limits.get(name, (0.0,)))
        places = decimals(value, 2)
        call(display, "SetPrecision3", places, places, tolerance, tolerance)
        for part, text in zip((PREFIX, SUFFIX), texts.get(name, ())):
            if text:
                call(display, "SetText", part, text)
    shown = _displayed(drawing)
    for view in _views(drawing):
        name = val(view, "GetName2")
        mine = [display for v, display, _ in shown if val(v, "GetName2") == name]
        call(drawing, "ActivateView", str(name))
        call(drawing, "ClearSelection2", True)
        if len([d for i, d in enumerate(mine) if chosen(d, bool(i))]) > 1:
            call(drawing.Extension, "AlignDimensions", 0, 0.0)                      # swAlignDimensionType_AutoArrange
    call(drawing, "ClearSelection2", True)


def _set_tolerances(model, planned):
    """Tolerances on the model's dimensions. Returns (number of each dimension, what could not be done)."""
    from .com import call, val
    problems, wanted = [], {}
    for row in planned["rows"]:
        if row["kind"] != "size":
            continue
        dim = call(model, "Parameter", row["native"])
        if dim is None:
            problems.append(f"{row['no']} {row['dim']}: 파트에서 치수를 찾지 못함")
            continue
        tolerance = val(dim, "Tolerance")
        if row["fit"]:
            tolerance.Type = TOL_FIT
            hole = row["fit"][0].isupper()
            call(tolerance, "SetFitValues", row["fit"] if hole else "", "" if hole else row["fit"])
        else:
            tolerance.Type = TOL_SYMMETRIC if abs(row["upper"] + row["lower"]) < 1e-9 else TOL_BILATERAL
            call(tolerance, "SetValues", row["lower"] / 1000.0, row["upper"] / 1000.0)
            if abs(float(val(tolerance, "GetMaxValue")) - row["upper"] / 1000.0) > 1e-9:
                problems.append(f"{row['no']} {row['dim']}: SolidWorks가 공차 값 {row['text']}을 받지 않음")
        wanted[row["native"]] = row["no"]
    return wanted, problems


def _number(drawing, wanted):
    """T1, T2, ... under the dimensions that carry a tolerance. Returns what is not visible in any view."""
    from .com import call
    shown = set()
    for _, display, name in _displayed(drawing):
        if name in wanted and name not in shown:
            call(display, "SetText", BELOW, wanted[name])
            shown.add(name)
    return [f"{number} {name}: 공차는 넣었지만 도면 뷰에 이 치수가 보이지 않음" for name, number in wanted.items() if name not in shown]


def _note(drawing, lines, x, y):
    from .com import call, val
    note = call(drawing, "InsertNote", "\n".join(lines))
    if note is None:
        return False
    call(val(note, "GetAnnotation"), "SetPosition2", x, y, 0.0)
    return True


TABLE_TEXT = 2.8                                              # mm


def _lines(text, width_mm):
    """Lines a text takes in a table cell; Korean letters are about as wide as they are high."""
    wide = sum(1.0 if ord(c) > 0x1100 else 0.55 for c in str(text)) * TABLE_TEXT * 1.05
    return max(1, math.ceil(wide / max(width_mm - 2.5, 1.0)))


def _table(sw, drawing, rows, x, y, widths_mm, corner="TopLeft"):
    """Table with its corner at x, y (m). None when SolidWorks does not make one."""
    from .com import call, const, put
    anchor = const(sw, f"swBOMConfigurationAnchor_{corner}", {"TopLeft": 1, "BottomRight": 4}[corner])
    table = call(drawing, "InsertTableAnnotation2", False, x, y, anchor, "", len(rows), len(rows[0]))
    if table is None:
        return None
    for column, width in enumerate(widths_mm):
        call(table, "SetColumnWidth", column, width / 1000.0, 0)
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            put(table, "Text", r, c, str(text))
        height = max(_lines(text, width) for text, width in zip(row, widths_mm)) * TABLE_TEXT * 1.45 + 3.0
        call(table, "SetRowHeight", r, height / 1000.0, 0)
    return table


def _title_block(sw, drawing, model, paper, scale):
    """Small title block; only when the template brings no sheet format of its own."""
    from .com import call, val
    sheet = val(drawing, "GetCurrentSheet")
    if int(list(val(sheet, "GetProperties2"))[1]) != NO_FORMAT:
        return True
    material = ((str(val(model, "MaterialIdName") or "").split("|") + [""])[1]) or "-"
    mass = call(model.Extension, "CreateMassProperty")
    source = os.path.basename(str(val(model, "GetPathName")))
    rows = [("품명", os.path.splitext(source)[0], "재질", material),
            ("척도", f"{scale[0]}:{scale[1]} ({paper})", "질량", f"{float(mass.Mass):.4g} kg" if mass is not None else "-"),
            ("각법", "제3각법, 단위 mm", "날짜", time.strftime("%Y-%m-%d")),
            ("파일", source, "상태", "검토용")]
    return _table(sw, drawing, rows, PAPERS[paper][1] - 0.01, 0.01, (14, 46, 14, 46), "BottomRight") is not None


def _reason_sheet(sw, drawing, planned, paper):
    """Second sheet with the reason table; a plain note when the table cannot be made."""
    from .com import call
    code, width, height = PAPERS[paper]
    rows = tolerances.reason_table(planned)
    call(drawing, "NewSheet3", "공차 근거표", code, NO_FORMAT, 1.0, 1.0, False, "", width, height, "")
    call(drawing, "ActivateSheet", "공차 근거표")
    _note(drawing, ["공차 근거표: 번호마다 넣은 이유와 계산, 검사 방법"], 0.015, height - 0.012)
    widths = [(width * 1000 - 30) * share for share in (0.05, 0.16, 0.17, 0.30, 0.22, 0.10)]
    if _table(sw, drawing, rows, 0.015, height - 0.025, widths) is None:
        _note(drawing, [" / ".join(row) for row in rows], 0.015, height - 0.03)
        return False
    return True


def create(sw, model, planned, path=None, paper="A3", configured_template=None, height_axis="Y"):
    """Make, save and export the drawing of a saved part or assembly. Returns {drawing, pdf, scale, problems, model_saved}.

    Tolerances, numbers and hole counts belong to the model's dimensions: closed without saving the model, they are
    gone from the drawing too. So the model is saved as well, unless it had other unsaved changes before.
    height_axis: the model axis that points up in the front view, Z for parts built from a pre-design."""
    from .com import call, const, new_document, save_in_place, switched, val
    source = str(val(model, "GetPathName") or "")
    if not source:
        raise DrawingError("save the part first: a drawing refers to the file")
    if paper not in PAPERS:
        raise DrawingError(f"paper must be one of {', '.join(PAPERS)}")
    path = path or os.path.splitext(source)[0] + ".SLDDRW"
    if not path.lower().endswith(".slddrw"):
        path += ".SLDDRW"
    if os.path.exists(path):
        raise DrawingError(f"{path} already exists; give another path")
    only_ours = not val(model, "GetSaveFlag")
    wanted, problems = _set_tolerances(model, planned)
    code, width, height = PAPERS[paper]
    drawing = new_document(sw, "drawing", configured_template, (code, width, height))
    title = val(drawing, "GetTitle")
    _fonts(sw, drawing)
    with switched(sw, {const(sw, "swAutomaticScaling3ViewDrawings", 86): False}):   # it changes the scale of the sheet
        scale, iso = _place(sw, drawing, model, source, paper, height_axis)
    _show_dimensions(sw, drawing, 1 if height_axis == "Z" else 0)
    problems += _number(drawing, wanted)
    _tidy(drawing, planned)
    if not iso:
        problems.append("등각 뷰를 넣지 못함 (뷰 이름을 찾지 못함)")
    first = str(val(val(drawing, "GetCurrentSheet"), "GetName"))
    if not _note(drawing, notes(planned), 0.015, 0.012 + 0.0055 * len(notes(planned))):
        problems.append("일반공차 노트를 넣지 못함")
    if not _title_block(sw, drawing, model, paper, scale):
        problems.append("표제란을 넣지 못함")
    if planned["rows"] and not _reason_sheet(sw, drawing, planned, paper):
        problems.append("근거표를 표가 아니라 글로 넣음")
    call(drawing, "ActivateSheet", first)
    val(drawing, "EditRebuild3")
    error = call(drawing, "SaveAs3", path, 0, 1)
    if error or not os.path.exists(path):
        raise DrawingError(f"the drawing '{title}' was made but not saved (error {error}); it is still open")
    model_saved = only_ours and not save_in_place(model)
    pdf = os.path.splitext(path)[0] + ".pdf"
    if call(drawing, "SaveAs3", pdf, 0, 3) or not os.path.exists(pdf):
        problems.append(f"PDF로 내보내지 못함 (글꼴 '{FONT}'이 있는지 확인)")
        if os.path.exists(pdf):
            os.remove(pdf)                                                          # written, but without the model edges
        pdf = None
    return {"drawing": path, "pdf": pdf, "scale": f"{scale[0]}:{scale[1]}", "paper": paper,
            "tolerances": sum(r["kind"] == "size" for r in planned["rows"]), "problems": problems, "model_saved": model_saved}


def sizes_from_document(doc):
    """{dimension name: {value, diameter}} of an open part, for plans without a pre-design."""
    from .revision.capture import dimensions_of, walk
    out = {}
    for feat, _ in walk(doc):
        try:
            found = dimensions_of(feat)
        except Exception:
            continue
        for dim in found:
            if dim["kind"] == "length":
                out.setdefault(dim["name"], {"value": abs(dim["value"]), "diameter": bool(dim.get("diameter"))})
    return out
