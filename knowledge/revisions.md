---
title: Versions and revisions of CAD files
tags: revision, 리비전, version, 버전, 버전 관리, PDM, 이력, history, compare, 비교, diff, restore, 되돌리기, 복원, rollback, 롤백, release, 확정, 배포, pack and go, interchangeability, 호환, 품번, part number, git, dropbox
authority: internal_guide
source: https://help.solidworks.com/2018/english/EnterprisePDM/FileExplorer/c_Versions_and_Revisions.htm
checked: 2026-12-26
applicability: Projects without a PDM system; with PDM, use its check-in and workflow instead
summary: How PDM shops and small teams keep versions, and how design_revision maps to that - save, compare, go back, release.
---

# Versions and revisions

## What teams do
- **With PDM**: every check-in makes a version that can be viewed, compared and restored. A revision (A, B, C) is a separate stamp that a workflow puts on one version when it is approved. Versions are many and cheap; revisions are few and deliberate.
- **Small teams without PDM**: revision in the file name, Pack and Go for every copy so that assemblies keep their references, old revisions in a separate folder. Copying in Explorer breaks references, and two files with one name cannot be open together. Sync drives can lock or damage open files.
- **Git with LFS**: commits work as checkpoints, but native CAD files cannot be merged, so one person edits a file at a time.
- **Interchangeability decides the number**: a change that still fits the old parts is a new revision; one that does not fit gets a new part number.

`design_revision` keeps the PDM idea without a server: a folder `.cadrev` in the project holds every version (each file stored once), what changed, and the releases.

## Use
| Step | Call | Notes |
|---|---|---|
| start | `init`, `project_dir`, optional `interfaces: ["pitch*", "pcd*"]` | one project folder; the first version is made at once |
| save | `save`, `message` = why | open parts give features and dimensions; unsaved work is stored through "save a copy", the user's file stays as it is |
| look | `status`, `log` | also `.cadrev/HISTORY.md` for people |
| compare | `diff`, `version`, `to` | default: last version against the present state; `deep: true` reads stored parts that were never open at a save |
| go back | `restore`, `version` | `copy` (default) into `_restored/`; `values` puts dimensions, variables and suppression back into the open part, `items: "pitch_*"` limits it; `replace` changes the files and stores the present state first |
| look at an earlier feature | `restore`, `mode: "feature"`, `items: "boss"` | moves the rollback bar; `items: "end"` undoes it |
| release | `release`, `approved_by`, `approval` | read-only copy in `releases/` with what changed since the last one |

- A script that changes a tracked part is preceded by an automatic version, at most one every 10 minutes.
- `release` needs the user's own words. Never write them for the user.
- Names of releases: A, B, C ... without I O Q S X Z, or v0.0.4 style when the project already uses it. There a changed mounting dimension raises the middle number, any other change the last one.
- A changed mounting dimension (`interfaces`) is marked. Then ask whether the old part still fits; if not, it needs a new part number.
- A feature that was deleted cannot be put back by values: restore a copy and take it from there.

## Sources
- SolidWorks PDM help, Versions and Revisions; GoEngineer, Understanding Version and Revisions in SOLIDWORKS PDM.
- GoEngineer, Non-PDM File Management Recommendations; Solid Solutions, The 6 Golden Rules of Managing Data in SOLIDWORKS.
- GrabCAD blog on part numbers and interchangeability; Anchorpoint, Git with SOLIDWORKS.
