---
title: Drawings and tolerances with reasons
tags: drawing, 도면, tolerance, 공차, 공차역, 기하공차, GD&T, datum, 데이텀, fit, 끼워맞춤, 일반공차, ISO 2768, ISO 286, 위치도, 평면도, 직각도, 이유, 근거표, design_drawing, slddrw, pdf, inspection, 검사
authority: internal_guide
source: repository:solidworks_mcp/tolerances.py, solidworks_mcp/drawing.py
checked: 2026-12-26
applicability: Machined, sheet and printed parts; the shop that makes the part has the last word on what it holds
summary: Which dimensions get a tolerance, how design_drawing checks each reason, what goes on the sheet, and the state of ISO 2768.
---

# Drawings and tolerances

## Rule
Only a dimension that a function depends on gets its own tolerance; everything else follows the general tolerance. Each tolerance costs machining and inspection time, so it carries a reason: **what goes wrong without it**. "Precision" is not a reason and is refused.

## Plan, then draw
1. `design_drawing(action="plan", design_id=...)` without tolerances: places that usually need one (bolt patterns, bearing seats, pins).
2. Add entries and call `plan` again until the table is right. With a preview it also returns a draft drawing (views, dimensions, numbered tolerances, reason table on page 2; `folder` writes drawing.png and drawing.pdf). Show the table and the draft to the user: this is the cheap place to change a tolerance.
```json
[{"dim": "bore", "for": "bearing_housing", "why": "베어링 외륜이 헛돌지 않고 손으로 끼워지게"},
 {"dim": "pitch_x@pins", "tol": 0.02, "why": "상대 부품의 핀 두 개가 함께 들어가게"},
 {"geo": "perpendicularity", "on": "베어링 자리", "value": 0.03, "to": ["A"], "why": "축이 똑바로 서야 떨지 않음"}]
```
   with `datums: [{"label": "A", "on": "바닥면", "why": "프레임에 닿아 자세를 정하는 면"}]`.
3. `action="create"` with the same input on the saved, active part: third-angle views (with `design_id` Z points up in the front view, as in the draft; otherwise SolidWorks' own front view), model dimensions, tolerances numbered T1, T2 ..., general note, sheet 2 with the reason table, PDF next to the drawing.

## What is computed for each reason
- Fit class -> limits in mm (ISO 286-1), and clearance or interference with the mating part.
- `bolt` + `hole` (+ `fixed` for a tapped hole on the other side) -> how far the holes may be apart and the widest pitch tolerance that still assembles; a wider one is refused.
- IT grade of the width, with a warning when the process (cnc, ream, grind, sheet, fdm, sls) does not normally hold it.
- A tolerance that is not tighter than the general one is reported as unnecessary.

`for` gives the usual class: bearing_housing H7, bearing_shaft k6, locating_bore H7 with h7, sliding_bore H7 with g6, running_bore H8 with f7, press_bore H7 with p6, pin_press_hole H7 with m6, pin_slip_hole E7 with m6, key slots N9 and JS9, bolt_pattern from the bolt clearance.

## On the sheet
- Tolerances, their numbers and hole counts are stored in the model's dimensions, so part and drawing agree. Closed without saving the part, they are gone from the drawing as well: the tool saves the part too, unless it had other unsaved changes before; then it says so, and the user decides.
- Geometric tolerances and datums appear in the general note and the reason table, not yet as feature control frames. Add the frames by hand where the shop needs them.
- Check every drawing by eye before it leaves: placement of dimensions is automatic and may overlap.

## General tolerances: state of the standard
- ISO 2768-2 (geometric) was withdrawn in 2021; ISO 22081:2021 took its place.
- ISO 2768:2026 (November 2026) replaced ISO 2768-1:1989 and covers linear and angular sizes only.
- The note therefore names the dated edition, "ISO 2768-1:1989 - m", and prints the values, so the reader needs no standard. Change the class with `general` (f, m, c, v).

## Sources
- ISO 286-1:2010 tables; ISO 2768-1:1989 table 1; DIN Media page of ISO 2768-2 (withdrawal); ISO 2768:2026 preview (ANSI webstore).
