"""Version-control actions behind the 'revision' tool: init, status, save, log, diff, restore, release.

SolidWorks is optional. Without it files are still stored and restored byte for byte; with it, open
documents also give feature-level comparison, and unsaved work is stored through 'save a copy', so the
user's file and window stay as they are.
"""
from __future__ import annotations

import os
import re
import shutil
import tempfile
import time
from fnmatch import fnmatchcase
from pathlib import Path

from ..state import replace_file, state_dir
from . import diff as compare
from .store import Project, RevisionError, next_release, now, tracked

ACTIONS = ("init", "status", "save", "log", "diff", "restore", "release")
CURRENT = "current"
_LAST_CHECK = {}                     # file path -> time of the last automatic checkpoint in this process
CHECKPOINT_INTERVAL = 600.0          # seconds


# ----------------------------------------------------------------------------------------
# project and open documents
# ----------------------------------------------------------------------------------------
def _path_of(doc):
    from ..com import val
    return str(val(doc, "GetPathName") or "") if doc is not None else ""


def _project(project_dir, sw):
    if project_dir:
        folder = Path(project_dir).expanduser()
        found = Project.find(folder)
        if found is None:
            raise RevisionError(f"{folder} is not under version control yet; run action 'init' first")
        return found
    if sw is not None:
        from ..com import val
        path = _path_of(val(sw, "ActiveDoc"))
        if path:
            found = Project.find(Path(path).parent)
            if found:
                return found
            raise RevisionError(f"{Path(path).parent} is not under version control yet; run action 'init' with project_dir")
    raise RevisionError("give project_dir (the folder of the CAD project)")


def _open_documents(project, sw):
    """{relative path: document} of the project files that SolidWorks has in memory."""
    if sw is None:
        return {}
    from ..com import val
    out = {}
    for doc in val(sw, "GetDocuments") or ():
        path = _path_of(doc)
        rel = project.relative(path) if path else None
        if rel and tracked(Path(path).name):
            out[rel] = doc
    return out


def _save_copy(project, doc, rel):
    """Bytes of an open document with its unsaved changes; the document itself is not saved or renamed."""
    from ..com import call
    folder = tempfile.mkdtemp(prefix="swrev_", dir=state_dir("tmp"))
    try:
        target = os.path.join(folder, Path(rel).name)
        error = call(doc, "SaveAs3", target, 0, 3)                       # silent + copy
        if error or not os.path.isfile(target):
            return None
        return project.put(target)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _current(project, sw, before, deadline, store):
    """State of the project now: ({rel: entry}, {sha: capture}, notes). store=False writes no file bytes."""
    from .capture import capture, fingerprint
    documents, files, captures, notes = _open_documents(project, sw), {}, {}, []
    for rel, entry in project.scan().items():
        doc = documents.get(rel)
        if doc is None:
            files[rel] = project.put(project.root / rel) if store else entry
            continue
        from ..com import val
        if not val(doc, "GetSaveFlag"):
            files[rel] = project.put(project.root / rel) if store else entry
            sha = files[rel]["sha256"]
            if project.capture(sha) is None:
                if time.monotonic() > deadline:
                    notes.append(f"{rel}: 시간이 모자라 피처 기록은 다음 save 때 남겨요")
                    continue
                taken = capture(doc, deadline)
                captures[sha] = taken
                if not taken.get("partial"):
                    project.add_capture(sha, taken)
            continue
        taken = capture(doc, deadline)                                   # unsaved changes: compare the content first
        old = before.get(rel)
        old_capture = project.capture(old["sha256"]) if old else None
        if old_capture and not taken.get("partial") and fingerprint(old_capture) == fingerprint(taken):
            files[rel] = {"sha256": old["sha256"], "size": old["size"]}
            continue
        if store:
            stored = _save_copy(project, doc, rel)
            if stored is None:
                notes.append(f"{rel}: 저장 안 된 변경을 복사하지 못해 디스크에 있는 상태로 넣었어요")
                files[rel] = project.put(project.root / rel)
                continue
            files[rel] = {**stored, "source": "unsaved"}
            captures[stored["sha256"]] = taken
            if not taken.get("partial"):
                project.add_capture(stored["sha256"], taken)
        else:
            key = "unsaved-" + fingerprint(taken)
            files[rel], captures[key] = {"sha256": key, "size": None, "source": "unsaved"}, taken
    return files, captures, notes


def _lookup(project, extra):
    return lambda sha: extra.get(sha) or project.capture(sha)


def _same(a, b):
    return {k: v["sha256"] for k, v in a.items()} == {k: v["sha256"] for k, v in b.items()}


# ----------------------------------------------------------------------------------------
# actions
# ----------------------------------------------------------------------------------------
def init(project_dir, sw=None, name=None, interfaces=(), agent=""):
    folder = project_dir
    if not folder and sw is not None:
        from ..com import val
        path = _path_of(val(sw, "ActiveDoc"))
        folder = str(Path(path).parent) if path else None
    if not folder:
        raise RevisionError("give project_dir (the folder of the CAD project)")
    project = Project.init(folder, name, interfaces)
    if interfaces and list(interfaces) != project.config.get("interfaces"):
        project.set_interfaces(interfaces)
    if project.numbers():
        return {"text": f"이미 버전 관리 중이에요: {project.root} (v{project.numbers()[-1]}까지)", "project": str(project.root)}
    out = save(project, sw, "버전 관리 시작", agent)
    return {**out, "project": str(project.root), "text": f"버전 관리를 시작했어요: {project.root}\n{out['text']}"}


def save(project, sw, message, agent="", label=None, kind="save", seconds=40.0, restored_from=None):
    message = str(message or "").strip()
    if len(message) < 4:
        raise RevisionError("message: say why the change was made (it becomes the version log)")
    deadline = time.monotonic() + seconds
    numbers = project.numbers()
    before = project.load()["files"] if numbers else {}
    files, extra, notes = _current(project, sw, before, deadline, store=True)
    if not files:
        raise RevisionError(f"no CAD files found in {project.root}")
    if numbers and _same(before, files) and restored_from is None:
        return {"version": numbers[-1], "changed": False, "notes": notes,
                "text": f"v{numbers[-1]} 이후 바뀐 게 없어서 새 버전을 만들지 않았어요."}
    changes = compare.compare_files(before, files, _lookup(project, extra), project.config.get("interfaces"))
    interface = bool(numbers) and compare.interface_changed(changes)
    manifest = project.commit(files, message, agent, kind, label,
                              compare.summary(changes) if numbers else [], interface, restored_from)
    _preview(project, sw, files)
    text = f"v{manifest['version']} 저장 ({len(files)}개 파일): {message}"
    if numbers:
        text += "\n" + compare.describe(changes, 20)
    if interface:
        text += "\n장착·체결 치수가 바뀌었어요. 이전 부품과 바꿔 끼울 수 없으면 리비전이 아니라 새 품번으로 나눠야 해요."
    return {"version": manifest["version"], "changed": True, "interface_change": interface, "notes": notes,
            "text": "\n".join([text] + notes)}


def _preview(project, sw, files):
    """Keep a small picture of the active document with its version (skipped when it is not in the project)."""
    if sw is None:
        return
    try:
        from ..com import val
        from ..verification import render_views
        doc = val(sw, "ActiveDoc")
        rel = project.relative(_path_of(doc)) if _path_of(doc) else None
        if rel in files and project.preview(files[rel]["sha256"]) is None and int(val(doc, "GetType")) in (1, 2):
            png = render_views(doc, ("iso",), 320, app=sw).get("image_png")
            if png:
                project.add_preview(files[rel]["sha256"], png)
    except Exception:
        pass                                                   # a picture is a convenience, never a reason to fail


def status(project, sw=None):
    numbers = project.numbers()
    if not numbers:
        return {"text": "저장된 버전이 없어요. save로 첫 버전을 만드세요.", "project": str(project.root)}
    latest = project.load()
    files, extra, notes = _current(project, sw, latest["files"], time.monotonic() + 20, store=False)
    changes = compare.compare_files(latest["files"], files, _lookup(project, extra), project.config.get("interfaces"))
    releases = project.releases()
    last = list(releases.values())[-1] if releases else None
    lines = [f"프로젝트 {project.config['name']} ({project.root})",
             f"마지막 버전 v{latest['version']} · {latest['created'][:16].replace('T', ' ')} · {latest['message']}",
             f"확정 리비전 {'Rev ' + last['revision'] + ' (v' + str(last['version']) + ')' if last else '없음'} · "
             f"저장소 {project.size() / 1e6:.1f} MB",
             "마지막 버전 이후: " + ("바뀐 게 없어요" if not changes else "\n" + compare.describe(changes, 15))]
    return {"project": str(project.root), "version": latest["version"], "changed": bool(changes),
            "released": last["revision"] if last else None, "text": "\n".join(lines + notes)}


def log(project, limit=10):
    numbers = project.numbers()
    names = {}
    for name, entry in project.releases().items():
        names.setdefault(entry["version"], []).append(f"Rev {name}")
    lines = []
    for number in list(reversed(numbers))[:max(1, int(limit))]:
        m = project.load(number)
        mark = f" [{', '.join(names[number])}]" if number in names else ""
        label = f" ({m['label']})" if m.get("label") else ""
        lines.append(f"v{number}{label}{mark} {m['created'][:16].replace('T', ' ')} {m['message']}"
                     + (f"\n    {'; '.join(m['summary'])}" if m.get("summary") else ""))
    if len(numbers) > len(lines):
        lines.append(f"… 이전 {len(numbers) - len(lines)}개 (전체: {project.dir / 'HISTORY.md'})")
    return {"text": "\n".join(lines) or "저장된 버전이 없어요.", "versions": len(numbers)}


def _read_stored(project, sw, entries, deadline):
    """Capture stored part files that were never open during a save, by opening a hidden read-only copy."""
    from ..com import byref_int, call, val
    from .capture import capture
    done = 0
    for rel, entry in entries:
        if not rel.lower().endswith(".sldprt") or project.capture(entry["sha256"]) or time.monotonic() > deadline:
            continue
        folder = tempfile.mkdtemp(prefix="swrev_", dir=state_dir("tmp"))
        doc = None
        try:                                                   # a name of its own: SolidWorks keeps one file per name open
            path = project.write_file(entry["sha256"], Path(folder) / f"{Path(rel).stem}_{entry['sha256'][:8]}.SLDPRT")
            call(sw, "DocumentVisible", False, 1)
            doc = call(sw, "OpenDoc6", str(path), 1, 3, "", byref_int(), byref_int())            # silent + read only
            if doc is not None:
                taken = capture(doc, deadline)
                if not taken.get("partial"):
                    project.add_capture(entry["sha256"], taken)
                    done += 1
        finally:
            call(sw, "DocumentVisible", True, 1)
            if doc is not None:
                call(sw, "CloseDoc", val(doc, "GetTitle"))
            shutil.rmtree(folder, ignore_errors=True)
    return done


def diff(project, sw=None, before="latest", after=CURRENT, file=None, deep=False, seconds=40.0):
    old = project.load(before)
    extra = {}
    if str(after).lower() == CURRENT:
        files, extra, _ = _current(project, sw, old["files"], time.monotonic() + seconds, store=False)
        name_b = "지금"
    else:
        new = project.load(after)
        files, name_b = new["files"], f"v{new['version']}"
    pick = lambda m: {k: v for k, v in m.items() if not file or fnmatchcase(k.lower(), f"*{str(file).lower()}*")}
    a, b = pick(old["files"]), pick(files)
    if deep and sw is not None:
        changed = [rel for rel in a if rel in b and a[rel]["sha256"] != b[rel]["sha256"]]
        _read_stored(project, sw, [(rel, side[rel]) for rel in changed for side in (a, b) if side[rel].get("size")],
                     time.monotonic() + seconds)
    changes = compare.compare_files(a, b, _lookup(project, extra), project.config.get("interfaces"))
    images = []
    for entry in changes:                                      # one picture pair, for the first file that has both
        if entry["state"] == "changed":
            pair = [project.preview(m[entry["file"]]["sha256"]) for m in (a, b)]
            if all(pair):
                images = [_side_by_side(pair, (f"v{old['version']}", name_b.replace("지금", "current")))]
                break
    return {"from": old["version"], "to": name_b, "files": changes, "interface_change": compare.interface_changed(changes),
            "text": f"v{old['version']} → {name_b}\n{compare.describe(changes)}", "images": [i for i in images if i]}


def _side_by_side(pair, labels):
    try:
        import io
        from PIL import Image, ImageDraw
        tiles = [Image.open(io.BytesIO(png)).convert("RGB") for png in pair]
        height = max(t.height for t in tiles)
        sheet = Image.new("RGB", (sum(t.width for t in tiles) + 8, height + 18), "white")
        x, draw = 0, ImageDraw.Draw(sheet)
        for tile, label in zip(tiles, labels):
            sheet.paste(tile, (x, 18))
            draw.text((x + 6, 3), label, fill=(60, 60, 60))
            x += tile.width + 8
        out = io.BytesIO()
        sheet.save(out, "PNG")
        return out.getvalue()
    except Exception:
        return None


def restore(project, sw=None, version="latest", mode="copy", file=None, items=None, into=None, agent=""):
    """copy: write the version into a new folder. values: put its dimensions and suppression states back into the
    open document. replace: make its files the current ones (the present state is stored first)."""
    manifest = project.load(version)
    if mode == "copy":
        return _restore_copy(project, sw, manifest, file, into)
    if mode == "values":
        return _restore_values(project, sw, manifest, file, items, agent)
    if mode == "replace":
        return _restore_replace(project, sw, manifest, file, agent)
    raise RevisionError("mode must be copy, values, replace or feature")


def roll_to(sw, feature):
    """Move the rollback bar of the active document to just after a feature ('end' for the full model)."""
    if sw is None:
        raise RevisionError("mode 'feature' needs SolidWorks with the document open")
    from ..com import call, const, feature as find, val
    doc = val(sw, "ActiveDoc")
    if doc is None:
        raise RevisionError("no active document")
    if str(feature or "").strip().lower() == "end":
        call(doc.FeatureManager, "EditRollback", const(sw, "swMoveRollbackBarToEnd", 1), "")
        return {"text": "모든 피처를 다시 켰어요 (롤백 막대를 끝으로)."}
    target = find(doc, str(feature or ""))
    if target is None:
        raise RevisionError(f"there is no feature '{feature}' in {val(doc, 'GetTitle')}")
    ok = call(doc.FeatureManager, "EditRollback", const(sw, "swMoveRollbackBarToAfterFeature", 4), target.Name)
    if not ok:
        raise RevisionError(f"SolidWorks did not roll back to '{feature}'")
    return {"text": f"'{feature}'까지만 보이게 되돌렸어요. 뒤의 피처는 지워지지 않았고, items='end'로 다시 켤 수 있어요."}


def _wanted(manifest, file):
    if not file:
        return None
    hits = {rel for rel in manifest["files"] if fnmatchcase(rel.lower(), f"*{str(file).lower()}*")}
    if not hits:
        raise RevisionError(f"v{manifest['version']} has no file matching '{file}'")
    return hits


def _restore_copy(project, sw, manifest, file, into):
    number = manifest["version"]
    if into:
        target = Path(into).expanduser()
    else:
        base = project.root / "_restored" / f"v{number}"
        target = next(p for p in (base, *(base.with_name(f"v{number}-{i}") for i in range(2, 1000))) if not p.exists())
    written = project.write_out(manifest, target, _wanted(manifest, file))
    linked = relink(sw, project.root, written)
    text = f"v{number}의 파일 {len(written)}개를 {target}에 꺼냈어요. 지금 작업 중인 파일은 그대로예요."
    return {"folder": str(target), "files": sorted(written), "relinked": linked, "text": text + _link_note(sw, written, linked)}


def _restore_replace(project, sw, manifest, file, agent):
    number, wanted = manifest["version"], _wanted(manifest, file)
    entries = {rel: e for rel, e in manifest["files"].items() if not wanted or rel in wanted}
    opened = sorted(rel for rel in _open_documents(project, sw) if rel in entries)
    if opened:
        raise RevisionError(f"close these documents first, SolidWorks has them open: {', '.join(opened)}")
    kept = save(project, sw, f"v{number}으로 되돌리기 전 상태", agent, kind="auto")
    current = project.load()["files"]
    changed = [rel for rel, e in entries.items() if current.get(rel, {}).get("sha256") != e["sha256"]]
    for rel in changed:
        target = project.root / rel
        temp = target.with_name(target.name + ".swrev")
        if temp.exists():
            temp.unlink()
        project.write_file(entries[rel]["sha256"], temp)
        replace_file(temp, target)
    out = save(project, sw, f"v{number}으로 되돌림", agent, kind="restore", restored_from=number)
    extra = sorted(set(current) - set(manifest["files"])) if not wanted else []
    note = f"\nv{number}에 없던 파일은 남겨 뒀어요: {', '.join(extra)}" if extra else ""
    return {"version": out["version"], "files": changed,
            "text": f"파일 {len(changed)}개를 v{number} 상태로 되돌리고 v{out['version']}로 저장했어요. "
                    f"되돌리기 전 상태는 v{kept['version']}에 있어요.{note}"}


def _restore_values(project, sw, manifest, file, items, agent):
    if sw is None:
        raise RevisionError("mode 'values' needs SolidWorks with the document open")
    from ..com import call, put, strings, val
    from ..verification import feature_errors
    from .capture import capture, walk
    doc = val(sw, "ActiveDoc")
    rel = project.relative(_path_of(doc)) if _path_of(doc) else None
    if rel is None:
        raise RevisionError("the active document is not part of this project")
    if file and not fnmatchcase(rel.lower(), f"*{str(file).lower()}*"):
        raise RevisionError(f"the active document is {rel}, not '{file}'; activate the right one first")
    entry = manifest["files"].get(rel)
    wanted = project.capture(entry["sha256"]) if entry else None
    if wanted is None:
        raise RevisionError(f"v{manifest['version']} has no feature record of {rel}; use mode 'copy'")
    save(project, sw, f"v{manifest['version']} 값으로 되돌리기 전 상태", agent, kind="auto")
    present = capture(doc)
    changes = compare.compare_captures(present, wanted, project.config.get("interfaces"))
    patterns = [items] if isinstance(items, str) else list(items or ())
    chosen = [c for c in changes if not patterns or any(
        fnmatchcase(c["name"], p) or fnmatchcase(c["name"].split("@", 1)[0], p) for p in patterns)]
    done, skipped = [], []
    # Global variables and equations first: they decide the dimensions that hang on them.
    manager, driven = val(doc, "GetEquationMgr"), compare.equations(present)
    index = {name: i for i, name in enumerate(driven)}
    for change in (c for c in chosen if c["kind"] == "equation"):
        if change["from"] is None or change["to"] is None:
            skipped.append(change["text"] + " (수식을 새로 만들거나 지우지는 않음)")
            continue
        put(manager, "Equation", index[change["name"]], f'"{change["name"]}" = {change["to"]}')
        done.append(change["text"])
    val(doc, "EditRebuild3")
    feats = {feat.Name: feat for feat, _ in walk(doc)}
    active = doc.ConfigurationManager.ActiveConfiguration.Name
    checks = []
    for change in chosen:
        if change["kind"] == "dimension":
            param = call(doc, "Parameter", change["name"])
            if param is None:
                skipped.append(change["text"] + " (치수를 찾지 못함)")
                continue
            scale = {"mm": 0.001, "°": 3.141592653589793 / 180.0}.get(change["unit"], 1.0)
            target = float(change["to"]) * scale
            if abs(float(param.SystemValue) - target) > 1e-9 and change["name"] not in driven:
                param.SystemValue = target
            checks.append((change, param, target))
        elif change["kind"] == "suppression" and change["name"] in feats:
            state = 0 if change["to"] else 1                             # suppress / unsuppress
            ok = bool(call(feats[change["name"]], "SetSuppression2", state, 3, strings([active])))
            (done if ok else skipped).append(change["text"] + ("" if ok else " (바꾸지 못함)"))
        elif change["kind"] in ("feature added", "feature removed"):
            verb = "지금은 없는 피처라 파일을 꺼내서 옮겨야 함" if change["kind"] == "feature added" else "그때 없던 피처라 남겨 둠"
            skipped.append(f"{change['name']} ({verb})")
    val(doc, "EditRebuild3")
    for change, param, target in checks:                                 # what counts is the value after the rebuild
        if abs(float(param.SystemValue) - target) < 1e-9:
            done.append(change["text"])
        else:
            rule = driven.get(change["name"])
            skipped.append(change["text"] + (f" (수식 {rule}이 정하는 치수: items에 그 변수를 넣기)" if rule else " (설계 테이블 등이 정하는 치수)"))
    errors = feature_errors(doc)
    lines = [f"{rel}: v{manifest['version']} 값으로 {len(done)}건 되돌림 (문서는 아직 저장 안 함)"]
    lines += [f"  {t}" for t in done] + ([f"되돌리지 못한 것 {len(skipped)}건"] + [f"  {t}" for t in skipped] if skipped else [])
    lines.append("리빌드 오류 없음" if not errors else f"리빌드 오류 {len(errors)}건: {', '.join(e['feature'] for e in errors[:5])}")
    return {"restored": done, "skipped": skipped, "errors": errors, "text": "\n".join(lines)}


def release(project, sw=None, version="latest", approval="", approved_by="", note="", revision=None):
    """Stamp a version as a released revision: read-only copy in releases/, with the approval on record."""
    approval, approved_by = str(approval or "").strip(), str(approved_by or "").strip()
    if not approval or not approved_by:
        raise RevisionError("a release needs the user's own approval: pass approved_by (name) and approval (their words)")
    manifest, releases = project.load(version), project.releases()
    held = [name for name, e in releases.items() if e["version"] == manifest["version"]]
    if held:
        raise RevisionError(f"v{manifest['version']} is already released as Rev {held[0]}")
    previous = list(releases.values())[-1] if releases else None
    changes, interface = [], False
    if previous:
        changes = compare.compare_files(project.load(previous["version"])["files"], manifest["files"], project.capture,
                                        project.config.get("interfaces"))
        interface = compare.interface_changed(changes)
    upcoming = next_release(releases, interface) if releases else project.first_release()
    name = str(revision).strip() if revision else upcoming
    if name.lower() in {n.lower() for n in releases}:
        raise RevisionError(f"Rev {name} exists already and cannot be changed; the next one is {upcoming}")
    if not re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z._-]{0,19}", name):
        raise RevisionError("a revision name has up to 20 letters, digits, dots or dashes, e.g. A or v0.0.4")
    folder = project.root / "releases" / f"{project.config['name']}_Rev{name}"
    written = project.write_out(manifest, folder)
    linked = relink(sw, project.root, written)
    text = [f"# {project.config['name']} Rev {name}", "", f"- 버전: v{manifest['version']} ({manifest['message']})",
            f"- 확정: {approved_by}, {now()[:16].replace('T', ' ')}", f"- 승인 내용: {approval}"]
    if note:
        text.append(f"- 메모: {note}")
    if previous:
        text += ["", f"## Rev {previous['revision']}에서 바뀐 것", "", compare.describe(changes, 200)]
    if interface:
        text += ["", "장착·체결 치수가 바뀌어 이전 리비전과 바꿔 끼울 수 없을 수 있어요. 그렇다면 새 품번으로 나누세요."]
    (folder / "RELEASE.md").write_text("\n".join(text) + "\n", encoding="utf-8")
    for path in folder.rglob("*"):
        if path.is_file():
            os.chmod(path, 0o444)
    project.add_release({"revision": name, "version": manifest["version"], "approved_by": approved_by, "approval": approval,
                         "note": note, "created": now(), "folder": folder.relative_to(project.root).as_posix(),
                         "interface_change": interface})
    summary = f"v{manifest['version']}을 Rev {name}로 확정했어요 (승인: {approved_by}). 읽기 전용 사본: {folder}"
    if interface:
        summary += "\n이전 리비전에서 장착·체결 치수가 바뀌었어요. 호환이 안 되면 새 품번을 쓰세요."
    return {"revision": name, "version": manifest["version"], "folder": str(folder), "interface_change": interface,
            "relinked": linked, "text": summary + _link_note(sw, written, linked)}


# ----------------------------------------------------------------------------------------
# references between files, and automatic checkpoints
# ----------------------------------------------------------------------------------------
def _counterpart(dependency, written):
    """The written file that stands for a stored reference: same relative path if possible, else a unique name."""
    path = str(dependency).replace("\\", "/").lower()
    by_tail = [rel for rel in written if path.endswith("/" + rel.lower())]
    if by_tail:
        return written[max(by_tail, key=len)]
    same_name = [rel for rel in written if rel.rsplit("/", 1)[-1].lower() == path.rsplit("/", 1)[-1]]
    return written[same_name[0]] if len(same_name) == 1 else None


def relink(sw, root, written):
    """Point copied assemblies and drawings at the copied parts instead of the originals.
    Returns the number of references changed, or None when SolidWorks was not available."""
    if sw is None:
        return None
    from ..com import call
    count = 0
    for rel, path in written.items():
        if path.suffix.lower() not in (".sldasm", ".slddrw"):
            continue
        try:
            found = list(call(sw, "GetDocumentDependencies2", str(path), False, True, False) or ())
        except Exception:
            continue
        for dependency in found[1::2]:                                   # name, path, name, path, ...
            target = _counterpart(dependency, written)
            if target is not None and str(target).lower() != str(dependency).lower():
                count += bool(call(sw, "ReplaceReferencedDocument", str(path), str(dependency), str(target)))
    return count


def _link_note(sw, written, linked):
    needs = any(p.suffix.lower() in (".sldasm", ".slddrw") for p in written.values())
    if needs and linked is None:
        return "\n어셈블리·도면의 참조는 아직 원본 파일을 가리켜요. SolidWorks가 켜져 있을 때 꺼내면 자동으로 바꿔요."
    return ""


def checkpoint(sw, doc, agent="", interval=CHECKPOINT_INTERVAL):
    """Store the state before an agent changes a tracked document; at most once per interval and file.
    Returns the version number, or None when nothing was stored. Never raises."""
    try:
        path = _path_of(doc)
        if not path or time.monotonic() - _LAST_CHECK.get(path.lower(), -1e9) < interval:
            return None
        project = Project.find(Path(path).parent)
        if project is None or not project.numbers():
            return None
        _LAST_CHECK[path.lower()] = time.monotonic()
        out = save(project, sw, f"작업 전 상태 ({Path(path).name})", agent, kind="auto", seconds=15)
        return out["version"] if out["changed"] else None
    except Exception:
        return None


def run(action, sw=None, agent="", **args):
    """Dispatcher of the MCP tool."""
    if action not in ACTIONS:
        raise RevisionError(f"action must be one of {', '.join(ACTIONS)}")
    if action == "init":
        return init(args.get("project_dir"), sw, args.get("name"), args.get("interfaces") or (), agent)
    if action == "restore" and args.get("mode") == "feature":            # works on any open document
        return roll_to(sw, args["items"][0] if isinstance(args.get("items"), list) and args["items"] else args.get("items"))
    project = _project(args.get("project_dir"), sw)
    if action == "status":
        return status(project, sw)
    if action == "save":
        return save(project, sw, args.get("message"), agent, args.get("label"))
    if action == "log":
        return log(project, args.get("limit") or 10)
    if action == "diff":
        return diff(project, sw, args.get("version") or "latest", args.get("to") or CURRENT, args.get("file"), bool(args.get("deep")))
    if action == "restore":
        if args.get("version") is None:
            raise RevisionError("give version (see action 'log')")
        return restore(project, sw, args["version"], args.get("mode") or "copy", args.get("file"), args.get("items"),
                       args.get("into"), agent)
    return release(project, sw, args.get("version") or "latest", args.get("approval"), args.get("approved_by"),
                   args.get("note") or "", args.get("name"))
