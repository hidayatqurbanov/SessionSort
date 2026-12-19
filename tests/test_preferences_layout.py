"""Навигация и сохранность ввода в окне настроек."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock
from PySide6.QtCore import Qt, QStandardPaths
from PySide6.QtWidgets import QApplication
from sessionsort.ui import Window
from sessionsort.preferences import Preferences


class PreferencesLayoutTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        QStandardPaths.setTestModeEnabled(True)

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.owner = Window(Path(self.temp.name) / 'data', integrations=False)
        self.addCleanup(self.owner.close)
        self.owner.hotkey = Mock(value='Ctrl+Alt+S')
        self.dialog = Preferences(self.owner)
        self.addCleanup(self.dialog.reject)
        self.dialog.show()
        self.app.processEvents()

    def test_panes_have_exclusive_selection_title_and_content_height(self):
        heights = []
        for index, (title, *_rest) in enumerate(self.dialog.PANES):
            self.dialog.pane_actions[index].trigger()
            self.app.processEvents()
            self.assertEqual(self.dialog.windowTitle(), title)
            self.assertEqual(self.dialog.stack.currentIndex(), index)
            self.assertEqual([a.isChecked() for a in self.dialog.pane_actions], [i == index for i in range(3)])
            self.assertFalse(self.dialog.toolbar.isMovable())
            self.assertFalse(self.dialog.toolbar.isFloatable())
            self.assertEqual(self.dialog.stack.height(), self.dialog.stack.currentWidget().sizeHint().height())
            heights.append(self.dialog.height())
        self.assertGreater(len(set(heights)), 1)

    def test_pane_navigation_preserves_unsaved_values(self):
        self.dialog.extensions['Video'].setText('.abc')
        self.dialog.select_pane(2)
        self.dialog.patterns.setPlainText('*.bak')
        self.dialog.select_pane(1)
        self.assertEqual(self.dialog.extensions['Video'].text(), '.abc')
        self.assertEqual(self.dialog.patterns.toPlainText(), '*.bak')
        self.assertNotEqual(self.owner.options['rules']['Video'], ['.abc'])

    def test_reopening_restores_pane(self):
        self.dialog.select_pane(2)
        self.dialog.reject()
        another = Preferences(self.owner)
        try:
            self.assertEqual(another.stack.currentIndex(), 2)
        finally:
            another.reject()

    def test_settings_has_no_minimize_or_maximize_and_toolbar_button_is_available(self):
        flags = self.dialog.windowFlags()
        self.assertFalse(flags & Qt.WindowType.WindowMinimizeButtonHint)
        self.assertFalse(flags & Qt.WindowType.WindowMaximizeButtonHint)
        self.assertFalse(self.owner.preferences_button.isHidden())
        self.assertTrue(self.owner.preferences_action.isEnabled())

    def test_accessibility_checking_action_changes_actual_pane(self):
        self.dialog.pane_actions[2].setChecked(True)
        self.assertEqual(self.dialog.stack.currentIndex(), 2)
        self.assertEqual(self.dialog.windowTitle(), 'Исключения')

    def test_growing_pane_stays_inside_available_screen(self):
        available = self.dialog.screen().availableGeometry()
        self.dialog.move(available.left(), available.bottom() - self.dialog.frameGeometry().height() + 1)
        self.dialog.pane_actions[1].trigger()
        self.app.processEvents()
        self.assertTrue(available.contains(self.dialog.frameGeometry()))

    def test_settings_button_opens_preferences(self):
        from unittest.mock import patch
        with patch('sessionsort.ui.Preferences') as preferences:
            self.owner.preferences_button.click()
        preferences.assert_called_once_with(self.owner)
        preferences.return_value.exec.assert_called_once()

    def test_status_explains_missing_selection_and_readiness(self):
        self.owner.project.setText(str(Path(self.temp.name)))
        self.owner.sources.clear()
        self.owner.refresh_controls()
        self.assertEqual(self.owner.state.text(), 'Добавьте исходные папки')
        source = Path(self.temp.name) / 'source'
        source.mkdir()
        self.owner.add_source_path(source)
        self.assertEqual(self.owner.state.text(), 'Можно начать сбор файлов')
        self.owner.set_all_sources(False)
        self.assertEqual(self.owner.state.text(), 'Не выбраны папки для сбора')

    def test_related_settings_have_visible_section_containers(self):
        from PySide6.QtWidgets import QGroupBox
        for name, control in (('shortcutGroup', self.dialog.hotkey),
                              ('notificationsGroup', self.dialog.notifications),
                              ('fileTypesGroup', self.dialog.extensions['Video']),
                              ('customExclusionsGroup', self.dialog.patterns)):
            group = self.dialog.findChild(QGroupBox, name)
            self.assertIsNotNone(group)
            self.assertTrue(group.isAncestorOf(control))
