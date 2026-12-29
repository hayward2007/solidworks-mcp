"""Small parts that use every operation of the pre-design spec. Unit tests build them on a stand-in,
native_check.py on SolidWorks itself."""
import json
from pathlib import Path

EXAMPLE = json.loads(Path(__file__).with_name("example.json").read_text(encoding="utf-8"))
PARTS = {
    "example": EXAMPLE,
    "outline and slots": {"name": "a", "params": {"L": 100, "T": 5}, "features": [
        {"id": "base", "op": "extrude", "sketch": [{"poly": [[0, 0], ["L", 0], ["L", 20], [60, 20], [60, 50], [0, 50]]}], "depth": "T"},
        {"id": "s1", "op": "cut", "on": "base.top", "sketch": [{"slot": [20, 5], "at": [30, 10]}], "depth": "through"},
        {"id": "s2", "op": "cut", "on": "base.top", "sketch": [{"slot": [10, 6], "at": [20, 35], "angle": 90}], "depth": 2},
        {"id": "rib", "op": "extrude", "on": "base.top", "sketch": [{"rect": [5, 10], "at": [45, 40]}], "depth": 10}]},
    "side planes": {"name": "b", "features": [
        {"id": "block", "op": "extrude", "on": "XZ", "sketch": [{"rect": [60, 40], "at": [10, 20]}], "depth": 30, "dir": "mid"},
        {"id": "h1", "op": "hole", "on": "YZ@40", "d": 10, "at": [[0, 10], [5, 30]], "depth": 15, "dir": "-"},
        {"id": "h2", "op": "cut", "on": "block.top", "sketch": [{"slot": [20, 10], "at": [10, 20]}], "depth": 5},
        {"id": "h3", "op": "cut", "on": "block.bottom", "sketch": [{"circle": 10, "at": [-5, 15]}], "depth": 5}]},
    "bolt circles": {"name": "c", "params": {"n": {"v": 6, "kind": "count"}, "PCD": 50}, "features": [
        {"id": "disc", "op": "extrude", "sketch": [{"circle": 80}, {"circle": 20}], "depth": 10},
        {"id": "p6", "op": "hole", "on": "disc.top", "clear": "M4", "polar": ["n", "PCD", 0]},
        {"id": "p3", "op": "hole", "on": "disc.top", "tap": "M4", "polar": [3, 65, 15], "depth": 5},
        {"id": "p4", "op": "hole", "on": "disc.top", "d": 3, "polar": [4, 35, 45], "depth": 5},
        {"id": "p2", "op": "hole", "on": "disc.top", "d": 2.5, "polar": [2, 70, 90], "depth": 5}]},
    "patterns": {"name": "d", "params": {"P": 20}, "features": [
        {"id": "bar", "op": "extrude", "sketch": [{"rect": [120, 40]}], "depth": 10},
        {"id": "hole", "op": "hole", "on": "bar.top", "clear": "M5", "at": [-40, 10], "cbore": True},
        {"id": "row", "op": "linear", "of": "hole", "count": 5, "pitch": "P", "dir": "X"},
        {"id": "other", "op": "mirror", "of": "hole", "plane": "XZ"},
        {"id": "boss", "op": "extrude", "on": "bar.top", "sketch": [{"circle": 10, "at": [0, -10]}], "depth": 5},
        {"id": "bosses", "op": "polar", "of": "boss", "count": 2, "axis": "Z"}]},
    "variables on both sides": {"name": "i", "params": {"P": 60, "H": 20, "T": 10, "A": {"v": 30, "kind": "angle"}}, "features": [
        {"id": "plate", "op": "extrude", "sketch": [{"rect": ["2*P", "4*H"]}], "depth": "T"},
        {"id": "left", "op": "cut", "on": "plate.top", "sketch": [{"circle": 10, "at": ["-P/2", "-H"]}], "depth": "through"},
        {"id": "pocket", "op": "cut", "on": "plate.top", "sketch": [{"rect": [10, "H/2"], "at": ["P/2", "0-H"]}], "depth": "T/2"},
        {"id": "corner", "op": "cut", "on": "plate.top", "sketch": [{"poly": [[0, 0], [0, "H/2"], ["P/6", 0]], "at": ["-P/2+5", "H"]}], "depth": 5},
        {"id": "pair", "op": "hole", "on": "plate.top", "d": 5, "polar": [2, "P/2", 45], "depth": 5},
        {"id": "three", "op": "hole", "on": "plate.top", "d": 2.5, "polar": [3, "P/3", "-A"], "depth": 5},
        {"id": "under", "op": "extrude", "on": "XY@-10", "sketch": [{"circle": "H"}], "depth": 10}]},
    "turned about Z": {"name": "e", "features": [
        {"id": "body", "op": "revolve", "axis": "Z", "profile": [[0, 0], [30, 0], [30, 10], [15, 10], [15, 40], [0, 40]]},
        {"id": "groove", "op": "revolve_cut", "axis": "Z", "profile": [[10, 20], [20, 20], [20, 25], [10, 25]]},
        {"id": "f", "op": "fillet", "r": 2, "edges": [{"circle": 60}, {"circle": 30, "on": "XY@40"}]}]},
    "half turned about X": {"name": "f", "features": [
        {"id": "body", "op": "revolve", "axis": "X", "profile": [[10, -20], [25, -20], [25, 20], [10, 20]], "angle": 180}]},
    "cone about Y": {"name": "g", "features": [{"id": "body", "op": "revolve", "axis": "Y", "profile": [[0, 0], [20, 0], [10, 30], [0, 30]]}]},
    "pinion on a shaft": {"name": "j", "params": {
        "b": 10, "tip": {"v": 22, "basis": "calc", "why": "d + 2 m"}, "j": {"v": 0.03, "basis": "calc", "why": "backlash of the output"}}, "features": [
        {"id": "shaft", "op": "extrude", "on": "XY@-10", "sketch": [{"circle": 15}], "depth": 10},
        {"id": "blank", "op": "extrude", "sketch": [{"circle": "tip"}], "depth": "b"},
        {"id": "teeth", "op": "teeth", "of": "blank", "module": 1, "z": 20, "backlash": "j"}]},
    "ring gear in a housing": {"name": "k", "params": {"tip": {"v": 38, "basis": "calc", "why": "d - 2 m"}}, "features": [
        {"id": "ring", "op": "extrude", "sketch": [{"circle": 60}], "depth": 20},
        {"id": "seat", "op": "cut", "on": "ring.top", "sketch": [{"circle": 45}], "depth": 5},
        {"id": "bore", "op": "cut", "on": "ring.bottom", "sketch": [{"circle": "tip"}], "depth": 15},
        {"id": "teeth", "op": "teeth", "of": "bore", "module": 1, "z": 40, "backlash": 0.05}]},
    "shelled box": {"name": "h", "features": [
        {"id": "box", "op": "extrude", "sketch": [{"rect": [80, 60]}], "depth": 30},
        {"id": "r", "op": "fillet", "r": 10, "edges": {"parallel": "Z", "of": "box"}},
        {"id": "wall", "op": "shell", "t": 2.5, "open": "box.top"}]},
}
