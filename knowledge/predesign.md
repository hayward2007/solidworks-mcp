---
title: Pre-design - check the shape in Python, then build it in SolidWorks
tags: predesign, pre-design, 가설계, 미리보기, preview, design_preview, spec, 형상, python, 파이썬, step, cadquery, visualize, 시각화, 0/5, 숫자, 단위, parameter, 파라미터, native build, 다른 CAD
authority: internal_guide
source: repository:solidworks_mcp/predesign
checked: 2026-12-26
applicability: New parts made of extrudes, cuts, holes, revolves, fillets, chamfers, shells, patterns and mirrors; other shapes through a STEP file
summary: Spec format of design_preview with an example, the 0/5 number rule, what the native build guarantees, and how to use the result in other CAD programs.
---

# Pre-design

## Order of work
1. `design_preview(action="check", spec=...)`: exact solid in Python in about 3 s, picture of top, front, right and iso at one scale, mass, thinnest wall, number check, STEP file.
2. Show the picture to the user and change the spec until they agree. Nothing has been drawn in CAD yet, so a change costs one call.
3. `action="build"`: a new part from the same spec. Every sketch is fully defined, every parameter that drives a dimension becomes a global variable (the number of holes drawn in one sketch cannot), and after each feature the volume and centre of mass are compared with the Python solid. A difference stops the build at that feature.
4. Shapes that the spec cannot express: write them in CadQuery or another script, export STEP, `check` with `step=...`, model with `execute_python`, then `action="compare"`.

`create_new_part` and scripts that create a part ask for a checked preview first; `skip_preview` takes a reason (trial part, import).
For another CAD program use `model.step`; `folder=...` also writes PNG, STL, GLB and params.json.

## Spec
Lengths mm, angles degrees, frame X forward, Y left, Z up, origin on the main axis. Numbers may be expressions of the parameters (`"W - 20"`).
```json
{"name": "motor-plate", "material": "AL6061",
 "params": {"W": 80, "T": 10, "P": "W - 20",
            "bore": {"v": 22, "basis": "cat", "why": "608 bearing outside diameter"}},
 "features": [
  {"id": "plate", "op": "extrude", "on": "XY", "sketch": [{"rect": ["W", "W"]}], "depth": "T"},
  {"id": "seat", "op": "cut", "on": "plate.top", "sketch": [{"circle": "bore"}], "depth": 7},
  {"id": "bolts", "op": "hole", "on": "plate.top", "clear": "M6", "grid": ["P", "P"], "cbore": true},
  {"id": "corners", "op": "fillet", "r": 10, "edges": {"parallel": "Z", "of": "plate"}},
  {"id": "breaks", "op": "chamfer", "c": 0.5, "edges": {"on": "plate.top", "of": "plate", "only": "outer"}}],
 "targets": {"mass_kg": {"le": 0.2}}}
```
| op | parameters |
|---|---|
| extrude, cut | `on`: XY, XZ, YZ, `XY@10`, `plate.top`, `plate.bottom`; `sketch`: shapes; `depth`: number (cut also `through`); `dir`: `+`, `-`, `mid`. On a face, material grows outward and a cut goes inward |
| hole | `on`, `at` (one or several points), `grid` or `polar`; one of `d`, `clear: "M6"` (ISO 273 medium), `tap: "M6"`; `depth` (default through); `cbore: true` or `[d, depth]` |
| teeth | `of`: the round extrude (gear) or round cut (ring gear) whose circle is the tip circle; `module`, `z`, `backlash` (of the mesh, default 0.04 m), `x`, `pressure_angle`. Spur teeth, ISO 21771 with the ISO 53 A rack; tip circle d + 2 m (1 + x), inside d - 2 m (1 - x). Put it last: it is the slow step |
| revolve, revolve_cut | `axis` X, Y, Z; `profile`: [[radius, height], ...]; `angle` |
| fillet, chamfer | `r` or `c`; `edges` |
| shell | `t`, `open`: the open face, e.g. `box.top` |
| polar, linear, mirror | `of`: feature or list; `count`, `axis` / `count`, `pitch`, `dir` / `plane` |

Shapes: `rect: [w, h]`, `circle: d`, `slot: [centre distance, width]` with `angle` 0 or 90, `poly: [[u, v], ...]`; each with `at: [u, v]` and `grid: [pitch, pitch]` (4 corners) or `polar: [count, pitch circle, start angle]`. Coordinates follow the model axes: XY (x, y), XZ (x, z), YZ (y, z). A loop inside another loop is a hole.
Edges: `parallel`: axis, `of`: feature, `on`: face or plane, `circle`: diameter, `only`: outer or inner. All keys of one selector must hold; a list means any of them.
`bodies` (default 1) and `targets` use the metric names of verify_model.

## The 0/5 number rule
A freely chosen size ends in 0 or 5 at the resolution that suits it: 5 mm from 10 mm up, 0.5 mm from 1 to 10 mm, 0.05 mm below 1 mm, 5 degrees. Round numbers are quick to read, measure and change, and a value that is not round then means something.
A value leaves the grid only when something outside decides it: `basis` req, measured, std, cat or calc, with `why`. Otherwise the check fails and names the two nearest grid values. Clearance holes, tap drills and counterbores from the tables need no reason.

## Native dimension names
`role@feature`: width, height, d, length, slot_width, pitch_x, pitch_y, pcd, x, y, depth, r, c, t, count, angle. `pitch_x@bolts` in a plan is `pitch_x@bolts sketch` in the part. The names stay the same through versions, so design_revision can say "pitch_x@bolts 60 -> 65 mm".
