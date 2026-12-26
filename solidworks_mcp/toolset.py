"""Which tools a client sees, and the definitions of the pre-design, version and drawing tools.

compact (default)  the tools that real sessions use; everything else stays one step away behind more_tools
full               every tool in the list (SOLIDWORKS_MCP_TOOLS=full, or "tools": "full" in config.json)

A tool list is paid for in every conversation, a schema on request only when it is needed.
"""
from __future__ import annotations

import os

from mcp.types import Tool

VISIBLE = {
    "create_new_part", "create_new_assembly", "open_document", "save_document", "close_document", "list_open_documents",
    "execute_python", "job_result", "model_report", "render_views", "export_model", "verify_model",
    "knowledge_search", "knowledge_get", "gear_design", "create_gear", "topology_optimize",
    "design_preview", "design_revision", "design_drawing", "design_context", "design_capture", "more_tools",
}
# Large schemas: the list shows the few parameters every call needs, more_tools gives the rest.
_REST = "Other parameters: more_tools(name='{}')."
SLIM = {
    "gear_design": ("Gear geometry, contact ratio, profile shifts, mesh phases and warnings without CAD (ISO 21771/53, Gleason bevel, DIN 3975 worm). ",
                    {"kind": {"type": "string", "enum": ["pair", "gear", "internal", "rack", "bevel", "planetary", "worm"]},
                     "module": {"type": "number"}, "teeth": {"description": "z or [z1, z2]"}, "helix_angle": {"type": "number"}}, []),
    "create_gear": ("Build a gear as native features and check its volume and mesh. Run gear_design first. ",
                    {"type": {"type": "string", "enum": ["spur", "helical", "herringbone", "internal", "rack", "bevel", "spiral_bevel",
                                                        "worm", "worm_wheel", "worm_set"]},
                     "module": {"type": "number"}, "teeth": {"description": "z or [z1, z2]"}, "bore": {"type": "number"},
                     "face_width": {"type": "number"}, "build_mate": {"type": "boolean"}, "save_path": {"type": "string"}}, ["type", "module"]),
    "topology_optimize": ("Topology optimisation of a plate or block for stiffness, heat or both at 2 x the maximum loads, with joint checks; "
                          "runs in the background. ",
                          {"problem": {"type": "object"}, "job": {"type": "string", "description": "poll or build a job"},
                           "wait": {"type": "number"}, "build": {"type": "boolean", "description": "make the SolidWorks part of a finished job"}}, []),
}


def _tool(name, description, properties, required=()):
    return Tool(name=name, description=description, inputSchema={"type": "object", "properties": properties, "required": list(required)})


def new_tools():
    """Definitions of the tools added in version 5."""
    text, items = {"type": "string"}, {"type": "array", "items": {"type": "object"}}
    return [
        _tool("design_preview", (
            "Python pre-design before SolidWorks. check: exact solid from a short shape spec (or a STEP file from CadQuery and others) -> 4-view "
            "picture, mass, thinnest wall, 0/5-number check, STEP for any CAD. Show the picture to the user, then build: native features from "
            "the same spec, sketches fully defined, every feature compared with the preview. compare: active part against a preview. "
            "Spec format with an example: knowledge_get('predesign')."), {
            "action": {"type": "string", "enum": ["check", "build", "compare"]},
            "spec": {"type": "object", "description": "name, material, params {W: 80, bore: {v: 22, basis: 'cat', why: '608 bearing'}}, features [{id, op, ...}], targets"},
            "step": {**text, "description": "STEP file instead of spec"}, "material": text,
            "design_id": {**text, "description": "build, compare: id from check"},
            "folder": {**text, "description": "check: also write iso/front/side/top.png, model.step/.stl/.glb, params.json here"},
            "save_path": {**text, "description": "build: new .SLDPRT file"}}, ["action"]),
        _tool("design_revision", (
            "Versions of a CAD project folder: save, compare and go back, also for unsaved work. A version is made on every save (with the "
            "reason); a release (Rev) only on the user's explicit words. diff lists changed dimensions, features and mass."), {
            "action": {"type": "string", "enum": ["init", "status", "save", "log", "diff", "restore", "release"]},
            "project_dir": {**text, "description": "default: project of the active document"},
            "message": {**text, "description": "save: why it changed"},
            "version": {"description": "diff (from), restore, release: 3, 'latest', 'Rev A'", "anyOf": [{"type": "integer"}, text]},
            "to": {"description": "diff: second version, default the present state", "anyOf": [{"type": "integer"}, text]},
            "file": {**text, "description": "limit to files whose name contains this"},
            "deep": {"type": "boolean", "description": "diff: read features of stored parts by opening hidden copies"},
            "mode": {"type": "string", "enum": ["copy", "values", "replace", "feature"], "description": (
                "restore: copy = into a new folder (default); values = dimensions and suppression back into the open part; "
                "replace = files in place, present state saved first; feature = roll the tree back to items, 'end' to undo")},
            "items": {"description": "restore values/feature: names, * allowed", "anyOf": [text, {"type": "array", "items": text}]},
            "approval": {**text, "description": "release: the user's own words"}, "approved_by": text,
            "name": {**text, "description": "release: revision name, default the next one"},
            "interfaces": {"type": "array", "items": text, "description": "init: mounting dimensions such as 'pitch*'"}}, ["action"]),
        _tool("design_drawing", (
            "Drawing with tolerances, each with its reason. plan: checks limits, fits, what the bolts allow and what the process holds; returns the "
            "reason table and, for a preview, a draft drawing (png, pdf). Without tolerances: suggestions. create: drawing of the active saved part with views, dimensions, numbered "
            "tolerances and the reason table on sheet 2, plus PDF. A tolerance without a real reason (what goes wrong without it) is refused."), {
            "action": {"type": "string", "enum": ["plan", "create"]},
            "design_id": {**text, "description": "sizes from this preview; else from the active part"},
            "tolerances": {**items, "description": (
                "[{dim: 'pitch_x@bolts', why, and tol: 'H7' | 0.1 | [0.2, 0] or for: bearing_housing | bearing_shaft | locating_bore | sliding_bore | "
                "press_bore | pin_press_hole | bolt_pattern (+ bolt, hole, fixed) ...}, {geo: flatness | perpendicularity | position ..., on, value, to: ['A'], why}]")},
            "datums": {**items, "description": "[{label: 'A', on, why}]"},
            "process": {"type": "string", "enum": ["cnc", "ream", "grind", "sheet", "fdm", "sls"]},
            "general": {"type": "string", "enum": ["f", "m", "c", "v"], "description": "general tolerance class, default m"},
            "folder": {**text, "description": "plan: write drawing.png and drawing.pdf here"},
            "path": {**text, "description": "create: .SLDDRW file"}, "paper": {"type": "string", "enum": ["A4", "A3", "A2", "A1"]}}, ["action"]),
        _tool("job_result", "Result of a call that answered [RUNNING]. Do not run the original call again.",
              {"job": text, "wait": {"type": "number", "description": "seconds, max 45"}}, ["job"]),
        _tool("sketch_audit", (
            "Sketches that are not fully defined and dimensions off the 0/5 grid in the active document. fix=true adds the missing relations and "
            "dimensions to open sketches."), {"fix": {"type": "boolean"}, "sketches": {"type": "array", "items": text}}),
        _tool("more_tools", (
            "Tools that are not listed: single sketch/feature steps, unit and document info, interference check, sketch_audit, and the Design Studio review "
            "tools (design_schema, design_submit, ...). Without arguments: names. With name: its parameters. With name and arguments: run it."),
            {"name": text, "arguments": {"type": "object"}}),
    ]


def profile(config=None):
    choice = os.environ.get("SOLIDWORKS_MCP_TOOLS") or getattr(config, "tools", None) or "compact"
    return "full" if str(choice).strip().lower() == "full" else "compact"


def visible(tools, mode):
    """The tool list of a client: everything, or the compact set with slim schemas."""
    if mode == "full":
        return tools
    out = []
    for tool in tools:
        if tool.name in SLIM:
            head, properties, required = SLIM[tool.name]
            tool = _tool(tool.name, head + _REST.format(tool.name), properties, required)
        if tool.name in VISIBLE:
            out.append(tool)
    return out


def catalogue(tools):
    """{name: first sentence} of the tools that the compact list leaves out."""
    return {t.name: t.description.split(". ")[0][:110] for t in tools if t.name not in VISIBLE}
