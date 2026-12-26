"""Run the version 5 features on SolidWorks itself and print what works:

    python -m solidworks_mcp.native_check [--keep] [--only build,revision,drawing,constants]

Works only in new documents and a temporary folder, and closes only the documents it created. When the
CAD Flywheel guard is installed next to this file it has to allow the run, and other server processes wait
meanwhile. Unit tests cannot replace this run: they use a stand-in for SolidWorks.

Inside the MCP server: execute_python with  from solidworks_mcp import native_check; native_check.main([])
"""
from __future__ import annotations

import argparse
import importlib
import json
import shutil
import sys
import time
from pathlib import Path

from . import com, constraints, drawing, native
from .com import call, enums, val
from .design.battery import run_battery
from .predesign import build, service, spec
from .predesign.samples import EXAMPLE, PARTS
from .revision import service as revisions
from .runtime import Lease
from .state import state_dir

# Numbers written into the code, by their name in the installed type library.
CONSTANTS = {
    "swInputDimValOnCreate": 10, "swEndCondBlind": native.BLIND, "swEndCondThroughAll": native.THROUGH_ALL, "swEndCondMidPlane": native.MID_PLANE,
    "swUnderConstrained": constraints.UNDER, "swFullyConstrained": constraints.FULLY, "swOverConstrained": constraints.OVER,
    "swTolFITWITHTOL": drawing.TOL_FIT, "swTolSYMMETRIC": drawing.TOL_SYMMETRIC, "swTolBILAT": drawing.TOL_BILATERAL,
    "swDimensionTextCalloutBelow": drawing.BELOW, "swDwgPaperA3size": drawing.PAPERS["A3"][0], "swDwgTemplateNone": drawing.NO_FORMAT,
    "swMoveRollbackBarToEnd": 1, "swMoveRollbackBarToAfterFeature": 4, "swMaterialPropertyDensity": 7,
}


class Checks:
    def __init__(self):
        self.rows = []

    def add(self, area, name, ok, detail="", seconds=None):
        self.rows.append({"area": area, "check": name, "ok": bool(ok), "detail": str(detail)[:300], "seconds": seconds})
        print(f"{'OK  ' if ok else 'FAIL'} {area:<9} {name}{'' if seconds is None else f'  {seconds:.1f}s'}{'' if ok or not detail else '  ' + str(detail)[:200]}", flush=True)

    def run(self, area, name, work):
        started = time.time()
        try:
            ok, detail = work()
        except Exception as exc:
            ok, detail = False, f"{type(exc).__name__}: {exc}"
        self.add(area, name, ok, detail, time.time() - started)
        return ok


def constants(sw, checks):
    known = enums(sw)
    checks.add("constants", "type library", len(known) > 1000, f"{len(known)} names")
    wrong = {n: (v, known.get(n)) for n, v in CONSTANTS.items() if known.get(n) != v}
    checks.add("constants", f"{len(CONSTANTS)} numbers in the code", not wrong, wrong)


def _build(sw, part):
    result = service.check(spec=part)
    return build.build(sw, spec.load(part), json.loads(json.dumps(result))), result


def builds(sw, checks, close):
    for name, part in PARTS.items():
        def work():
            out, _ = _build(sw, part)
            doc = val(sw, "ActiveDoc")
            battery = run_battery(doc, sw)
            detail = out.get("error") or {"sketches": out["sketches"], "failed": [r["check"] for r in battery["rows"] if r["pass"] is False], "linked": out["linked"]}
            close.append(val(doc, "GetTitle"))
            return out["ok"] and (out["linked"] or not part.get("params")) and set(out["sketches"].values()) == {"fully"} and battery["passed"], detail
        checks.run("build", name, work)
        if name == "variables on both sides":
            for variable in part["params"]:
                checks.run("variables", variable, lambda: _change(sw, part, variable))


def _change(sw, part, variable):
    """Change one variable of the active part and compare its volume with the same change in the spec."""
    doc, value = val(sw, "ActiveDoc"), spec.load(part).params[variable].value
    manager = val(doc, "GetEquationMgr")
    index = next(i for i in range(int(val(manager, "GetCount"))) if call(manager, "Equation", i).startswith(f'"{variable}"'))
    other = json.loads(json.dumps(part))
    given = other["params"][variable]
    other["params"][variable] = {**given, "v": value + 5} if isinstance(given, dict) else value + 5
    wanted = service.check(spec=other)["metrics"]["volume_mm3"]
    com.put(manager, "Equation", index, f'"{variable}" = {value + 5:g}')
    val(doc, "EditRebuild3")
    volume = build._mass(doc)[0]
    com.put(manager, "Equation", index, f'"{variable}" = {value:g}')
    val(doc, "EditRebuild3")
    return abs(volume - wanted) < 1e-5 * wanted, f"SolidWorks {volume:.2f} mm3, spec {wanted:.2f} mm3"


def _draw(sw, doc, plan, path, close):
    """drawing.create(), and its document on the list of those to close, also when it stops half way."""
    before = {val(d, "GetTitle") for d in val(sw, "GetDocuments") or ()}
    try:
        return drawing.create(sw, doc, plan, path, height_axis="Z")
    finally:
        made = val(sw, "ActiveDoc")
        if made is not None and int(val(made, "GetType")) == 3 and val(made, "GetTitle") not in before:
            close.append(val(made, "GetTitle"))


def versions_and_drawing(sw, checks, close, folder, wanted):
    out, _ = _build(sw, EXAMPLE)
    doc = val(sw, "ActiveDoc")
    if not out["ok"]:
        checks.add("revision", "example part", False, out.get("error"))
        close.append(val(doc, "GetTitle"))
        return
    path = folder / "plate.SLDPRT"
    call(doc, "SaveAs3", str(path), 0, 1)
    close.append(val(doc, "GetTitle"))
    checks.add("revision", "part saved", path.is_file(), path)
    design = spec.load(EXAMPLE)
    if "revision" in wanted:
        run = lambda action, **more: revisions.run(action, sw, "native_check", project_dir=str(folder), **more)
        checks.run("revision", "init", lambda: (run("init")["project"], ""))
        index = next(i for i in range(int(val(val(doc, "GetEquationMgr"), "GetCount"))) if call(val(doc, "GetEquationMgr"), "Equation", i).startswith('"W"'))

        def change():
            com.put(val(doc, "GetEquationMgr"), "Equation", index, '"W" = 90')
            val(doc, "EditRebuild3")
            text = run("diff")["text"]
            return "변수 W: 80 → 90" in text and "pitch_x@bolts sketch 60 → 70 mm" in text, text
        checks.run("revision", "unsaved change is compared", change)
        checks.run("revision", "save without touching the user's file", lambda: (run("save", message="실기 확인")["version"] == 2 and bool(val(doc, "GetSaveFlag")), ""))
        checks.run("revision", "values go back", lambda: ((t := run("restore", version=1, mode="values")["text"]) and "리빌드 오류 없음" in t and "되돌리지 못한" not in t, t))
        checks.run("revision", "roll back to a feature", lambda: (run("restore", mode="feature", items="boss") and run("restore", mode="feature", items="end"), ""))
        checks.run("revision", "copy of version 1", lambda: (len(run("restore", version=1)["files"]) >= 1, ""))
    if "drawing" in wanted:
        plan = drawing.make_plan([{"dim": "bore", "for": "bearing_housing", "why": "베어링 외륜이 헛돌지 않게"},
                                  {"dim": "pitch_x@bolts", "tol": 0.1, "why": "볼트만으로 위치를 잡음"},
                                  {"geo": "flatness", "on": "바닥면", "value": 0.05, "why": "조일 때 휘지 않게"}], design=design)

        def make():
            call(sw, "ActivateDoc3", val(doc, "GetTitle"), False, 2, com.byref_int())
            made = _draw(sw, doc, plan, str(folder / "plate.SLDDRW"), close)
            views = [val(v, "GetName2") for v in drawing._views(val(sw, "ActiveDoc"))]
            if len(views) != 4:
                return False, f"views: {views}"
            return not made["problems"] and Path(made["pdf"] or "").is_file(), made
        checks.run("drawing", "views, tolerances, reason table, PDF", make)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--keep", action="store_true", help="leave the documents and the folder for a look")
    parser.add_argument("--only", default="constants,build,revision,drawing")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        guard = importlib.import_module(f"{__package__}.flywheel_guard")
    except ImportError:
        guard = None
    blocked = guard.check("native_check", {})[0] if guard else None
    lease = Lease()
    holder = None if blocked else lease.take("native_check", "native_check")
    if blocked or holder:
        print(blocked or f"[BUSY] SolidWorks is used by {holder.get('agent')} (pid {holder['pid']})")
        return 2
    from .automation import SolidWorksAutomation
    automation = SolidWorksAutomation()
    reply = automation.connect()
    if not reply["success"]:
        print(reply["message"])
        return 2
    sw, checks, close, wanted = automation.app, Checks(), [], set(args.only.split(","))
    folder = state_dir("native_check", time.strftime("%Y%m%d-%H%M%S"))
    before = val(sw, "ActiveDoc")
    before = val(before, "GetTitle") if before is not None else None
    try:
        if "constants" in wanted:
            checks.run("constants", "read", lambda: (constants(sw, checks) is None, ""))
        if "build" in wanted:
            builds(sw, checks, close)
        if wanted & {"revision", "drawing"}:
            versions_and_drawing(sw, checks, close, folder, wanted)
    finally:
        if not args.keep:
            for title in reversed(close):
                call(sw, "CloseDoc", title)
            if before:
                call(sw, "ActivateDoc3", before, False, 2, com.byref_int())
            shutil.rmtree(folder, ignore_errors=True)
        lease.done()
    failed = [r for r in checks.rows if not r["ok"]]
    report = state_dir("native_check") / "last.json"
    report.write_text(json.dumps(checks.rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n{len(checks.rows) - len(failed)}/{len(checks.rows)} OK, report: {report}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
