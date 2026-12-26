---
name: "solidworks-design"
description: "Use when designing, modeling, drawing or versioning SolidWorks parts and assemblies through the solidworks connector (gears, brackets, lightweight parts, mechanisms)."
---

# SolidWorks design with the solidworks connector

The connector sends its working rules as MCP server instructions, but Cowork does not pass those on. This skill brings them in.

## 0. Check the connector
If only `design_*` tools are available, the portable part is ready (pre-design checks, tolerance plans, Design Studio review); building in SolidWorks additionally needs the Windows server.
If no solidworks tools (`execute_python`, `design_preview`, `knowledge_get`, ...) are available, the connector is not installed or Claude Desktop was not restarted after installing it. Do not try to model another way: point the user to the one-line install in https://github.com/hayward2007/solidworks-mcp (they can simply ask Claude to install it), then to fully quitting Claude Desktop from the tray icon and starting it again.

## 1. Load the rules once per task
- `knowledge_get("agent-guide")`: the one note for routine work.
- `knowledge_get("predesign")` before the first shape spec, `knowledge_get("assembly-guide")` before the first component of an assembly, `knowledge_get("revisions")` or `knowledge_get("drawings")` when you use those tools.
- Anything else (gears, bearings, fasteners, fits, shafts and keys, materials, DFM, API recipes): `knowledge_search`, then one section.
- Formal product review only: `design_context` in quality mode, and `design_schema`, `design_submit`, `design_review_packet` through `more_tools`. Wait for a real user review before `design_handoff`; never run the human-only review CLI.
- Do not load a note that is already in the conversation.

## 2. Specify, then look at the shape in Python
Purpose, envelope, interfaces (mating parts, shafts, bolt patterns), maximum and design loads (joints and critical features: 2 x), process and material, the numbers to hit. For vague requests read the open documents first, state assumptions in one line and continue; ask only when the answer changes the concept.
Freely chosen sizes end in 0 or 5 (5 mm from 10 mm up, 0.5 mm from 1 to 10 mm, 5 degrees). Any other value carries a basis (req, measured, std, cat, calc) and a reason.
1. `design_preview(action="check")` with a shape spec, or with a STEP file from CadQuery or another script.
2. Show the picture and the numbers to the user; change the spec until they agree.
3. `action="build"`: native features, sketches fully defined, every feature compared with the preview. After modelling by script: `action="compare"`.

Gears: `gear_design`, then `create_gear` (`build_mate: true` for pairs; check `volume_error_pct`, `bodies`, `mesh_check`). Lightweight or heat-spreading parts: `topology_optimize` with maximum loads and heat; read `safety` before `build: true`.

## 3. Model the rest in stages
`execute_python`, one stage per call, `document` set to the part's title, parameters at the top. `Sketch` makes fully defined sketches, `native` holds the long feature calls. API units are metres and radians.
`[RUNNING]`: fetch with `job_result`, never repeat the call. `[BUSY]`, `[BLOCKED]`, `[WRONG DOCUMENT]`: stop and follow the text.

## 4. Verify, save a version
- `verify_model` after every stage: rebuild errors, bodies, fully defined sketches, 0/5 numbers, targets; assemblies with justified interference allowances, parked before render or capture.
- Fix the first failure only; after 3 attempts change the approach.
- Tracked projects: `design_revision` save with the reason. `diff` compares, `restore` goes back. `release` only on the user's explicit words, quoted in `approval`.

## 5. Draw
`design_drawing(action="plan")`, show the reason table to the user, then `create`. Tolerate only what a function depends on; the reason says what goes wrong without the tolerance.

## 6. Respect the user's open work
Do not modify, save or close documents the user already has open unless asked. Save and close each part you created once it passes; keep only the assembly open while assembling.

## 7. Report
What changed, key sizes with their basis, failed checks, open issues, at most 3 next options, saved files, and what was not checked. Print only counts and key values, never whole trees or point lists.
