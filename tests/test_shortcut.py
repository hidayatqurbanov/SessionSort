"""Запись сочетаний, отмена настройки и восстановление регистрации."""

import sys
import unittest
from unittest.mock import Mock, patch
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget, QMessageBox
from sessionsort.shortcut import ShortcutRecorder
from sessionsort.preferences import Preferences
from sessionsort.engine import CATEGORIES


class ShortcutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.field = ShortcutRecorder('Ctrl+Alt+S')
        self.field.show()
        self.addCleanup(self.field.close)

    def test_click_and_chord_replaces_entire_value(self):
        QTest.mouseClick(self.field, Qt.MouseButton.LeftButton)
        physical_control = Qt.KeyboardModifier.MetaModifier if sys.platform == 'darwin' else Qt.KeyboardModifier.ControlModifier
        QTest.keyClick(self.field, Qt.Key.Key_K, physical_control | Qt.KeyboardModifier.AltModifier)
        self.assertEqual(self.field.value(), 'Ctrl+Alt+K')
        self.assertFalse(self.field.recording)

    def test_invalid_input_does_not_edit_letters(self):
        self.field.begin()
        QTest.keyClick(self.field, Qt.Key.Key_A)
        self.assertEqual(self.field.value(), 'Ctrl+Alt+S')
        QTest.keyClick(self.field, Qt.Key.Key_F1, Qt.KeyboardModifier.AltModifier)
        self.assertEqual(self.field.value(), 'Ctrl+Alt+S')

    def test_backspace_clears_whole_chord(self):
        self.field.begin()
        QTest.keyClick(self.field, Qt.Key.Key_Backspace)
        self.assertEqual(self.field.value(), '')

    def test_escape_cancels_capture(self):
        self.field.begin()
        QTest.keyClick(self.field, Qt.Key.Key_Escape)
        self.assertEqual(self.field.value(), 'Ctrl+Alt+S')
        self.assertFalse(self.field.recording)

    def owner(self):
        owner = QWidget()
        owner.options = dict(hotkey='Ctrl+Alt+S', notifications=False, patterns=[],
                             rules={k: sorted(v) for k, v in CATEGORIES.items()})
        owner.hotkey = Mock(value='Ctrl+Alt+S')
        owner.centralWidget = lambda: owner
        owner.save_settings = Mock(return_value=True)
        self.addCleanup(owner.close)
        return owner

    def test_cancel_restores_suspended_binding(self):
        owner = self.owner()
        dialog = Preferences(owner)
        owner.hotkey.close.assert_called_once()
        dialog.reject()
        owner.hotkey.register.assert_called_once_with('Ctrl+Alt+S')

    def test_save_applies_recorded_chord(self):
        owner = self.owner()
        dialog = Preferences(owner)
        dialog.hotkey.begin()
        QTest.keyClick(dialog.hotkey, Qt.Key.Key_K, Qt.KeyboardModifier.AltModifier)
        dialog.apply()
        owner.hotkey.register.assert_called_once_with('Alt+K')
        self.assertEqual(owner.options['hotkey'], 'Alt+K')
        owner.save_settings.assert_called_once()

    def test_conflict_does_not_save_new_binding(self):
        owner = self.owner()
        dialog = Preferences(owner)
        owner.hotkey.register.side_effect = ValueError('Сочетание занято')
        with patch.object(QMessageBox, 'warning') as warning:
            dialog.apply()
        warning.assert_called_once()
        owner.save_settings.assert_not_called()
        owner.hotkey.register.side_effect = None
        dialog.reject()


if __name__ == '__main__':
    unittest.main()
