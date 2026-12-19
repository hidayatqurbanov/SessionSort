"""Отказы файловой системы и сохранность данных при перемещении и отмене."""

import errno
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from sessionsort.engine import Session, signature
from sessionsort.storage import HistoryStore


class FailureSafetyTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.source = self.root / 'source'
        self.project = self.root / 'project'
        self.source.mkdir()
        self.project.mkdir()
        self.store = HistoryStore(self.root / 'history.sqlite3')
        self.session = Session(self.project, [self.source], mode='move', store=self.store)
        self.session.start()
        self.payload = b'important original data\n' * 100
        self.original = self.source / 'file.txt'
        self.original.write_bytes(self.payload)
        self.destination = self.project / 'Documents/file.txt'

    def transfer(self):
        self.session.copy_file(self.original, signature(self.original))

    def assert_original_preserved(self):
        self.assertEqual(self.original.read_bytes(), self.payload)
        self.assertFalse(any(op.status == 'Перемещено' for op in self.session.operations))
        self.assertEqual(self.session.operations[-1].status, 'Ошибка')

    def test_undo_keeps_restored_copy_when_destination_changes_during_undo(self):
        self.transfer()
        def change_destination(path):
            if path == self.source:
                self.destination.write_bytes(b'changed by another program')
        with patch('sessionsort.engine.sync_directory', side_effect=change_destination):
            with self.assertRaises(OSError):
                self.session.undo_last()
        self.assertEqual(self.original.read_bytes(), self.payload)
        self.assertEqual(self.destination.read_bytes(), b'changed by another program')
        self.assertFalse(self.session.undo_done)

    def test_replaced_destination_root_cannot_receive_move(self):
        disconnected = self.root / 'disconnected-project'
        self.project.rename(disconnected)
        self.project.mkdir()
        self.transfer()
        self.assert_original_preserved()
        self.assertEqual(list(self.project.iterdir()), [])

    def test_cleanup_stat_failure_does_not_hide_transfer_error(self):
        from sessionsort.engine import signature as real_signature
        fail_stat = [False]
        def broken_sync(path):
            fail_stat[0] = True
            raise OSError(errno.ENODEV, 'Destination disconnected')
        def disconnected_signature(path):
            if Path(path) == self.destination and fail_stat[0]:
                raise OSError(errno.EIO, 'Cannot inspect disconnected file')
            return real_signature(path)
        with patch('sessionsort.engine.sync_directory', side_effect=broken_sync), patch('sessionsort.engine.signature', side_effect=disconnected_signature):
            self.transfer()
        self.assert_original_preserved()

    def test_write_failures_and_disk_full_keep_original(self):
        real_open = Path.open
        for code in (errno.ENOSPC, errno.EIO, errno.ENODEV, errno.EACCES):
            with self.subTest(errno=code):
                def open_file(path, mode='r', *args, **kwargs):
                    stream = real_open(path, mode, *args, **kwargs)
                    return FaultStream(stream, write_error=OSError(code, 'simulated write failure')) if mode == 'xb' else stream
                with patch.object(Path, 'open', open_file):
                    self.transfer()
                self.assert_original_preserved()
                self.assertFalse(self.destination.exists())

    def test_destination_open_permission_error_preserves_original(self):
        real_open = Path.open
        def open_file(path, mode='r', *args, **kwargs):
            if mode == 'xb':
                raise PermissionError(errno.EACCES, 'Destination is read-only')
            return real_open(path, mode, *args, **kwargs)
        with patch.object(Path, 'open', open_file):
            self.transfer()
        self.assert_original_preserved()

    def test_source_disappears_during_read(self):
        self.payload = b'a' * (3 * 1024 * 1024)
        self.original.write_bytes(self.payload)
        real_open = Path.open
        def open_file(path, mode='r', *args, **kwargs):
            stream = real_open(path, mode, *args, **kwargs)
            return FaultStream(stream, read_error=OSError(errno.ENODEV, 'Source disconnected')) if mode == 'rb' and path == self.original else stream
        with patch.object(Path, 'open', open_file):
            self.transfer()
        self.assert_original_preserved()
        self.assertFalse(self.destination.exists())

    def test_short_write_is_detected_before_original_delete(self):
        real_open = Path.open
        def open_file(path, mode='r', *args, **kwargs):
            stream = real_open(path, mode, *args, **kwargs)
            return FaultStream(stream, short_write=True) if mode == 'xb' else stream
        with patch.object(Path, 'open', open_file):
            self.transfer()
        self.assert_original_preserved()
        self.assertFalse(self.destination.exists())

    def test_flush_failure_preserves_original(self):
        real_open = Path.open
        def open_file(path, mode='r', *args, **kwargs):
            stream = real_open(path, mode, *args, **kwargs)
            return FaultStream(stream, flush_error=OSError(errno.EIO, 'Flush failed')) if mode == 'xb' else stream
        with patch.object(Path, 'open', open_file):
            self.transfer()
        self.assert_original_preserved()

    def test_file_fsync_failure_preserves_original(self):
        with patch('sessionsort.engine.os.fsync', side_effect=OSError(errno.EIO, 'fsync failed')):
            self.transfer()
        self.assert_original_preserved()
        self.assertFalse(self.destination.exists())

    def test_verification_read_failure_preserves_original(self):
        with patch('sessionsort.engine.digest', side_effect=OSError(errno.ENODEV, 'Cannot read destination')):
            self.transfer()
        self.assert_original_preserved()

    def test_disconnected_destination_is_not_deleted_through_reused_path(self):
        disconnected = self.root / 'offline'
        def disconnect(path):
            self.project.rename(disconnected)
            self.project.mkdir()
        with patch('sessionsort.engine.sync_directory', side_effect=disconnect):
            self.transfer()
        self.assert_original_preserved()
        self.assertEqual(list(self.project.iterdir()), [])
        self.assertEqual((disconnected / 'Documents/file.txt').read_bytes(), self.payload)

    def test_destination_disconnect_immediately_before_delete_keeps_original(self):
        from sessionsort.engine import digest as real_digest
        disconnected = self.root / 'offline'
        def disconnect(path):
            result = real_digest(path)
            if Path(path) == self.original:
                self.project.rename(disconnected)
                self.project.mkdir()
            return result
        with patch('sessionsort.engine.digest', side_effect=disconnect):
            self.transfer()
        self.assert_original_preserved()
        self.assertEqual((disconnected / 'Documents/file.txt').read_bytes(), self.payload)

    def test_failed_partial_cleanup_is_reported_without_losing_original(self):
        real_unlink = Path.unlink
        def cannot_remove(path, *args, **kwargs):
            if path == self.destination:
                raise OSError(errno.ENODEV, 'Cannot remove partial file')
            return real_unlink(path, *args, **kwargs)
        with patch('sessionsort.engine.os.fsync', side_effect=OSError(errno.ENOSPC, 'Disk full')), patch.object(Path, 'unlink', cannot_remove):
            self.transfer()
        self.assert_original_preserved()
        self.assertTrue(self.destination.exists())
        self.assertIn('Автоматически он не удалён', self.session.operations[-1].detail)

    def test_source_mutation_during_copy_is_detected(self):
        real_open = Path.open
        changed = b'new contents written by another program'
        def open_file(path, mode='r', *args, **kwargs):
            stream = real_open(path, mode, *args, **kwargs)
            if path == self.original and mode == 'rb':
                return FaultStream(stream, after_read=lambda: self.original.write_bytes(changed))
            return stream
        with patch.object(Path, 'open', open_file):
            self.transfer()
        self.assertEqual(self.original.read_bytes(), changed)
        self.assertFalse(self.destination.exists())
        self.assertEqual(self.session.operations[-1].status, 'Ошибка')

    def test_history_append_failure_after_delete_preserves_destination_and_intent(self):
        with patch.object(self.store, 'append', side_effect=OSError('History disk full')):
            self.transfer()
        self.assertFalse(self.original.exists())
        self.assertEqual(self.destination.read_bytes(), self.payload)
        self.assertTrue(self.store.unfinished())
        self.assertEqual(self.session.operations[-1].status, 'Ошибка')
        self.assertIn('История недоступна', self.session.operations[-1].detail)

    def test_history_complete_failure_preserves_destination_and_intent(self):
        with patch.object(self.store, 'complete', side_effect=OSError('History disk full')):
            self.transfer()
        self.assertFalse(self.original.exists())
        self.assertEqual(self.destination.read_bytes(), self.payload)
        self.assertTrue(self.store.unfinished())
        self.assertIsNotNone(self.session.last_success)

    def test_history_unavailable_before_delete_retains_original(self):
        with patch.object(self.store, 'prepare', side_effect=OSError('History unavailable')), patch.object(self.store, 'append', side_effect=OSError('History unavailable')), patch.object(self.store, 'complete', side_effect=OSError('History unavailable')):
            self.transfer()
        self.assert_original_preserved()
        self.assertIn('История недоступна', self.session.operations[-1].detail)

    def test_source_directory_replacement_is_reported_once(self):
        self.source.rename(self.root / 'old-source')
        self.source.mkdir()
        (self.source / 'foreign.txt').write_bytes(b'foreign')
        self.session.tick()
        self.session.tick()
        self.assertEqual(len(self.session.operations), 1)
        self.assertEqual(self.session.operations[0].status, 'Ошибка')
        self.assertEqual((self.root / 'old-source/file.txt').read_bytes(), self.payload)
        self.assertFalse((self.project / 'Documents').exists())

    def test_temporarily_unavailable_source_recovers_and_other_source_continues(self):
        second = self.root / 'second'
        second.mkdir()
        session = Session(self.project, [self.source, second], mode='copy', stable_seconds=0)
        session.start()
        (self.source / 'new.txt').write_bytes(b'one')
        (second / 'second.txt').write_bytes(b'two')
        real_iterdir = Path.iterdir
        def unavailable(path):
            if path == self.source:
                raise OSError(errno.ENODEV, 'Source unavailable')
            return real_iterdir(path)
        with patch.object(Path, 'iterdir', unavailable):
            session.tick()
            session.tick()
        self.assertEqual((self.project / 'Documents/second.txt').read_bytes(), b'two')
        self.assertEqual(sum(op.status == 'Ошибка' for op in session.operations), 1)
        session.tick()
        self.assertEqual((self.project / 'Documents/new.txt').read_bytes(), b'one')

    def test_stop_request_prevents_following_file_from_starting(self):
        now = [0]
        session = Session(self.project, [self.source], mode='move', clock=lambda: now[0])
        session.start()
        (self.source / 'a.txt').write_bytes(b'a')
        (self.source / 'b.txt').write_bytes(b'b')
        session.tick()
        now[0] = 3
        stopped = [False]
        session.on_operation = lambda operation: stopped.__setitem__(0, True)
        session.tick(lambda: stopped[0])
        self.assertEqual((self.project / 'Documents/a.txt').read_bytes(), b'a')
        self.assertEqual((self.source / 'b.txt').read_bytes(), b'b')
        self.assertFalse((self.project / 'Documents/b.txt').exists())

    def test_zero_byte_and_multiblock_unicode_files_move_correctly(self):
        for name, payload in (('empty.txt', b''), ('Видео тест 你好.mp4', b'1234567890' * 400000)):
            with self.subTest(name=name):
                source = self.source / name
                source.write_bytes(payload)
                self.session.copy_file(source, signature(source))
                category = 'Video' if name.endswith('.mp4') else 'Documents'
                self.assertEqual((self.project / category / name).read_bytes(), payload)
                self.assertFalse(source.exists())

    def test_collision_during_move_preserves_both_files(self):
        self.destination.parent.mkdir()
        self.destination.write_bytes(b'previous')
        self.transfer()
        self.assertEqual(self.destination.read_bytes(), b'previous')
        self.assertEqual(self.destination.with_name('file (1).txt').read_bytes(), self.payload)
        self.assertFalse(self.original.exists())

    def test_undo_write_and_fsync_failures_keep_project_copy(self):
        self.transfer()
        real_open = Path.open
        def open_file(path, mode='r', *args, **kwargs):
            stream = real_open(path, mode, *args, **kwargs)
            return FaultStream(stream, write_error=OSError(errno.ENOSPC, 'Restore disk full')) if mode == 'xb' else stream
        for failure in ('write', 'fsync'):
            with self.subTest(failure=failure):
                context = patch.object(Path, 'open', open_file) if failure == 'write' else patch('sessionsort.engine.os.fsync', side_effect=OSError(errno.EIO, 'Restore fsync failed'))
                with context, self.assertRaises(OSError):
                    self.session.undo_last()
                self.assertEqual(self.destination.read_bytes(), self.payload)
                self.assertFalse(self.original.exists())
                self.assertFalse(self.session.undo_done)

    def test_undo_destination_disconnect_preserves_restored_copy(self):
        self.transfer()
        disconnected = self.root / 'offline'
        def disconnect(path):
            if path == self.source:
                self.project.rename(disconnected)
        with patch('sessionsort.engine.sync_directory', side_effect=disconnect), self.assertRaises(OSError):
            self.session.undo_last()
        self.assertEqual(self.original.read_bytes(), self.payload)
        self.assertEqual((disconnected / 'Documents/file.txt').read_bytes(), self.payload)

    def test_undo_missing_source_directory_preserves_destination(self):
        self.transfer()
        self.source.rmdir()
        with self.assertRaises(OSError):
            self.session.undo_last()
        self.assertEqual(self.destination.read_bytes(), self.payload)

    def test_undo_refuses_changed_restored_copy_before_deleting_destination(self):
        self.transfer()
        changed = b'changed during restoration'
        def mutate(path):
            if path == self.source:
                self.original.write_bytes(changed)
        with patch('sessionsort.engine.sync_directory', side_effect=mutate), self.assertRaises(OSError):
            self.session.undo_last()
        self.assertEqual(self.destination.read_bytes(), self.payload)
        self.assertEqual(self.original.read_bytes(), changed)
        self.assertFalse(self.session.undo_done)

    def test_undo_history_failure_after_delete_keeps_restored_file_and_intent(self):
        self.transfer()
        with patch.object(self.store, 'append', side_effect=OSError('History offline')), self.assertRaises(OSError):
            self.session.undo_last()
        self.assertEqual(self.original.read_bytes(), self.payload)
        self.assertFalse(self.destination.exists())
        self.assertTrue(self.session.undo_done)
        self.assertTrue(self.store.unfinished())

    def test_undo_cleanup_failure_keeps_both_files(self):
        self.transfer()
        real_unlink = Path.unlink
        def fail_unlink(path, *args, **kwargs):
            raise PermissionError(errno.EACCES, 'Cannot delete either copy')
        with patch.object(Path, 'unlink', fail_unlink), self.assertRaises(OSError):
            self.session.undo_last()
        self.assertEqual(self.destination.read_bytes(), self.payload)
        self.assertEqual(self.original.read_bytes(), self.payload)
        self.assertFalse(self.session.undo_done)

    def test_process_crash_leaves_recoverable_intent_before_and_after_delete(self):
        import subprocess
        import sys
        script = r'''
import os,sys
from pathlib import Path
from sessionsort.engine import Session,signature
from sessionsort.storage import HistoryStore
root=Path(sys.argv[1]);stage=sys.argv[2]
source=root/'source';project=root/'project'
source.mkdir();project.mkdir()
store=HistoryStore(root/'history.sqlite3')
session=Session(project,[source],mode='move',store=store);session.start()
original=source/'file.txt';original.write_bytes(b'crash recovery payload')
if stage=='before-delete':
    prepare=store.prepare
    def crash(operation,data):
        prepare(operation,data);os._exit(73)
    store.prepare=crash
else:
    unlink=Path.unlink
    def crash(path,*args,**kwargs):
        result=unlink(path,*args,**kwargs)
        if path==original:os._exit(73)
        return result
    Path.unlink=crash
session.copy_file(original,signature(original))
os._exit(99)
'''
        for stage in ('before-delete', 'after-delete'):
            with self.subTest(stage=stage):
                root = self.root / stage
                root.mkdir()
                result = subprocess.run([sys.executable, '-c', script, str(root), stage], cwd=Path(__file__).resolve().parents[1], capture_output=True, timeout=20)
                self.assertEqual(result.returncode, 73, result.stderr.decode(errors='replace'))
                self.assertEqual((root / 'project/Documents/file.txt').read_bytes(), b'crash recovery payload')
                self.assertEqual((root / 'source/file.txt').exists(), stage == 'before-delete')
                recovered = HistoryStore(root / 'history.sqlite3').unfinished()
                self.assertEqual(len(recovered), 1)
                self.assertEqual(recovered[0]['destination'], str(root / 'project/Documents/file.txt'))


class FaultStream:
    def __init__(self, stream, write_error=None, read_error=None, flush_error=None, short_write=False, after_read=None):
        self.stream = stream
        self.write_error = write_error
        self.read_error = read_error
        self.flush_error = flush_error
        self.short_write = short_write
        self.after_read = after_read
        self.reads = 0

    def __getattr__(self, name):
        return getattr(self.stream, name)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return self.stream.__exit__(*args)

    def write(self, data):
        if self.write_error:
            self.stream.write(data[:min(128, len(data))])
            raise self.write_error
        if self.short_write:
            return self.stream.write(data[:max(1, len(data) // 2)])
        return self.stream.write(data)

    def read(self, size):
        self.reads += 1
        if self.read_error and self.reads > 1:
            raise self.read_error
        data = self.stream.read(size)
        if self.after_read and data:
            callback, self.after_read = self.after_read, None
            callback()
        return data

    def flush(self):
        if self.flush_error:
            raise self.flush_error
        return self.stream.flush()
