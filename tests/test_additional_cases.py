"""Дополнительные отказы, восстановление настроек и граничные действия интерфейса."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock
import runpy
import unittest
from unittest.mock import Mock, patch
from PySide6.QtCore import QEvent, QStandardPaths, Qt
from PySide6.QtGui import QFocusEvent
from PySide6.QtWidgets import QApplication, QMessageBox, QFileDialog, QListWidgetItem
from sessionsort.engine import Session, signature, digest
from sessionsort.platform import Hotkey, MAC_KEY_CODES
from sessionsort.ui import Window, Worker, UndoWorker
from sessionsort.shortcut import ShortcutRecorder
from sessionsort.report import SessionReportDialog


class AdditionalCases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        QStandardPaths.setTestModeEnabled(True)

    def setUp(self):
        self.temp = TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.source = self.root / 'Источник'; self.project = self.root / 'Проект'
        self.source.mkdir(); self.project.mkdir()
        self.now = 0.0

    def session(self, mode='move'):
        s = Session(self.project, [self.source], mode=mode, clock=lambda: self.now)
        s.start(); self.addCleanup(s.stop)
        return s

    def window(self, data=None):
        w = Window(data or self.root / 'data', integrations=False)
        self.addCleanup(w.close)
        return w

    def file(self):
        p = self.source / 'материал.txt'; p.write_bytes(b'original data'); return p

    def test_importing_entry_point_does_not_launch_application(self):
        import sessionsort.ui
        with patch.object(sessionsort.ui, 'run') as start:
            runpy.run_path(str(Path(sessionsort.ui.__file__).resolve().parents[1] / 'main.py'), run_name='import_check')
        start.assert_not_called()

    def test_copy_before_session_start_preserves_original(self):
        s = Session(self.project, [self.source], mode='move')
        p = self.file(); s.copy_file(p, signature(p))
        self.assertEqual(p.read_bytes(), b'original data')
        self.assertEqual(list(self.project.iterdir()), [])
        self.assertEqual(s.operations[-1].status, 'Ошибка')
        self.assertIn('не подготовлены', s.operations[-1].detail)

    def test_modified_source_before_copy_is_rejected(self):
        s = self.session(); p = self.file(); expected = signature(p)
        p.write_bytes(b'changed original data')
        s.copy_file(p, expected)
        self.assertEqual(p.read_bytes(), b'changed original data')
        self.assertFalse((self.project / 'Documents' / p.name).exists())
        self.assertIn('перед копированием', s.operations[-1].detail)

    def test_stat_failure_on_new_destination_does_not_delete_unknown_file(self):
        s = self.session(); p = self.file()
        with patch('sessionsort.engine.os.fstat', side_effect=OSError('fstat unavailable')):
            s.copy_file(p, signature(p))
        self.assertEqual(p.read_bytes(), b'original data')
        self.assertEqual(s.operations[-1].status, 'Ошибка')
        self.assertIn('Автоматически он не удалён', s.operations[-1].detail)
        self.assertTrue((self.project / 'Documents' / p.name).exists())

    def test_source_changes_after_copy_verification_before_delete(self):
        s = self.session(); p = self.file()
        real_digest = digest
        def changed_before_delete(path):
            if path == p:
                p.write_bytes(b'new contents from another application')
            return real_digest(path)
        with patch('sessionsort.engine.digest', side_effect=changed_before_delete):
            s.copy_file(p, signature(p))
        self.assertEqual(p.read_bytes(), b'new contents from another application')
        self.assertFalse((self.project / 'Documents' / p.name).exists())
        self.assertIn('Оригинал изменился', s.operations[-1].detail)

    def test_undo_rejects_restored_contents_that_fail_verification(self):
        s = self.session(); p = self.file(); s.copy_file(p, signature(p))
        dest = self.project / 'Documents' / p.name
        real_digest = digest
        def invalid_restored_digest(path):
            return 'invalid digest' if path == p else real_digest(path)
        with patch('sessionsort.engine.digest', side_effect=invalid_restored_digest):
            with self.assertRaisesRegex(OSError, 'не прошла проверку'):
                s.undo_last()
        self.assertEqual(dest.read_bytes(), b'original data')
        self.assertFalse(p.exists())
        self.assertFalse(s.undo_done)

    def test_undo_stat_failure_keeps_project_copy(self):
        s = self.session(); p = self.file(); s.copy_file(p, signature(p))
        dest = self.project / 'Documents' / p.name
        with patch('sessionsort.engine.os.fstat', side_effect=OSError('cannot stat restored file')):
            with self.assertRaises(OSError):s.undo_last()
        self.assertEqual(dest.read_bytes(), b'original data')
        self.assertFalse(s.undo_done)
        self.assertEqual(p.read_bytes(), b'')
        self.assertIn('оставлен для проверки', s.operations[-1].detail)

    def test_initial_discovery_permission_error_is_reported(self):
        s = self.session(); p = self.file()
        with patch('sessionsort.engine.signature', side_effect=PermissionError('permission denied')):
            s.tick()
        self.assertEqual(s.pending, {})
        self.assertEqual(s.operations[-1].status, 'Ошибка')
        self.assertEqual(p.read_bytes(), b'original data')

    def test_pending_symbolic_link_replacement_is_reported_before_read(self):
        s = self.session(); p = self.file(); s.tick(); self.now = 3
        original_check = Path.is_symlink
        def changed_to_link(path):
            return True if path == p else original_check(path)
        # Симулируется смена типа ожидающего пути без создания системной ссылки.
        with patch.object(Path, 'is_symlink', changed_to_link):s.tick()
        self.assertEqual(p.read_bytes(), b'original data')
        self.assertEqual(s.pending, {})
        self.assertEqual(s.operations[-1].status, 'Ошибка')
        self.assertIn('ссылкой', s.operations[-1].detail)
        self.assertEqual(list(self.project.iterdir()), [])

    def test_stop_arriving_immediately_before_transfer_prevents_copy(self):
        s = self.session(); p = self.file(); s.tick(); self.now = 3
        checks = iter((False, False, True))
        s.tick(lambda: next(checks, True))
        self.assertEqual(s.operations, [])
        self.assertEqual(p.read_bytes(), b'original data')
        self.assertEqual(list(self.project.iterdir()), [])

    def test_rename_without_identity_or_available_parent_is_not_assumed(self):
        s = self.session(); p = self.file(); expected = signature(p)
        self.assertFalse(s._renamed_before_transfer(p, (*expected[:3], 0), set()))
        (self.source / 'новая папка').mkdir()
        with patch('sessionsort.engine.signature', side_effect=FileNotFoundError('renamed again')):
            candidate = self.source / 'кандидат.txt'; candidate.write_bytes(b'other')
            self.assertFalse(s._renamed_before_transfer(p, expected, {candidate}))
        with patch('sessionsort.engine.directory_identity', side_effect=OSError('source disconnected')):
            self.assertFalse(s._renamed_before_transfer(p, expected, set()))

    def test_settings_malformed_optional_fields_restore_safe_defaults(self):
        cases = [
            [],
            {'project': 4, 'sources': 'not a list', 'options': []},
            {'sources': [42, {}, {'path': False}], 'options': {'mode': 'wrong', 'rules': {}, 'patterns': 'wrong', 'hotkey': 8}},
            {'sources': [], 'options': {'notifications': 'true'}},
        ]
        for i, contents in enumerate(cases):
            with self.subTest(contents=contents):
                data = self.root / f'bad-settings-{i}'; data.mkdir()
                (data / 'settings.json').write_text(json.dumps(contents), encoding='utf-8')
                w = self.window(data)
                self.assertEqual(w.sources.count(), 0)
                self.assertEqual(w.options['mode'], 'copy')
                self.assertEqual(w.options['hotkey'], 'Ctrl+Alt+S')
                self.assertFalse(w.options['notifications'])
                self.assertEqual(w.options['patterns'], [])

    def test_legacy_sources_load_and_unavailable_source_explains_start(self):
        data = self.root / 'legacy'; data.mkdir()
        missing = self.root / 'исчезнувшая'
        (data / 'settings.json').write_text(json.dumps({'project':str(self.project),'sources':[str(missing)]}),encoding='utf-8')
        w = self.window(data)
        self.assertEqual(w.active_sources(), [str(missing)])
        self.assertFalse(w.toggle.isEnabled())
        self.assertEqual(w.state.text(), 'Исходные папки недоступны')

    def test_cancel_report_save_never_creates_a_file(self):
        w = self.window(); w.session = self.session('copy')
        dialog = SessionReportDialog(w); self.addCleanup(dialog.close)
        with patch.object(QFileDialog, 'getSaveFileName', return_value=('', '')), patch('builtins.open') as writer:
            dialog.save_report()
        writer.assert_not_called()

    def test_repeated_hotkey_registration_retains_backend(self):
        key = Hotkey(); backend = Mock(); key.backend = backend; key.value = 'Ctrl+Alt+S'
        key.register('Ctrl+Alt+S')
        self.assertIs(key.backend, backend)
        backend.close.assert_not_called()
        key.close()

    def test_shortcut_focus_loss_cancels_recording_without_changing_value(self):
        field = ShortcutRecorder('Ctrl+Alt+S'); self.addCleanup(field.close)
        field.begin(); field.focusOutEvent(QFocusEvent(QEvent.Type.FocusOut))
        self.assertFalse(field.recording)
        self.assertEqual(field.value(), 'Ctrl+Alt+S')
        self.assertNotEqual(field.text(), 'Нажмите сочетание…')

    def test_native_key_code_preserves_physical_letter_in_another_layout(self):
        for system, code in [('darwin', MAC_KEY_CODES['K']), ('win32', ord('K'))]:
            with self.subTest(system=system):
                field = ShortcutRecorder('Ctrl+Alt+S'); self.addCleanup(field.close); field.begin()
                event = Mock(); event.isAutoRepeat.return_value = False
                event.key.return_value = 0x416; event.modifiers.return_value = Qt.KeyboardModifier.AltModifier
                event.nativeVirtualKey.return_value = code
                with patch('sessionsort.shortcut.sys.platform', system):field.capture(event)
                self.assertEqual(field.value(), 'Alt+K')
                self.assertFalse(field.recording)

    def test_worker_stopped_during_start_does_not_signal_ready_or_poll(self):
        session = Mock(); worker = Worker(session)
        session.start.side_effect = worker.stop_requested.set
        ready = []; worker.ready.connect(lambda: ready.append(True))
        worker.run()
        self.assertEqual(ready, []); session.tick.assert_not_called(); session.stop.assert_called_once()

    def test_successful_undo_worker_without_history_restores_callback(self):
        session = Mock(lock=RLock(), store=None); previous = session.on_operation
        worker = UndoWorker(session, 'operation'); failed = []; worker.failed.connect(failed.append)
        worker.run()
        session.undo_last.assert_called_once_with('operation')
        self.assertIs(session.on_operation, previous); self.assertEqual(failed, [])

    def test_history_selection_is_retained_and_missing_selection_falls_back(self):
        w = self.window()
        def row(id):return {'id':id,'started':'2026-12-29T00:00:00','project':str(self.project),'report':'Отчёт '+id}
        a,b,c=row('a'),row('b'),row('c')
        with patch.object(w.store, 'sessions', return_value=[a,b,c]):
            w.populate_history_scopes();w.history_scope.setCurrentIndex(2)
            w.populate_history_scopes()
        self.assertEqual(w.history_scope.currentData()['id'], 'b')
        self.assertEqual(w.session_report.toPlainText(), 'Отчёт b')
        with patch.object(w.store, 'sessions', return_value=[a]):w.populate_history_scopes()
        self.assertIsNone(w.history_scope.currentData())
        self.assertEqual(w.session_report.toPlainText(), '')

    def test_stale_worker_signal_does_not_start_monitoring_again(self):
        w = self.window(); w.state.setText('Сбор файлов остановлен')
        w.session_ready();self.assertEqual(w.state.text(), 'Сбор файлов остановлен')
        worker = Mock();worker.stop_requested.is_set.return_value = True;w.worker=worker
        try:
            w.session_ready();self.assertEqual(w.state.text(), 'Сбор файлов остановлен')
        finally:w.worker=None

    def test_operation_before_session_and_visible_error_are_handled(self):
        w = self.window();p = self.file()
        data={'time':'00:00:00','source':str(p),'destination':'','category':'','status':'Ошибка','detail':'access denied'}
        w.add_operation(data);self.assertEqual(w.history.rowCount(),1)
        w.session=self.session();w.session.emit(p,'Ошибка','access denied')
        with patch.object(w,'isVisible',return_value=True),patch.object(w,'reveal') as reveal:
            w.add_operation(vars(w.session.operations[-1]))
        reveal.assert_not_called();self.assertIn('access denied',w.stateHint.text())

    def test_session_failure_does_not_open_success_report(self):
        w=self.window();w.worker=Mock();w.failure=True
        with patch.object(w,'show_report') as report:w.session_finished()
        report.assert_not_called();self.assertEqual(w.state.text(),'Ошибка при сборе файлов')

    def test_ui_file_open_or_parse_failure_is_reported(self):
        with patch('sessionsort.ui.QFile') as file:
            file.return_value.open.return_value=False;file.return_value.errorString.return_value='layout unavailable'
            with self.assertRaisesRegex(RuntimeError,'layout unavailable'):Window(self.root/'bad-ui',integrations=False)
        with patch('sessionsort.ui.QUiLoader') as loader:
            loader.return_value.load.return_value=None;loader.return_value.errorString.return_value='invalid layout'
            with self.assertRaisesRegex(RuntimeError,'invalid layout'):Window(self.root/'bad-parse',integrations=False)

    def test_hotkey_initialization_failure_leaves_window_usable(self):
        with patch('sessionsort.ui.QStandardPaths.isTestModeEnabled',return_value=False),patch('sessionsort.ui.Hotkey') as key,patch.object(Window,'setup_tray'),patch.object(QMessageBox,'warning') as warning:
            key.return_value.register.side_effect=ValueError('combination occupied')
            w=Window(self.root/'integration-data',integrations=True);self.addCleanup(w.close)
            self.app.processEvents()
            self.assertTrue(w.add_source.isEnabled())
            warning.assert_called_once();self.assertIn('occupied',warning.call_args.args[2])
