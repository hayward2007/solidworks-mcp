"""The self-check for the real SolidWorks, rehearsed on the stand-in.  python -m unittest solidworks_mcp.tests.test_native_check"""
import importlib.util
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from solidworks_mcp.tests import fake_solidworks as fake

fake.install_stubs()

from solidworks_mcp import automation, drawing, native_check  # noqa: E402


@unittest.skipUnless(importlib.util.find_spec("OCP"), "needs the pre-design kernel for the stand-in geometry")
class NativeCheckTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        folder = Path(self.temp.name)
        for kind in ("prtdot", "drwdot"):
            (folder / f"t.{kind}").write_text("x")
        self.app = app = fake.App(folder / "t.prtdot")
        self.user = app.NewDocument(str(folder / "t.prtdot"), 0, 0, 0)

        class Automation:
            def __init__(self):
                self.app = app

            def connect(self):
                return {"success": True, "message": ""}
        for context in (patch.dict(os.environ, {"SOLIDWORKS_MCP_HOME": str(folder / "state")}), patch.object(automation, "SolidWorksAutomation", Automation)):
            context.start()
            self.addCleanup(context.stop)
        self.report = folder / "state" / "native_check" / "last.json"

    def test_runs_every_step_and_leaves_only_the_users_document(self):
        self.assertEqual(native_check.main(["--only", "revision,drawing"]), 0)
        self.assertEqual(len(json.loads(self.report.read_text(encoding="utf-8"))), 8)
        self.assertEqual(self.app.documents, [self.user])
        self.assertIs(self.app.ActiveDoc, self.user)

    def test_a_failure_is_reported_and_the_half_made_drawing_is_closed(self):
        with patch.object(drawing, "_reason_sheet", side_effect=RuntimeError("no table")):
            self.assertEqual(native_check.main(["--only", "drawing"]), 1)
        self.assertEqual([r["check"] for r in json.loads(self.report.read_text(encoding="utf-8")) if not r["ok"]], ["views, tolerances, reason table, PDF"])
        self.assertEqual(self.app.documents, [self.user])

    def test_the_queue_guard_decides_first(self):
        guard = types.ModuleType("solidworks_mcp.flywheel_guard")
        guard.check = lambda tool, arguments: ("[BLOCKED] 사용자가 SolidWorks를 쓰는 중입니다.", None)
        with patch.dict(sys.modules, {"solidworks_mcp.flywheel_guard": guard}):
            self.assertEqual(native_check.main([]), 2)
        self.assertFalse(self.report.exists())


if __name__ == "__main__":
    unittest.main()
