---
title: SolidWorks API recipes (verified on SolidWorks 2025)
tags: solidworks, 솔리드웍스, api, com, recipe, 레시피, sketch, 스케치, extrude, 돌출, revolve, 회전, loft, 로프트, sweep, pattern, 패턴, mirror, 대칭, configuration, 구성, assembly, 어셈블리, mate, 메이트, gear mate, 기어메이트, interference, 간섭, mass, 질량, export, 내보내기, korean, 한국어, localized
summary: Calls and argument lists that are known to work through this server, plus the COM and localization pitfalls that waste the most attempts.
---

# SolidWorks API recipes

## Rules that prevent most failures
- Late binding: read zero-argument members with `val(obj, "Name")`, call methods that take arguments with `call(obj, "Name", ...)`. Never write `obj.GetType()`.
- The API uses metres and radians (`mm`, `deg` helpers); `Sketch` and `native` take mm and degrees.
- Sketch entities land exactly on the given coordinates: the server draws them straight into the database (`AddToDB`), however the script calls them, and gives an exactly horizontal or vertical line that relation. The plain API call snaps to what is near on the screen without an error: measured 0.2 to 0.5 mm off in 100 to 500 mm parts, and with a 2 m plate in view one small circle 7 mm off or more and another not drawn at all.
- While a script models, the view and the feature tree are redrawn once at the end (about twice as fast). `render()` works as usual; a script that saves or calls `SaveBMP` keeps the view on.
- Localized UI: default planes and origin are named per language (Korean: 정면, 윗면, 우측면, 원점). Use `plane("front")`. Feature type names (`GetTypeName2`) are language independent.
- Named views like "*Isometric" fail in localized UI: use view ids, `call(doc, "ShowNamedView2", "", 7)` (1 front, 2 back, 3 left, 4 right, 5 top, 6 bottom, 7 iso).
- After creating a feature in a part, rename it right away: `call(doc, "FeatureByPositionReverse", 0).Name = "..."`. Not in an assembly: there the last feature is the MateGroup (Korean 메이트); find new mates with `FeatureByName` or a feature-list diff (assembly-guide).
- Long argument lists live in `native` (extrude, cut, revolve, fillet, chamfer, shell, patterns, mirror): use those instead of typing them. `FeatureFillet3` takes 14 arguments and `InsertFeatureChamfer` 8 as (options, type, width, angle, ...).
- New documents: `new_document("part")` uses the default template or any installed one; template file names are localized (파트.prtdot).
- Edges and faces: `native.select_edges(doc, [(x, y, z) mm, ...])` picks by geometry (closest point), so the view and hidden edges do not matter.
- Enumeration values: `from solidworks_mcp.com import const; const(sw, "swInputDimValOnCreate")` reads them from the installed type library.
- Signatures: `pythoncom.LoadTypeLib(r"C:\Program Files\SOLIDWORKS Corp\SOLIDWORKS\sldworks.tlb")`; enum values in `swconst.tlb`.

## 2D sketch and revolve
```python
sm = doc.SketchManager
select(doc, plane("front"), "PLANE")
call(sm, "InsertSketch", True)                       # enter sketch
for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]):
    call(sm, "CreateLine", x1 * mm, y1 * mm, 0, x2 * mm, y2 * mm, 0)
call(sm, "CreateCenterLine", -5 * mm, 0, 0, 40 * mm, 0, 0)   # revolve axis
call(sm, "InsertSketch", True)                       # exit
sk = call(doc, "FeatureByPositionReverse", 0)
call(sk, "Select2", False, 0)
rev = call(doc.FeatureManager, "FeatureRevolve2", True, True, False, False, False, False, 0, 0,
           2 * math.pi, 0, False, False, 0, 0, 0, 0, 0, True, True, True)
```
- Shared end points become one point; check `len(val(val(sm, "ActiveSketch"), "GetSketchContours"))`.

## Fully defined sketches
```python
with Sketch(sw, doc, "top", "bolts sketch") as s:       # mm; front (x, y), top (x, z), right (y, z)
    s.rectangle((0, 0), (60, 40)); s.circle((15, 10), 5)
# on another plane: Sketch(sw, doc, "plate top", "seat sketch", lambda u, v: (u, v, 10))
```
- `Sketch` draws exact coordinates (AddToDB), merges end points, adds horizontal/vertical, midpoint, equal and tangent relations, and names the dimensions (width, height, d, pitch_x ...). It raises when the sketch is not fully defined at the end. Shapes: `rectangle`, `circle`, `slot`, `polygon`, `draw(spec shape)`.
- `sketch_audit` lists open sketches and sizes off the 0/5 grid; `fix: true` runs Fully Define Sketch with the origin as datum.
- Dimension dialogs are switched off while dimensions are added (`swInputDimValOnCreate`) and restored afterwards.

## 3D sketch splines
```python
call(sm, "Insert3DSketch", True); sm.AddToDB = True
call(sm, "CreateSpline2", arr([c * mm for p in points for c in p]), False)
call(sm, "CreateLine", *a, *b)                       # metres, shared endpoints merge
sm.AddToDB = False; call(sm, "Insert3DSketch", True)
```

## Loft cut with guide curves
```python
call(doc, "ClearSelection2", True)
for f in profiles: call(f, "Select2", True, 1)     # mark 1, in order
for g in guides:   call(g, "Select2", True, 2)     # mark 2
cut = call(doc.FeatureManager, "InsertCutBlend", False, False, False, 1.0, 0, 0, False, 0, 0, 0, True, True)
```
- Profiles built from the same segment sequence still mis-match when consecutive sections are rotated more than about half the profile width; guide curves through matching corners fix it.

## Axis, circular pattern, mirror, delete body
```python
select(doc, plane("front"), "PLANE"); select(doc, plane("top"), "PLANE", append=True)
call(doc, "InsertAxis2", True)                       # X axis from two planes
call(axis, "Select2", False, 1); call(cut, "Select2", True, 4)
call(doc.FeatureManager, "FeatureCircularPattern5", n, 2 * math.pi, False, "NULL", False, True,
     False, False, False, False, 1, 0.0, "NULL", False)
select(doc, plane("front"), "PLANE", mark=2); select(doc, body_name, "SOLIDBODY", append=True, mark=256)
call(doc.FeatureManager, "InsertMirrorFeature2", True, False, False, False, 0)   # mirror body
select(doc, body_name, "SOLIDBODY"); call(doc.FeatureManager, "InsertDeleteBody2", False)
```

## Configurations
```python
cm = doc.ConfigurationManager
call(cm, "AddConfiguration2", "LH", "comment", "", 0, "", "", True)   # becomes active
# ... add features ...
call(feature_obj, "SetSuppression2", 0, 3, strings(["기본"]))       # suppress in a named configuration
call(doc, "ShowConfiguration2", "기본")
```
In an assembly: `component.ReferencedConfiguration = "LH"` then `val(asm, "EditRebuild3")`.

## Assembly placement and mates
- Procedure, mate rules, parking and pose tests: `assembly-guide` (A0-A8). The lines below are API details.
- Component pose: rows of `Transform2.ArrayData[0:9]` are the component X, Y, Z axes in assembly coordinates, `[9:12]` the origin (metres). Set with `comp.Transform2 = call(val(sw, "GetMathUtility"), "CreateTransform", arr(rows + origin + [1, 0, 0, 0]))`.
- Selection strings: `f"Point1@원점@{comp}@{asm_title}"` type `EXTSKETCHPOINT`; `f"{axis}@{comp}@{asm_title}"` type `AXIS`; assembly origin `"Point1@원점"`.
- `call(asm, "AddMate5", kind, align, flip, dist, 0, 0, ratio_num, ratio_den, angle, 0, 0, positioning_only, lock_rotation, 0, byref_int())` with kind 0 coincident, 1 concentric, 2 perpendicular, 3 parallel, 5 distance, 6 angle, 10 gear. The error status 1 means success.
- A gear mate locks the phase that exists when it is created: set the mesh phase first.
- `ForPositioningOnly` angle mates did not move a component reliably; use a temporary real mate and delete it.

## Checks without changing the model
```python
mp = val(doc.Extension, "CreateMassProperty")          # Volume m3, Mass kg, CenterOfMass
mass, density = mp.Mass, mp.Density                     # read these first: after Volume/SurfaceArea they come back for 1 kg/m3
body_copy = val(body, "Copy"); call(body_copy, "ApplyTransform", transform)
hit = call(val(body, "Copy"), "Operations2", 15901, body_copy, byref_int())   # temporary intersect
```
Temporary body booleans are fast (about 0.3 s for two gears) and accept mirror transforms; use them to test meshes or clearances before adding features.
- Tight extents: `call(body, "GetExtremePoint", dx, dy, dz, x, y, z)` with three `byref_double()` outputs. Component bodies from `GetBodies2` are in part coordinates: map the direction in with the component transform rows and the point back out. `GetBodyBox` and the assembly `GetBox` are not tight (+0.2 to +0.4 mm on gears).
- Open without a window: `call(sw, "DocumentVisible", False, doc_type)` before `OpenDoc6`, and `True` afterwards. Interference detection needs the assembly visible and active (its manager is `None` otherwise).

## Images and export
- `render_views` / `render()` hide sketches, planes and axes, save PNGs, return one small grid, and restore the user's view.
- `export_model` uses Save As copy (STEP, STL, 3MF, IGES, Parasolid, PDF for drawings).
- `ViewZoomtofit2` takes 0.5 s because the view glides there (`swViewAnimationSpeed`, 38); `render()` switches that off while it takes pictures.

## Drawings (verified on SolidWorks 2025)
- PDF with Korean notes: in the default font (Century Gothic) or 맑은 고딕, `SaveAs3(pdf, 0, 3)` answers 1 and the views come out without model edges. 굴림 works.
- The first view changes the scale of the sheet when "automatically scale new drawing views" is on (toggle 86).
- `InsertModelAnnotations3` brings the depth of blind holes only with hidden-feature dimensions on. Select dimensions with `Select2`; `Select3` answers False through late binding. `AlignDimensions(0, 0.0)` arranges the selected dimensions of one view.

## Starting and connecting
- `GetActiveObject("SldWorks.Application")` finds the running SolidWorks. `Dispatch` starts another one when none is registered yet (`SLDWORKS.exe -Embedding`): hidden, and reported to come up as Standard where the desktop start gives Premium. The server starts it through the shell (`explorer.exe <path>`, 15 s to `StartupProcessCompleted`, Premium).
- `sw.GetCurrentLicenseType()`: 0 Standard, 6 Professional, 7 Premium.

## Speed from another process
- Every call waits for the idle work of SolidWorks, 13 to 20 ms; with `sw.CommandInProgress = True` it takes about 0.3 ms. The property counts: every True needs its own False. The server sets it around each tool call and takes back whatever is left.

## Gears, sweeps, imports (verified on SolidWorks 2025)
- With many entities set `sm.AddToDB = True` once after `InsertSketch` and `False` at the end: it saves the switch per entity, and lines then get no horizontal or vertical relation.
- Cut sweep with constant twist: `call(fm, "InsertCutSwept5", False, True, 8, False, False, 0, 0, False, 0, 0, 0, 0, True, True, twist, True, False, False, False, False, 0, 0)` (profile mark 1, path mark 4, twist in radians, sign honoured). The twist is silently dropped when the path (the gear axis) runs inside the body: keep the axis in air (construction bore) and add the hub afterwards.
- A sweep starts at the path end nearer the profile; start translation paths at the middle of the profile, or the result goes the opposite way.
- Probe material without changing the model: `call(modeler, "CreateBodyFromCyl", arr([x, y, z, ax, ay, az, r, h]))` (base centre, axis, radius, height) and intersect with `call(body.Copy, "Operations2", 15901, tool, err)`; err 0/1 is success, anything else is a failed boolean (do not read it as zero volume).
- Body poses for checks: `ApplyTransform` with rows = images of the X, Y, Z axes, then the translation (metres).
- Revolve cut (e.g. a worm-wheel throat torus): `FeatureRevolve2(True, True, False, True, ...)`.
- Splines through sparse points overshoot on straight runs: split closed contours at corners and resample every ~1 element before `CreateSpline2`.
- STL as a solid body: set `SetUserPreferenceIntegerValue(208, 2)` (solid), `(210, 0)` (mm) and toggle 679 = True (mesh BREP), then `LoadFile4(path, "r", GetImportFileData(path), err)`; restore the preferences afterwards. With toggle 679 False the STL becomes a surface body.
