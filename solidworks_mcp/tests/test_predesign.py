"""Pre-design: spec, solid, picture, native build.  python -m unittest solidworks_mcp.tests.test_predesign

The native build runs on a stand-in (fake_solidworks.py) that computes real geometry and the real constraint
rank of every sketch. It does not replace a run on SolidWorks.
"""
import importlib.util
import json
import math
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from solidworks_mcp.tests import fake_solidworks as fake

fake.install_stubs()

from solidworks_mcp import sizes  # noqa: E402
from solidworks_mcp.predesign import spec  # noqa: E402
from solidworks_mcp.predesign.dims import find, named  # noqa: E402
from solidworks_mcp.predesign.samples import EXAMPLE, PARTS  # noqa: E402

HAS_KERNEL = importlib.util.find_spec("OCP") is not None


class NumberTests(unittest.TestCase):
    def test_grid(self):
        self.assertTrue(all(sizes.on_grid(v) for v in (0, 0.25, 0.5, 2.5, 6, 8.5, 10, 45, 120)))
        self.assertFalse(any(sizes.on_grid(v) for v in (0.33, 6.3, 12, 47)))
        self.assertEqual((sizes.neighbours(12), sizes.snap(47), sizes.snap(6.3)), ((10, 15), 45, 6.5))

    def test_free_choice_needs_the_grid_and_a_fixed_one_needs_a_reason(self):
        self.assertFalse(sizes.judge(12)["ok"])
        self.assertFalse(sizes.judge(22, basis="cat")["ok"])
        self.assertTrue(sizes.judge(22, basis="cat", why="608 bearing outside diameter")["ok"])
        self.assertEqual(sizes.recognise(6.6), "M6 clearance hole, medium (ISO 273)")


class SpecTests(unittest.TestCase):
    def test_expressions_are_arithmetic_only(self):
        self.assertEqual(spec.evaluate("(W - 20) / 2 + sin(30)", {"W": 80}), 30.5)
        for text in ("__import__('os')", "W ** 9", "W.real", "open('x')", "[1][0]"):
            with self.assertRaises(spec.SpecError):
                spec.evaluate(text, {"W": 1})

    def test_messages_name_the_feature_and_the_fix(self):
        base = {"name": "x", "features": [{"id": "plate", "op": "extrude", "sketch": [{"rect": [10, 10]}], "depth": 5}]}
        cases = [({"id": "h", "op": "hole", "on": "plate.top", "clear": "M7"}, "M7 is not in the table"),
                 ({"id": "h", "op": "cut", "on": "wall.top", "sketch": [{"circle": 5}], "depth": 5}, "'wall' is not an extrude"),
                 ({"id": "h", "op": "cut", "sketch": [{"circle": "D"}], "depth": 5}, "unknown parameter 'D'"),
                 ({"id": "h", "op": "cut", "sketch": [{"circle": 5}], "depht": 5}, "unknown key depht")]
        for feature, message in cases:
            with self.assertRaisesRegex(spec.SpecError, message):
                spec.load({**base, "features": base["features"] + [feature]})

    def test_off_grid_numbers_are_listed_unless_they_have_a_reason(self):
        self.assertEqual(spec.number_issues(spec.load(EXAMPLE)), [])
        loose = json.loads(json.dumps(EXAMPLE))
        loose["params"].update(T=12, bore=22)
        found = {i["where"]: i["suggest"] for i in spec.number_issues(spec.load(loose))}
        self.assertEqual(found, {"T": [10, 15], "bore": [20, 25]})

    def test_dimension_names(self):
        design = spec.load(EXAMPLE)
        self.assertEqual(find(design, "bore")["native"], "d@seat sketch")
        self.assertEqual(find(design, "pitch_x@bolts")["value"], 60)
        with self.assertRaisesRegex(ValueError, "sets several dimensions"):
            find(design, "W")


@unittest.skipUnless(HAS_KERNEL, "needs the pre-design kernel: pip install cadquery-ocp-novtk")
class KernelTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.folder = Path(self._temp.name)
        for suffix in ("prtdot", "asmdot", "drwdot"):
            (self.folder / f"파트.{suffix}").write_text("template")
        os.environ["SOLIDWORKS_MCP_HOME"] = str(self.folder / "state")
        self.addCleanup(os.environ.pop, "SOLIDWORKS_MCP_HOME", None)
        self.sw = fake.App(self.folder / "파트.prtdot")

    def evaluate(self, part):
        from solidworks_mcp.predesign.worker import evaluate
        return json.loads(json.dumps(evaluate({"spec": part}, self.folder)))

    def test_volumes_against_closed_forms(self):
        from solidworks_mcp.predesign import solid
        volume = lambda part: solid.volume(solid.build(spec.load(part)).shape)
        plate = lambda extra: {"name": "p", "features": [{"id": "b", "op": "extrude", "sketch": [{"rect": [80, 60]}], "depth": 10}] + extra}
        self.assertAlmostEqual(volume(plate([])), 48000, places=6)
        holes = plate([{"id": "h", "op": "hole", "on": "b.top", "d": 5, "grid": [60, 40]}])
        self.assertAlmostEqual(volume(holes), 48000 - 4 * math.pi * 2.5 ** 2 * 10, places=6)
        slot = plate([{"id": "s", "op": "cut", "on": "b.top", "sketch": [{"slot": [20, 10]}], "depth": 5}])
        self.assertAlmostEqual(volume(slot), 48000 - (200 + math.pi * 25) * 5, places=6)
        rounded = plate([{"id": "r", "op": "fillet", "r": 10, "edges": {"parallel": "Z"}}])
        self.assertAlmostEqual(volume(rounded), 48000 - (4 - math.pi) * 100 * 10, places=5)
        ring = {"name": "r", "features": [{"id": "r", "op": "revolve", "axis": "X", "profile": [[10, 0], [20, 0], [20, 5], [10, 5]]}]}
        self.assertAlmostEqual(volume(ring), math.pi * (400 - 100) * 5, places=6)

    def test_outer_edges_only(self):
        from solidworks_mcp.predesign import solid
        boss = lambda only: {"name": "p", "features": [
            {"id": "plate", "op": "extrude", "sketch": [{"rect": [80, 80]}], "depth": 10},
            {"id": "boss", "op": "extrude", "on": "plate.top", "sketch": [{"circle": 40}], "depth": 10},
            {"id": "c", "op": "chamfer", "c": 1, "edges": {"on": "plate.top", "of": "plate", **only}}]}
        self.assertEqual(len(solid.build(spec.load(boss({}))).edges["c"]), 5)
        self.assertEqual(len(solid.build(spec.load(boss({"only": "outer"}))).edges["c"]), 4)
        self.assertEqual(len(solid.build(spec.load(boss({"only": "inner"}))).edges["c"]), 1)

    def test_thin_wall_picture_and_files(self):
        import struct
        from solidworks_mcp.predesign import render, solid
        built = solid.build(spec.load(PARTS["shelled box"]))
        mesh = solid.mesh(built.shape)
        self.assertAlmostEqual(render.thinnest_wall(mesh)[0], 2.5, delta=0.02)                # measured on facets
        png = render.sheet(mesh, "box")
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        from PIL import Image
        import io
        image = Image.open(io.BytesIO(png)).convert("L")
        self.assertGreater(sum(1 for v in image.getdata() if v < 200), 30000)                # something was drawn
        render.write_stl(mesh, self.folder / "m.stl")
        render.write_glb(mesh, self.folder / "m.glb")
        self.assertEqual(struct.unpack_from("<I", (self.folder / "m.stl").read_bytes(), 80)[0], len(mesh[1]))
        glb = (self.folder / "m.glb").read_bytes()
        self.assertEqual((glb[:4], struct.unpack_from("<I", glb, 8)[0]), (b"glTF", len(glb)))
        solid.write_step(built.shape, self.folder / "m.step")
        self.assertAlmostEqual(solid.volume(solid.read_step(self.folder / "m.step")), solid.volume(built.shape), places=3)

    def test_service_keeps_a_result_and_the_gate_uses_it_once(self):
        from solidworks_mcp.predesign import service
        korean = self.folder / "김형석 작업"
        first = service.check(spec={**EXAMPLE, "name": "모터 판"}, folder=str(korean))
        self.assertTrue(first["passed"])
        self.assertEqual(sorted(p.name for p in korean.iterdir()), sorted(service.FILES))
        again = service.check(spec={**EXAMPLE, "name": "모터 판"})
        self.assertEqual((again["id"], again["time_s"]), (first["id"], first["time_s"]))      # not computed again
        other = service.check(step=str(korean / "model.step"), material="AL6061")
        self.assertAlmostEqual(other["metrics"]["volume_mm3"], first["metrics"]["volume_mm3"], places=2)
        self.assertIsNone(service.gate())
        self.assertEqual({service.claim("파트1"), service.claim("파트2")}, {first["id"], other["id"]})
        self.assertIn("[PREVIEW]", service.gate())
        self.assertIsNone(service.gate(skip="시험"))
        loose = json.loads(json.dumps(EXAMPLE))
        loose["params"]["T"] = 12
        failed = service.check(spec=loose)
        self.assertFalse(failed["passed"])
        self.assertIn("T = 12 → 10 또는 15", service.describe(failed))
        self.assertIn(failed["id"], service.gate())

    def test_impossible_features_say_which_one(self):
        from solidworks_mcp.predesign import solid
        base = PARTS["shelled box"]["features"][:1]
        for feature, message in (({"id": "r", "op": "fillet", "r": 50, "edges": {"parallel": "Z"}}, "r: fillet 50 does not fit"),
                                 ({"id": "h", "op": "hole", "on": "box.top", "d": 5, "at": [500, 0]}, "h: changes nothing"),
                                 ({"id": "c", "op": "chamfer", "c": 1, "edges": {"circle": 7}}, "c: no edge matches")):
            with self.assertRaisesRegex(spec.SpecError, message):
                solid.build(spec.load({"name": "x", "features": base + [feature]}))

    def test_native_build_is_fully_defined_and_matches(self):
        from solidworks_mcp.predesign import build
        for name, part in PARTS.items():
            with self.subTest(name):
                design = spec.load(part)
                out = build.build(self.sw, design, self.evaluate(part))
                doc = self.sw.ActiveDoc
                self.assertTrue(out["ok"], out)
                self.assertEqual(set(out["sketches"].values()), {"fully"})
                self.assertEqual(doc.forced, 0)                      # no help from FullyDefineSketch
                for f in doc.tree:
                    if f.sketch:
                        unknowns, rank, equations = f.sketch.analyse()
                        self.assertEqual((rank, equations), (unknowns, unknowns), f.Name)
                native = {f"{d.Name}@{f.Name}": d.SystemValue * {0: 1000, 1: 180 / math.pi, 2: 1}[d.kind]
                          for f in doc.tree if f.kind != "RefPlane" for d in (f.sketch.dims if f.sketch else f.dims) if d.Name != "D2"}
                for dim in named(design):
                    self.assertAlmostEqual(native[dim["native"]], dim["value"], places=6, msg=dim["name"])

    def test_teeth_follow_the_involute_and_say_what_does_not_fit(self):
        from solidworks_mcp.gears.geometry import Gear
        from solidworks_mcp.predesign import solid
        volume = lambda name: solid.volume(solid.build(spec.load(PARTS[name])).shape)
        pinion, ring = Gear(1, 20, backlash=0.03), Gear(1, 40, backlash=0.05, internal=True)
        self.assertAlmostEqual(volume("pinion on a shaft"), math.pi * 7.5 ** 2 * 10 + pinion.transverse_area() * 10, delta=0.02)
        body = ring.transverse_area(rim_diameter=60) * 15 + math.pi * (30 ** 2 - 22.5 ** 2) * 5
        self.assertAlmostEqual(volume("ring gear in a housing"), body, delta=0.05)
        part = json.loads(json.dumps(PARTS["pinion on a shaft"]))
        for change, message in (({"z": 21}, "21 teeth of module 1 have a tip circle of 23 mm"), ({"of": "teeth"}, "names a round extrude"),
                                ({"z": 20.5}, "whole number of teeth"), ({"z": 12}, "undercut|tip circle")):
            wrong = {**part, "features": part["features"][:2] + [{**part["features"][2], **change}]}
            with self.assertRaisesRegex(spec.SpecError, message):
                spec.load(wrong)

    def test_wrong_direction_is_noticed_and_a_wrong_solid_stops_the_build(self):
        from solidworks_mcp.predesign import build
        result = self.evaluate(EXAMPLE)
        result["steps"][2]["volume_mm3"] += 50                         # the seat came out differently from the preview
        out = build.build(self.sw, spec.load(EXAMPLE), result)
        self.assertFalse(out["ok"])
        self.assertIn("seat: SolidWorks volume", out["error"])
        self.assertEqual(out["built"], ["plate", "boss"])

    def test_end_points_are_read_through_the_line_interface_when_the_segment_does_not_offer_them(self):
        from solidworks_mcp import constraints
        from solidworks_mcp.constraints import Sketch
        asked, real = [], fake.Segment.__getattribute__

        def general(segment, name):                                  # what a plain ISketchSegment answers
            if name in ("GetStartPoint2", "GetEndPoint2", "GetCenterPoint2"):
                raise AttributeError(name)
            return real(segment, name)

        def typed(sw, segment, interface):
            asked.append(interface)
            if (interface == "ISketchLine") != (segment.kind == "line"):
                raise KeyError(interface)
            return type("Typed", (), {n: (lambda self, n=n: getattr(fake.Segment, n)(segment)) for n in ("GetStartPoint2", "GetEndPoint2", "GetCenterPoint2")})()
        doc = self.sw.NewDocument("t.prtdot", 0, 0, 0)
        with patch.object(fake.Segment, "__getattribute__", general), patch.object(constraints, "as_interface", typed):
            with Sketch(self.sw, doc, "front", "slot sketch") as s:
                s.slot((10, 0), (20, 10))
                s.circle((-20, 0), 5)
        self.assertEqual((s.status, doc.forced), ("fully", 0))
        self.assertEqual(set(asked), {"ISketchLine", "ISketchArc"})

    def test_every_variable_drives_the_native_part_like_the_spec(self):
        """Change one variable in the part and in the spec: both solids have to be the same again."""
        from solidworks_mcp.com import put
        from solidworks_mcp.predesign import build, solid
        changed = 0
        for name, part in PARTS.items():
            if any(f["op"] in ("fillet", "chamfer", "shell") for f in part["features"]) or not part.get("params"):
                continue                                             # the stand-in cannot renew those features
            toothed = any(f["op"] == "teeth" for f in part["features"])
            for variable in [n for n in part["params"] if n == "b" or not toothed]:      # the teeth are computed for one tip circle
                with self.subTest(f"{name}: {variable}"):
                    design = spec.load(part)
                    out = build.build(self.sw, design, self.evaluate(part))
                    self.assertGreater(out["linked"], 0)
                    doc, value = self.sw.ActiveDoc, design.params[variable].value
                    text, new = f'"{variable}" = {value:g}', value + 5
                    if design.params[variable].kind == "count":      # the holes are drawn: a variable would only mislead
                        self.assertNotIn(text, doc.equations.items)
                        continue
                    put(doc.equations, "Equation", doc.equations.items.index(text), f'"{variable}" = {new:g}')
                    doc.EditRebuild3()
                    other = json.loads(json.dumps(part))
                    given = other["params"][variable]
                    other["params"][variable] = {**given, "v": new} if isinstance(given, dict) else new
                    wanted = solid.build(spec.load(other)).shape
                    got, want = solid.properties(doc.shape), solid.properties(wanted)
                    self.assertAlmostEqual(got["volume_mm3"], want["volume_mm3"], places=4)
                    for a, b in zip(got["center_mm"], want["center_mm"]):
                        self.assertAlmostEqual(a, b, places=5)
                    changed += 1
        self.assertGreaterEqual(changed, 8)


if __name__ == "__main__":
    unittest.main()
