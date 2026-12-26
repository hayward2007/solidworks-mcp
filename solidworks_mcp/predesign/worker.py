"""Evaluate one pre-design in its own process:

    python -m solidworks_mcp.predesign.worker JOB_DIR          the check
    python -m solidworks_mcp.predesign.worker JOB_DIR draft    the draft drawing of a checked spec (draft.json)

The geometry kernel writes to stdout and could stop the process on bad input, so it never runs inside
the MCP server. JOB_DIR/job.json holds {"spec": {...}} or {"step": "file.step", "name", "material",
"targets", "bodies"} plus "all_files". The job writes result.json, sheet.png and model.step; with
all_files also iso/front/side/top.png, model.stl, model.glb and params.json.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
import traceback
from pathlib import Path

from ..design.battery import parse_targets, row
from . import render, solid
from .spec import MATERIALS, SpecError, load, number_issues

PICTURES = (("iso", "iso.png"), ("front", "front.png"), ("right", "side.png"), ("top", "top.png"))
# Preview numbers are exact B-rep values; the uncertainty is the reporting step.
UNITS = {"mass_kg": ("kg", 1e-6), "volume_mm3": ("mm3", 1e-2), "area_mm2": ("mm2", 1e-2), "extent_x": ("mm", 1e-3),
         "extent_y": ("mm", 1e-3), "extent_z": ("mm", 1e-3), "solid_bodies": ("1", 0), "min_wall_mm": ("mm", 5e-2)}


def _round(value, digits=6):
    return [round(float(v), digits) for v in value]


def _metrics(shape, density, mesh):
    props = solid.properties(shape)
    low, high = solid.box(shape)
    wall, where = render.thinnest_wall(mesh)
    metrics = {"mass_kg": props["volume_mm3"] * 1e-9 * density, "volume_mm3": props["volume_mm3"], "area_mm2": props["area_mm2"],
               "extent_x": high[0] - low[0], "extent_y": high[1] - low[1], "extent_z": high[2] - low[2],
               "solid_bodies": len(solid.solids(shape)), "min_wall_mm": wall}
    return metrics, {"center_mm": _round(props["center_mm"], 4), "box_min_mm": _round(low, 4), "box_max_mm": _round(high, 4),
                     "thinnest_at_mm": where}


def _rows(metrics, valid, bodies, targets, issues):
    plan = {"solid_bodies": ("eq", float(bodies), 0.0), **targets}
    out = [row("valid_solid", {"value": int(valid), "unit": "1", "uncertainty": 0}, "eq", 1.0)]
    for name in list(plan) + [n for n in metrics if n not in plan]:
        value = metrics.get(name)
        unit, step = UNITS.get(name, (None, None))
        entry = {"value": None if value is None else round(value, 6), "unit": unit, "uncertainty": step if value is not None else None}
        out.append(row(name, entry, *plan.get(name, ())))
    if issues is not None:
        out.append(row("off_grid_numbers", {"value": len(issues), "unit": "1", "uncertainty": 0}, "eq", 0.0))
    return out


def _edges(infos):
    return [{"kind": e.kind, "middle": _round(e.middle), "start": _round(e.start), "end": _round(e.end),
             "length": round(e.length, 5), **({"diameter": round(e.diameter, 5)} if e.diameter else {})} for e in infos]


def evaluate(job, folder):
    """Result dictionary of a job; files go to folder. The kernel gets plain relative names only, because it does
    not take every non-ASCII path on Windows."""
    started, folder, back = time.time(), Path(folder), os.getcwd()
    os.chdir(folder)
    try:
        return _evaluate(job, folder, started)
    finally:
        os.chdir(back)


def _evaluate(job, folder, started):
    if job.get("spec") is not None:
        design = load(job["spec"])
        built = solid.build(design)
        shape, name, density, material = built.shape, design.name, design.density, design.material
        bodies, targets, issues = design.bodies, design.targets, number_issues(design)
        extra = {"source": "spec", "steps": built.steps, "edges": {k: _edges(v) for k, v in built.edges.items()},
                 "faces": {k: _round(v) for k, v in built.faces.items()},
                 "params": [{"name": p.name, "value": p.value, "unit": {"length": "mm", "angle": "deg"}.get(p.kind, "ea"),
                             "tag": p.basis if p.tagged else "neutral", "why": p.why} for p in design.params.values()]}
    else:
        shutil.copyfile(job["step"], folder / "input.step")
        shape = solid.read_step("input.step")
        name, material = job.get("name") or Path(job["step"]).stem, job.get("material") or "AL6061"
        density = float(material["density"]) if isinstance(material, dict) else MATERIALS.get(material, 0)
        if not density:
            raise SpecError(f"material '{material}' is unknown; use one of {', '.join(MATERIALS)} or {{name, density}}")
        material = material.get("name", "custom") if isinstance(material, dict) else material
        bodies, targets, issues = int(job.get("bodies", 1)), parse_targets(job.get("targets")), None
        extra = {"source": "step", "file": str(job["step"])}
    if solid.volume(shape) <= 0:
        raise SpecError("the shape has no volume")
    mesh = solid.mesh(shape, deflection=max(0.02, min(0.2, max(b - a for a, b in zip(*solid.box(shape))) / 1500)))
    metrics, places = _metrics(shape, density, mesh)
    rows = _rows(metrics, solid.is_valid(shape), bodies, targets, issues)
    passed = all(r["pass"] for r in rows if r["pass"] is not None)
    size = " x ".join(f"{metrics['extent_' + a]:.5g}" for a in "xyz")
    (folder / "sheet.png").write_bytes(render.sheet(mesh, f"{name}", f"{size} mm   {material}   {metrics['mass_kg']:.4g} kg"))
    solid.write_step(shape, "model.step")
    if job.get("all_files"):
        for view, file in PICTURES:
            (folder / file).write_bytes(render.single(mesh, view))
        render.write_stl(mesh, folder / "model.stl", name)
        render.write_glb(mesh, folder / "model.glb", name)
        (folder / "params.json").write_text(json.dumps(extra.get("params", []), ensure_ascii=False, indent=1), encoding="utf-8")
    return {"state": "done", "name": name, "material": material, "density": density, "passed": passed, "rows": rows,
            "number_issues": issues or [], "metrics": metrics, "bodies": bodies, **places, **extra, "time_s": round(time.time() - started, 2)}


def draft(folder):
    """drawing.png, drawing.pdf and a small picture of a checked spec with its tolerance plan."""
    from ..drawing import make_plan
    from . import sheet
    read = lambda name: json.loads((folder / name).read_text(encoding="utf-8"))
    job, design = read("draft.json"), load(read("spec.json"))
    planned = make_plan(job.get("tolerances"), job.get("datums"), design, process=job.get("process") or "cnc", general=job.get("general") or "m")
    pages = sheet.draft(design, read("result.json"), planned, job.get("paper") or "A3")
    sheet.save(pages, folder)
    (folder / "drawing_small.png").write_bytes(sheet.thumbnail(pages[0]))
    return 0


def run(folder):
    folder = Path(folder).resolve()
    job = json.loads((folder / "job.json").read_text(encoding="utf-8"))
    try:
        result = evaluate(job, folder)
    except (SpecError, ValueError) as exc:
        result = {"state": "error", "error": str(exc)}
    except Exception as exc:
        result = {"state": "error", "error": f"{type(exc).__name__}: {exc}", "traceback": traceback.format_exc()[-1500:]}
    temp = folder / "result.json.tmp"
    temp.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    os.replace(temp, folder / "result.json")
    return 0 if result["state"] == "done" else 1


if __name__ == "__main__":
    sys.exit(draft(Path(sys.argv[1]).resolve()) if sys.argv[2:] == ["draft"] else run(sys.argv[1]))
