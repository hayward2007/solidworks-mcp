"""The MCP tools end to end on a stand-in SolidWorks.  python -m unittest solidworks_mcp.tests.test_server"""
import asyncio
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from solidworks_mcp.tests import fake_solidworks as fake

fake.install_stubs()

from solidworks_mcp import server  # noqa: E402
from solidworks_mcp.predesign.samples import EXAMPLE  # noqa: E402
from solidworks_mcp.revision import service as revisions  # noqa: E402
from solidworks_mcp.runtime import Lease, Runtime  # noqa: E402

HAS_KERNEL = importlib.util.find_spec("OCP") is not None


@unittest.skipUnless(HAS_KERNEL, "needs the pre-design kernel: pip install cadquery-ocp-novtk")
class ToolTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.folder = Path(self._temp.name)
        for suffix in ("prtdot", "asmdot", "drwdot"):
            (self.folder / f"파트.{suffix}").write_text("template")
        self.sw = fake.App(self.folder / "파트.prtdot")
        automation = server.sw_automation
        self.runtime = Runtime(Lease(self.folder / "lease.json"), wait=20)
        self.addCleanup(self.runtime.pool.shutdown)
        for target in (patch.dict(os.environ, {"SOLIDWORKS_MCP_HOME": str(self.folder / "state")}),
                       patch.object(automation, "_sw_app", self.sw), patch.object(automation, "_connected", True),
                       patch.object(server, "runtime", self.runtime)):
            target.start()
            self.addCleanup(target.stop)
        revisions._LAST_CHECK.clear()

    def call(self, tool, /, **arguments):
        content = asyncio.run(server.call_tool(tool, arguments))
        self.images = [c for c in content if c.type == "image"]
        return "\n".join(c.text for c in content if c.type == "text")

    def checked(self):
        text = self.call("design_preview", action="check", spec=EXAMPLE)
        self.assertIn("확인 항목 모두 통과", text)
        self.assertEqual(len(self.images), 1)
        return json.loads(text.split("Details: ")[1])["design_id"]

    def test_preview_build_verify_change_compare_restore_and_draw(self):
        design_id = self.checked()
        path = str(self.folder / "project" / "plate.SLDPRT")
        Path(path).parent.mkdir()
        text = self.call("design_preview", action="build", design_id=design_id, save_path=path)
        self.assertIn("모두 완전 구속, 가설계와 부피·외곽·바디 수 일치", text)
        self.assertTrue(Path(path).is_file())

        verified = json.loads(self.call("verify_model").split("Details: ")[1])
        self.assertTrue(verified["passed"], verified["issues"])
        rows = {r["check"]: r["value"] for r in verified["rows"]}
        self.assertEqual((rows["open_sketches"], rows["off_grid_dimensions"]), (0, 0))        # 22 mm carries its reason

        self.assertIn("버전 관리를 시작했어요", self.call("design_revision", action="init", project_dir=str(Path(path).parent)))
        text = self.call("execute_python", code="doc.equations.items[0] = '\"W\" = 90'; val(doc, 'EditRebuild3'); doc.dirty = True")
        self.assertIn("[활성 문서] 파트1 (저장 안 됨)", text)
        text = self.call("design_revision", action="diff")
        self.assertIn("변수 W: 80 → 90", text)
        self.assertIn("pitch_x@bolts sketch 60 → 70 mm  ⚠ 장착·체결 치수", text)
        self.assertIn("v2 저장", self.call("design_revision", action="save", message="장착판을 넓힘"))
        self.call("design_revision", action="restore", version=1, mode="values")
        self.assertEqual(self.sw.ActiveDoc.equations.items[0], '"W" = 80')

        bearing = {"dim": "bore", "for": "bearing_housing", "why": "베어링 외륜이 헛돌지 않게"}
        text = self.call("design_drawing", action="plan", design_id=design_id, tolerances=[bearing], folder=str(self.folder / "초안"))
        self.assertIn("H7 (+0.021/0)", text)
        self.assertEqual(len(self.images), 1)
        self.assertTrue((self.folder / "초안" / "drawing.pdf").is_file())
        self.assertIn("bearing_housing", self.call("design_drawing", action="plan", design_id=design_id))
        text = self.call("design_drawing", action="create", design_id=design_id, tolerances=[bearing])
        self.assertIn("도면 저장", text)
        self.assertNotIn("확인 필요", text)
        self.assertIn("say why", self.call("design_drawing", action="plan", design_id=design_id, tolerances=[{**bearing, "why": ""}]))

    def test_new_part_needs_a_preview_or_a_reason(self):
        self.assertIn("[PREVIEW]", self.call("create_new_part"))
        self.assertIn("[PREVIEW]", self.call("execute_python", code="d = new_document('part')"))
        self.assertEqual(self.sw.documents, [])
        self.assertIn("SUCCESS", self.call("create_new_part", skip_preview="API 시험용"))
        self.assertIn("SUCCESS", self.call("execute_python", code="d = new_document('drawing')"))
        self.assertNotIn("[PREVIEW]", self.call("execute_python", code="t = sw.GetUserPreferenceStringValue(9)  # then NewDocument"))
        self.checked()
        self.assertIn("SUCCESS", self.call("execute_python", code="d = new_document('part')"))
        self.assertIn("[PREVIEW]", self.call("execute_python", code="d = new_document('part')"))      # one preview, one part

    def test_every_way_to_draw_is_exact(self):
        """The stand-in refuses to draw while SolidWorks would snap to what is near on the screen."""
        self.call("create_new_part", skip_preview="시험")
        text = self.call("execute_python", code="""
sm = doc.SketchManager
select(doc, plane('front'), 'PLANE'); call(sm, 'InsertSketch', True)
call(sm, 'CreateLine', 0.0, 0.0, 0.0, 0.05, 0.0, 0.0)
sm.CreateLine(0.05, 0.0, 0.0, 0.05, 0.03, 0.0)
getattr(sm, 'CreateLine')(0.0, 0.01, 0.0, 0.05, 0.0103, 0.0)
print(sm.AddToDB, [name for name, _ in val(sm, 'ActiveSketch').relations])""")
        self.assertIn("False ['sgHORIZONTAL2D', 'sgVERTICAL2D']", text)                     # not for the sloping line
        self.assertIn("SUCCESS", self.call("draw_circle", x=10, y=5, radius=3))
        self.assertIn("SUCCESS", self.call("draw_rectangle", x1=0, y1=0, x2=5, y2=5))
        sketch = self.sw.ActiveDoc.SketchManager.ActiveSketch
        self.assertEqual([(s.points[0].X, s.points[0].Y) for s in sketch.segments if s.kind == "circle"], [(0.01, 0.005)])

    def test_a_modelling_script_redraws_once(self):
        self.call("create_new_part", skip_preview="시험")
        self.call("execute_python", code="store['part'] = doc.FeatureManager, doc.ActiveView")
        look = "print(getattr(store['part'][0], 'EnableFeat' + 'ureTree'), getattr(store['part'][1], 'EnableGraph' + 'icsUpdate'))"
        self.assertIn("True True", self.call("execute_python", code=look))                          # reads only
        self.assertIn("False False", self.call("execute_python", code=look + "  # InsertSketch"))
        self.assertIn("False True", self.call("execute_python", code=look + "  # InsertSketch, SaveAs3"))   # thumbnail
        self.assertIn("ZeroDivisionError", self.call("execute_python", code="InsertSketch = 1 / 0"))
        self.assertIn("True True", self.call("execute_python", code=look))

    def test_script_for_another_document_does_not_run(self):
        self.call("create_new_part", skip_preview="시험")
        text = self.call("execute_python", code="print('ran')", document="다른파트.SLDPRT")
        self.assertIn("[WRONG DOCUMENT]", text)
        self.assertNotIn("ran\n", text)
        self.assertIn("ran", self.call("execute_python", code="print('ran')", document="파트1.SLDPRT"))

    def test_open_sketch_is_reported_and_can_be_fixed(self):
        self.call("create_new_part", skip_preview="시험")
        code = ("select(doc, plane('front'), 'PLANE'); sm = doc.SketchManager; call(sm, 'InsertSketch', True); sm.AddToDB = True\n"
                "call(sm, 'CreateCircleByRadius', 0.01, 0, 0, 0.012); sm.AddToDB = False; call(sm, 'InsertSketch', True)")
        self.assertIn("완전 구속되지 않은 스케치 1개: 스케치1", self.call("execute_python", code=code))
        self.assertIn("덜 된 스케치: 스케치1 (under)", self.call("more_tools", name="sketch_audit", arguments={}))
        self.assertIn("open_sketches = 1", self.call("verify_model"))
        self.assertIn("스케치1: under → fully", self.call("more_tools", name="sketch_audit", arguments={"fix": True}))
        self.assertIn("1개 중 1개 완전 구속", self.call("more_tools", name="sketch_audit", arguments={}))

    def test_script_with_a_fully_defined_sketch(self):
        self.call("create_new_part", skip_preview="시험")
        text = self.call("execute_python", code="""
with Sketch(sw, doc, "right", "plate sketch") as s:
    s.rectangle((10, 20), (60, 40)); s.circle((15, 10), 5); s.slot((0, 25), (10, 5), 90)
call(s.feature, "Select2", False, 0)
native.extrude(doc, 10).Name = "plate"
result = (s.status, native.select_edges(doc, [(5, 40, 40)]))
""")
        self.assertIn('=== Result ===\n["fully",1]', text)
        self.assertIn("lengths are mm here", self.call("execute_python", code="native.extrude(doc, 10 * mm)"))
        self.assertNotIn("[스케치]", text)
        self.assertIn('"open_sketches"', self.call("verify_model"))

    def test_automatic_version_before_a_script_changes_a_tracked_part(self):
        self.call("create_new_part", skip_preview="시험")
        project = self.folder / "tracked"
        project.mkdir()
        self.sw.ActiveDoc.SaveAs3(str(project / "a.SLDPRT"), 0, 1)
        self.call("design_revision", action="init", project_dir=str(project))
        self.sw.ActiveDoc.equations.items.append('"T" = 5')
        self.sw.ActiveDoc.dirty = True
        self.assertIn("[버전] 바꾸기 전 상태를 v2로 저장했어요", self.call("execute_python", code="x = 'FeatureExtrusion3'"))
        self.assertNotIn("[버전]", self.call("execute_python", code="x = 'FeatureExtrusion3'"))


class ProtocolTests(unittest.TestCase):
    """The real server process over stdio, on a host where SolidWorks is not running."""

    def test_portable_tools_over_stdio(self):
        import sys
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        start = "from solidworks_mcp.tests.fake_solidworks import install_stubs; install_stubs(); from solidworks_mcp.server import run; run()"

        async def go(folder):
            environment = {**os.environ, "SOLIDWORKS_MCP_HOME": str(folder / "state"), "SOLIDWORKS_MCP_TOOLS": "compact"}
            parameters = StdioServerParameters(command=sys.executable, args=["-c", start], env=environment,
                                               cwd=str(Path(server.__file__).resolve().parents[1]))
            async with stdio_client(parameters) as (reader, writer), ClientSession(reader, writer) as session:
                await session.initialize()
                self.assertEqual(len((await session.list_tools()).tools), 23)
                project = folder / "bracket"
                project.mkdir()
                (project / "a.SLDPRT").write_bytes(b"1")
                texts = []
                for name, arguments in (("design_revision", {"action": "init", "project_dir": str(project)}),
                                        ("design_revision", {"action": "log", "project_dir": str(project)}),
                                        ("design_revision", {"action": "release", "project_dir": str(project)}),
                                        ("knowledge_get", {"id": "agent-guide"}),
                                        ("more_tools", {"name": "design_calculate"}),
                                        ("design_preview", {"action": "check", "spec": EXAMPLE})):
                    result = await session.call_tool(name, arguments)
                    texts.append(result.content[0].text)
                return texts, result
        with tempfile.TemporaryDirectory() as temp:
            texts, preview = asyncio.run(asyncio.wait_for(go(Path(temp)), 120))
        self.assertIn("버전 관리를 시작했어요", texts[0])
        self.assertIn("v1", texts[1])
        self.assertIn("needs the user's own approval", texts[2])
        self.assertIn("Pre-design", texts[3])
        self.assertIn("cantilever", texts[4])
        if HAS_KERNEL:
            self.assertIn("확인 항목 모두 통과", texts[5])
            self.assertEqual([c.type for c in preview.content], ["text", "image"])
        else:
            self.assertIn("pip install cadquery-ocp-novtk", texts[5])


if __name__ == "__main__":
    unittest.main()
