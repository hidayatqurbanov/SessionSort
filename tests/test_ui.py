"""Проверка настоящего окна и фонового потока; работает также с offscreen Qt."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

try:
    from PySide6.QtCore import QStandardPaths, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from sessionsort.ui import Window
    HAS_QT = True
except ImportError:
    HAS_QT = False


@unittest.skipUnless(HAS_QT, "Для проверки окна установите requirements.txt")
class WindowTests(unittest.TestCase):
    def test_session_copies_in_background_and_finishes(self):
        app = QApplication.instance() or QApplication([])
        app.setApplicationName("SessionSortTests")
        QStandardPaths.setTestModeEnabled(True)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source, project = root / "source", root / "project"
            source.mkdir()
            project.mkdir()
            (source / "old.mp3").write_bytes(b"old")
            window = Window()
            window.settings_file = root / "settings.json"
            window.project.setText(str(project))
            window.sources.clear()
            window.sources.addItem(str(source))
            reports = []
            window.show_report = lambda: reports.append(window.session.report())
            window.show()
            window.toggle_session()
            try:
                for _ in range(100):
                    QTest.qWait(20)
                    if window.session.active:
                        break
                self.assertTrue(window.session.active)
                new = source / "new.mp3"
                new.write_bytes(b"audio")
                for _ in range(250):
                    QTest.qWait(20)
                    if window.history.rowCount():
                        break
                self.assertEqual((project / "Audio/new.mp3").read_bytes(), b"audio")
                self.assertFalse((project / "Audio/old.mp3").exists())
                self.assertEqual(new.read_bytes(), b"audio")
                if os.environ.get("SESSIONSORT_PREVIEW"):
                    window.grab().save(os.environ["SESSIONSORT_PREVIEW"])
                window.toggle_session()
                for _ in range(100):
                    QTest.qWait(20)
                    if window.worker is None:
                        break
                self.assertIsNone(window.worker)
                self.assertEqual(len(reports), 1)
                self.assertIn("Скопировано: 1", reports[0])
                self.assertTrue(window.choose_project.isEnabled())
            finally:
                if window.worker:
                    window.worker.stop_requested.set()
                    window.worker.wait(10000)
                    app.processEvents()
                window.close()

    def test_start_readiness_and_source_removal(self):
        app = QApplication.instance() or QApplication([])
        app.setApplicationName("SessionSortTests")
        QStandardPaths.setTestModeEnabled(True)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source, project = root / "source", root / "project"
            source.mkdir()
            project.mkdir()
            window = Window()
            window.settings_file = root / "settings.json"
            window.project.clear()
            window.sources.clear()
            window.show()
            try:
                self.assertFalse(window.toggle.isEnabled())
                self.assertTrue(window.empty_sources.isVisible())
                window.sources.addItem(str(source))
                self.assertFalse(window.empty_sources.isVisible())
                self.assertFalse(window.toggle.isEnabled())
                window.project.setText(str(project))
                self.assertTrue(window.toggle.isEnabled())
                self.assertIn("project", window.choose_project.text())
                window.sources.setCurrentRow(0)
                QTest.mouseClick(window.remove_source, Qt.MouseButton.LeftButton)
                self.assertEqual(window.sources.count(), 0)
                self.assertFalse(window.toggle.isEnabled())
                self.assertFalse(window.remove_source.isEnabled())
            finally:
                window.close()

    def test_history_disclosure_returns_to_compact_window(self):
        app = QApplication.instance() or QApplication([])
        app.setApplicationName("SessionSortTests")
        QStandardPaths.setTestModeEnabled(True)
        window = Window()
        window.show()
        app.processEvents()
        try:
            compact_height = window.height()
            self.assertFalse(window.history.isVisible())
            QTest.mouseClick(window.historyToggle, Qt.MouseButton.LeftButton)
            app.processEvents()
            self.assertTrue(window.history.isVisible())
            self.assertGreater(window.height(), compact_height)
            QTest.mouseClick(window.historyToggle, Qt.MouseButton.LeftButton)
            app.processEvents()
            self.assertFalse(window.history.isVisible())
            self.assertEqual(window.height(), compact_height)
        finally:
            window.close()


if __name__ == "__main__":
    unittest.main()
