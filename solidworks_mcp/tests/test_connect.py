"""How SolidWorks is found and started.  python -m unittest solidworks_mcp.tests.test_connect"""
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from solidworks_mcp.tests import fake_solidworks as fake

fake.install_stubs()

import win32com.client  # noqa: E402

from solidworks_mcp.automation import SolidWorksAutomation, base  # noqa: E402


class ConnectTests(unittest.TestCase):
    """The user's own SolidWorks: the running one, or one started as from the desktop; never through Dispatch()."""

    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        exe = Path(self._temp.name) / "SLDWORKS.exe"
        exe.write_text("")
        self.app, self.running, self.processes, self.started = fake.App("t.prtdot"), False, [], []
        self.automation = SolidWorksAutomation()
        self.automation._sw_exe_path = str(exe)
        self.automation._config = types.SimpleNamespace(exe_path="auto", startup_timeout=0.2, connection_retry_interval=0.01)

        def active(name):
            if not self.running:
                raise OSError("not in the running object table")
            return self.app

        def popen(command, **options):
            self.started.append(command)
            self.running = True
        wmi = types.SimpleNamespace(ExecQuery=lambda query: [types.SimpleNamespace(CommandLine=c) for c in self.processes])
        for target, name, new in ((win32com.client, "GetActiveObject", active), (base.subprocess, "Popen", popen)):
            patcher = patch.object(target, name, new)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(win32com.client, "GetObject", lambda moniker: wmi, create=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_running_one_is_used(self):
        self.running = True
        out = self.automation.connect()
        self.assertEqual((out["success"], out["data"]["edition"], out["data"]["launched"], self.started), (True, "Premium", False, []))
        self.assertIn("SOLIDWORKS Premium 33.1.0", out["message"])

    def test_started_through_the_shell_when_none_runs(self):
        out = self.automation.connect()                       # Dispatch() of the stub would raise
        self.assertEqual(self.started, [["explorer.exe", self.automation._sw_exe_path]])
        self.assertTrue(out["data"]["launched"] and self.automation.is_connected)

    def test_no_second_one_while_the_first_is_starting(self):
        self.processes = ['"C:\\SOLIDWORKS\\SLDWORKS.exe" ']
        self.assertFalse(self.automation.connect()["success"])
        self.assertEqual((self.started, self.automation.is_connected), ([], False))

    def test_a_hidden_automation_server_does_not_count(self):
        self.processes = ["C:\\SOLIDW~1\\SLDWORKS.exe -Embedding"]
        self.assertTrue(self.automation.connect()["success"])
        self.assertEqual(len(self.started), 1)

    def test_waits_until_start_up_is_complete(self):
        self.running, self.app.StartupProcessCompleted = True, False
        self.assertIn("did not finish starting", self.automation.connect()["message"])


if __name__ == "__main__":
    unittest.main()
