"""Version control: store, comparison, restore and release.  python -m unittest solidworks_mcp.tests.test_revision

Runs without SolidWorks. Documents are stand-ins (fake_solidworks.py), so nothing here proves behaviour of
SolidWorks itself.
"""
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path

from solidworks_mcp.tests import fake_solidworks as fake

fake.install_stubs()

from solidworks_mcp.revision import diff, service, store  # noqa: E402
from solidworks_mcp.revision.store import Project, RevisionError, next_release  # noqa: E402

HAS_KERNEL = importlib.util.find_spec("OCP") is not None


def capture(width=80.0, pitch=60.0, extra=(), **more):
    return {"type": "part", "features": [
        {"name": "plate sketch", "type": "ProfileFeature", "sketch": "fully",
         "dims": [{"name": "width@plate sketch", "value": width, "kind": "length"}]},
        {"name": "bolts sketch", "type": "ProfileFeature", "sketch": "fully",
         "dims": [{"name": "pitch_x@bolts sketch", "value": pitch, "kind": "length"}]}, *extra], **more}


class Folder(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name) / "bracket"
        self.root.mkdir()

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())
        return path


class StoreTests(Folder):
    def test_save_restore_is_byte_exact_and_reuses_unchanged_files(self):
        self.write("plate.SLDPRT", "one")
        self.write("ref/motor.step", "motor")
        self.write("notes.txt", "not tracked")
        self.write("_archive/old.SLDPRT", "not tracked")
        out = service.init(str(self.root))
        project = Project(self.root)
        self.assertEqual(sorted(project.load()["files"]), ["plate.SLDPRT", "ref/motor.step"])
        self.write("plate.SLDPRT", "two")
        self.assertEqual(service.save(project, None, "두께를 키움")["version"], 2)
        self.assertEqual(len(list((self.root / ".cadrev/objects").glob("*/*"))), 3)
        back = service.restore(project, None, 1)
        self.assertEqual(Path(back["folder"], "plate.SLDPRT").read_bytes(), b"one")
        self.assertEqual((self.root / "plate.SLDPRT").read_bytes(), b"two")
        self.assertIn("버전 관리를 시작했어요", out["text"])

    def test_nothing_changed_makes_no_version_and_a_reason_is_required(self):
        self.write("plate.SLDPRT", "one")
        service.init(str(self.root))
        project = Project(self.root)
        self.assertFalse(service.save(project, None, "다시 저장")["changed"])
        with self.assertRaises(RevisionError):
            service.save(project, None, "")

    def test_replace_keeps_the_present_state_as_its_own_version(self):
        self.write("plate.SLDPRT", "one")
        service.init(str(self.root))
        project = Project(self.root)
        self.write("plate.SLDPRT", "two, never saved")
        service.restore(project, None, 1, mode="replace")
        self.assertEqual((self.root / "plate.SLDPRT").read_bytes(), b"one")
        kept = project.load(2)
        self.assertEqual(project._object(kept["files"]["plate.SLDPRT"]["sha256"]).read_bytes(), b"two, never saved")
        self.assertEqual(project.load(3)["restored_from"], 1)

    def test_damaged_store_is_detected(self):
        self.write("plate.SLDPRT", "one")
        service.init(str(self.root))
        project = Project(self.root)
        sha = project.load()["files"]["plate.SLDPRT"]["sha256"]
        project._object(sha).write_bytes(b"other")
        with self.assertRaisesRegex(RevisionError, "damaged"):
            service.restore(project, None, 1)

    def test_nested_projects_and_drives_are_refused(self):
        self.write("a.SLDPRT", "1")
        service.init(str(self.root))
        (self.root / "sub").mkdir()
        with self.assertRaises(RevisionError):
            Project.init(self.root / "sub")
        with self.assertRaises(RevisionError):
            Project.init(Path(self.root.anchor))


class ReleaseTests(Folder):
    def test_names(self):
        self.assertEqual([next_release([]), next_release(["A"]), next_release(list("ABCDEFGH"))], ["A", "B", "J"])
        self.assertEqual(next_release(["v0.0.3"]), "v0.0.4")
        self.assertEqual(next_release(["v0.0.3"], interface_change=True), "v0.1.0")

    def test_release_needs_the_users_words_and_cannot_be_changed(self):
        self.write("plate.SLDPRT", "one")
        service.init(str(self.root))
        project = Project(self.root)
        with self.assertRaisesRegex(RevisionError, "approval"):
            service.release(project, None)
        out = service.release(project, None, approval="이대로 발주해", approved_by="홍길동")
        self.assertEqual(out["revision"], "A")
        frozen = Path(out["folder"], "plate.SLDPRT")
        self.assertFalse(os.access(frozen, os.W_OK) and os.name == "nt")
        self.assertEqual(frozen.stat().st_mode & 0o222, 0)
        self.assertIn("이대로 발주해", Path(out["folder"], "RELEASE.md").read_text(encoding="utf-8"))
        with self.assertRaisesRegex(RevisionError, "already released"):
            service.release(project, None, approval="또 확정", approved_by="홍길동")
        self.assertIn("**Rev A**", (self.root / ".cadrev/HISTORY.md").read_text(encoding="utf-8"))
        for path in Path(out["folder"]).rglob("*"):
            os.chmod(path, 0o666)                               # lets Windows clean the folder up

    def test_changed_mounting_dimension_raises_the_middle_number(self):
        (self.root / "v0.0.3").mkdir()
        self.write("plate.SLDPRT", "one")
        service.init(str(self.root))
        project = Project(self.root)
        first = service.release(project, None, approval="좋아", approved_by="홍길동")
        self.assertEqual(first["revision"], "v0.0.3")
        self.write("plate.SLDPRT", "two")
        service.save(project, None, "볼트 간격 변경")
        for number, pitch in ((1, 60.0), (2, 65.0)):
            project.add_capture(project.load(number)["files"]["plate.SLDPRT"]["sha256"], capture(pitch=pitch))
        second = service.release(project, None, approval="좋아", approved_by="홍길동")
        self.assertEqual(second["revision"], "v0.1.0")
        self.assertTrue(second["interface_change"])
        for path in (self.root / "releases").rglob("*"):
            os.chmod(path, 0o777)


class DiffTests(unittest.TestCase):
    def test_dimension_feature_and_mass_changes(self):
        a = capture(mass={"mass_kg": 0.4})
        b = capture(width=90.0, pitch=65.0, extra=[{"name": "rib", "type": "Extrusion"}], mass={"mass_kg": 0.5})
        changes = diff.compare_captures(a, b, store.DEFAULT_INTERFACES)
        text = "\n".join(c["text"] for c in changes)
        self.assertIn("width@plate sketch 80 → 90 mm", text)
        self.assertIn("+ rib", text)
        self.assertIn("질량 0.4 → 0.5 kg (+25.0%)", text)
        flagged = [c["name"] for c in changes if c.get("interface")]
        self.assertEqual(flagged, ["pitch_x@bolts sketch"])

    def test_equal_captures_have_no_changes(self):
        self.assertEqual(diff.compare_captures(capture(), capture()), [])


if __name__ == "__main__":
    unittest.main()
