"""Pre-design jobs behind the 'design_preview' tool: check a shape in Python, remember it, build it natively.

A preview is stored under its own id (name + hash of the input), so the same shape is never computed
twice and the native build uses exactly what was looked at.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from ..state import replace_file, state_dir
from . import solid
from .spec import SpecError, load

FILES = ("iso.png", "front.png", "side.png", "top.png", "model.step", "model.stl", "model.glb", "params.json", "spec.json")
RECENT_HOURS = 24.0
TIMEOUT = 100.0


def _slug(name):
    return re.sub(r"[^0-9A-Za-z가-힣]+", "-", str(name)).strip("-")[:32] or "part"


def _folder(design_id):
    if not re.fullmatch(r"[0-9A-Za-z가-힣\-]{1,48}", str(design_id or "")):
        raise SpecError("design_id is the id that action 'check' returned")
    return state_dir("preview") / design_id


def read(design_id):
    """Stored result of a preview."""
    try:
        return json.loads((_folder(design_id) / "result.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise SpecError(f"there is no preview '{design_id}'; run action 'check' first") from None


def _write(folder, name, data):
    temp = folder / (name + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    replace_file(temp, folder / name)


def _worker(place, timeout, *mode):
    """Run the geometry kernel in its own process; its output goes to run.log. Returns the exit code."""
    with open(place / "run.log", "wb") as log:
        try:
            return subprocess.run([sys.executable, "-m", "solidworks_mcp.predesign.worker", str(place), *mode], timeout=timeout,
                                  cwd=str(Path(__file__).resolve().parents[2]), stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"the pre-design took longer than {timeout:g} s; simplify the shape") from None


def _log_tail(place):
    return (place / "run.log").read_text(encoding="utf-8", errors="replace")[-400:]


def draft(design_id, plan, folder=None, timeout=50.0):
    """Draft drawing (png and pdf) of a checked spec with a tolerance plan: {picture, files}.

    plan holds the arguments of design_drawing: tolerances, datums, process, general, paper."""
    place = _folder(design_id)
    if read(design_id).get("source") != "spec":
        raise SpecError("a draft drawing needs a preview made from a shape spec")
    small = place / "drawing_small.png"
    small.unlink(missing_ok=True)
    _write(place, "draft.json", {k: plan.get(k) for k in ("tolerances", "datums", "process", "general", "paper")})
    if _worker(place, timeout, "draft") or not small.is_file():
        raise RuntimeError(f"the draft drawing failed: {_log_tail(place)}")
    files = [place / "drawing.png", place / "drawing.pdf"]
    if folder:
        target = Path(folder).expanduser()
        target.mkdir(parents=True, exist_ok=True)
        files = [Path(shutil.copyfile(f, target / f.name)) for f in files]
    return {"picture": small.read_bytes(), "files": [str(f) for f in files]}


def check(spec=None, step=None, folder=None, name=None, material=None, targets=None, bodies=None, timeout=TIMEOUT):
    """Evaluate a spec or a STEP file from another tool. Returns the stored result with its id."""
    if (spec is None) == (step is None):
        raise SpecError("give either spec (shape spec) or step (STEP file of a script such as CadQuery)")
    if not solid.available():
        raise RuntimeError(f"the pre-design kernel is not installed; run once: {sys.executable} -m {solid.INSTALL} (about 48 MB)")
    if spec is not None:
        spec = json.loads(spec) if isinstance(spec, str) else spec
        design = load(spec)                                              # quick refusal with a clear message
        job, label = {"spec": spec}, design.name
        content = json.dumps(spec, ensure_ascii=False, sort_keys=True).encode("utf-8")
    else:
        source = Path(step).expanduser()
        if not source.is_file() or source.suffix.lower() not in (".step", ".stp"):
            raise SpecError(f"{source} is not a STEP file on this computer")
        job, label = {"step": str(source.resolve())}, name or source.stem
        job.update({k: v for k, v in (("name", name), ("material", material), ("targets", targets), ("bodies", bodies)) if v})
        content = source.read_bytes() + json.dumps(job, sort_keys=True).encode("utf-8")
    from .. import __version__
    design_id = f"{_slug(label)}-{hashlib.sha256(content + __version__.encode()).hexdigest()[:8]}"
    place = _folder(design_id)
    everything = bool(folder)
    done = place / "result.json"
    if not done.is_file() or (everything and not (place / "model.glb").is_file()):
        shutil.rmtree(place, ignore_errors=True)
        place.mkdir(parents=True, exist_ok=True)
        _write(place, "job.json", {**job, "all_files": everything})
        _worker(place, timeout)
        if not done.is_file():
            raise RuntimeError(f"the pre-design process stopped without a result: {_log_tail(place)}")
    result = read(design_id)
    if result["state"] != "done":
        shutil.rmtree(place, ignore_errors=True)                         # nothing to reuse
        raise SpecError(result["error"])
    if spec is not None:
        _write(place, "spec.json", spec)
    result.update(id=design_id, created=time.time())
    _write(place, "result.json", result)
    if folder:
        target = Path(folder).expanduser()
        target.mkdir(parents=True, exist_ok=True)
        result["files"] = [str(shutil.copyfile(place / f, target / f)) for f in FILES if (place / f).is_file()]
    return result


def picture(design_id):
    return (_folder(design_id) / "sheet.png").read_bytes()


def previews():
    """Stored results, newest first."""
    out = []
    for path in state_dir("preview").glob("*/result.json"):
        try:
            result = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if result.get("state") == "done" and result.get("created"):
            out.append(result)
    return sorted(out, key=lambda r: -r["created"])


def mark_used(design_id, document):
    place = _folder(design_id)
    result = read(design_id)
    result.setdefault("used", []).append({"document": document, "time": time.time()})
    _write(place, "result.json", result)


def gate(skip=None):
    """None when a new part may be modelled now, else the text that explains what is missing.

    A new part needs a preview that passed its checks within the last day and has not been used for another
    part. skip is the caller's reason to do without (a trial part, an import, ...).
    """
    if os.environ.get("SOLIDWORKS_MCP_PREVIEW", "on").strip().lower() in ("off", "0", "no", "false"):
        return None
    if str(skip or "").strip():
        return None
    fresh = [r for r in previews() if time.time() - r["created"] < RECENT_HOURS * 3600]
    if any(r["passed"] and not r.get("used") for r in fresh):
        return None
    failed = next((r for r in fresh if not r["passed"] and not r.get("used")), None)
    hint = f" 마지막 가설계 {failed['id']}는 확인 항목을 통과하지 못했어요." if failed else ""
    return ("[PREVIEW] 새 파트는 Python 가설계로 형상을 확인한 뒤에 그려요." + hint +
            " design_preview(action='check')로 그림과 수치를 보고 사용자에게 보여준 다음 action='build'를 부르세요."
            " 시험용 파트처럼 필요 없는 경우에는 skip_preview에 이유를 적으세요.")


def claim(document):
    """Tie the newest unused, passing preview to a part that is modelled by script. Returns its id or None."""
    for result in previews():
        if result["passed"] and not result.get("used") and time.time() - result["created"] < RECENT_HOURS * 3600:
            mark_used(result["id"], document)
            return result["id"]
    return None


# ----------------------------------------------------------------------------------------
# text for the agent
# ----------------------------------------------------------------------------------------
def describe(result):
    m = result["metrics"]
    size = " × ".join(f"{m['extent_' + a]:.5g}" for a in "xyz")
    lines = [f"가설계 {result['id']}: {size} mm, {result['material']} {m['mass_kg']:.4g} kg, 바디 {m['solid_bodies']}개"
             + (f", 가장 얇은 벽 {m['min_wall_mm']:.3g} mm" if m.get("min_wall_mm") else "")]
    failed = [r for r in result["rows"] if r["pass"] is False]
    lines.append("확인 항목 모두 통과" if not failed else "통과하지 못한 항목:")
    for r in failed:
        lines.append(f"  {r['check']} = {r['value']} (기준 {r['op']} {r['limit']:g})")
    for issue in result.get("number_issues", [])[:12]:
        choice = " 또는 ".join(f"{v:g}" for v in issue["suggest"])
        lines.append(f"  {issue['where']} = {issue['value']:g} → {choice}, 아니면 basis와 why로 근거를 적기")
    if result.get("files"):
        lines.append(f"파일 {len(result['files'])}개: {Path(result['files'][0]).parent}")
    if result["passed"]:
        lines.append("다음: 이 그림을 사용자에게 보여 확인받고 " + (
            "design_preview(action='build', design_id=…)로 SolidWorks에 만들기 (다른 CAD는 model.step)" if result["source"] == "spec"
            else "execute_python으로 모델링한 뒤 design_preview(action='compare', design_id=…)로 비교하기"))
    return "\n".join(lines)


def compact(result):
    """Result without the bulky geometry lists (they stay in the job folder)."""
    keep = ("id", "name", "material", "passed", "source", "center_mm", "thinnest_at_mm", "files", "time_s")
    return {**{k: result[k] for k in keep if result.get(k) is not None},
            "metrics": {k: round(v, 4) for k, v in result["metrics"].items() if v is not None},
            "step_file": str(_folder(result["id"]) / "model.step")}
