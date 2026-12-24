"""Итоговые сценарии и границы. Только временные папки и тестовые данные."""
import ctypes
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from unittest.mock import Mock, patch
from PySide6.QtCore import QStandardPaths, QEvent, Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QApplication, QMessageBox, QFileDialog
from sessionsort.engine import Session, CATEGORIES, validate_rules
from sessionsort.ui import Window, Worker, UndoWorker
from sessionsort.preferences import Preferences
from sessionsort.storage import HistoryStore
from sessionsort.platform import Hotkey, WindowsHotkey

class AcceptanceTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        QStandardPaths.setTestModeEnabled(True)

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.source = self.root / 'Источник'
        self.project = self.root / 'Проект'
        self.source.mkdir()
        self.project.mkdir()
        self.now = 0.0

    def window(self):
        window = Window(self.root / 'data', integrations=False)
        self.addCleanup(window.close)
        window.project.setText(str(self.project))
        window.add_source_path(self.source)
        return window

    def session(self, **kwargs):
        session = Session(self.project, [self.source], clock=lambda: self.now, **kwargs)
        session.start()
        self.addCleanup(session.stop)
        return session

    def test_AT01_complete_project_collection_and_persistent_report(self):
        """Новые файлы разных типов собираются; старые и исключённые остаются."""
        old = self.source / 'старый.txt'
        old.write_bytes(b'old')
        store = HistoryStore(self.root / 'history.sqlite3')
        session = self.session(store=store, patterns=['*.bak'])
        files = {'ролик.MP4': 'Video', 'звук.mp3': 'Audio', 'фото.png': 'Images', 'текст.txt': 'Documents', 'архив.zip': 'Archives', 'безрасширения': 'Other'}
        for name in files:
            (self.source / name).write_bytes(name.encode())
        (self.source / 'черновик.bak').write_bytes(b'ignore')
        session.tick()
        self.now = 2.0
        session.tick()
        session.stop()
        for name, category in files.items():
            with self.subTest(name=name):
                self.assertEqual((self.project / category / name).read_bytes(), name.encode())
                self.assertTrue((self.source / name).exists())
        self.assertFalse((self.project / 'Documents/старый.txt').exists())
        self.assertFalse((self.project / 'Other/черновик.bak').exists())
        reopened = HistoryStore(store.path)
        self.assertEqual(len(reopened.recent()), 7)
        self.assertIn('Скопировано: 6', reopened.sessions()[0]['report'])
        self.assertIn('Пропущено: 1', session.report())
        self.assertEqual(reopened.unfinished(), [])

    def test_AT02_stability_just_below_exact_and_above_boundary(self):
        for elapsed, ready in ((1.999, False), (2.0, True), (2.001, True)):
            with self.subTest(elapsed=elapsed):
                self.now = 0
                session = self.session()
                path = self.source / f'{elapsed}.txt'
                path.write_bytes(b'data')
                session.tick()
                self.now = elapsed
                session.tick()
                self.assertEqual((self.project / 'Documents' / path.name).exists(), ready)
                self.assertEqual(path.read_bytes(), b'data')
                session.stop()

    def test_AT03_changing_file_restarts_stability_interval(self):
        session = self.session()
        path = self.source / 'растёт.txt'
        path.write_bytes(b'a')
        session.tick()
        self.now = 1.999
        path.write_bytes(b'ab')
        session.tick()
        self.now = 3.0
        session.tick()
        self.assertFalse((self.project / 'Documents' / path.name).exists())
        self.now = 4.0
        session.tick()
        self.assertEqual((self.project / 'Documents' / path.name).read_bytes(), b'ab')

    def test_AT04_invalid_selection_never_starts(self):
        cases = [(self.project, [], 'copy'), (self.root / 'missing', [self.source], 'copy'), (self.project, [self.root / 'missing'], 'copy'), (self.project, [self.project], 'copy'), (self.root, [self.source], 'copy'), (self.project, [self.project / 'child'], 'copy')]
        (self.project / 'child').mkdir()
        for destination, sources, mode in cases:
            with self.subTest(destination=destination, sources=sources):
                session = Session(destination, sources, mode=mode)
                with self.assertRaises(ValueError):
                    session.start()
                self.assertFalse(session.active)
        with self.assertRaises(ValueError):
            Session(self.project, [self.source], mode='erase')

    def test_AT05_deleted_pending_file_is_error_and_next_file_succeeds(self):
        session = self.session(mode='move')
        missing = self.source / 'gone.txt'
        missing.write_bytes(b'gone')
        session.tick()
        missing.unlink()
        self.now = 3
        session.tick()
        self.assertEqual(session.operations[-1].status, 'Ошибка')
        good = self.source / 'good.txt'
        good.write_bytes(b'good')
        session.tick()
        self.now = 6
        session.tick()
        self.assertEqual((self.project / 'Documents/good.txt').read_bytes(), b'good')
        self.assertFalse(good.exists())

    def test_AT06_invalid_rules_and_long_unicode_filename(self):
        for ext in ('.', 'mp4', '.*', '../x', '.a/b', '.a\\b', '.a b', '.a\tb'):
            with self.subTest(extension=ext):
                rules = {k: [] for k in CATEGORIES}
                rules['Video'] = [ext]
                with self.assertRaises(ValueError):
                    validate_rules(rules)
        with self.assertRaises(ValueError):
            validate_rules({'Unknown': ['.txt']})
        rules = {k: [] for k in CATEGORIES}
        rules['Video'] = [' .ABC ']
        self.assertEqual(validate_rules(rules)['Video'], {'.abc'})
        session = self.session()
        name = 'ы' * 90 + '.txt'
        (self.source / name).write_bytes(b'long')
        session.tick()
        self.now = 2
        session.tick()
        self.assertEqual((self.project / 'Documents' / name).read_bytes(), b'long')

    def test_AT07_corrupt_and_mixed_settings_restore_safe_defaults(self):
        window = self.window()
        for text in ('{broken', '[]', 'null'):
            with self.subTest(text=text):
                window.settings_file.write_text(text)
                window.load_settings()
                self.assertEqual(window.options['mode'], 'copy')
        data = {'project': str(self.project), 'sources': [str(self.source), 7, {'path': str(self.root / 'gone'), 'enabled': False}], 'options': {'mode': 'move', 'rules': {'bad': ['x']}, 'patterns': ['*.bak', 5], 'notifications': 'true', 'hotkey': ''}}
        window.settings_file.write_text(json.dumps(data))
        window.load_settings()
        self.assertEqual(window.mode.currentData(), 'move')
        self.assertEqual(window.options['patterns'], ['*.bak'])
        self.assertFalse(window.options['notifications'])
        self.assertEqual(set(window.options['rules']), set(CATEGORIES))
        self.assertEqual(window.sources.count(), 2)

    def test_AT08_failed_settings_write_preserves_previous_file(self):
        window = self.window()
        self.assertTrue(window.save_settings())
        before = window.settings_file.read_bytes()
        with patch.object(Path, 'replace', side_effect=PermissionError('read only')), patch.object(QMessageBox, 'warning') as warning:
            self.assertFalse(window.save_settings())
        self.assertEqual(window.settings_file.read_bytes(), before)
        warning.assert_called_once()

    def test_AT09_preferences_reject_path_mask_and_roll_back_save_failure(self):
        window = self.window()
        window.hotkey = Mock(value='Ctrl+Alt+S')
        dialog = Preferences(window)
        self.addCleanup(dialog.reject)
        before = window.options.copy()
        dialog.patterns.setPlainText('../outside')
        with patch.object(QMessageBox, 'warning') as warning:
            dialog.apply()
        warning.assert_called_once()
        self.assertEqual(window.options, before)
        dialog.patterns.setPlainText('.bak\n\n*.tmp')
        dialog.notifications.setChecked(True)
        with patch.object(window, 'save_settings', return_value=False):
            dialog.apply()
        self.assertEqual(window.options, before)
        self.assertFalse(dialog._applied)
        dialog.apply()
        self.assertEqual(window.options['patterns'], ['*.bak', '*.tmp'])
        self.assertTrue(window.options['notifications'])
        self.assertTrue(dialog._applied)

    def test_AT10_preferences_restore_reports_registration_conflict(self):
        window = self.window()
        window.hotkey = Mock(value='Ctrl+Alt+S')
        dialog = Preferences(window)
        window.hotkey.register.side_effect = ValueError('occupied')
        with patch.object(QMessageBox, 'warning') as warning:
            dialog.reject()
        warning.assert_called_once()
        self.assertFalse(dialog._applied)

    def test_AT11_folder_dialogs_reject_overlap_and_cancel(self):
        window = self.window()
        with patch.object(QFileDialog, 'getExistingDirectory', return_value=str(self.source)), patch.object(QMessageBox, 'warning') as warning:
            window.pick_project()
        warning.assert_called_once()
        self.assertEqual(window.project.text(), str(self.project))
        with patch.object(QFileDialog, 'getExistingDirectory', return_value=str(self.project)), patch.object(QMessageBox, 'warning') as warning:
            window.pick_source()
        warning.assert_called_once()
        self.assertEqual(window.sources.count(), 1)
        second = self.root / 'second'
        second.mkdir()
        with patch.object(QFileDialog, 'getExistingDirectory', return_value=str(second)):
            window.pick_source()
        self.assertEqual(window.sources.count(), 2)
        with patch.object(QFileDialog, 'getExistingDirectory', return_value=''):
            window.pick_source()
            window.pick_project()
        self.assertEqual(window.sources.count(), 2)
        third = self.root / 'third'
        third.mkdir()
        with patch.object(QFileDialog, 'getExistingDirectory', return_value=str(third)):
            window.pick_project()
        self.assertEqual(window.project.text(), str(third))

    def test_AT12_open_project_handles_os_failure(self):
        window = self.window()
        with patch('sessionsort.ui.QDesktopServices.openUrl', return_value=False) as open_url, patch.object(QMessageBox, 'warning') as warning:
            window.open_project()
        open_url.assert_called_once()
        warning.assert_called_once()
        window.project.clear()
        with patch.object(QMessageBox, 'warning') as warning:
            window.open_project()
        warning.assert_called_once()

    def test_AT13_start_requires_selection_save_and_move_confirmation(self):
        window = self.window()
        window.sources.clear()
        with patch.object(QMessageBox, 'warning') as warning:
            window.toggle_session()
        warning.assert_called_once()
        self.assertIsNone(window.worker)
        window.add_source_path(self.source)
        with patch.object(window, 'save_settings', return_value=False):
            window.toggle_session()
        self.assertIsNone(window.worker)
        window.mode.setCurrentIndex(1)
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.No):
            window.toggle_session()
        self.assertIsNone(window.worker)
        window.undo_last()
        self.assertIsNone(window.undo_worker)

    def test_AT14_worker_reports_start_and_stop_errors(self):
        session = Mock()
        session.start.side_effect = OSError('source unavailable')
        session.stop.side_effect = OSError('history full')
        worker = Worker(session)
        failed = []
        worker.failed.connect(failed.append)
        worker.run()
        self.assertEqual(len(failed), 2)
        self.assertIn('source unavailable', failed[0])
        self.assertIn('history full', failed[1])
        session.stop.assert_called_once()

    def test_AT15_undo_worker_restores_callback_after_failure(self):
        session = self.session()
        original = Mock()
        session.on_operation = original
        worker = UndoWorker(session, 'missing')
        failed = []
        worker.failed.connect(failed.append)
        worker.run()
        self.assertEqual(len(failed), 1)
        self.assertIs(session.on_operation, original)

    def test_AT16_tray_state_close_and_busy_exit(self):
        window = self.window()
        with patch('sessionsort.ui.QSystemTrayIcon.isSystemTrayAvailable', return_value=False):
            window.setup_tray()
        self.assertIsNone(window.tray)
        with patch('sessionsort.ui.QSystemTrayIcon') as tray_class:
            tray_class.isSystemTrayAvailable.return_value = True
            window.setup_tray()
            self.assertIs(window.tray, tray_class.return_value)
            window.update_tray(True)
            self.assertEqual(window.tray_toggle.text(), 'Остановить сбор')
            window.update_tray(False)
            self.assertEqual(window.tray_toggle.text(), 'Начать сбор')
            event = QCloseEvent()
            window.closeEvent(event)
            self.assertFalse(event.isAccepted())
            window.worker = Mock()
            with patch.object(QMessageBox, 'information') as info:
                window.quit_app()
            info.assert_called_once()
            self.assertFalse(window.quitting)
            window.worker = None
            window.quitting = True
            event = QCloseEvent()
            window.closeEvent(event)
            self.assertTrue(event.isAccepted())
        window.tray = None

    def test_AT17_error_notification_and_success_notification_conditions(self):
        window = self.window()
        window.tray = Mock()
        window.tray_toggle = Mock()
        window.session = self.session()
        window.session.emit(self.source / 'x.txt', 'Ошибка', 'access denied')
        window.add_operation(vars(window.session.operations[-1]))
        self.assertTrue(window.historyToggle.isChecked())
        window.tray.showMessage.assert_called_once()
        window.tray.reset_mock()
        window.options['notifications'] = False
        window.session.emit(self.source / 'ok.txt', 'Скопировано')
        data = vars(window.session.operations[-1])
        window.add_operation(data)
        window.tray.showMessage.assert_not_called()
        window.options['notifications'] = True
        window.add_operation(data)
        window.tray.showMessage.assert_called_once()
        window.tray = None

    def test_AT18_storage_failure_translates_to_actionable_oserror(self):
        store = HistoryStore(self.root / 'history.sqlite3')
        import sqlite3
        with patch.object(store, 'connect', side_effect=sqlite3.OperationalError('database locked')):
            with self.assertRaisesRegex(OSError, 'локальную историю'):
                store.recent()

    def test_AT19_hotkey_debounce_normalization_disable_and_unsupported_os(self):
        hotkey = Hotkey()
        received = []
        hotkey.activated.connect(lambda: received.append(True))
        with patch('sessionsort.platform.time.monotonic', side_effect=[1.0, 1.499, 1.5, 1.501]):
            for _ in range(4):
                hotkey.trigger()
        self.assertEqual(len(received), 2)
        with patch('sessionsort.platform.sys.platform', 'linux'):
            with self.assertRaises(ValueError):
                hotkey.register('Ctrl+Alt+S')
        with patch('sessionsort.platform.sys.platform', 'darwin'), patch('sessionsort.platform.MacHotkey') as backend:
            hotkey.register('Ctrl+Alt+S')
            hotkey.register('ctrl + alt + s')
            backend.assert_called_once()
            hotkey.register('Ctrl+Alt+9')
            self.assertEqual(backend.call_count, 2)
            hotkey.register('')
            self.assertEqual(hotkey.value, '')
            self.assertIsNone(hotkey.backend)

    def test_AT20_windows_hotkey_message_filter_with_simulated_win32(self):
        """Контракт Win32 в изоляции; не заменяет проверку настоящей ОС."""
        from ctypes import wintypes
        app = Mock()
        lib = Mock()
        lib.RegisterHotKey.return_value = 1
        trigger = Mock()
        with patch.object(ctypes, 'WinDLL', return_value=lib, create=True), patch('sessionsort.platform.QApplication.instance', return_value=app):
            backend = WindowsHotkey(trigger, ['CTRL', 'ALT'], 'S')
            message = wintypes.MSG()
            message.message = 786
            message.wParam = backend.id
            self.assertEqual(backend.nativeEventFilter(b'windows_generic_MSG', ctypes.addressof(message)), (True, 0))
            trigger.assert_called_once()
            message.wParam = backend.id + 1
            self.assertEqual(backend.nativeEventFilter(b'windows_dispatcher_MSG', ctypes.addressof(message)), (False, 0))
            self.assertEqual(backend.nativeEventFilter(b'other', 0), (False, 0))
            backend.close()
            app.removeNativeEventFilter.assert_called_once_with(backend)
            lib.RegisterHotKey.return_value = 0
            with patch.object(ctypes, 'get_last_error', return_value=1409, create=True):
                with self.assertRaisesRegex(ValueError, '1409'):
                    WindowsHotkey(trigger, ['CTRL'], 'S')

    def test_AT21_busy_controls_prevent_source_mutation_and_close(self):
        window = self.window()
        window.worker = Mock()
        window.worker.stop_requested.is_set.return_value = False
        before = window.all_sources()
        window.add_source_path(self.root)
        window.set_all_sources(False)
        window.remove_source_item(window.sources.item(0))
        self.assertEqual(window.all_sources(), before)
        event = QCloseEvent()
        with patch.object(QMessageBox, 'information') as info:
            window.closeEvent(event)
        info.assert_called_once()
        self.assertFalse(event.isAccepted())
        window.toggle_session()
        self.assertFalse(window.toggle.isEnabled())
        window.worker = None

    def test_AT22_hotkey_does_not_toggle_behind_modal_dialog(self):
        window = self.window()
        with patch.object(window, 'toggle_session') as toggle:
            with patch('sessionsort.ui.QApplication.activeModalWidget', return_value=object()):
                window.hotkey_toggle()
            toggle.assert_not_called()
            with patch('sessionsort.ui.QApplication.activeModalWidget', return_value=None):
                window.hotkey_toggle()
            toggle.assert_called_once()

    def test_AT23_launcher_delegates_to_application(self):
        import runpy
        with patch('sessionsort.ui.run') as start:
            runpy.run_path(str(Path(__file__).resolve().parents[1] / 'main.py'), run_name='__main__')
        start.assert_called_once()

    def test_AT24_application_lock_startup_errors_and_normal_exit(self):
        from sessionsort.ui import run
        with patch('sessionsort.ui.QApplication') as application, patch('sessionsort.ui.QLockFile') as lock, patch('sessionsort.ui.Window') as window:
            lock.return_value.tryLock.return_value = False
            with patch.object(QMessageBox, 'information') as info:
                run()
            info.assert_called_once()
            window.assert_not_called()
            lock.return_value.tryLock.return_value = True
            window.side_effect = OSError('no permission')
            with patch.object(QMessageBox, 'critical') as critical:
                run()
            critical.assert_called_once()
            window.side_effect = None
            application.return_value.exec.return_value = 0
            with self.assertRaises(SystemExit) as result:
                run()
            self.assertEqual(result.exception.code, 0)
            window.return_value.show.assert_called_once()
            lock.return_value.unlock.assert_called_once()

    def test_AT25_quit_is_blocked_until_work_finishes(self):
        window = self.window()
        with patch.object(window, 'quit_app') as quit_app:
            self.assertTrue(window.eventFilter(self.app, QEvent(QEvent.Type.Quit)))
            quit_app.assert_called_once()
        with patch('sessionsort.ui.QApplication.instance', return_value=Mock()) as instance:
            window.quit_app()
            instance.return_value.quit.assert_called_once()
        self.assertTrue(window.quitting)

    def test_AT26_hotkey_mac_backend_error_and_event_contract(self):
        """Carbon проверяется по контракту, включая отказы подключения."""
        from sessionsort.platform import MacHotkey
        lib = Mock()
        lib.GetEventDispatcherTarget.return_value = 123
        lib.InstallEventHandler.return_value = -1
        with patch('sessionsort.platform.C.CDLL', return_value=lib):
            with self.assertRaisesRegex(ValueError, 'подключить'):
                MacHotkey(Mock(), ['CTRL'], 'S')
            lib.InstallEventHandler.return_value = 0
            lib.RegisterEventHotKey.return_value = -9878
            with self.assertRaisesRegex(ValueError, 'занято'):
                MacHotkey(Mock(), ['CTRL'], 'S')
            lib.RegisterEventHotKey.return_value = 0
            trigger = Mock()
            backend = MacHotkey(trigger, ['CTRL'], 'S')
            lib.GetEventParameter.return_value = -1
            self.assertEqual(backend.callback(None, None, None), -9874)

            def event_parameter(event, name, type_, size, value_size, actual_size, output):
                event_id = ctypes.cast(output, ctypes.POINTER(MacHotkey.KeyID)).contents
                event_id.signature = backend.key_id.signature
                event_id.id = backend.key_id.id
                return 0
            lib.GetEventParameter.side_effect = event_parameter
            self.assertEqual(backend.callback(None, None, None), 0)
            trigger.assert_called_once()
            backend.ref = ctypes.c_void_p(1)
            backend.handler = ctypes.c_void_p(2)
            backend.close()
            lib.UnregisterEventHotKey.assert_called_once()
            lib.RemoveEventHandler.assert_called_once()

    def test_AT27_unfinished_transfer_warning_does_not_remove_files(self):
        data = self.root / 'crash-data'
        store = HistoryStore(data / 'history.sqlite3')
        source = self.source / 'safe.txt'
        source.write_bytes(b'original')
        destination = self.project / 'safe.txt'
        destination.write_bytes(b'copy')
        store.prepare('incomplete', {'source': str(source), 'destination': str(destination)})
        with patch.object(QMessageBox, 'warning') as warning:
            window = Window(data, integrations=False)
            self.app.processEvents()
        self.addCleanup(window.close)
        warning.assert_called_once()
        self.assertIn(str(source), warning.call_args.args[2])
        self.assertEqual(source.read_bytes(), b'original')
        self.assertEqual(destination.read_bytes(), b'copy')

    def test_AT28_stale_undo_refused_and_worker_reports_successful_undo(self):
        window = self.window()
        session = self.session(store=window.store)
        path = self.source / 'undo.txt'
        path.write_bytes(b'undo')
        session.tick()
        self.now = 2
        session.tick()
        window.session = session
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.No):
            window.undo_last()
        self.assertIsNone(window.undo_worker)
        self.assertFalse(session.undo_done)
        original = session.on_operation
        worker = UndoWorker(session, session.last_success['id'])
        operations = []
        worker.operation.connect(operations.append)
        worker.run()
        self.assertTrue(session.undo_done)
        self.assertEqual(operations[-1]['status'], 'Отменено')
        self.assertIs(session.on_operation, original)
        self.assertIn('Отменено: 1', window.store.sessions()[0]['report'])

    def test_AT29_failure_state_and_historical_report_selection(self):
        window = self.window()
        with patch.object(QMessageBox, 'warning') as warning:
            window.session_failed('disk error')
        self.assertTrue(window.failure)
        warning.assert_called_once()
        session = self.session(store=window.store)
        session.stop()
        window.populate_history_scopes()
        self.assertEqual(window.history_scope.count(), 2)
        window.history_scope.setCurrentIndex(1)
        self.assertEqual(window.session_report.toPlainText(), session.report())
        window.history_scope.setCurrentIndex(0)
        self.assertEqual(window.session_report.toPlainText(), '')

    def test_AT30_shortcut_rejects_plain_keys_and_accepts_replacement(self):
        from PySide6.QtGui import QKeyEvent
        from sessionsort.shortcut import ShortcutRecorder
        recorder = ShortcutRecorder('Ctrl+Alt+S')
        recorder.begin()
        recorder.capture(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_A, Qt.KeyboardModifier.NoModifier, 'a', True, 2))
        recorder.capture(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Shift, Qt.KeyboardModifier.ShiftModifier))
        recorder.capture(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_F12, Qt.KeyboardModifier.ControlModifier))
        recorder.capture(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_A, Qt.KeyboardModifier.NoModifier, 'a'))
        self.assertEqual(recorder.value(), 'Ctrl+Alt+S')
        self.assertTrue(recorder.recording)
        recorder.capture(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier))
        self.assertFalse(recorder.recording)
        self.assertEqual(recorder.value(), 'Ctrl+Alt+S')
class PerformanceToolTests(unittest.TestCase):

    def test_report_and_stdout_use_utf8_with_legacy_console(self):
        """Русский протокол пишется при cp1252; сокращённый замер не считается полным."""
        import os
        import subprocess
        import sys
        with TemporaryDirectory() as directory:
            output = Path(directory) / 'результат.json'
            environment = dict(os.environ, PYTHONIOENCODING='cp1252', QT_QPA_PLATFORM='offscreen')
            completed = subprocess.run([sys.executable, 'tools/performance.py', '--idle-seconds', '0', '--output', str(output)],
                                       cwd=Path(__file__).resolve().parents[1], env=environment,
                                       capture_output=True, timeout=60)
            self.assertEqual(completed.returncode, 1, completed.stderr.decode('utf-8', errors='replace'))
            data = json.loads(output.read_text(encoding='utf-8'))
            console = json.loads(completed.stdout.decode('utf-8'))
            self.assertEqual(data, console)
            self.assertFalse(data['measurements']['QR-06']['full_duration'])
            self.assertIn('QR-06', data['failures'])
            self.assertIn('Исходники', data['scope'])
            self.assertEqual(len(data['diagnostics']['complete_switch_seconds']), 20)
            self.assertEqual(len(data['diagnostics']['stability_deadline_to_start_seconds']), 20)
            self.assertEqual(len(data['measurements']['QR-03']['samples_seconds']), 1)
            self.assertIn(data['measurements']['QR-03']['samples_seconds'][0], data['diagnostics']['stability_deadline_to_start_seconds'])

if __name__ == '__main__':
    unittest.main()
