---
title: Agent guide - SolidWorks work through this server
tags: agent, guide, workflow, token, 토큰, 절약, 가이드, 워크플로, text-to-cad, 텍스트 투 캐드, iteration, 반복, 이터레이션, quality, 품질, report, 보고, vague, 모호
authority: internal_guide
checked: 2026-12-26
applicability: Every modelling task; formal product reviews also follow product-design-policy, design-evidence and design-review
summary: The one note to read before routine modelling - pre-design, build, verify, versions, drawing, output rules and script helpers.
---

# Agent guide

## The loop
1. **Specify**: purpose, envelope, mating parts and bolt patterns, loads (maximum and design values), process, material, numbers to hit. Measure existing geometry instead of inventing it. State assumptions in one line; ask only when the answer changes the concept.
2. **Pre-design**: `design_preview` check -> show the picture -> user agrees -> build (`predesign`). Gears: `gear_design`, then `create_gear`. Lightweight parts: `topology_optimize`. Assemblies: `assembly-guide` before the first component.
3. **Anything the spec cannot express**: `execute_python`, one stage per call, base -> main features -> patterns -> holes -> fillets and chamfers last. Pass `document` so the script cannot run on another part.
4. **Verify every stage**: `verify_model` (rebuild errors 0, one body, every sketch fully defined, targets met). Fix the first failure only; after 3 attempts on a stage change the approach.
5. **Version**: in a tracked project `design_revision` save with the reason after every change that works (`revisions`).
6. **Drawing**: `design_drawing` plan, show the reason table, then create (`drawings`).

## Rules for numbers and sketches
- Freely chosen sizes end in 0 or 5 (5 mm from 10 mm up, 0.5 mm from 1 to 10 mm, 5 degrees). Any other value needs a basis (req, measured, std, cat, calc) and a reason.
- Every sketch is fully defined by relations and named dimensions, tied to the origin. `Sketch` in scripts does this; `sketch_audit` with `fix` repairs old ones.
- Joints and critical features are designed for 2 x the maximum force and heat.

## Output rules
- One script per stage; print counts and key values, never whole trees, point lists or arrays.
- Do not read a note again that is already in the conversation. For a detail use `knowledge_search`, then one section.
- Pictures at milestones and for every visual decision; numbers for the rest.
- `[RUNNING]`: fetch the result with `job_result`, never repeat the call. `[BUSY]`: stop and follow the text.
- Never modify, save or close documents the user has open unless asked. Close the parts you created once they are saved.

## Script helpers
`val(obj, "Member")` reads, `call(obj, "Method", ...)` calls, `put(obj, "Property", index, value)` writes a property with arguments; `arr`, `strings`, `byref_int`, `byref_bool`, `byref_double`, `select`, `plane("front")`, `feats()`, `feat(name)`, `active()`, `report()`, `render("iso")`, `store` (kept between calls), `new_document("part")`, `mm`, `deg`. API units are metres and radians.
`Sketch` and `native` take mm and degrees. `native` holds the long argument lists: `extrude`, `cut`, `revolve`, `fillet`, `chamfer`, `shell`, `offset_plane`, `axis`, `circular_pattern`, `linear_pattern`, `mirror`, `select_edges(doc, [points])`, `select_face`.
```python
with Sketch(sw, doc, "front", "seat sketch") as s:      # mm; front (x, y), top (x, z), right (y, z)
    s.circle((0, 0), 22)                                 # also rectangle, slot, polygon
call(s.feature, "Select2", False, 0)
native.cut(doc, 7).Name = "seat"
result = report()
```

## Report
What changed, key sizes with their basis, failed checks, open issues, at most 3 next options, saved files.
Say what was not checked. A passing check is not a strength test, a trial assembly or an approval.
