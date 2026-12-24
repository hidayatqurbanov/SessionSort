"""Проверки перемещения, конфликтов отмены и сохранности истории."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from sessionsort.engine import Session, CATEGORIES, validate_rules
from sessionsort.storage import HistoryStore
from sessionsort.platform import parse_hotkey


class FeatureTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.source, self.project = self.root / 'source', self.root / 'project'
        self.source.mkdir()
        self.project.mkdir()
        self.store = HistoryStore(self.root / 'history.sqlite3')
        self.now = 0

    def begin(self, mode='copy', **kwargs):
        self.session = Session(self.project, [self.source], mode=mode,
                               clock=lambda: self.now, store=self.store, **kwargs)
        self.session.start()
        return self.session

    def collect(self, name='x.txt', content=b'important'):
        path = self.source / name
        path.write_bytes(content)
        self.session.tick()
        self.now += 3
        self.session.tick()
        return path

    def test_move_and_undo_without_collecting_restored_file_again(self):
        session = self.begin('move')
        source = self.collect()
        destination = self.project / 'Documents/x.txt'
        self.assertFalse(source.exists())
        self.assertEqual(destination.read_bytes(), b'important')
        session.undo_last()
        self.assertEqual(source.read_bytes(), b'important')
        self.assertFalse(destination.exists())
        session.tick()
        self.now += 3
        session.tick()
        self.assertTrue(source.exists())
        self.assertEqual([op.status for op in session.operations], ['Перемещено', 'Отменено'])
        with self.assertRaises(ValueError):
            session.undo_last()
        self.assertIn('Перемещено: 0', session.report())
        self.assertIn('Отменено: 1', session.report())

    def test_copy_undo_preserves_original(self):
        session = self.begin()
        source = self.collect()
        session.undo_last()
        self.assertEqual(source.read_bytes(), b'important')
        self.assertFalse((self.project / 'Documents/x.txt').exists())

    def test_undo_refuses_modified_destination(self):
        session = self.begin()
        self.collect()
        destination = self.project / 'Documents/x.txt'
        destination.write_bytes(b'edited')
        with self.assertRaises(OSError):
            session.undo_last()
        self.assertEqual(destination.read_bytes(), b'edited')
        self.assertFalse(session.undo_done)
        self.assertEqual(self.store.recent()[-1]['action'], 'undo')

    def test_undo_move_refuses_source_conflict(self):
        session = self.begin('move')
        source = self.collect()
        source.write_bytes(b'new unrelated file')
        with self.assertRaises(OSError):
            session.undo_last()
        self.assertEqual(source.read_bytes(), b'new unrelated file')
        self.assertEqual((self.project / 'Documents/x.txt').read_bytes(), b'important')

    def test_failed_move_keeps_original(self):
        self.begin('move')
        source = self.source / 'x.txt'
        real_unlink = Path.unlink
        def fail(path, *args, **kwargs):
            if path == source:
                raise PermissionError('No delete permission')
            return real_unlink(path, *args, **kwargs)
        with patch.object(Path, 'unlink', fail):
            self.collect()
        self.assertEqual(source.read_bytes(), b'important')
        self.assertFalse((self.project / 'Documents/x.txt').exists())
        self.assertEqual(self.session.operations[-1].status, 'Ошибка')

    def test_failed_verification_never_deletes_original(self):
        self.begin('move')
        with patch('sessionsort.engine.digest', return_value='wrong digest'):
            source = self.collect()
        self.assertTrue(source.exists())
        self.assertFalse((self.project / 'Documents/x.txt').exists())

    def test_move_syncs_category_and_project_before_deleting_source(self):
        self.begin('move')
        synchronized = []
        def synchronize(path):
            self.assertTrue((self.source / 'x.txt').exists())
            synchronized.append(path)
        with patch('sessionsort.engine.sync_directory', side_effect=synchronize):
            source = self.collect()
        self.assertEqual(synchronized, [self.project / 'Documents', self.project])
        self.assertFalse(source.exists())

    def test_destination_changed_during_move_preserves_original(self):
        self.begin('move')
        from sessionsort.engine import digest
        def changed(path):
            if path.parent == self.source:
                (self.project / 'Documents/x.txt').write_bytes(b'changed externally')
            return digest(path)
        with patch('sessionsort.engine.digest', side_effect=changed):
            source = self.collect()
        self.assertEqual(source.read_bytes(), b'important')
        self.assertEqual((self.project / 'Documents/x.txt').read_bytes(), b'changed externally')

    def test_history_failure_before_delete_keeps_original(self):
        self.begin('move')
        with patch.object(self.store, 'prepare', side_effect=OSError('disk full')):
            source = self.collect()
        self.assertTrue(source.exists())
        self.assertFalse((self.project / 'Documents/x.txt').exists())

    def test_history_survives_reopen_with_paths_and_mode(self):
        session = self.begin('move')
        self.collect()
        session.stop()
        reopened = HistoryStore(self.store.path)
        event = reopened.recent()[0]
        self.assertEqual(event['action'], 'move')
        self.assertEqual(event['source'], str(self.source / 'x.txt'))
        self.assertEqual(event['destination'], str(self.project / 'Documents/x.txt'))
        self.assertEqual(reopened.unfinished(), [])
        self.assertIn('Перемещено: 1', reopened.sessions()[0]['report'])

    def test_custom_rules_and_masks(self):
        rules = {k: set(v) for k, v in CATEGORIES.items()}
        rules['Video'].add('.custom')
        session = self.begin(rules=rules, patterns=['draft*', '*.log'])
        self.collect('clip.custom')
        self.collect('draft.txt')
        self.collect('debug.LOG')
        self.assertTrue((self.project / 'Video/clip.custom').exists())
        self.assertEqual(sum(op.status == 'Пропущено' for op in session.operations), 2)

    def test_system_files_are_ignored(self):
        session = self.begin()
        self.collect('Thumbs.db')
        self.collect('desktop.ini')
        self.assertTrue(all(op.status == 'Пропущено' for op in session.operations))

    def test_rules_reject_duplicate_and_unsafe_extension(self):
        rules = {k: set(v) for k, v in CATEGORIES.items()}
        rules['Audio'].add('.mp4')
        with self.assertRaises(ValueError):
            validate_rules(rules)
        rules['Audio'].remove('.mp4')
        rules['Audio'].add('../outside')
        with self.assertRaises(ValueError):
            validate_rules(rules)

    def test_symlink_category_is_rejected(self):
        external = self.root / 'external'
        external.mkdir()
        try:
            (self.project / 'Documents').symlink_to(external, target_is_directory=True)
        except OSError:
            self.skipTest('Создание ссылок недоступно в этой учётной записи')
        self.begin('move')
        source = self.collect()
        self.assertTrue(source.exists())
        self.assertEqual(list(external.iterdir()), [])

    def test_confirmed_undo_target_cannot_change_silently(self):
        session = self.begin()
        self.collect()
        expected_id = session.last_success['id']
        self.collect('next.txt')
        with self.assertRaises(ValueError):
            session.undo_last(expected_id)
        self.assertTrue((self.project / 'Documents/next.txt').exists())

    def test_copy_undo_preserves_only_copy_when_original_is_missing_or_changed(self):
        for change in ('missing', 'changed', 'replaced_parent'):
            with self.subTest(change=change):
                session = self.begin()
                source = self.collect(change + '.txt', b'original bytes')
                destination = Path(session.last_success['destination'])
                if change == 'missing':
                    source.unlink()
                elif change == 'changed':
                    source.write_bytes(b'new user content')
                else:
                    self.source.rename(self.root / 'old-source')
                    self.source.mkdir()
                    source.write_bytes(b'original bytes')
                with self.assertRaises(OSError):
                    session.undo_last()
                self.assertEqual(destination.read_bytes(), b'original bytes')
                self.assertFalse(session.undo_done)
                self.assertEqual(session.operations[-1].status, 'Ошибка')
                if change == 'changed':
                    self.assertEqual(source.read_bytes(), b'new user content')
                session.stop()

    def test_hotkey_validation(self):
        self.assertEqual(parse_hotkey('Ctrl+Alt+S'), (['CTRL', 'ALT'], 'S'))
        for value in ('S', 'Shift+S', 'Ctrl+Ctrl+S', 'Ctrl+Ы', 'Ctrl+Alt+F12'):
            with self.assertRaises(ValueError):
                parse_hotkey(value)


if __name__ == '__main__':
    unittest.main()
