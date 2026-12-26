"""Version store of one CAD project, kept in <project>/.cadrev.

    objects/ab/<sha256>       file bytes, stored once however many versions use them
    versions/v0001.json       one immutable manifest per version: files, why, who, what changed
    captures/<sha256>.json    feature tree and dimensions of that exact file (see capture.py)
    previews/<sha256>.png     small picture of that exact file
    releases/A.json           a released revision: a name on one version, with the approval
    HISTORY.md                readable log, rewritten on every change

Versions are cheap and automatic; a revision is a deliberate stamp on one of them. That is how PDM
systems separate the two. Plain files only (no database), so the folder can live in a synced drive.
Pure Python, no COM.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import uuid
from datetime import datetime
from pathlib import Path

from ..state import replace_file

FOLDER = ".cadrev"
SCHEMA = 1
TRACKED = (".sldprt", ".sldasm", ".slddrw", ".step", ".stp", ".x_t", ".dxf", ".dwg", ".pdf", ".predesign.json")
SKIP_FOLDERS = {FOLDER, "_archive", "_restored", "releases", ".git"}
# ASME Y14.35 leaves these letters out because they read as digits or other letters.
_SKIPPED_LETTERS = set("IOQSXZ")
LETTERS = [c for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if c not in _SKIPPED_LETTERS]


class RevisionError(ValueError):
    """A request the store cannot carry out; the message says what to do instead."""


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _write_atomic(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f"{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    temp.write_bytes(data)
    replace_file(temp, path)


def _dump(value):
    return (json.dumps(value, ensure_ascii=False, indent=1, sort_keys=False) + "\n").encode("utf-8")


def tracked(name):
    lower = name.lower()
    return not name.startswith("~$") and lower.endswith(TRACKED)


_NUMBERED = re.compile(r"(v?)(\d+)\.(\d+)\.(\d+)", re.I)
# Dimensions that other parts depend on, by the names the pre-design builder and most drawings use.
DEFAULT_INTERFACES = ("pitch*", "pcd*", "*@bolt*", "*@mount*", "*@seat*", "*@bore*")


def next_release(used, interface_change=False):
    """Name after the newest release: A, B, ... (without I O Q S X Z), or v0.0.4 style when that is in use.

    With numbered names a changed mounting dimension raises the middle number, any other change the last one.
    """
    used = list(used)
    match = _NUMBERED.fullmatch(used[-1]) if used else None
    if match:
        prefix, (major, minor, patch) = match.group(1), map(int, match.groups()[1:])
        while True:
            major, minor, patch = (major, minor + 1, 0) if interface_change else (major, minor, patch + 1)
            name = f"{prefix}{major}.{minor}.{patch}"
            if name not in used:
                return name
    names = list(LETTERS) + [a + b for a in LETTERS for b in LETTERS]
    return next(name for name in names if name not in used)


class Project:
    def __init__(self, root):
        self.root = Path(root).expanduser().resolve()
        self.dir = self.root / FOLDER
        if not (self.dir / "config.json").is_file():
            raise RevisionError(f"{self.root} is not under version control yet; run action 'init' with project_dir")
        self.config = json.loads((self.dir / "config.json").read_text(encoding="utf-8"))
        if self.config.get("schema") != SCHEMA:
            raise RevisionError("this .cadrev folder was written by another release of the tool; update the tool first")

    # --- project -------------------------------------------------------------------------------------
    @classmethod
    def init(cls, root, name=None, interfaces=()):
        root = Path(root).expanduser().resolve()
        if not root.is_dir():
            raise RevisionError(f"folder not found: {root}")
        if root.parent == root or root == Path.home().resolve():
            raise RevisionError("choose the folder of one CAD project, not a drive or the home folder")
        above = cls.find(root.parent)
        if above is not None:
            raise RevisionError(f"{above.root} already tracks this folder")
        config = root / FOLDER / "config.json"
        if not config.is_file():
            _write_atomic(config, _dump({"schema": SCHEMA, "name": name or root.name, "created": now(),
                                         "interfaces": list(interfaces or DEFAULT_INTERFACES)}))
        return cls(root)

    @classmethod
    def find(cls, path):
        """The project that contains a file or folder, or None."""
        path = Path(path).expanduser().resolve()
        for folder in (path, *path.parents):
            if (folder / FOLDER / "config.json").is_file():
                return cls(folder)
        return None

    def set_interfaces(self, patterns):
        self.config["interfaces"] = list(patterns)
        _write_atomic(self.dir / "config.json", _dump(self.config))

    def relative(self, path):
        """Forward-slash path inside the project, or None when the file is outside it."""
        try:
            return Path(path).resolve().relative_to(self.root).as_posix()
        except ValueError:
            return None

    # --- files -----------------------------------------------------------------------------------------
    def scan(self):
        """{relative path: {sha256, size}} of the tracked files on disk. Unchanged files are not re-read."""
        index_path = self.dir / "index.json"
        try:
            index = json.loads(index_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            index = {}
        found, fresh = {}, {}
        for folder, names, files in os.walk(self.root):
            names[:] = sorted(n for n in names if n not in SKIP_FOLDERS)
            for name in sorted(files):
                if not tracked(name):
                    continue
                path = Path(folder, name)
                info = path.stat()
                rel = path.relative_to(self.root).as_posix()
                known = index.get(rel)
                sha = known[2] if known and known[:2] == [info.st_size, info.st_mtime_ns] else sha256_file(path)
                fresh[rel] = [info.st_size, info.st_mtime_ns, sha]
                found[rel] = {"sha256": sha, "size": info.st_size}
        if fresh != index:
            _write_atomic(index_path, _dump(fresh))
        return found

    def _object(self, sha):
        return self.dir / "objects" / sha[:2] / sha

    def put(self, path):
        """Store a file's bytes and return {sha256, size}."""
        sha, size = sha256_file(path), os.path.getsize(path)
        target = self._object(sha)
        if not target.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            temp = target.with_name(f"{sha}.{uuid.uuid4().hex[:8]}.tmp")
            shutil.copyfile(path, temp)
            if sha256_file(temp) != sha:                       # the file changed while it was being copied
                temp.unlink()
                raise RevisionError(f"{path} changed while it was being stored; try again")
            replace_file(temp, target)
        return {"sha256": sha, "size": size}

    def write_file(self, sha, target):
        """Write a stored file back, checking the bytes; an existing file is never overwritten."""
        source, target = self._object(sha), Path(target)
        if not source.is_file():
            raise RevisionError(f"stored bytes are missing for {target.name}")
        if target.exists():
            raise RevisionError(f"{target} already exists; choose another folder")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        if sha256_file(target) != sha:
            target.unlink()
            raise RevisionError(f"stored bytes of {target.name} are damaged")
        return target

    # --- captures and previews (keyed by file content, so every version that has the file shares them) ----
    def capture(self, sha):
        try:
            return json.loads((self.dir / "captures" / f"{sha}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def add_capture(self, sha, capture):
        _write_atomic(self.dir / "captures" / f"{sha}.json", _dump(capture))

    def preview(self, sha):
        path = self.dir / "previews" / f"{sha}.png"
        return path.read_bytes() if path.is_file() else None

    def add_preview(self, sha, png):
        _write_atomic(self.dir / "previews" / f"{sha}.png", png)

    # --- versions --------------------------------------------------------------------------------------
    def numbers(self):
        folder = self.dir / "versions"
        found = (re.fullmatch(r"v(\d{4,})\.json", p.name) for p in folder.glob("v*.json")) if folder.is_dir() else ()
        return sorted(int(m.group(1)) for m in found if m)

    def load(self, ref="latest"):
        """Manifest of a version: 3, 'v3', 'latest', a label such as 'v0.0.3', or a release 'A' / 'Rev A'."""
        numbers = self.numbers()
        if not numbers:
            raise RevisionError("no version saved yet; run action 'save'")
        text = str(ref).strip()
        if text.lower() == "latest":
            return self._read(numbers[-1])
        match = re.fullmatch(r"v?(\d+)", text, re.I)
        if match and int(match.group(1)) in numbers:
            return self._read(int(match.group(1)))
        wanted = re.sub(r"^rev\.?\s*", "", text, flags=re.I).lower()
        released = next((e for name, e in self.releases().items() if name.lower() == wanted), None)
        if released:
            return self._read(released["version"])
        for number in reversed(numbers):
            manifest = self._read(number)
            if manifest.get("label") == text:
                return manifest
        raise RevisionError(f"version '{ref}' not found; saved: v{numbers[0]} to v{numbers[-1]}")

    def _read(self, number):
        return json.loads((self.dir / "versions" / f"v{number:04d}.json").read_text(encoding="utf-8"))

    def commit(self, files, message, author="", kind="save", label=None, summary=(), interface_change=False,
               restored_from=None):
        """Write the next version. files: {relative path: {sha256, size, ...}} whose bytes are already stored."""
        for rel, entry in files.items():
            if not self._object(entry["sha256"]).is_file():
                raise RevisionError(f"bytes of {rel} were not stored")
        folder = self.dir / "versions"
        folder.mkdir(parents=True, exist_ok=True)
        while True:
            numbers = self.numbers()
            number = numbers[-1] + 1 if numbers else 1
            manifest = {"schema": SCHEMA, "version": number, "parent": numbers[-1] if numbers else None, "kind": kind,
                        "created": now(), "author": author, "message": message, "label": label,
                        "summary": list(summary), "interface_change": bool(interface_change),
                        "files": dict(sorted(files.items()))}
            if restored_from is not None:
                manifest["restored_from"] = restored_from
            try:                                                # two writers cannot claim the same number
                with open(folder / f"v{number:04d}.json", "xb") as stream:
                    stream.write(_dump(manifest))
                break
            except FileExistsError:
                continue
        self.write_history()
        return manifest

    # --- releases --------------------------------------------------------------------------------------
    def releases(self):
        folder = self.dir / "releases"
        out = {}
        for path in sorted(folder.glob("*.json")) if folder.is_dir() else ():
            entry = json.loads(path.read_text(encoding="utf-8"))
            out[entry["revision"]] = entry
        return dict(sorted(out.items(), key=lambda item: (item[1]["created"], len(item[0]), item[0])))       # oldest first

    def first_release(self):
        """Name of the first release: the highest v0.0.3 style folder name in use, else A."""
        names = [self.root.name] + [p.name for p in self.root.iterdir() if p.is_dir()]
        numbered = [m for m in map(_NUMBERED.fullmatch, names) if m]
        return max(numbered, key=lambda m: tuple(map(int, m.groups()[1:]))).group(0) if numbered else LETTERS[0]

    def size(self):
        """Bytes used by the stored files."""
        folder = self.dir / "objects"
        return sum(p.stat().st_size for p in folder.glob("*/*")) if folder.is_dir() else 0

    def add_release(self, entry):
        path = self.dir / "releases" / f"{entry['revision']}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "xb") as stream:
            stream.write(_dump(entry))
        self.write_history()

    # --- output ----------------------------------------------------------------------------------------
    def write_out(self, manifest, target, only=None, read_only=False):
        """Write the files of a version into a new folder with the same sub-folders; returns {rel: path}."""
        target = Path(target)
        if target.exists() and any(target.iterdir()):
            raise RevisionError(f"{target} is not empty; choose another folder")
        written = {}
        for rel, entry in manifest["files"].items():
            if only and rel not in only:
                continue
            path = self.write_file(entry["sha256"], target / rel)
            written[rel] = path
        if read_only:
            for path in written.values():
                os.chmod(path, stat.S_IREAD | stat.S_IRGRP | stat.S_IROTH)
        return written

    def write_history(self):
        """HISTORY.md: newest first, one line per version, with the releases marked."""
        releases = {}
        for name, entry in self.releases().items():
            releases.setdefault(entry["version"], []).append(f"**Rev {name}**")
        lines = [f"# {self.config.get('name')} 버전 기록", "",
                 "자동으로 만든 파일이에요. 버전은 저장할 때마다, 리비전(Rev)은 사람이 확정할 때만 생겨요.", "",
                 "| 버전 | 날짜 | 이유 | 바뀐 것 | 확정 |", "|---|---|---|---|---|"]
        for number in reversed(self.numbers()):
            m = self._read(number)
            cell = lambda text: str(text).replace("|", "\\|").replace("\n", " ")
            changed = "; ".join(m.get("summary") or []) or ("처음 저장" if m["parent"] is None else "-")
            label = f" ({m['label']})" if m.get("label") else ""
            auto = " 자동" if m["kind"] == "auto" else ""
            lines.append(f"| v{number}{cell(label)}{auto} | {m['created'][:16].replace('T', ' ')} | {cell(m['message'])} | "
                         f"{cell(changed)}{' ⚠ 장착·체결 치수 변경' if m.get('interface_change') else ''} | "
                         f"{' '.join(releases.get(number, []))} |")
        _write_atomic(self.dir / "HISTORY.md", ("\n".join(lines) + "\n").encode("utf-8"))
