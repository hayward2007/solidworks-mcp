"""Tolerances and drawings.  python -m unittest solidworks_mcp.tests.test_drawing"""
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from solidworks_mcp.tests import fake_solidworks as fake

fake.install_stubs()

from solidworks_mcp import drawing, tolerances as tol  # noqa: E402
from solidworks_mcp.predesign import spec  # noqa: E402
from solidworks_mcp.predesign.samples import EXAMPLE, PARTS  # noqa: E402

HAS_KERNEL = importlib.util.find_spec("OCP") is not None
SEAT = {"dim": "bore", "for": "bearing_housing", "why": "베어링 외륜이 헛돌지 않고 손으로 끼워지게"}


class LimitTests(unittest.TestCase):
    def test_iso_286_values(self):
        table = {("H7", 22): (21, 0), ("g6", 22): (-7, -20), ("k6", 25): (15, 2), ("K7", 25): (6, -15), ("N7", 25): (-7, -28),
                 ("P7", 25): (-14, -35), ("M7", 25): (0, -21), ("H7", 3): (10, 0), ("N9", 5): (0, -30), ("P9", 5): (-12, -42),
                 ("JS9", 5): (15, -15), ("s6", 60): (72, 53), ("s6", 70): (78, 59), ("f7", 40): (-25, -50), ("h11", 100): (0, -220)}
        for (name, size), expected in table.items():
            self.assertEqual(tol.limits(name, size), expected, (name, size))

    def test_fit_and_bolts(self):
        self.assertEqual(tol.fit(20, "H7", "g6")["kind"], "clearance")
        self.assertEqual(tol.fit(20, "H7", "p6")["kind"], "interference")
        self.assertEqual(tol.fastener_position(6.6, 6), 0.6)
        self.assertEqual(tol.fastener_position(6.6, 6, fixed=True), 0.3)

    def test_general_note_prints_its_values_and_the_edition(self):
        note = tol.general_note("m", largest=100)
        self.assertIn("ISO 2768-1:1989 - m", note)
        self.assertIn("0.5~6: ±0.1, 6~30: ±0.2, 30~120: ±0.3", note)


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.design = spec.load(EXAMPLE)

    def test_a_tolerance_without_a_reason_is_refused(self):
        for why in ("", "정밀", "needed"):
            with self.assertRaisesRegex(ValueError, "say why"):
                drawing.make_plan([{**SEAT, "why": why}], design=self.design)

    def test_reason_table(self):
        plan = drawing.make_plan([SEAT, {"geo": "perpendicularity", "on": "베어링 자리", "value": 0.03, "to": ["A"], "why": "축이 똑바로 서야 떨지 않음"}],
                                 [{"label": "A", "on": "바닥면", "why": "프레임에 닿아 자세를 정하는 면"}], self.design)
        self.assertEqual(plan["rows"][0]["native"], "d@seat sketch")
        table = tol.reason_table(plan)
        self.assertEqual(table[2][:4], ["T1", "d@seat Ø22", "H7 (+0.021/0)", SEAT["why"]])
        self.assertEqual(table[-1][1], "나머지 치수")
        self.assertIn("| T2 | 베어링 자리 | 직각도 0.03 \\| A |", drawing.markdown(plan))

    def test_wider_than_the_bolts_allow_is_refused_and_a_useless_one_is_flagged(self):
        entry = {"dim": "pitch_x@bolts", "bolt": 6, "hole": 6.6, "why": "M6 볼트 4개가 한 번에 들어가게"}
        with self.assertRaisesRegex(ValueError, "wider than the bolts allow"):
            drawing.make_plan([{**entry, "tol": 0.5}], design=self.design)
        plan = drawing.make_plan([{**entry, "tol": 0.3}], design=self.design)
        self.assertIn("not tighter than the general tolerance", plan["warnings"][0])

    def test_undefined_datum_and_unknown_dimension(self):
        with self.assertRaisesRegex(ValueError, "datum B is not defined"):
            drawing.make_plan([{"geo": "position", "on": "구멍", "value": 0.1, "to": ["B"], "why": "핀이 맞아야 함"}], design=self.design)
        with self.assertRaisesRegex(ValueError, "unknown dimension 'x@y'"):
            drawing.make_plan([{"dim": "x@y", "tol": 0.1, "why": "조립할 때 닿지 않게"}], design=self.design)

    def test_suggestions_name_places_not_reasons(self):
        ideas = {i["dim"]: i for i in drawing.suggest(self.design)}
        self.assertEqual(ideas["d@seat"]["for"], "bearing_housing")
        self.assertEqual((ideas["pitch_x@bolts"]["bolt"], ideas["pitch_x@bolts"]["hole"]), (6, 6.6))
        self.assertTrue(all("why" not in i for i in ideas.values()))

    def test_scale(self):
        self.assertEqual(drawing.pick_scale([80, 80, 25], "A3"), (1, 1))
        self.assertEqual(drawing.pick_scale([400, 200, 100], "A3"), (1, 5))


@unittest.skipUnless(HAS_KERNEL, "needs the pre-design kernel")
class DraftTests(unittest.TestCase):
    """Draft drawing from the pre-design, without SolidWorks."""

    def test_every_dimension_is_placed_once_and_tolerances_are_numbered(self):
        from solidworks_mcp.predesign import sheet
        from solidworks_mcp.predesign.dims import named
        from solidworks_mcp.predesign.worker import evaluate
        design = spec.load(EXAMPLE)
        plan = drawing.make_plan([SEAT, {"dim": "pitch_x@bolts", "tol": 0.1, "why": "핀 없이 볼트만으로 위치를 잡음"}], design=design)
        with tempfile.TemporaryDirectory() as folder:
            result = evaluate({"spec": EXAMPLE}, Path(folder))
            placed = sheet.collect(design, result)
            sheet._tidy(placed, plan)
            items = [i for view in placed.views.values() for i in view["lines"] + view["leaders"]]
            names = [n for i in items for n in i.names]
            folded = {"pitch_x@bolts_cbore", "pitch_y@bolts_cbore", "d@bolts_cbore", "depth@bolts_cbore"}        # written with their hole
            self.assertLessEqual({d["name"] for d in named(design)} - folded, set(names))
            texts = {sheet._content(i)[0]: sheet._content(i)[1] for i in items}
            self.assertEqual(texts["Ø22 깊이 7 H7 (+0.021/0)"], ["T1"])
            self.assertEqual(texts["60 ±0.1"], ["T2"])
            self.assertIn("4× Ø6.6 관통, 자리 Ø11 깊이 6.5", texts)
            pages = sheet.draft(design, result, plan)
            files = sheet.save(pages, folder)
            self.assertEqual(len(pages), 2)
            self.assertEqual(Path(files[1]).read_bytes()[:4], b"%PDF")
            for name, part in PARTS.items():
                with self.subTest(name):
                    design, result = spec.load(part), evaluate({"spec": part}, Path(folder))
                    self.assertEqual(len(sheet.draft(design, result, None, "A3", 3.0)), 1)
                    labels = [i.text for view in sheet.collect(design, result).views.values() for i in view["leaders"]]
                    if name == "variables on both sides":
                        self.assertIn("PCD Ø20, 첫 구멍 -30°", labels)


@unittest.skipUnless(HAS_KERNEL, "needs the pre-design kernel for the stand-in geometry")
class NativeDrawingTests(unittest.TestCase):
    def setUp(self):
        from solidworks_mcp.predesign import build
        from solidworks_mcp.predesign.worker import evaluate
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        folder = self.folder = Path(self._temp.name)
        for suffix in ("prtdot", "drwdot"):
            (folder / f"t.{suffix}").write_text("template")
        os.environ["SOLIDWORKS_MCP_HOME"] = str(folder / "state")
        self.addCleanup(os.environ.pop, "SOLIDWORKS_MCP_HOME", None)
        self.sw = fake.App(folder / "t.prtdot")
        self.design = spec.load(EXAMPLE)
        build.build(self.sw, self.design, json.loads(json.dumps(evaluate({"spec": EXAMPLE}, folder))))
        self.part = self.sw.ActiveDoc
        self.plan = drawing.make_plan([SEAT, {"dim": "pitch_x@bolts", "tol": 0.1, "why": "핀 없이 볼트만으로 위치를 잡음"},
                                       {"geo": "flatness", "on": "바닥면", "value": 0.05, "why": "조일 때 휘지 않게"}], design=self.design)

    def test_drawing_with_numbered_tolerances_and_reason_sheet(self):
        with self.assertRaisesRegex(drawing.DrawingError, "save the part first"):
            drawing.create(self.sw, self.part, self.plan)
        self.part.SaveAs3(str(self.folder / "plate.SLDPRT"), 0, 1)
        out = drawing.create(self.sw, self.part, self.plan)
        self.assertEqual(out["problems"], [])
        self.assertTrue(Path(out["drawing"]).is_file() and Path(out["pdf"]).is_file())
        seat, pitch = self.part.Parameter("d@seat sketch"), self.part.Parameter("pitch_x@bolts sketch")
        self.assertEqual((seat.Tolerance.Type, seat.Tolerance.fit), (8, "H7"))
        self.assertEqual((pitch.Tolerance.Type, round(pitch.Tolerance.high, 6)), (4, 0.0001))
        sheet = self.sw.ActiveDoc
        shown = {f"{s.dim.Name}@{s.dim.owner.feature.Name}": s for v in sheet.views for s in v.shown}
        self.assertEqual(shown["d@seat sketch"].texts, {4: "T1"})
        self.assertEqual(shown["d@seat sketch"].precision, (0, 0, 3, 3))             # 22 +0.021/0
        self.assertEqual(shown["pitch_x@bolts sketch"].texts, {4: "T2"})
        self.assertEqual((shown["d@bolts sketch"].texts, shown["d@bolts sketch"].precision), ({1: "4× <MOD-DIAM>", 2: " 관통"}, (1, 1, 0, 0)))
        self.assertEqual(shown["c@breaks"].texts, {1: "C"})
        self.assertFalse([n for n in shown if n.startswith("offset@") or n in self.plan["left_out"]])
        self.assertTrue(shown["depth@seat"])                                         # hole depths stay
        self.assertEqual(len(shown), sum(len(v.shown) for v in sheet.views))         # each in one view only
        self.assertEqual(sheet.arranged, ["정면도", "평면도"])
        self.assertEqual([s.name for s in sheet.sheets], ["시트1", "공차 근거표"])
        self.assertFalse(sheet.sheets[0].properties[4])                              # third angle
        self.assertEqual((sheet.sheets[0].properties[2:4], out["scale"]), ([1.0, 1.0], "1:1"))
        self.assertTrue(self.sw.toggles[86])                                         # the user's option is back
        self.assertEqual(sheet.sheets[1].tables[0].cells, tol.reason_table(self.plan))
        self.assertEqual([row[1] for row in sheet.sheets[0].tables[0].cells][:2], ["plate", "1:1 (A3)"])
        self.assertIn("6061 합금", sheet.sheets[0].tables[0].cells[0])
        self.assertIn("T3  평면도 0.05  (바닥면)", sheet.notes[0])
        self.assertEqual(sheet.active, 0)
        self.assertEqual([v.name for v in sheet.views[1:]], ["정면도", "평면도", "우측면도", "*등각투상"])
        with self.assertRaisesRegex(drawing.DrawingError, "already exists"):
            drawing.create(self.sw, self.part, self.plan)

    def test_the_part_is_saved_with_its_tolerances_unless_it_had_other_changes(self):
        """They belong to the part: closed without saving it, they are gone from the drawing."""
        path = str(self.folder / "plate.SLDPRT")
        for other_changes in (False, True):
            self.part.SaveAs3(path, 0, 1)
            self.part.dirty = other_changes
            out = drawing.create(self.sw, self.part, self.plan, str(self.folder / f"{other_changes}.SLDDRW"))
            self.assertEqual((out["model_saved"], self.part.GetSaveFlag()), (not other_changes, other_changes))
            self.sw.CloseDoc("plate" if self.part.GetTitle() == "plate" else self.part.GetTitle())
            self.assertEqual(self.part.Parameter("d@seat sketch").Tolerance.fit, None if other_changes else "H7")
            self.sw.OpenDoc6(path, 1, 1, "", None, None)

    def test_without_tolerances_there_is_one_sheet(self):
        self.part.SaveAs3(str(self.folder / "plate.SLDPRT"), 0, 1)
        drawing.create(self.sw, self.part, drawing.make_plan([], design=self.design))
        self.assertEqual([s.name for s in self.sw.ActiveDoc.sheets], ["시트1"])
        self.assertNotIn("2쪽", self.sw.ActiveDoc.notes[0])

    def test_a_failed_pdf_is_reported_and_removed(self):
        """SolidWorks writes the file but answers 1 when it has no letters for the text; the views are then blank."""
        self.part.SaveAs3(str(self.folder / "plate.SLDPRT"), 0, 1)
        with patch.object(drawing, "FONT", "맑은 고딕"):
            out = drawing.create(self.sw, self.part, self.plan)
        self.assertIsNone(out["pdf"])
        self.assertIn("PDF로 내보내지 못함", out["problems"][0])
        self.assertFalse((self.folder / "plate.pdf").exists())

    def test_views_keep_room_for_dimensions_and_stay_on_the_sheet(self):
        for paper, (_, width, height) in drawing.PAPERS.items():
            for box in ((100, 15, 50), (60, 40, 30), (300, 20, 300), (8, 300, 8), (2000, 10, 1000)):
                up, down = drawing.pick_scale(box, paper)
                x, y, z = (v * up / down / 1000 for v in box)
                front, top, right = drawing.view_spots(x, y, z, width, height)
                self.assertGreaterEqual(round((top[1] - z / 2) - (front[1] + y / 2), 6), 0.035)
                self.assertGreaterEqual(round((right[0] - z / 2) - (front[0] + x / 2), 6), 0.035)
                self.assertLess(top[1] + z / 2, height)
                self.assertLess(right[0] + z / 2, width)

    def test_decimals_and_row_heights(self):
        self.assertEqual([drawing.decimals(v) for v in (80, 6.6, 0.021, 12.25)], [0, 1, 3, 2])
        self.assertEqual((drawing._lines("±0.1", 60), drawing._lines("구멍 6.6 - 볼트 6: 어긋남 0.6까지, 피치 ±0.42까지 조립됨", 85)), (1, 2))

    def test_views_of_a_pre_designed_part_stand_upright(self):
        """Height along Z: the front view is SolidWorks' bottom view, with the plan above it as in the draft."""
        self.part.SaveAs3(str(self.folder / "plate.SLDPRT"), 0, 1)
        out = drawing.create(self.sw, self.part, self.plan, height_axis="Z")
        self.assertEqual(out["problems"], [])
        views = self.sw.ActiveDoc.views[1:]
        self.assertEqual([v.name for v in views], ["*아랫면", "*아랫면 위", "*아랫면 오른쪽", "*등각투상"])
        self.assertEqual([v.mode for v in views], [1, 2, 1, 2])                      # hidden lines where holes are seen from the side
        self.assertTrue(any(s.dim.Name == "pitch_x" for s in views[1].shown))        # sketches in the plan
        with patch.object(fake.Part, "GetModelViewNames", lambda part: ("*Front", "*Isometric")):
            out = drawing.create(self.sw, self.part, self.plan, str(self.folder / "other.SLDDRW"), height_axis="Z")
        self.assertEqual([v.name for v in self.sw.ActiveDoc.views[1:]], ["정면도", "평면도", "우측면도", "*Isometric"])


if __name__ == "__main__":
    unittest.main()
