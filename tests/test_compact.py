"""Проверки списка источников и единой панели операций."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from PySide6.QtCore import Qt, QStandardPaths
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from sessionsort.ui import Window, source_path
from sessionsort.engine import Session


class CompactTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        QStandardPaths.setTestModeEnabled(True)

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.project = self.root / 'project'
        self.project.mkdir()
        self.window = Window(self.root / 'data', integrations=False)
        self.window.project.setText(str(self.project))
        self.window.show()
        self.addCleanup(self.window.close)

    def add(self, name, enabled=True):
        path = self.root / name
        path.mkdir(exist_ok=True)
        self.window.add_source_path(path, enabled)
        return path

    def test_fifteen_sources_scroll_and_bulk_settings_survive_restart(self):
        for number in reversed(range(15)):
            self.add(f'Папка {number + 1}', enabled=number < 12)
        self.app.processEvents()
        window = self.window
        height = window.height()
        self.assertEqual(window.source_count.text(), 'Выбрано папок: 12 из 15')
        self.assertGreater(window.sources.verticalScrollBar().maximum(), 0)
        self.assertEqual(Path(source_path(window.sources.item(1))).name, 'Папка 2')
        QTest.mouseClick(window.disable_all, Qt.MouseButton.LeftButton)
        self.assertEqual(window.active_sources(), [])
        self.assertFalse(window.toggle.isEnabled())
        QTest.mouseClick(window.enable_all, Qt.MouseButton.LeftButton)
        self.assertEqual(len(window.active_sources()), 15)
        self.assertTrue(window.toggle.isEnabled())
        self.assertEqual(window.height(), height)
        saved = json.loads(window.settings_file.read_text())
        self.assertTrue(all(source['enabled'] for source in saved['sources']))
        second = Window(self.root / 'data', integrations=False)
        try:
            self.assertEqual(len(second.active_sources()), 15)
            self.assertEqual(second.source_count.text(), 'Выбрано папок: 15 из 15')
        finally:
            second.close()

    def test_minus_removes_source_without_deleting_folder_or_files(self):
        path = self.add('Материалы')
        original = path / 'important.txt'
        original.write_bytes(b'keep me')
        row = self.window.sources.itemWidget(self.window.sources.item(0))
        QTest.mouseClick(row.remove, Qt.MouseButton.LeftButton)
        self.assertEqual(self.window.sources.count(), 0)
        self.assertEqual(original.read_bytes(), b'keep me')
        self.assertFalse(self.window.enable_all.isEnabled())
        self.assertFalse(self.window.disable_all.isEnabled())

    def test_row_checkbox_updates_model_and_settings(self):
        self.add('Загрузки')
        item = self.window.sources.item(0)
        row = self.window.sources.itemWidget(item)
        QTest.mouseClick(row.checkbox, Qt.MouseButton.LeftButton)
        self.assertEqual(item.checkState(), Qt.CheckState.Unchecked)
        self.assertEqual(self.window.source_count.text(), 'Выбрано папок: 0 из 1')
        self.assertFalse(json.loads(self.window.settings_file.read_text())['sources'][0]['enabled'])

    def test_russian_alphabet_and_duplicate_paths(self):
        for name in ('Журнал', 'Ёж', 'Еда'):
            self.add(name)
        self.window.add_source_path(self.root / 'Еда')
        names = [Path(source_path(self.window.sources.item(i))).name for i in range(3)]
        self.assertEqual(names, ['Еда', 'Ёж', 'Журнал'])
        self.assertEqual(self.window.sources.count(), 3)

    def test_previous_session_report_available_in_operations_panel(self):
        source = self.add('Загрузки')
        session = Session(self.project, [source], stable_seconds=0, store=self.window.store)
        session.start()
        (source / 'note.txt').write_text('hello')
        session.tick()
        session.stop()
        self.window.populate_history_scopes()
        self.window.historyToggle.setChecked(True)
        self.window.history_scope.setCurrentIndex(1)
        self.app.processEvents()
        self.assertTrue(self.window.session_report.isVisible())
        self.assertFalse(self.window.history.isVisible())
        self.assertIn('Скопировано: 1', self.window.session_report.toPlainText())
        self.window.history_scope.setCurrentIndex(0)
        self.assertTrue(self.window.history.isVisible())
