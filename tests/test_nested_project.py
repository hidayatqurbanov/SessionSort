"""Рабочий стол → проект внутри рабочего стола; обе последовательности выбора."""
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from PySide6.QtCore import QStandardPaths
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
from sessionsort.engine import Session
from sessionsort.ui import Window


class NestedProjectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        QStandardPaths.setTestModeEnabled(True)

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.desktop = self.root / 'Рабочий стол'
        self.project = self.desktop / 'Курсовая'
        self.project.mkdir(parents=True)
        self.now = 0.0

    def window(self):
        w = Window(self.root / 'data', integrations=False)
        self.addCleanup(w.close)
        return w

    def test_nested_destination_copy_move_and_undo_without_feedback(self):
        for mode in ('copy', 'move'):
            with self.subTest(mode=mode):
                project = self.project / mode
                project.mkdir()
                old = self.desktop / (mode + '-old.txt')
                old.write_bytes(b'old')
                s = Session(project, [self.desktop], mode=mode, clock=lambda: self.now)
                s.start()
                self.addCleanup(s.stop)
                new = self.desktop / (mode + '-new.txt')
                new.write_bytes(b'new')
                s.tick(); self.now += 3; s.tick()
                result = project / 'Documents' / new.name
                self.assertEqual(result.read_bytes(), b'new')
                self.assertEqual(new.exists(), mode == 'copy')
                self.assertFalse((project / 'Documents' / old.name).exists())
                # Output, unrelated subfolders and their contents are not collected.
                (project / 'inside.txt').write_bytes(b'output')
                unrelated = self.desktop / (mode + '-folder')
                unrelated.mkdir(); (unrelated / 'hidden.txt').write_bytes(b'nested')
                for _ in range(3):
                    self.now += 3; s.tick()
                self.assertEqual(len(s.operations), 1)
                self.assertEqual(s.pending, {})
                s.undo_last()
                self.assertEqual(new.read_bytes(), b'new')
                self.assertFalse(result.exists())
                self.assertEqual(old.read_bytes(), b'old')
                s.stop()

    def test_destination_itself_and_its_children_remain_invalid_sources(self):
        child = self.project / 'Documents'; child.mkdir()
        for source in (self.project, child):
            with self.subTest(source=source), self.assertRaises(ValueError):
                Session(self.project, [source]).start()

    def test_choose_project_inside_already_added_source(self):
        w = self.window()
        w.add_source_path(self.desktop)
        with patch.object(QFileDialog, 'getExistingDirectory', return_value=str(self.project)), patch.object(QMessageBox, 'warning') as warning:
            w.pick_project()
        warning.assert_not_called()
        self.assertEqual(w.project.text(), str(self.project))

    def test_choose_parent_source_after_project(self):
        w = self.window()
        w.project.setText(str(self.project))
        with patch.object(QFileDialog, 'getExistingDirectory', return_value=str(self.desktop)), patch.object(QMessageBox, 'warning') as warning:
            w.pick_source()
        warning.assert_not_called()
        self.assertEqual(w.active_sources(), [str(self.desktop)])

    def test_window_worker_collects_into_nested_project(self):
        w = self.window()
        w.project.setText(str(self.project)); w.add_source_path(self.desktop)
        w.show_report = lambda: None
        def wait_for(predicate):
            deadline = time.monotonic() + 10
            while not predicate() and time.monotonic() < deadline:
                QTest.qWait(20)
            self.assertTrue(predicate())
        try:
            with patch.object(QMessageBox, 'warning'):
                w.toggle_session(); wait_for(lambda: w.session.active)
            new = self.desktop / 'документ.txt'; new.write_bytes(b'worker')
            wait_for(lambda: bool(w.session.operations))
            self.assertEqual((self.project / 'Documents' / new.name).read_bytes(), b'worker')
            self.assertEqual(new.read_bytes(), b'worker')
            self.assertEqual(len(w.session.operations), 1)
            w.toggle_session(); wait_for(lambda: w.worker is None)
            self.assertIn('Ошибок: 0', w.session.report())
        finally:
            if w.worker:
                w.worker.stop_requested.set(); w.worker.wait(10000); self.app.processEvents()
            w.close()
