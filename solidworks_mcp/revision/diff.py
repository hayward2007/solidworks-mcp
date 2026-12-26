"""Compare two versions feature by feature and dimension by dimension. Pure Python, no COM."""
from __future__ import annotations

import math
from fnmatch import fnmatchcase

UNITS = {"length": " mm", "angle": "°", "count": ""}
STATUS_KO = {"under": "덜 구속", "fully": "완전 구속", "over": "과구속", "unknown": "확인 안 됨"}


def _num(value):
    text = f"{float(value):.4f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def _dims(captured):
    return {d["name"]: d for f in captured.get("features", ()) for d in f.get("dims", ())}


def is_interface(name, patterns):
    """True when a dimension (w@base) matches a protected pattern such as 'pitch_*' or 'bore@*'."""
    base = name.split("@", 1)[0]
    return any(fnmatchcase(name, p) or fnmatchcase(base, p) for p in patterns or ())


def equations(captured):
    """{left side: right side} of the global variables and equations."""
    out = {}
    for text in captured.get("equations", ()):
        left, _, right = str(text).partition("=")
        out[left.strip().strip('"')] = right.strip()
    return out


def compare_captures(before, after, interfaces=()):
    """Changes between two captures of one file: list of {kind, name, from, to, text, interface?}."""
    changes = []

    def add(kind, name, old, new, text, **more):
        changes.append({"kind": kind, "name": name, "from": old, "to": new, "text": text, **more})

    old_dims, new_dims = _dims(before), _dims(after)
    for name, new in new_dims.items():
        old = old_dims.get(name)
        if old is None:
            continue
        if abs(old["value"] - new["value"]) > 1e-4 or old.get("kind") != new.get("kind"):
            unit = UNITS.get(new.get("kind"), "")
            add("dimension", name, old["value"], new["value"], f"{name} {_num(old['value'])} → {_num(new['value'])}{unit}",
                unit=unit.strip(), **({"interface": True} if is_interface(name, interfaces) else {}))

    old_feats = {f["name"]: f for f in before.get("features", ())}
    new_feats = {f["name"]: f for f in after.get("features", ())}
    for name, feat in new_feats.items():
        if name not in old_feats:
            add("feature added", name, None, feat["type"], f"+ {name}")
    for name, feat in old_feats.items():
        if name not in new_feats:
            hit = any(is_interface(d["name"], interfaces) for d in feat.get("dims", ()))
            add("feature removed", name, feat["type"], None, f"- {name}", **({"interface": True} if hit else {}))
    for name in (n for n in new_feats if n in old_feats):
        a, b = old_feats[name], new_feats[name]
        if bool(a.get("suppressed")) != bool(b.get("suppressed")):
            add("suppression", name, bool(a.get("suppressed")), bool(b.get("suppressed")),
                f"{name} {'억제됨' if b.get('suppressed') else '억제 해제'}")
        if a.get("sketch") != b.get("sketch") and a.get("sketch") and b.get("sketch"):
            add("sketch", name, a["sketch"], b["sketch"],
                f"{name} {STATUS_KO.get(a['sketch'], a['sketch'])} → {STATUS_KO.get(b['sketch'], b['sketch'])}")
        for dim in (d for d in a.get("dims", ()) if d["name"] not in new_dims):
            add("dimension removed", dim["name"], dim["value"], None, f"- 치수 {dim['name']} {_num(dim['value'])}")
        for dim in (d for d in b.get("dims", ()) if d["name"] not in old_dims):
            add("dimension added", dim["name"], None, dim["value"], f"+ 치수 {dim['name']} {_num(dim['value'])}")
    order_a = [n for n in old_feats if n in new_feats]
    order_b = [n for n in new_feats if n in old_feats]
    if order_a != order_b:
        add("order", "feature tree", None, None, "피처 순서 바뀜")

    for key, label in (("material", "재질"), ("configuration", "활성 구성")):
        if before.get(key) != after.get(key):
            add(key, key, before.get(key), after.get(key), f"{label} {before.get(key) or '없음'} → {after.get(key) or '없음'}")
    old, new = equations(before), equations(after)
    for name in [*new, *(n for n in old if n not in new)]:
        if old.get(name) != new.get(name):
            label = "수식" if "@" in name else "변수"
            add("equation", name, old.get(name), new.get(name), f"{label} {name}: {old.get(name) or '없음'} → {new.get(name) or '없음'}",
                **({"interface": True} if is_interface(name, interfaces) else {}))
    old, new = before.get("properties", {}), after.get("properties", {})
    for key in sorted(old.keys() | new.keys()):
        if old.get(key) != new.get(key):
            add("property", key, old.get(key), new.get(key), f"속성 {key}: {old.get(key) or '-'} → {new.get(key) or '-'}")
    _components(before.get("components", {}), after.get("components", {}), add)

    a, b = before.get("mass") or {}, after.get("mass") or {}
    for key, label, unit in (("mass_kg", "질량", "kg"), ("volume_mm3", "부피", "mm³")):
        if key in a and key in b and abs(a[key] - b[key]) > 1e-6 * max(abs(a[key]), 1e-9):
            share = f" ({100 * (b[key] - a[key]) / a[key]:+.1f}%)" if a[key] else ""
            add("mass", key, a[key], b[key], f"{label} {_num(a[key])} → {_num(b[key])} {unit}{share}")
            break                                            # mass already tells what the volume would
    if before.get("box_mm") and after.get("box_mm") and before["box_mm"] != after["box_mm"]:
        size = lambda box: " × ".join(_num(v) for v in box)
        add("box", "box_mm", before["box_mm"], after["box_mm"], f"외곽 {size(before['box_mm'])} → {size(after['box_mm'])} mm")
    return changes


def _components(old, new, add):
    for name in sorted(new.keys() - old.keys()):
        add("component added", name, None, new[name].get("file"), f"+ 부품 {name}")
    for name in sorted(old.keys() - new.keys()):
        add("component removed", name, old[name].get("file"), None, f"- 부품 {name}")
    for name in sorted(old.keys() & new.keys()):
        a, b = old[name], new[name]
        for key, label in (("file", "파일"), ("configuration", "구성")):
            if a.get(key) != b.get(key):
                add("component", name, a.get(key), b.get(key), f"부품 {name} {label} {a.get(key)} → {b.get(key)}")
        if bool(a.get("suppressed")) != bool(b.get("suppressed")):
            add("component", name, a.get("suppressed"), b.get("suppressed"),
                f"부품 {name} {'억제됨' if b.get('suppressed') else '억제 해제'}")
        p, q = a.get("pose"), b.get("pose")
        if p and q:
            shift = math.dist(p[9:12], q[9:12])
            turned = max(abs(x - y) for x, y in zip(p[:9], q[:9])) > 1e-4
            if shift > 0.01 or turned:
                add("component", name, p, q, f"부품 {name} 이동 {_num(round(shift, 2))} mm{' + 회전' if turned else ''}")


def compare_files(before, after, captures=None, interfaces=()):
    """Compare two {relative path: {sha256}} maps. captures(sha) returns the capture of a file, or None.

    Returns [{file, state: added|removed|changed, changes: [...], captured: bool}], unchanged files left out.
    """
    captures = captures or (lambda sha: None)
    out = []
    for rel in sorted(before.keys() | after.keys()):
        a, b = before.get(rel), after.get(rel)
        if a and b and a["sha256"] == b["sha256"]:
            continue
        entry = {"file": rel, "state": "changed" if a and b else "added" if b else "removed", "changes": [], "captured": False}
        if a and b:
            old, new = captures(a["sha256"]), captures(b["sha256"])
            if old and new:
                entry["changes"] = compare_captures(old, new, interfaces)
                entry["captured"] = True
        out.append(entry)
    return out


def interface_changed(files):
    return any(change.get("interface") for entry in files for change in entry["changes"])


_RANK = ("equation", "dimension", "feature added", "feature removed", "suppression", "component added", "component removed",
         "component", "material", "sketch", "mass", "box")


def summary(files, limit=6):
    """Short lines for the version log, the most telling changes first."""
    lines = []
    many = len(files) > 1
    for entry in files:
        name = entry["file"].rsplit("/", 1)[-1]
        if entry["state"] != "changed":
            lines.append((0, f"{'+' if entry['state'] == 'added' else '-'} {name}"))
        elif not entry["captured"]:
            lines.append((1, f"{name} 바뀜"))
        elif not entry["changes"]:
            lines.append((9, f"{name} 다시 저장(피처·치수 같음)"))
        else:
            for change in entry["changes"]:
                if change["kind"] in _RANK:
                    lines.append((_RANK.index(change["kind"]), (f"{name}: " if many else "") + change["text"]))
    lines.sort(key=lambda item: item[0])
    texts = [text for _, text in lines]
    return texts[:limit] + ([f"그 밖에 {len(texts) - limit}건"] if len(texts) > limit else [])


def describe(files, limit=40):
    """Full text of a comparison, one block per file."""
    if not files:
        return "바뀐 파일이 없어요."
    lines, left = [], limit
    for entry in files:
        head = {"added": "새 파일", "removed": "없어진 파일", "changed": "바뀐 파일"}[entry["state"]]
        lines.append(f"[{head}] {entry['file']}")
        if entry["state"] == "changed" and not entry["captured"]:
            lines.append("  피처 기록이 없어 파일이 다르다는 것만 알 수 있어요 (열어 둔 채 save 하거나 diff에 deep=true)")
        elif entry["state"] == "changed" and not entry["changes"]:
            lines.append("  피처·치수는 같아요 (다시 저장만 됨)")
        for change in entry["changes"][:max(left, 0)]:
            lines.append(f"  {change['text']}{'  ⚠ 장착·체결 치수' if change.get('interface') else ''}")
        hidden = len(entry["changes"]) - max(left, 0)
        if hidden > 0:
            lines.append(f"  … {hidden}건 더 있음")
        left -= len(entry["changes"])
    return "\n".join(lines)
