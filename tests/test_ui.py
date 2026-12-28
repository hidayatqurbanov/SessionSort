"""Проверка настоящего окна и фонового потока; работает также с offscreen Qt."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

try:
    from PySide6.QtCore import QStandardPaths, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMessageBox
    from sessionsort.ui import Window
    HAS_QT = True
except ImportError:
    HAS_QT = False


@unittest.skipUnless(HAS_QT, "Для проверки окна установите requirements.txt")
class WindowTests(unittest.TestCase):
    def test_missing_project_explains_disabled_start(self):
        self.app = QApplication.instance() or QApplication([])
        QStandardPaths.setTestModeEnabled(True)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'source'
            source.mkdir()
            window = Window(root / 'data', integrations=False)
            try:
                window.project.setText(str(root / 'missing'))
                window.add_source_path(source)
                window.refresh_controls()
                self.assertFalse(window.toggle.isEnabled())
                self.assertEqual(window.state.text(), 'Папка проекта недоступна')
            finally:
                window.close()

    def wait_for(self, predicate, seconds=8):
        for _ in range(int(seconds * 50)):
            QTest.qWait(20)
            if predicate():
                return
        self.fail('Операция не завершилась вовремя')

    def test_created_file_renamed_while_waiting_does_not_show_error(self):
        app = QApplication.instance() or QApplication([])
        QStandardPaths.setTestModeEnabled(True)
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            source, project = root / 'source', root / 'project'
            source.mkdir()
            project.mkdir()
            window = Window(root / 'data', integrations=False)
            window.project.setText(str(project))
            window.add_source_path(source)
            window.show_report = lambda: None
            window.show()
            try:
                window.toggle_session()
                self.wait_for(lambda: window.session.active)
                original = source / 'Текстовый документ.txt'
                original.write_bytes(b'new document')
                self.wait_for(lambda: original in window.session.pending)
                renamed = original.rename(source / '123.txt')
                self.wait_for(lambda: bool(window.session.last_success))
                self.wait_for(lambda: window.history.rowCount() == 1)
                self.assertEqual((project / 'Documents/123.txt').read_bytes(), b'new document')
                self.assertEqual(renamed.read_bytes(), b'new document')
                self.assertEqual(window.history.item(0, 3).text(), 'Скопировано')
                self.assertFalse(window.historyToggle.isChecked())
                self.assertNotIn('Не удается найти', window.stateHint.text())
                self.assertEqual([op.status for op in window.session.operations], ['Скопировано'])
                window.toggle_session()
                self.wait_for(lambda: window.worker is None)
                self.assertIn('Ошибок: 0', window.session.report())
            finally:
                if window.worker:
                    window.worker.stop_requested.set()
                    window.worker.wait(10000)
                    app.processEvents()
                window.close()

    def test_move_and_undo_through_window(self):
        app = QApplication.instance() or QApplication([])
        QStandardPaths.setTestModeEnabled(True)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source, project = root / 'source', root / 'project'
            source.mkdir()
            project.mkdir()
            window = Window(root / 'data', integrations=False)
            window.project.setText(str(project))
            window.sources.clear()
            window.add_source_path(source)
            window.mode.setCurrentIndex(1)
            window.show_report = lambda: None
            window.show()
            try:
                with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes):
                    window.toggle_session()
                self.wait_for(lambda: window.session.active)
                self.assertFalse(window.mode.isEnabled())
                self.assertFalse(window.sources.isEnabled())
                new = source / 'clip.mp4'
                new.write_bytes(b'video')
                self.wait_for(lambda: bool(window.session.last_success))
                self.assertFalse(new.exists())
                # Отмена работает и во время активной сессии.
                with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes):
                    window.undo_last()
                self.wait_for(lambda: window.undo_worker is None)
                self.assertEqual(new.read_bytes(), b'video')
                self.assertFalse((project / 'Video/clip.mp4').exists())
                self.assertFalse(window.undo_button.isEnabled())
                window.toggle_session()
                self.wait_for(lambda: window.worker is None)
                self.assertTrue(window.mode.isEnabled())
                self.assertIn('Отменено: 1', window.session.report())
            finally:
                if window.worker:
                    window.worker.stop_requested.set()
                    window.worker.wait(10000)
                    app.processEvents()
                if window.undo_worker:
                    window.undo_worker.wait(10000)
                    app.processEvents()
                window.close()

    def test_settings_restore_disabled_sources_and_custom_options(self):
        self.app = QApplication.instance() or QApplication([])
        QStandardPaths.setTestModeEnabled(True)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source, project = root / 'source', root / 'project'
            source.mkdir()
            project.mkdir()
            first = Window(root / 'data', integrations=False)
            first.project.setText(str(project))
            first.add_source_path(source, enabled=False)
            first.mode.setCurrentIndex(1)
            first.options.update(patterns=['*.bak'], notifications=True, hotkey='Ctrl+Alt+9')
            first.save_settings()
            first.close()
            second = Window(root / 'data', integrations=False)
            try:
                self.assertEqual(second.project.text(), str(project))
                self.assertEqual(second.active_sources(), [])
                self.assertEqual(second.mode.currentData(), 'move')
                self.assertEqual(second.options['patterns'], ['*.bak'])
                self.assertTrue(second.options['notifications'])
                self.assertFalse(second.toggle.isEnabled())
                second.sources.item(0).setCheckState(Qt.CheckState.Checked)
                self.assertTrue(second.toggle.isEnabled())
            finally:
                second.close()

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
            window.add_source_path(source)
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
                window.add_source_path(source)
                self.assertFalse(window.empty_sources.isVisible())
                self.assertFalse(window.toggle.isEnabled())
                window.project.setText(str(project))
                app.processEvents()  # Обновление геометрии и подписи выполняется при Resize.
                self.assertTrue(window.toggle.isEnabled())
                self.assertIn("project", window.open_button.text(),
                              f"button={window.open_button.size()}, font={window.open_button.font().toString()}")
                self.assertEqual(window.open_button.toolTip(), str(project))
                window.sources.setCurrentRow(0)
                QTest.mouseClick(window.sources.itemWidget(window.sources.item(0)).remove, Qt.MouseButton.LeftButton)
                self.assertEqual(window.sources.count(), 0)
                self.assertFalse(window.toggle.isEnabled())
                self.assertFalse(window.enable_all.isEnabled())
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
