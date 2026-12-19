"""Просмотр отчёта и сохранение без перезаписи существующего файла."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from PySide6.QtWidgets import QApplication, QWidget, QGroupBox
from sessionsort.report import SessionReportDialog


class ReportDialogTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.owner = QWidget()
        self.owner.session = Mock()
        self.owner.session.report.return_value = 'Отчёт о сборе\nФайлов: 2'
        self.owner.open_project = Mock()
        self.addCleanup(self.owner.close)
        self.dialog = SessionReportDialog(self.owner)
        self.addCleanup(self.dialog.close)

    def test_report_is_read_only_and_folder_action_is_available(self):
        self.assertTrue(self.dialog.text.isReadOnly())
        self.assertEqual(self.dialog.text.toPlainText(), self.owner.session.report.return_value)
        self.assertTrue(self.dialog.findChild(QGroupBox, 'reportGroup').isAncestorOf(self.dialog.text))
        self.dialog.open_button.click()
        self.owner.open_project.assert_called_once()

    def test_export_preserves_existing_file(self):
        path = Path(self.temp.name) / 'report.md'
        with patch('sessionsort.report.QFileDialog.getSaveFileName', return_value=(str(path), '')):
            self.dialog.save_report()
            self.assertEqual(path.read_text(encoding='utf-8'), self.owner.session.report.return_value)
            path.write_text('Не перезаписывать', encoding='utf-8')
            with patch('sessionsort.report.QMessageBox.warning') as warning:
                self.dialog.save_report()
            warning.assert_called_once()
            self.assertEqual(path.read_text(encoding='utf-8'), 'Не перезаписывать')
