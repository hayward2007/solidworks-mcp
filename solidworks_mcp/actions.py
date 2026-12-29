"""What the pre-design, version, drawing and sketch tools do, as plain functions that return a tool result.

The server decides which thread they run in and whether SolidWorks may be used; 'sw' is None when it may not.
"""
from __future__ import annotations

import re

from .predesign import service as previews
from .revision import service as revisions


def ok(message, data=None, images=None):
    out = {"success": True, "message": message, "error_code": 0, "error_name": "swSuccess"}
    if data:
        out["data"] = data
    if images:
        out["images"] = images
    return out


def fail(message, code=999):
    return {"success": False, "message": message, "error_code": code, "error_name": "swUnknownError"}


# ----------------------------------------------------------------------------------------
# pre-design
# ----------------------------------------------------------------------------------------
def preview_check(arguments):
    result = previews.check(arguments.get("spec"), arguments.get("step"), arguments.get("folder"), material=arguments.get("material"), timeout=50.0)
    m = result["metrics"]
    data = {"design_id": result["id"], "volume_mm3": round(m["volume_mm3"], 2), "center_mm": [round(c, 2) for c in result["center_mm"]],
            "step_file": previews.compact(result)["step_file"], "time_s": result["time_s"]}
    if result.get("thinnest_at_mm"):
        data["thinnest_at_mm"] = result["thinnest_at_mm"]
    return ok(previews.describe(result), data, [previews.picture(result["id"])])


def _design_of(result):
    from .predesign.spec import load
    import json
    folder = previews._folder(result["id"])
    return load(json.loads((folder / "spec.json").read_text(encoding="utf-8")))


def _picture(sw, doc):
    from .verification import render_views
    try:
        png = render_views(doc, ("iso", "front", "top", "right"), 320, app=sw).get("image_png")
        return [png] if png else None
    except Exception:
        return None                                            # the numbers are the result; the picture is extra


def preview_build(sw, arguments):
    import os
    from .com import call, val
    from .config import get_config
    from .predesign import build
    result = previews.read(arguments.get("design_id"))
    if result.get("source") != "spec":
        return fail("이 가설계는 STEP에서 온 것이라 자동으로 그릴 수 없어요. execute_python으로 모델링한 뒤 action='compare'로 비교하세요.")
    path = arguments.get("save_path")
    if path:
        path = path if path.lower().endswith(".sldprt") else path + ".SLDPRT"
        if os.path.exists(path):
            return fail(f"{path} 파일이 이미 있어요. 다른 이름을 주세요 (덮어쓰지 않아요).")
    template = getattr(get_config(), "part_template", "auto")
    out = build.build(sw, _design_of(result), result, configured_template=None if template == "auto" else template)
    doc = val(sw, "ActiveDoc")
    sketches = out["sketches"]
    done = f"피처 {len(out['built'])}개, 스케치 {len(sketches)}개 {'모두 완전 구속' if all(s == 'fully' for s in sketches.values()) else sketches}"
    if not out["ok"]:
        why = out.get("error") or "; ".join(f"{r['check']}: 가설계 {r['preview']}, SolidWorks {r['native']}" for r in out["compare"] if not r["pass"])
        return {**fail(f"가설계와 다르게 만들어져 멈췄어요 ({out['document']}, {done}까지): {why}\n문서는 확인할 수 있게 열어 뒀어요."), "data": {"steps": out["steps"]}}
    previews.mark_used(result["id"], out["document"])
    lines = [f"{out['document']}: {done}, 가설계와 부피·외곽·바디 수 일치 ({out['time_s']:g}초)",
             (f"변수·수식 {out['linked']}개 연결 (가설계의 파라미터 이름 그대로)" + (f", 변수로 바꿀 수 없는 것: {', '.join(out['not_linked'])}" if out["not_linked"] else ""))
             if out["linked"] else "변수 연결은 하지 않음 (치수 값은 가설계와 같음)",
             f"재질 {out['material']}" if out.get("material") else "라이브러리 재질을 찾지 못해 밀도만 넣음"]
    if path:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        error = call(doc, "SaveAs3", path, 0, 1)
        lines.append(f"저장: {path}" if not error and os.path.exists(path) else f"저장하지 못함 (오류 {error}): {path}")
    else:
        lines.append("아직 저장 안 함")
    return ok("\n".join(lines), {"document": val(doc, "GetTitle"), "design_id": result["id"]}, _picture(sw, doc))


def preview_compare(sw, arguments):
    from .com import val
    from .predesign import build
    result = previews.read(arguments.get("design_id"))
    doc = val(sw, "ActiveDoc")
    if doc is None or int(val(doc, "GetType")) != 1:
        return fail("비교할 파트를 활성 문서로 두세요.")
    rows = build.compare(doc, result)
    title, same = val(doc, "GetTitle"), all(r["pass"] for r in rows)
    lines = [f"{title}: 가설계 {result['id']}와 {'일치' if same else '다름'}"]
    lines += [f"  {r['check']}: 가설계 {r['preview']:g}, SolidWorks {r['native'] if r['native'] is not None else '-'}{'' if r['pass'] else '  ← 다름'}" for r in rows]
    if same:
        previews.mark_used(result["id"], title)
    return (ok if same else fail)("\n".join(lines))


# ----------------------------------------------------------------------------------------
# versions
# ----------------------------------------------------------------------------------------
def revision(sw, arguments, agent=""):
    arguments = dict(arguments)
    action = arguments.pop("action", None)
    out = revisions.run(action, sw, agent, **arguments)
    text = out.pop("text")
    images = out.pop("images", None)
    keep = {k: out[k] for k in ("version", "changed", "revision", "folder", "interface_change") if out.get(k) not in (None, False)}
    return ok(text, keep, images)


# ----------------------------------------------------------------------------------------
# drawings
# ----------------------------------------------------------------------------------------
def _plan(arguments, doc=None):
    from . import drawing
    design = _design_of(previews.read(arguments["design_id"])) if arguments.get("design_id") else None
    sizes = None if design is not None or doc is None else drawing.sizes_from_document(doc)
    if design is None and sizes is None:
        raise ValueError("give design_id, or open the part in SolidWorks")
    planned = drawing.make_plan(arguments.get("tolerances"), arguments.get("datums"), design, sizes,
                                arguments.get("process") or "cnc", arguments.get("general") or "m")
    return planned, design


def drawing_plan(arguments, doc=None):
    from . import drawing
    planned, design = _plan(arguments, doc)
    if arguments.get("tolerances"):
        text, images = "공차 계획을 확인했어요. 사용자에게 이 표를 보여주세요.\n\n" + drawing.markdown(planned), None
        if design is not None:
            try:
                made = previews.draft(arguments["design_id"], arguments, arguments.get("folder"))
                text += "\n\n도면 초안(검토용): " + ", ".join(made["files"])
                images = [made["picture"]]
            except (RuntimeError, OSError) as exc:                # the plan itself is still good
                text += f"\n\n도면 초안 그림은 만들지 못했어요: {exc}"
        return ok(text, None, images)
    ideas = drawing.suggest(design) if design is not None else []
    import json
    lines = ["넣은 공차가 없어요. 기능에 필요한 치수에만 넣고, 나머지는 일반공차로 두세요.", planned["general_note"]]
    if ideas:
        lines += ["보통 공차가 필요한 곳 (why는 직접 써야 해요):"] + ["  " + json.dumps(i, ensure_ascii=False) for i in ideas]
    return ok("\n".join(lines))


def drawing_create(sw, arguments):
    from . import drawing
    from .com import val
    from .config import get_config
    doc = val(sw, "ActiveDoc")
    if doc is None or int(val(doc, "GetType")) == 3:
        return fail("도면으로 만들 파트나 어셈블리를 활성 문서로 두세요.")
    planned, design = _plan(arguments, doc)
    template = getattr(get_config(), "drawing_template", "auto")
    out = drawing.create(sw, doc, planned, arguments.get("path"), arguments.get("paper") or "A3", None if template == "auto" else template,
                         "Y" if design is None else "Z")
    lines = [f"도면 저장: {out['drawing']} ({out['paper']}, {out['scale']})", f"PDF: {out['pdf']}" if out["pdf"] else "",
             f"공차 {out['tolerances']}개를 모델 치수에 넣고 번호를 붙였어요. 이유는 2쪽 표에 있어요." if out["tolerances"] else "",
             "공차와 번호는 모델 파일에 들어 있어서 모델도 저장했어요." if out["model_saved"] else
             "⚠ 모델에 저장 안 한 변경이 있어서 모델은 저장하지 않았어요. 저장하지 않고 닫으면 도면의 공차와 번호도 사라져요: "
             "사용자에게 확인하고 open_document로 모델을 활성화한 뒤 save_document"]
    lines += [f"확인 필요: {p}" for p in out["problems"] + planned["warnings"]]
    return ok("\n".join(line for line in lines if line) + "\n\n" + drawing.markdown({**planned, "warnings": []}))


# ----------------------------------------------------------------------------------------
# sketches
# ----------------------------------------------------------------------------------------
def basis_of(title):
    """{dimension: {basis, why}} of the preview that a document was built from."""
    from .predesign.dims import named
    for result in previews.previews():
        if any(u.get("document") == title for u in result.get("used", ())) and result.get("source") == "spec":
            design, out = _design_of(result), {}
            for dim in named(design):
                param = design.params.get(dim["expr"])
                hole = design.feature(dim["feature"]).data.get("hole")
                if param is not None:
                    out[dim["native"]] = {"basis": param.basis, "why": param.why}
                elif hole and hole.get("thread"):
                    out[dim["native"]] = {"basis": "std", "why": f"{hole['thread']} {hole['type']}"}
                elif re.search(r"[A-Za-z_]", dim["expr"]):
                    out[dim["native"]] = {"basis": "calc", "why": f"= {dim['expr']}"}
            return out
    return {}


def sketch_audit(sw, arguments):
    from .com import val
    from .constraints import audit, define
    doc = val(sw, "ActiveDoc")
    if doc is None or int(val(doc, "GetType")) == 3:
        return fail("파트나 어셈블리를 활성 문서로 두세요.")
    lines, fixed = [], []
    if arguments.get("fix"):
        fixed = define(sw, doc, arguments.get("sketches"))
        lines += [f"{f['sketch']}: {f['before']} → {f['after']}" for f in fixed]
    out = audit(doc, basis_of(val(doc, "GetTitle")))
    lines.insert(0, f"스케치 {out['sketches']}개 중 {out['fully']}개 완전 구속, 치수 {out['dimensions']}개 중 {out['on_grid']}개가 0/5 단위, "
                    f"{len(out['justified'])}개는 근거 있음")
    lines += [f"덜 된 스케치: {s['sketch']} ({s['status']})" for s in out["open"][:20]]
    lines += [f"0/5가 아닌 치수: {d['name']} = {d['value']:g} → {' 또는 '.join(f'{v:g}' for v in d['suggest'])}" for d in out["off_grid"][:20]]
    if out["open"] and not arguments.get("fix"):
        lines.append("fix=true로 부르면 빠진 구속과 치수를 넣어요.")
    return ok("\n".join(lines), {"open": len(out["open"]), "off_grid": len(out["off_grid"])})


def open_sketches_line(doc):
    """One line for the end of a script result when sketches are not fully defined; None when all are."""
    from .constraints import audit
    out = audit(doc)
    if not out["open"]:
        return None
    names = ", ".join(s["sketch"] for s in out["open"][:5])
    return f"[스케치] 완전 구속되지 않은 스케치 {len(out['open'])}개: {names}. 치수를 넣거나 more_tools(name='sketch_audit', arguments={{'fix': true}})"
