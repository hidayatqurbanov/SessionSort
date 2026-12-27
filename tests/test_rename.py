"""Переименование нового файла до начала передачи, включая гонки опроса."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from sessionsort.engine import Session, signature


class RenameTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.source = self.root / 'Источник'
        self.project = self.root / 'Проект'
        self.source.mkdir()
        self.project.mkdir()
        self.now = 0.0

    def begin(self, mode='copy'):
        self.session = Session(self.project, [self.source], mode=mode,
                               clock=lambda: self.now)
        self.session.start()
        self.addCleanup(self.session.stop)
        return self.session

    def complete(self):
        self.session.tick()
        self.now += 3
        self.session.tick()

    def test_create_then_immediate_rename_copies_final_name_once_without_error(self):
        session = self.begin()
        old = self.source / 'Текстовый документ.txt'
        old.write_bytes(b'new document')
        session.tick()
        new = old.rename(self.source / '123.txt')
        self.complete()
        session.tick()
        self.assertEqual([op.status for op in session.operations], ['Скопировано'])
        self.assertEqual(session.operations[0].source, str(new))
        self.assertEqual((self.project / 'Documents/123.txt').read_bytes(), b'new document')
        self.assertFalse((self.project / 'Documents/Текстовый документ.txt').exists())
        self.assertEqual(new.read_bytes(), b'new document')
        self.assertEqual(session.pending, {})
        self.assertIn('Ошибок: 0', session.report())

    def test_repeated_rename_restarts_wait_and_move_undo_uses_final_name(self):
        session = self.begin('move')
        path = self.source / 'first.txt'
        path.write_bytes(b'important')
        session.tick()
        for now, name in ((1.9, 'second.txt'), (3.8, 'final.pdf')):
            self.now = now
            path = path.rename(self.source / name)
            session.tick()
            self.assertEqual(session.operations, [])
            self.assertEqual(list(self.project.iterdir()), [])
        self.now = 5.79
        session.tick()
        self.assertEqual(session.operations, [])
        self.now = 5.81
        session.tick()
        self.assertEqual([op.status for op in session.operations], ['Перемещено'])
        self.assertFalse(path.exists())
        self.assertEqual((self.project / 'Documents/final.pdf').read_bytes(), b'important')
        session.undo_last()
        self.assertEqual(path.read_bytes(), b'important')
        self.assertFalse((self.project / 'Documents/final.pdf').exists())
        session.tick()
        self.assertFalse(any(op.status == 'Ошибка' for op in session.operations))

    def test_rename_between_directory_snapshot_and_pending_stat_is_recognized(self):
        session = self.begin()
        old = self.source / 'first.txt'
        old.write_bytes(b'content')
        session.tick()
        new = self.source / 'renamed.txt'
        renamed = False

        def rename_before_stat(path):
            nonlocal renamed
            if path == old and not renamed:
                old.rename(new)
                renamed = True
            return signature(path)

        with patch('sessionsort.engine.signature', side_effect=rename_before_stat):
            session.tick()
        self.assertEqual(session.operations, [])
        self.complete()
        self.assertEqual([op.status for op in session.operations], ['Скопировано'])
        self.assertEqual((self.project / 'Documents/renamed.txt').read_bytes(), b'content')

    def test_rename_during_initial_discovery_is_picked_up_next_poll(self):
        session = self.begin()
        old = self.source / 'first.txt'
        old.write_bytes(b'content')
        new = self.source / 'renamed.txt'
        renamed = False

        def rename_before_stat(path):
            nonlocal renamed
            if path == old and not renamed:
                old.rename(new)
                renamed = True
            return signature(path)

        with patch('sessionsort.engine.signature', side_effect=rename_before_stat):
            session.tick()
        self.assertEqual(session.operations, [])
        self.complete()
        self.assertEqual([op.status for op in session.operations], ['Скопировано'])
        self.assertEqual((self.project / 'Documents/renamed.txt').read_bytes(), b'content')

    def test_rename_to_excluded_extension_does_not_create_error_or_copy(self):
        session = self.begin()
        old = self.source / 'first.txt'
        old.write_bytes(b'content')
        session.tick()
        new = old.rename(self.source / 'draft.tmp')
        self.complete()
        self.assertEqual([op.status for op in session.operations], ['Пропущено'])
        self.assertEqual(list(self.project.iterdir()), [])
        self.assertEqual(new.read_bytes(), b'content')

    def test_different_new_file_does_not_hide_disappearance_of_pending_file(self):
        session = self.begin()
        old = self.source / 'first.txt'
        old.write_bytes(b'old')
        session.tick()
        # Сохраняем старый inode вне источника, чтобы исключить повторное использование.
        old.rename(self.root / 'removed.txt')
        (self.source / 'new.txt').write_bytes(b'different file')
        self.complete()
        self.assertEqual([op.status for op in session.operations], ['Ошибка', 'Скопировано'])
        self.assertEqual((self.project / 'Documents/new.txt').read_bytes(), b'different file')
        self.assertEqual((self.root / 'removed.txt').read_bytes(), b'old')

    def test_existing_hard_link_does_not_turn_later_deletion_into_rename(self):
        session = self.begin()
        old = self.source / 'first.txt'
        old.write_bytes(b'content')
        alias = self.source / 'alias.txt'
        try:
            os.link(old, alias)
        except OSError:
            self.skipTest('Файловая система не поддерживает создание жёстких ссылок')
        session.tick()
        old.unlink()
        self.complete()
        self.assertTrue(any(op.source == str(old) and op.status == 'Ошибка'
                            for op in session.operations))
        self.assertEqual(alias.read_bytes(), b'content')

    def test_permission_error_while_waiting_is_not_silenced(self):
        session = self.begin()
        path = self.source / 'first.txt'
        path.write_bytes(b'content')
        session.tick()
        with patch('sessionsort.engine.signature', side_effect=PermissionError('access denied')):
            session.tick()
        self.assertEqual(session.operations[-1].status, 'Ошибка')
        self.assertIn('access denied', session.operations[-1].detail)
        self.assertEqual(path.read_bytes(), b'content')


if __name__ == '__main__':
    unittest.main()
