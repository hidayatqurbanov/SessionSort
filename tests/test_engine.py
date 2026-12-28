from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from sessionsort.engine import Session, category_for


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.source = base / "in"
        self.project = base / "project"
        self.source.mkdir()
        self.project.mkdir()
        self.now = 0.0
        self.session = Session(self.project, [self.source], clock=lambda: self.now)

    def settle(self):
        self.session.tick()
        self.now += 3
        self.session.tick()

    def test_existing_files_are_not_processed(self):
        (self.source / "old.mp3").write_bytes(b"old")
        self.session.start()
        self.settle()
        self.assertEqual(list(self.project.iterdir()), [])

    def test_copy_preserves_original_and_bytes(self):
        self.session.start()
        original = self.source / "track.MP3"
        original.write_bytes(b"audio")
        self.settle()
        self.assertEqual((self.project / "Audio/track.MP3").read_bytes(), b"audio")
        self.assertEqual(original.read_bytes(), b"audio")
        self.assertEqual(self.session.operations[-1].status, "Скопировано")

    def test_waits_for_stability(self):
        self.session.start()
        original = self.source / "video.mp4"
        original.write_bytes(b"a")
        self.session.tick()
        self.now += 3
        original.write_bytes(b"ab")
        self.session.tick()
        self.assertFalse((self.project / "Video").exists())
        self.now += 3
        self.session.tick()
        self.assertEqual((self.project / "Video/video.mp4").read_bytes(), b"ab")

    def test_collision_preserves_existing(self):
        (self.project / "Images").mkdir()
        (self.project / "Images/pic.png").write_bytes(b"first")
        self.session.start()
        (self.source / "pic.png").write_bytes(b"second")
        self.settle()
        self.assertEqual((self.project / "Images/pic.png").read_bytes(), b"first")
        self.assertEqual((self.project / "Images/pic (1).png").read_bytes(), b"second")

    def test_ignored_files_are_logged_once(self):
        self.session.start()
        for name in ("a.part", "b.crdownload", ".DS_Store"):
            (self.source / name).write_bytes(b"ignored")
        self.settle()
        self.settle()
        self.assertEqual(len(self.session.operations), 3)
        self.assertTrue(all(op.status == "Пропущено" for op in self.session.operations))
        self.assertEqual(list(self.project.iterdir()), [])

    def test_unknown_extension_goes_to_other(self):
        self.session.start()
        (self.source / "file.unknown").write_bytes(b"x")
        self.settle()
        self.assertTrue((self.project / "Other/file.unknown").exists())

    def test_off_session_does_not_process(self):
        self.session.start()
        self.session.stop()
        (self.source / "off.txt").write_bytes(b"x")
        self.settle()
        self.assertEqual(list(self.project.iterdir()), [])

    def test_source_inside_project_rejected(self):
        nested = self.source / "project"
        nested.mkdir()
        with self.assertRaises(ValueError):
            Session(self.source, [nested]).start()

    def test_multiple_sources(self):
        second = self.source.parent / "second"
        second.mkdir()
        self.session = Session(self.project, [self.source, second], clock=lambda: self.now)
        self.session.start()
        (self.source / "a.mp3").write_bytes(b"a")
        (second / "b.pdf").write_bytes(b"b")
        self.settle()
        self.assertTrue((self.project / "Audio/a.mp3").exists())
        self.assertTrue((self.project / "Documents/b.pdf").exists())

    def test_copy_failure_removes_partial_keeps_original(self):
        self.session.start()
        original = self.source / "notes.txt"
        original.write_bytes(b"important")
        with patch("sessionsort.engine.os.fsync", side_effect=OSError("test disk full")):
            self.settle()
        self.assertEqual(original.read_bytes(), b"important")
        self.assertEqual(list((self.project / "Documents").iterdir()), [])
        self.assertEqual(self.session.operations[-1].status, "Ошибка")

    def test_report_counts_and_bytes(self):
        self.session.start()
        (self.source / "x.wav").write_bytes(b"123")
        (self.source / "x.tmp").write_bytes(b"ignored")
        self.settle()
        self.session.stop()
        report = self.session.report()
        self.assertIn("Скопировано: 1", report)
        self.assertIn("Пропущено: 1", report)
        self.assertIn("Объём: 3 байт", report)

    def test_subfolders_not_traversed(self):
        self.session.start()
        child = self.source / "child"
        child.mkdir()
        (child / "x.mp3").write_bytes(b"x")
        self.settle()
        self.assertEqual(list(self.project.iterdir()), [])

    def test_classification(self):
        for name, expected in (("x.MOV", "Video"), ("x.zip", "Archives"),
                               ("x.pdf", "Documents"), ("file", "Other")):
            self.assertEqual(category_for(Path(name)), expected)

    def test_repeated_ticks_do_not_duplicate(self):
        self.session.start()
        (self.source / "x.mp3").write_bytes(b"x")
        self.settle()
        self.settle()
        self.assertEqual(len(list((self.project / "Audio").iterdir())), 1)

    def test_stop_request_discards_pending_before_copy(self):
        self.session.start()
        (self.source / "x.mp3").write_bytes(b"x")
        self.session.tick()
        self.now += 3
        self.session.tick(lambda: True)
        self.assertEqual(list(self.project.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
