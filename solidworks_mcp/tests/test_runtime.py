"""Job runner and lease.  python -m unittest solidworks_mcp.tests.test_runtime"""
import asyncio
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from solidworks_mcp.runtime import Lease, Runtime
from solidworks_mcp.state import replace_file
from solidworks_mcp.tests import fake_solidworks as fake


def ok(text):
    return {"success": True, "message": text, "error_code": 0, "error_name": "swSuccess"}


class LeaseTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.path = Path(self._temp.name) / "lease.json"
        self.now = [1000.0]

    def lease(self, pid):
        return Lease(self.path, pid, lambda: self.now[0])

    def test_second_process_waits_until_the_first_is_idle(self):
        other = os.getppid()                                  # a process that is certainly alive
        first, second = self.lease(other), self.lease(os.getpid())
        self.assertIsNone(first.take("desktop", "execute_python"))
        self.assertEqual(second.take("code", "render_views")["agent"], "desktop")
        first.done()
        self.now[0] += 30
        self.assertIsNotNone(second.take("code", "render_views"))
        self.now[0] += 40
        self.assertIsNone(second.take("code", "render_views"))

    def test_dead_holder_loses_the_lease(self):
        self.assertIsNone(self.lease(2 ** 22 + 12345).take("gone", "execute_python"))
        self.assertIsNone(self.lease(os.getpid()).take("code", "render_views"))

    def test_can_be_switched_off(self):
        self.lease(os.getppid()).take("desktop", "execute_python")
        os.environ["SOLIDWORKS_MCP_LEASE"] = "off"
        self.addCleanup(os.environ.pop, "SOLIDWORKS_MCP_LEASE", None)
        self.assertIsNone(self.lease(os.getpid()).take("code", "x"))


class ReplaceTests(unittest.TestCase):
    """Windows refuses to replace a file that Dropbox, a virus scanner or another process has open."""

    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.temp, self.target = Path(self._temp.name) / "a.tmp", Path(self._temp.name) / "a"
        self.temp.write_text("new")
        self.target.write_text("old")

    def test_short_lock_is_waited_out(self):
        real, refusals = os.replace, [PermissionError(), PermissionError()]

        def busy(*args):
            if refusals:
                raise refusals.pop()
            return real(*args)
        with patch("solidworks_mcp.state.os.replace", busy):
            replace_file(self.temp, self.target)
        self.assertEqual(self.target.read_text(), "new")

    def test_lasting_lock_keeps_the_old_file_and_leaves_nothing_behind(self):
        with patch("solidworks_mcp.state.os.replace", side_effect=PermissionError()):
            with self.assertRaises(PermissionError):
                replace_file(self.temp, self.target, patience=0.05)
            self.assertIsNone(Lease(self.target, 1).take("desktop", "execute_python"))        # modelling goes on without the file
        self.assertEqual([p.name for p in Path(self._temp.name).iterdir()], ["a"])
        self.assertEqual(self.target.read_text(), "old")


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.runtime = Runtime(Lease(Path(self._temp.name) / "lease.json"), wait=0.2)
        self.addCleanup(self.runtime.pool.shutdown)

    def test_everything_runs_in_one_thread(self):
        async def go():
            return [(await self.runtime.call("t", lambda: ok(threading.current_thread().name)))["message"] for _ in range(3)]
        self.assertEqual(len(set(asyncio.run(go()))), 1)

    def test_long_call_becomes_a_job_and_blocks_the_next_one(self):
        gate = threading.Event()

        async def go():
            first = await self.runtime.call("verify_model", lambda: gate.wait(5) and ok("finished"))
            self.assertIn("[RUNNING]", first["message"])
            blocked = await self.runtime.call("render_views", lambda: ok("never"))
            self.assertFalse(blocked["success"])
            self.assertIn("[BUSY]", blocked["message"])
            still = await self.runtime.result(first["data"]["job"], 0.01)
            self.assertIn("[RUNNING]", still["message"])
            gate.set()
            return await self.runtime.result(first["data"]["job"])
        self.assertEqual(asyncio.run(go())["message"], "finished")

    def test_parallel_short_calls_take_turns(self):
        async def go():
            calls = [self.runtime.call(str(i), lambda i=i: (time.sleep(0.01), ok(str(i)))[1]) for i in range(5)]
            return [r["message"] for r in await asyncio.gather(*calls)]
        self.assertEqual(asyncio.run(go()), list("01234"))

    def test_errors_are_reported_not_raised(self):
        out = asyncio.run(self.runtime.call("boom", lambda: 1 / 0))
        self.assertFalse(out["success"])
        self.assertIn("ZeroDivisionError", out["message"])

    def test_unknown_job(self):
        self.assertFalse(asyncio.run(self.runtime.result("j99"))["success"])


class DrawingPathTests(unittest.TestCase):
    def test_objects_of_pywin32_draw_exactly(self):
        fake.install_stubs()
        from solidworks_mcp import com

        class CDispatch:
            def __getattr__(self, name):
                if name.startswith("_") or name == "AddToDB":
                    raise AttributeError(name)
                return lambda *args: (name, args, self.AddToDB)
        module = types.ModuleType("win32com.client.dynamic")
        module.CDispatch = CDispatch
        with patch.dict(sys.modules, {"win32com.client.dynamic": module}):
            com.draw_exactly()
            com.draw_exactly()                                # once is enough
        manager = CDispatch()
        manager.AddToDB = False
        self.assertEqual(manager.CreatePoint(1, 2, 0), ("CreatePoint", (1, 2, 0), True))
        self.assertEqual(manager.InsertSketch(True), ("InsertSketch", (True,), False))
        self.assertFalse(manager.AddToDB)
        self.assertEqual(CDispatch().CreatePoint.func, com._exactly)


class UninterruptedTests(unittest.TestCase):
    """SolidWorks does no idle work between the calls of one job, and always does afterwards."""

    def setUp(self):
        fake.install_stubs()
        from solidworks_mcp.com import uninterrupted
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.sw = fake.App("t.prtdot")
        self.runtime = Runtime(Lease(Path(self._temp.name) / "lease.json"), around=lambda: uninterrupted(self.sw))
        self.addCleanup(self.runtime.pool.shutdown)

    def run_job(self, work):
        return asyncio.run(self.runtime.call("t", work))

    def test_only_during_the_job(self):
        self.assertEqual(self.run_job(lambda: ok(str(self.sw.CommandInProgress)))["message"], "True")
        self.assertFalse(self.sw.CommandInProgress)

    def test_back_to_normal_after_an_error(self):
        self.assertIn("ZeroDivisionError", self.run_job(lambda: 1 / 0)["message"])
        self.assertFalse(self.sw.CommandInProgress)

    def test_left_on_by_a_killed_server(self):
        self.sw.commands = 3
        self.run_job(lambda: ok("done"))
        self.assertEqual(self.sw.commands, 0)

    def test_without_solidworks(self):
        self.sw = None
        self.assertEqual(self.run_job(lambda: ok("done"))["message"], "done")

    def test_pictures_without_animation_also_while_the_view_is_still(self):
        from solidworks_mcp.com import pictures, still
        doc = fake.Part(self.sw, "part")
        with still(doc):
            with self.assertRaises(ZeroDivisionError), pictures(self.sw, doc.ActiveView):
                self.assertEqual((self.sw.numbers[38], doc.ActiveView.EnableGraphicsUpdate), (0.0, True))
                1 / 0
            self.assertEqual((self.sw.numbers[38], doc.ActiveView.EnableGraphicsUpdate), (0.5, False))
        self.assertTrue(doc.ActiveView.EnableGraphicsUpdate and doc.FeatureManager.EnableFeatureTree)


if __name__ == "__main__":
    unittest.main()
