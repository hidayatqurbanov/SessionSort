"""Регрессии плотности окна, размещения действий и системной палитры."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from PySide6.QtCore import QPoint, QStandardPaths, Qt
from PySide6.QtGui import QPalette, QColor
from PySide6.QtWidgets import QApplication
from sessionsort.ui import Window


class MacLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        QStandardPaths.setTestModeEnabled(True)

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.window = Window(self.root / 'data', integrations=False)
        self.window.show()
        self.addCleanup(self.window.close)

    def add(self, number):
        path = self.root / f'source-{number}'
        path.mkdir()
        self.window.add_source_path(path)

    def test_small_list_uses_less_height_and_large_list_is_bounded(self):
        for i in range(3):
            self.add(i)
        self.app.processEvents()
        small = self.window.height()
        for i in range(3, 15):
            self.add(i)
        self.app.processEvents()
        large = self.window.height()
        self.assertGreater(large, small)
        self.assertGreater(self.window.sources.verticalScrollBar().maximum(), 0)
        for i in range(15, 30):
            self.add(i)
        self.app.processEvents()
        self.assertEqual(self.window.height(), large)
        self.window.sources.clear()
        self.app.processEvents()
        self.assertLess(self.window.height(), small)

    def test_primary_action_remains_above_sources_and_history(self):
        self.app.processEvents()
        top = self.window.toggle.mapTo(self.window, QPoint(0, 0)).y()
        sources = self.window.sources.mapTo(self.window, QPoint(0, 0)).y()
        history = self.window.historyToggle.mapTo(self.window, QPoint(0, 0)).y()
        self.assertLess(top, sources)
        self.assertLess(top, history)

    def test_source_surface_follows_application_palette(self):
        self.add(0)
        original = self.app.palette()
        try:
            palette = QPalette(original)
            palette.setColor(QPalette.ColorRole.Base, QColor('#222222'))
            palette.setColor(QPalette.ColorRole.WindowText, QColor('#eeeeee'))
            self.app.setPalette(palette)
            self.window.refresh_controls()
            self.app.processEvents()
            row = self.window.sources.itemWidget(self.window.sources.item(0))
            self.assertEqual(row.palette().color(row.backgroundRole()), palette.color(QPalette.ColorRole.Base))
        finally:
            self.app.setPalette(original)

    def test_commands_are_in_toolbar_and_menu(self):
        self.assertTrue(self.window.command_toolbar.isAncestorOf(self.window.toggle))
        self.assertTrue(self.window.command_toolbar.isAncestorOf(self.window.undo_button))
        self.assertEqual(self.window.toggle_action.isEnabled(), self.window.toggle.isEnabled())
        self.assertEqual(self.window.undo_action.isEnabled(), self.window.undo_button.isEnabled())

    def test_source_label_is_clickable_and_keyboard_operable(self):
        from PySide6.QtTest import QTest
        self.add(0)
        self.app.processEvents()
        item = self.window.sources.item(0)
        row = self.window.sources.itemWidget(item)
        QTest.mouseClick(row.checkbox, Qt.MouseButton.LeftButton, pos=QPoint(45, row.checkbox.height() // 2))
        self.assertEqual(item.checkState(), Qt.CheckState.Unchecked)
        row.checkbox.setFocus()
        QTest.keyClick(row.checkbox, Qt.Key.Key_Space)
        self.assertEqual(item.checkState(), Qt.CheckState.Checked)

    def test_minimum_width_does_not_clip_main_controls(self):
        self.add(0)
        self.window.resize(self.window.minimumWidth(), self.window.height())
        self.app.processEvents()
        for control in (self.window.toggle, self.window.mode, self.window.choose_project, self.window.enable_all, self.window.disable_all):
            top_left = control.mapTo(self.window, QPoint(0, 0))
            self.assertGreaterEqual(top_left.x(), 0)
            self.assertLessEqual(top_left.x() + control.width(), self.window.width())

    def test_user_resize_is_blocked_but_history_can_expand_and_collapse(self):
        self.add(0)
        self.app.processEvents()
        compact = self.window.size()
        self.window.resize(1400, 1000)
        self.app.processEvents()
        self.assertEqual(self.window.size(), compact)
        self.assertEqual(self.window.minimumSize(), self.window.maximumSize())
        self.window.historyToggle.setChecked(True)
        self.app.processEvents()
        self.assertEqual(self.window.width(), compact.width())
        self.assertGreater(self.window.height(), compact.height())
        self.window.historyToggle.setChecked(False)
        self.app.processEvents()
        self.assertEqual(self.window.size(), compact)
        self.assertFalse(self.window.windowFlags() & Qt.WindowType.WindowMaximizeButtonHint)
        self.assertTrue(self.window.windowFlags() & Qt.WindowType.WindowMinimizeButtonHint)

    def test_related_controls_stay_together(self):
        self.app.processEvents()
        def position(control):
            return control.mapTo(self.window, QPoint(0, 0))
        folder, change = position(self.window.open_button), position(self.window.choose_project)
        self.assertLessEqual(change.x() - folder.x() - self.window.open_button.width(), 12)
        mode, explanation = position(self.window.mode), position(self.window.stateHint)
        # Native pop-up controls include an outer focus-ring margin.
        self.assertLessEqual(abs(mode.x() - explanation.x()), 4)
        self.assertLessEqual(explanation.y() - mode.y() - self.window.mode.height(), 8)
        heading, add = position(self.window.sourceCaption), position(self.window.add_source)
        self.assertLessEqual(add.x() - heading.x() - self.window.sourceCaption.width(), 12)
        self.assertTrue(self.window.undo_button.text())
        self.assertLessEqual(self.window.open_button.iconSize().width(), 16)

    def test_source_stripes_follow_sorting_removal_and_system_palette(self):
        for i in (9, 1, 4):
            self.add(i)
        original = self.app.palette()
        try:
            palette = QPalette(original)
            palette.setColor(QPalette.ColorRole.Base, QColor('#202020'))
            palette.setColor(QPalette.ColorRole.AlternateBase, QColor('#353535'))
            self.app.setPalette(palette)
            self.window.refresh_controls()
            def check_rows():
                self.app.processEvents()
                for index in range(self.window.sources.count()):
                    item = self.window.sources.item(index)
                    row = self.window.sources.itemWidget(item)
                    role = QPalette.ColorRole.AlternateBase if index % 2 else QPalette.ColorRole.Base
                    self.assertEqual(row.background_color(), palette.color(role))
                    image = row.grab().toImage()
                    self.assertEqual(image.pixelColor(row.width() // 2, row.height() // 2), palette.color(role), f'row={index}, rect={row.rect()}, background={row.backgroundRole()}')
            check_rows()
            self.window.remove_source_item(self.window.sources.item(0))
            check_rows()
        finally:
            self.app.setPalette(original)

    def test_alternate_background_stays_subtle_in_light_and_dark_palettes(self):
        from sessionsort.ui import source_background
        for base, alternate, text in (('#171717', '#ffffff', '#eeeeee'), ('#ffffff', '#ffffff', '#111111')):
            palette = QPalette(self.app.palette())
            palette.setColor(QPalette.ColorRole.Base, QColor(base))
            palette.setColor(QPalette.ColorRole.AlternateBase, QColor(alternate))
            palette.setColor(QPalette.ColorRole.Text, QColor(text))
            stripe = source_background(palette, 1)
            self.assertNotEqual(stripe, QColor(base))
            self.assertLess(abs(stripe.lightnessF() - QColor(base).lightnessF()), 0.1)

    def test_setup_has_two_full_width_cards_with_clear_boundaries(self):
        from PySide6.QtWidgets import QGroupBox, QLabel
        self.app.processEvents()
        destination = self.window.findChild(QGroupBox, 'destinationGroup')
        processing = self.window.findChild(QGroupBox, 'processingGroup')
        sources = self.window.findChild(QGroupBox, 'sourcesGroup')
        self.assertTrue(destination.isAncestorOf(self.window.open_button))
        self.assertTrue(destination.isAncestorOf(self.window.choose_project))
        self.assertTrue(processing.isAncestorOf(self.window.mode))
        self.assertTrue(processing.isAncestorOf(self.window.stateHint))
        self.assertTrue(sources.isAncestorOf(self.window.sources))
        self.assertEqual(destination.y(), processing.y())
        self.assertEqual(destination.height(), processing.height())
        self.assertLessEqual(abs(destination.width() - processing.width()), 1)
        self.assertLess(destination.geometry().right(), processing.geometry().left())
        self.assertGreater(destination.width() + processing.width(), self.window.width() * 0.85)
        for name, control in (('projectCaption', self.window.open_button), ('modeCaption', self.window.mode)):
            label = self.window.findChild(QLabel, name)
            self.assertLess(label.mapTo(self.window, QPoint(0, 0)).y(), control.mapTo(self.window, QPoint(0, 0)).y())

    def test_source_panel_orders_header_list_and_selection_footer(self):
        self.add(0)
        self.app.processEvents()
        y = lambda widget: widget.mapTo(self.window, QPoint(0, 0)).y()
        self.assertLess(y(self.window.sourceCaption), y(self.window.sources))
        self.assertGreater(y(self.window.source_count), y(self.window.sources) + self.window.sources.height() - 1)
        self.assertGreater(y(self.window.enable_all), y(self.window.sources) + self.window.sources.height() - 1)
        self.assertEqual(self.window.toggle.text(), 'Начать сбор')
        self.window.set_all_sources(False)
        self.assertFalse(self.window.toggle.isEnabled())
        self.assertEqual(self.window.state.text(), 'Выберите папку для файлов')
        self.assertIn('отметьте хотя бы одну папку', self.window.source_help.text())

    def test_collection_controls_are_grouped_left_and_undo_is_separate(self):
        self.app.processEvents()
        def x(widget):
            return widget.mapTo(self.window, QPoint(0, 0)).x()
        self.assertLess(x(self.window.toggle), x(self.window.preferences_button))
        self.assertLess(x(self.window.preferences_button), x(self.window.undo_button))
        self.assertEqual(x(self.window.state), x(self.window.toggle))
