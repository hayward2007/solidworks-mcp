"""Tolerances with reasons: ISO 286 limits, general tolerances and a checked tolerance plan.

A plan entry is refused without a reason. The numbers behind the reason (limits, clearance with the
mating part, what the bolts allow, what the process can hold) are computed here, so the drawing table
states a checked consequence next to the designer's words. Pure Python, no COM.

Sources of the tables: ISO 286-1:2010 (standard tolerances and fundamental deviations up to 500 mm)
and ISO 2768-1:1989 (general tolerances for lengths and angles). ISO 2768-2 was withdrawn in 2021
(ISO 22081) and ISO 2768-1 was replaced by ISO 2768:2026, which covers sizes only. The drawing note
therefore names the dated edition and prints the values it uses.
"""
from __future__ import annotations

import math
import re

# --- ISO 286 -----------------------------------------------------------------------------------------
# Upper end of each nominal size range (mm); a size belongs to the first range it does not exceed.
RANGES = (3, 6, 10, 18, 30, 50, 80, 120, 180, 250, 315, 400, 500)
IT = {  # standard tolerance in micrometres per range
    5: (4, 5, 6, 8, 9, 11, 13, 15, 18, 20, 23, 25, 27),
    6: (6, 8, 9, 11, 13, 16, 19, 22, 25, 29, 32, 36, 40),
    7: (10, 12, 15, 18, 21, 25, 30, 35, 40, 46, 52, 57, 63),
    8: (14, 18, 22, 27, 33, 39, 46, 54, 63, 72, 81, 89, 97),
    9: (25, 30, 36, 43, 52, 62, 74, 87, 100, 115, 130, 140, 155),
    10: (40, 48, 58, 70, 84, 100, 120, 140, 160, 185, 210, 230, 250),
    11: (60, 75, 90, 110, 130, 160, 190, 220, 250, 290, 320, 360, 400),
    12: (100, 120, 150, 180, 210, 250, 300, 350, 400, 460, 520, 570, 630),
    13: (140, 180, 220, 270, 330, 390, 460, 540, 630, 720, 810, 890, 970),
    14: (250, 300, 360, 430, 520, 620, 740, 870, 1000, 1150, 1300, 1400, 1550),
}
# Shaft fundamental deviations (micrometres). d..g: upper limit es; k..p: lower limit ei (k for IT4 to IT7).
_SHAFT_UPPER = {
    "d": (-20, -30, -40, -50, -65, -80, -100, -120, -145, -170, -190, -210, -230),
    "e": (-14, -20, -25, -32, -40, -50, -60, -72, -85, -100, -110, -125, -135),
    "f": (-6, -10, -13, -16, -20, -25, -30, -36, -43, -50, -56, -62, -68),
    "g": (-2, -4, -5, -6, -7, -9, -10, -12, -14, -15, -17, -18, -20),
    "h": (0,) * 13,
}
_SHAFT_LOWER = {
    "k": (0, 1, 1, 1, 2, 2, 2, 3, 3, 4, 4, 4, 5),
    "m": (2, 4, 6, 7, 8, 9, 11, 13, 15, 17, 20, 21, 23),
    "n": (4, 8, 10, 12, 15, 17, 20, 23, 27, 31, 34, 37, 40),
    "p": (6, 12, 15, 18, 22, 26, 32, 37, 43, 50, 56, 62, 68),
}
# r and s change inside the main ranges above 50 mm.
_FINE_RANGES = (3, 6, 10, 18, 30, 50, 65, 80, 100, 120, 140, 160, 180, 200, 225, 250, 280, 315, 355, 400, 450, 500)
_SHAFT_LOWER_FINE = {
    "r": (10, 15, 19, 23, 28, 34, 41, 43, 51, 54, 63, 65, 68, 77, 80, 84, 94, 98, 108, 114, 126, 132),
    "s": (14, 19, 23, 28, 35, 43, 53, 59, 71, 79, 92, 100, 108, 122, 130, 140, 158, 170, 190, 208, 232, 252),
}
_CLASS = re.compile(r"^(js|JS|[a-zA-Z])(\d{1,2})$")


def _index(size, ranges=RANGES):
    size = float(size)
    if not 0 < size <= ranges[-1]:
        raise ValueError(f"ISO 286 values here cover sizes above 0 up to {ranges[-1]} mm, got {size:g}")
    return next(i for i, top in enumerate(ranges) if size <= top + 1e-9)


def it_grade(size, grade):
    """Standard tolerance ITn in micrometres."""
    if grade not in IT:
        raise ValueError(f"IT{grade} is not in the table (IT{min(IT)} to IT{max(IT)})")
    return IT[grade][_index(size)]


def limits(tolerance_class, size):
    """Upper and lower deviation in micrometres, e.g. limits('H7', 22) -> (21, 0)."""
    match = _CLASS.match(str(tolerance_class).strip())
    if not match:
        raise ValueError(f"'{tolerance_class}' is not a tolerance class such as H7 or g6")
    letter, grade = match.group(1), int(match.group(2))
    width, i = it_grade(size, grade), _index(size)
    low = letter.lower()
    if low == "js":
        return width / 2, -width / 2
    if letter.islower():                                                    # shaft
        if low in _SHAFT_UPPER:
            upper = _SHAFT_UPPER[low][i]
            return upper, upper - width
        if low in _SHAFT_LOWER or low in _SHAFT_LOWER_FINE:
            if low == "k" and not 4 <= grade <= 7:
                lower = 0
            elif low in _SHAFT_LOWER:
                lower = _SHAFT_LOWER[low][i]
            else:
                lower = _SHAFT_LOWER_FINE[low][_index(size, _FINE_RANGES)]
            return lower + width, lower
    else:                                                                   # hole
        if low in _SHAFT_UPPER:
            lower = -_SHAFT_UPPER[low][i]
            return lower + width, lower
        if low in ("k", "m", "n") and grade <= 8 or low in ("p", "r", "s") and grade <= 7:
            shaft = _SHAFT_LOWER[low][i] if low in _SHAFT_LOWER else _SHAFT_LOWER_FINE[low][_index(size, _FINE_RANGES)]
            if grade - 1 not in IT:
                raise ValueError(f"{tolerance_class}: grade too fine for the table")
            delta = 0 if float(size) <= 3 else width - it_grade(size, grade - 1)
            upper = -shaft + delta
            if low == "m" and grade == 6 and 250 < float(size) <= 315:
                upper = -9                                                  # tabulated exception (rule gives -11)
            return upper, upper - width
        if low == "n" and grade >= 9:
            upper = 0 if float(size) > 3 else -4
            return upper, upper - width
        if low == "p" and grade >= 8:
            upper = -_SHAFT_LOWER["p"][i]
            return upper, upper - width
    raise ValueError(f"tolerance class {tolerance_class} is not covered (d-h, js, k-s and D-H, JS, K-S are)")


def fit(size, hole, shaft):
    """Clearance of a hole/shaft pair in mm: {min, max, kind}; negative clearance is interference."""
    hu, hl = limits(hole, size)
    su, sl = limits(shaft, size)
    low, high = (hl - su) / 1000.0, (hu - sl) / 1000.0
    kind = "clearance" if low >= 0 else "interference" if high <= 0 else "transition"
    return {"hole": hole, "shaft": shaft, "min": round(low, 4), "max": round(high, 4), "kind": kind}


# --- General tolerances ------------------------------------------------------------------------------
_LINEAR_TOPS = (3, 6, 30, 120, 400, 1000, 2000, 4000)
_LINEAR = {"f": (0.05, 0.05, 0.1, 0.15, 0.2, 0.3, 0.5, None),
           "m": (0.1, 0.1, 0.2, 0.3, 0.5, 0.8, 1.2, 2.0),
           "c": (0.2, 0.3, 0.5, 0.8, 1.2, 2.0, 3.0, 4.0),
           "v": (None, 0.5, 1.0, 1.5, 2.5, 4.0, 6.0, 8.0)}


def general(size, grade="m"):
    """General tolerance +/- mm for a length (ISO 2768-1:1989, table 1); None when the class has no value."""
    if grade not in _LINEAR:
        raise ValueError("general tolerance class must be f, m, c or v")
    size = abs(float(size))
    if size < 0.5:
        return None                                         # the standard asks for an individual tolerance
    for top, value in zip(_LINEAR_TOPS, _LINEAR[grade]):
        if size <= top + 1e-9:
            return value
    return None


def general_note(grade="m", largest=400, language="ko"):
    """Drawing note with the actual values, so the reader does not need the standard."""
    steps, low = [], 0.5
    for top, value in zip(_LINEAR_TOPS, _LINEAR[grade]):
        if steps and steps[-1][2] == value:
            steps[-1][1] = top                              # neighbours with the same value read as one range
        elif value is not None:
            steps.append([low, top, value])
        low = top
        if top >= largest:
            break
    parts = [f"{a:g}~{b:g}: ±{value:g}" for a, b, value in steps]
    head = {"ko": f"지시 없는 길이·각도 공차: ISO 2768-1:1989 - {grade}",
            "en": f"Lengths and angles without a tolerance: ISO 2768-1:1989 - {grade}"}[language]
    return head + " (" + ", ".join(parts) + ")"


# --- What a process holds and what bolts allow ---------------------------------------------------------
# Finest IT grade a process is normally asked for without special care. Working values, not a guarantee:
# the shop that makes the part decides.
PROCESSES = {"cnc": (7, "CNC 밀링·선삭"), "ream": (7, "리머·정밀 보링"), "grind": (5, "연삭"),
             "sheet": (12, "판금"), "fdm": (13, "FDM 출력"), "sls": (12, "SLS/MJF 출력")}


def equivalent_grade(size, width_mm):
    """Coarsest IT grade that still fits inside a tolerance width; None when finer than the table."""
    size = min(max(abs(float(size)), 0.1), RANGES[-1])
    fits = [grade for grade in sorted(IT) if it_grade(size, grade) / 1000.0 <= width_mm + 1e-9]
    return max(fits) if fits else None


def fastener_position(hole, bolt, fixed=False):
    """How far a hole pair may be out of line (mm) with the bolt still passing: H - F, or half of it
    when the bolt is held by a tapped hole in the other part (fixed fastener)."""
    gap = float(hole) - float(bolt)
    if gap <= 0:
        raise ValueError("the hole must be larger than the bolt")
    return round(gap / 2 if fixed else gap, 4)


def pitch_limit(hole, bolt, fixed=False):
    """Largest +/- tolerance on a hole pitch when both parts use it on both axes.

    With one pattern at +t and the other at -t, centred on each other, every hole pair is t apart on
    each axis, so sqrt(2) t in total; that must not exceed fastener_position()."""
    return fastener_position(hole, bolt, fixed) / math.sqrt(2)


# Common functions -> usual tolerance and what it is for. A plan may name one with "for"; the entry still
# needs its own reason.
FUNCTIONS = {
    "bearing_housing": {"tol": "H7", "mate": None, "ko": "베어링 외륜 자리", "inspect": "내경 마이크로미터"},
    "bearing_shaft": {"tol": "k6", "mate": None, "ko": "회전하는 베어링 내륜 자리", "inspect": "외경 마이크로미터"},
    "locating_bore": {"tol": "H7", "mate": "h7", "ko": "위치를 잡는 끼움 구멍", "inspect": "플러그 게이지 H7"},
    "locating_boss": {"tol": "h7", "mate": "H7", "ko": "위치를 잡는 끼움 턱", "inspect": "외경 마이크로미터"},
    "sliding_bore": {"tol": "H7", "mate": "g6", "ko": "미끄러지는 안내 구멍", "inspect": "플러그 게이지 H7"},
    "sliding_shaft": {"tol": "g6", "mate": "H7", "ko": "미끄러지는 축", "inspect": "외경 마이크로미터"},
    "running_bore": {"tol": "H8", "mate": "f7", "ko": "헐겁게 도는 구멍", "inspect": "내경 마이크로미터"},
    "pin_press_hole": {"tol": "H7", "mate": "m6", "ko": "핀 박는 구멍(m6 핀)", "inspect": "플러그 게이지 H7"},
    "pin_slip_hole": {"tol": "E7", "mate": "m6", "ko": "핀이 들어가고 빠지는 구멍(m6 핀)", "inspect": "플러그 게이지 E7"},
    "press_bore": {"tol": "H7", "mate": "p6", "ko": "압입 구멍", "inspect": "내경 마이크로미터"},
    "key_slot_shaft": {"tol": "N9", "mate": "h9", "ko": "축 키홈 폭", "inspect": "블록 게이지"},
    "key_slot_hub": {"tol": "JS9", "mate": "h9", "ko": "허브 키홈 폭", "inspect": "블록 게이지"},
    "bolt_pattern": {"tol": None, "mate": None, "ko": "볼트 구멍 위치", "inspect": "3차원 측정 또는 핀 게이지"},
    "mounting_face": {"tol": None, "mate": None, "ko": "장착 기준면", "inspect": "정반 + 다이얼 게이지"},
}
GEOMETRIC = {  # characteristic: (Korean name, SolidWorks symbol, needs a datum)
    "flatness": ("평면도", "FLAT", False), "straightness": ("진직도", "STRAIGHT", False),
    "circularity": ("진원도", "CIRC", False), "cylindricity": ("원통도", "CYL", False),
    "parallelism": ("평행도", "PARA", True), "perpendicularity": ("직각도", "PERP", True),
    "angularity": ("경사도", "ANGULAR", True), "position": ("위치도", "POSI", True),
    "concentricity": ("동심도", "CONC", True), "symmetry": ("대칭도", "SYMM", True),
    "circular_runout": ("원주 흔들림", "SRUN", True), "total_runout": ("온 흔들림", "TRUN", True),
    "surface_profile": ("면 윤곽도", "SPROF", False), "line_profile": ("선 윤곽도", "LPROF", False),
}
_EMPTY_REASONS = {"필요", "필요함", "필요해서", "중요", "중요함", "정밀", "정밀도", "공차", "기본", "일반", "needed",
                  "required", "important", "precision", "tolerance", "default", "standard"}


def _reason(entry, label):
    why = str(entry.get("why") or "").strip()
    if len(why) < 6 or why.lower().strip(" .") in _EMPTY_REASONS:
        raise ValueError(f"{label}: say why this tolerance is needed (why), i.e. what goes wrong without it")
    return why


def _mm(value):
    text = f"{value:.4f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def _signed(value):
    return "0" if abs(value) < 5e-7 else ("+" if value > 0 else "") + _mm(value)


def plan(entries, sizes=None, datums=None, grade="m", process="cnc"):
    """Check a tolerance plan and compute the numbers behind every reason.

    entries: [{dim|on, tol: 'H7' | 0.05 | [upper, lower], for?, mate?, bolt?, fixed?, why, inspect?}]
             or [{geo: 'flatness', on, value, to?: ['A'], why}]
    sizes:   {dimension name: nominal mm or {value, diameter}}; an entry may carry its own 'size'
    datums:  [{label, on, why}]
    Returns {rows, datums, warnings, general, general_note}. Raises ValueError on a missing reason,
    an unknown dimension or an undefined datum.
    """
    sizes, warnings, rows = dict(sizes or {}), [], []
    if process not in PROCESSES:
        raise ValueError(f"process must be one of {', '.join(PROCESSES)}")
    if grade not in _LINEAR:
        raise ValueError("general tolerance class must be f, m, c or v")
    known = {}
    for datum in datums or ():
        label = str(datum.get("label") or "").strip().upper()
        if not re.fullmatch(r"[A-Z]{1,2}", label) or label in ("I", "O", "Q"):
            raise ValueError("a datum label is a capital letter other than I, O or Q")
        if label in known:
            raise ValueError(f"datum {label} is defined twice")
        known[label] = {"label": label, "on": str(datum.get("on") or ""), "why": _reason(datum, f"datum {label}")}
    finest, process_name = PROCESSES[process]
    for number, entry in enumerate(entries, 1):
        tag = f"T{number}"
        if entry.get("geo"):
            rows.append(_geometric(tag, entry, known))
            continue
        name = str(entry.get("dim") or entry.get("on") or "").strip()
        if not name:
            raise ValueError(f"{tag}: name the dimension (dim)")
        why = _reason(entry, f"{tag} {name}")
        known_size = sizes.get(name)
        if isinstance(known_size, dict):
            known_size, round_feature = known_size.get("value"), bool(known_size.get("diameter"))
        else:
            round_feature = bool(entry.get("diameter"))
        size = entry.get("size", known_size)
        if size is None:
            raise ValueError(f"{tag}: unknown dimension '{name}'; known: {', '.join(sorted(sizes)) or 'none'}")
        size = float(size)
        role = FUNCTIONS.get(entry["for"]) if entry.get("for") else None
        if entry.get("for") and role is None:
            raise ValueError(f"{tag}: unknown function '{entry['for']}'; use one of {', '.join(FUNCTIONS)}")
        tol = entry.get("tol", role["tol"] if role else None)
        facts, fit_class = [], None
        if entry.get("bolt") is not None:
            if entry.get("hole") is None:
                raise ValueError(f"{tag}: give the clearance hole diameter (hole) with bolt")
            hole, bolt, fixed = float(entry["hole"]), float(entry["bolt"]), bool(entry.get("fixed"))
            allowed, most = fastener_position(hole, bolt, fixed), pitch_limit(hole, bolt, fixed)
            facts.append(f"구멍 {_mm(hole)} - 볼트 {_mm(bolt)}{', 반대쪽 탭 고정' if fixed else ''}: 어긋남 {_mm(allowed)}까지, "
                         f"피치 ±{math.floor(most * 100) / 100:g}까지 조립됨")
            if tol is None:
                tol = round(math.floor(allowed / 2 / 0.05 + 1e-9) * 0.05, 4)      # on the 0.05 step, with margin
                if tol <= 0:
                    raise ValueError(f"{tag}: the bolt leaves no room for a pitch tolerance")
            elif isinstance(tol, (int, float)) and tol > most + 1e-9:
                raise ValueError(f"{tag}: ±{_mm(tol)} is wider than the bolts allow (±{_mm(most)})")
        if tol is None:
            raise ValueError(f"{tag}: give tol (fit class, ± value or [upper, lower])")
        if isinstance(tol, str):
            fit_class = tol.strip()
            upper, lower = (v / 1000.0 for v in limits(fit_class, size))
            mate = entry.get("mate", role["mate"] if role else None)
            if mate:
                pair = fit(size, fit_class, mate) if fit_class[0].isupper() else fit(size, mate, fit_class)
                low, high = pair["min"], pair["max"]
                words = {"clearance": f"틈새 {_mm(low)}~{_mm(high)}", "interference": f"죔새 {_mm(-high)}~{_mm(-low)}",
                         "transition": f"죔새 {_mm(-low)}~틈새 {_mm(high)}"}[pair["kind"]]
                facts.append(f"{pair['hole']}/{pair['shaft']}: {words}")
            text = f"{fit_class} ({_signed(upper)}/{_signed(lower)})"
        else:
            if isinstance(tol, (int, float)):
                upper, lower = abs(float(tol)), -abs(float(tol))
            else:
                upper, lower = (float(v) for v in tol)
                if upper < lower:
                    upper, lower = lower, upper
            if upper - lower <= 0:
                raise ValueError(f"{tag}: the tolerance has no width")
            text = f"±{_mm(upper)}" if abs(upper + lower) < 1e-9 else f"{_signed(upper)}/{_signed(lower)}"
        width = upper - lower
        default = general(size, grade)
        if default is not None and width >= 2 * default - 1e-9 and fit_class is None:
            warnings.append(f"{tag} {name}: {text} is not tighter than the general tolerance ±{_mm(default)}; leave it out")
        held = equivalent_grade(size, width)
        if held is None or held < finest:
            warnings.append(f"{tag} {name}: {text} is finer than {process_name} normally holds (IT{finest}, "
                            f"{_mm(it_grade(min(size, 500), finest) / 1000)} mm); change the process or widen it")
        if held is not None:
            facts.append(f"폭 {_mm(width)} (IT{held} 수준)")
        rows.append({"no": tag, "kind": "size", "dim": name, "size": size, "diameter": round_feature,
                     "text": text, "fit": fit_class,
                     "upper": round(upper, 4), "lower": round(lower, 4), "why": why, "facts": facts,
                     "function": role["ko"] if role else None,
                     "inspect": entry.get("inspect") or (role["inspect"] if role else _inspect(width))})
    seen = {}
    for row in rows:
        if row["kind"] == "size" and row["dim"] in seen:
            raise ValueError(f"{row['no']}: '{row['dim']}' already has a tolerance ({seen[row['dim']]})")
        if row["kind"] == "size":
            seen[row["dim"]] = row["no"]
    used = {label for row in rows for label in row.get("to", ())}
    warnings += [f"datum {label} is not used by any tolerance" for label in known if label not in used]
    return {"rows": rows, "datums": list(known.values()), "warnings": warnings, "general": grade, "process": process,
            "general_note": general_note(grade)}


def _geometric(tag, entry, known):
    kind = str(entry["geo"]).strip().lower()
    if kind not in GEOMETRIC:
        raise ValueError(f"{tag}: geo must be one of {', '.join(GEOMETRIC)}")
    korean, symbol, needs = GEOMETRIC[kind]
    target = str(entry.get("on") or entry.get("dim") or "").strip()
    if not target:
        raise ValueError(f"{tag}: say which face or feature (on)")
    why = _reason(entry, f"{tag} {korean}")
    value = float(entry.get("value") or 0)
    if value <= 0:
        raise ValueError(f"{tag}: give value in mm")
    refs = [str(label).strip().upper() for label in entry.get("to") or ()]
    if needs and not refs:
        raise ValueError(f"{tag}: {kind} needs a datum (to: ['A'])")
    if not needs and refs and kind not in ("surface_profile", "line_profile"):
        raise ValueError(f"{tag}: {kind} takes no datum")
    missing = [label for label in refs if label not in known]
    if missing:
        raise ValueError(f"{tag}: datum {', '.join(missing)} is not defined in datums")
    diameter = bool(entry.get("diameter", kind in ("position", "concentricity")))
    text = f"{korean} {'Ø' if diameter else ''}{_mm(value)}" + (f" | {' | '.join(refs)}" if refs else "")
    return {"no": tag, "kind": "geometric", "geo": kind, "symbol": symbol, "on": target, "value": value, "to": refs,
            "diameter": diameter, "text": text, "why": why, "facts": [], "function": None,
            "inspect": entry.get("inspect") or "3차원 측정"}


def _inspect(width):
    return "버니어 캘리퍼스" if width >= 0.1 else "마이크로미터"


def reason_table(planned, language="ko"):
    """Rows for the drawing: header plus one row per tolerance and datum (no, where, tolerance, why, check)."""
    head = {"ko": ["번호", "위치", "공차", "넣는 이유", "계산·근거", "검사"],
            "en": ["No.", "Where", "Tolerance", "Reason", "Numbers", "Inspection"]}[language]
    rows = [head]
    for datum in planned["datums"]:
        rows.append([datum["label"], datum["on"], "데이텀" if language == "ko" else "Datum", datum["why"], "-", "-"])
    for row in planned["rows"]:
        where = row.get("dim") or row.get("on")
        if row["kind"] == "size":
            where = f"{where} {'Ø' if row['diameter'] else ''}{_mm(row['size'])}"
        rows.append([row["no"], where, row["text"], row["why"], ", ".join(row["facts"]) or "-", row["inspect"]])
    rows.append(["-", "나머지 치수" if language == "ko" else "Everything else", f"ISO 2768-1:1989 - {planned['general']}",
                 "기능에 영향이 없어 일반 가공 정밀도로 충분" if language == "ko" else "No function depends on them",
                 "-", "버니어 캘리퍼스" if language == "ko" else "Caliper"])
    return rows
