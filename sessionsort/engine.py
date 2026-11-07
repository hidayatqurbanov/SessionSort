"""Файловая логика без зависимости от графического интерфейса.

Копирование, проверяемое перемещение и отмена последней операции.
"""

from collections import Counter
from dataclasses import dataclass, asdict
from datetime import datetime
from pathlib import Path
import os
import time
import hashlib
import fnmatch
from threading import RLock
from uuid import uuid4


CATEGORIES = {
    "Video": {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v"},
    "Audio": {".mp3", ".wav", ".aac", ".m4a", ".flac", ".ogg"},
    "Images": {".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".tiff", ".svg"},
    "Documents": {".pdf", ".doc", ".docx", ".txt", ".rtf", ".md", ".xls", ".xlsx", ".ppt", ".pptx"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz"},
}
IGNORED = {".tmp", ".part", ".crdownload", ".download"}


def category_for(path, rules=None):
    return next((name for name, extensions in (rules or CATEGORIES).items()
                 if path.suffix.lower() in extensions), "Other")


def signature(path):
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns, stat.st_dev, stat.st_ino


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def same_file(path, identity):
    try:
        stat = path.lstat()
        return not path.is_symlink() and (stat.st_dev, stat.st_ino) == identity
    except OSError:
        return False


def sync_directory(path):
    if os.name != 'nt':
        descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def windows_hidden(path):
    try:
        return os.name == 'nt' and bool(getattr(path.stat(), 'st_file_attributes', 0) & 6)
    except OSError:
        return False


def validate_rules(rules):
    if set(rules) != set(CATEGORIES):
        raise ValueError('Нужны категории Video, Audio, Images, Documents и Archives.')
    seen = set()
    result = {}
    for category, extensions in rules.items():
        result[category] = set()
        for extension in extensions:
            extension = extension.strip().lower()
            if (not extension.startswith('.') or len(extension) < 2
                    or any(c in extension for c in '/\\*?[] \t\n')):
                raise ValueError(f'Некорректное расширение: {extension}')
            if extension in seen:
                raise ValueError(f'Расширение {extension} указано несколько раз.')
            seen.add(extension)
            result[category].add(extension)
    return result


@dataclass
class Operation:
    time: str
    source: str
    destination: str = ""
    category: str = ""
    status: str = ""
    detail: str = ""
    size: int = 0
    action: str = 'copy'
    id: str = ''
    timestamp: str = ''
    related: str = ''


class Session:
    def __init__(self, project, sources, ignored=None, stable_seconds=2.0,
                 clock=time.monotonic, on_operation=None, mode='copy', rules=None,
                 patterns=None, store=None):
        self.project = Path(project).expanduser().resolve()
        self.sources = list(dict.fromkeys(Path(p).expanduser().resolve() for p in sources))
        self.ignored = IGNORED | set(ignored or ())
        self.stable_seconds = stable_seconds
        self.clock = clock
        self.on_operation = on_operation
        self.known = {}
        self.pending = {}
        self.operations = []
        self.active = False
        self.started = None
        self.ended = None
        self.unavailable = set()
        if mode not in ('copy', 'move'):
            raise ValueError('Неизвестный режим обработки.')
        self.mode = mode
        self.rules = validate_rules(rules if rules is not None else CATEGORIES)
        self.patterns = list(patterns or ())
        self.store = store
        self.id = uuid4().hex
        self.lock = RLock()
        self.last_success = None
        self.undo_done = False

    def start(self):
        if not self.project.is_dir() or not self.sources:
            raise ValueError("Выберите существующую папку проекта и хотя бы один источник.")
        for source in self.sources:
            if not source.is_dir():
                raise ValueError(f"Источник недоступен: {source}")
            if (source == self.project or self.project.is_relative_to(source)
                    or source.is_relative_to(self.project)):
                raise ValueError("Проект и источники не должны находиться друг внутри друга.")
        # Снимок при старте исключает старые файлы независимо от их даты создания.
        self.known = {p: set(p.iterdir()) for p in self.sources}
        self.pending.clear()
        self.operations.clear()
        self.unavailable.clear()
        self.started = datetime.now().astimezone()
        self.ended = None
        self.active = True
        if self.store:
            self.store.save_session(self.id, self.summary())

    def emit(self, path, status, detail="", destination="", category="", size=0,
             action=None, operation_id=None, related=''):
        op = Operation(datetime.now().strftime("%H:%M:%S"), str(path),
                       str(destination), category, status, detail, size,
                       action or self.mode, operation_id or uuid4().hex,
                       datetime.now().astimezone().isoformat(timespec='seconds'), related)
        if self.store:
            self.store.append(self.id, asdict(op))
        self.operations.append(op)
        if self.on_operation:
            self.on_operation(asdict(op))

    def tick(self, should_stop=lambda: False):
        with self.lock:
            self._tick(should_stop)

    def _tick(self, should_stop):
        if not self.active:
            return
        for source in self.sources:
            if should_stop():
                return
            try:
                current = set(source.iterdir())
            except OSError as exc:
                if source not in self.unavailable:
                    self.emit(source, "Ошибка", str(exc))
                    self.unavailable.add(source)
                continue
            self.unavailable.discard(source)
            for path in sorted(current - self.known[source]):
                self.known[source].add(path)
                if path.is_symlink() or not path.is_file():
                    continue
                if (path.name.startswith('.') or path.name.lower() in ('thumbs.db', 'desktop.ini')
                        or windows_hidden(path)
                        or path.suffix.lower() in self.ignored
                        or any(fnmatch.fnmatchcase(path.name.lower(), p.lower())
                               for p in self.patterns)):
                    self.emit(path, "Пропущено", "Правило игнорирования")
                    continue
                try:
                    self.pending[path] = (signature(path), self.clock())
                except OSError as exc:
                    self.emit(path, "Ошибка", str(exc))
            self.known[source].intersection_update(current)
        for path, (last_signature, since) in list(self.pending.items()):
            if should_stop():
                return
            try:
                if path.is_symlink():
                    raise OSError("Файл заменён символической ссылкой.")
                actual = signature(path)
                if actual != last_signature:
                    self.pending[path] = (actual, self.clock())
                elif self.clock() - since >= self.stable_seconds:
                    self.pending.pop(path)
                    with self.lock:
                        if not should_stop():
                            self.copy_file(path, actual)
            except OSError as exc:
                self.pending.pop(path, None)
                self.emit(path, "Ошибка", str(exc))

    def copy_file(self, source, expected):
        """Эксклюзивное создание исключает перезапись уже существующего имени."""
        destination = None
        created = False
        category = category_for(source, self.rules)
        operation_id = uuid4().hex
        removed = False
        completed = False
        identity = None
        destination_signature = None
        previous_success, previous_undo = self.last_success, self.undo_done
        try:
            folder = self.project / category
            folder.mkdir(exist_ok=True)
            # Категорию нельзя перенаправить наружу проекта через символьную ссылку.
            if folder.is_symlink() or folder.resolve().parent != self.project:
                raise OSError("Папка категории должна находиться внутри проекта.")
            if source.is_symlink() or signature(source) != expected:
                raise OSError("Исходный файл изменился перед копированием.")
            number = 0
            while True:
                name = source.name if not number else f"{source.stem} ({number}){source.suffix}"
                destination = folder / name
                try:
                    target = destination.open("xb")
                    created = True
                    stat = os.fstat(target.fileno())
                    identity = (stat.st_dev, stat.st_ino)
                    break
                except FileExistsError:
                    number += 1
            with target, source.open("rb") as original:
                copied_hash = hashlib.sha256()
                while block := original.read(1024 * 1024):
                    target.write(block)
                    copied_hash.update(block)
                target.flush()
                os.fsync(target.fileno())
            destination_signature = signature(destination)
            if signature(source) != expected or destination.stat().st_size != expected[0]:
                raise OSError("Файл изменился во время копирования; копия отменена.")
            fingerprint = copied_hash.hexdigest()
            if digest(destination) != fingerprint:
                raise OSError('Содержимое копии не прошло проверку.')
            sync_directory(folder)
            sync_directory(self.project)
            record = dict(source=str(source), destination=str(destination),
                          signature=list(signature(destination)), digest=fingerprint,
                          category=category, size=expected[0], action=self.mode,
                          id=operation_id, session=self.id,
                          source_parent=list(signature(source.parent)[2:]),
                          destination_parent=list(signature(folder)[2:]))
            # Запись намерения предшествует удалению оригинала. После сбоя
            # она остаётся доступной для ручного восстановления без удаления копий.
            if self.store:
                self.store.prepare(operation_id, record)
            if self.mode == 'move':
                if source.is_symlink() or digest(source) != fingerprint or signature(source) != expected:
                    raise OSError('Оригинал изменился; перемещение отменено.')
                if (not same_file(destination, identity) or digest(destination) != fingerprint
                        or signature(destination) != destination_signature):
                    raise OSError('Копия в проекте изменилась; оригинал сохранён.')
                source.unlink()
                removed = True
            self.last_success = record
            self.undo_done = False
            self.emit(source, 'Перемещено' if self.mode == 'move' else 'Скопировано',
                      destination=destination, category=category, size=expected[0],
                      operation_id=operation_id)
            completed = True
            if self.store:
                self.store.complete(operation_id)
        except OSError as exc:
            if not removed and not completed:
                self.last_success, self.undo_done = previous_success, previous_undo
            if (created and not removed and not completed and same_file(destination, identity)
                    and (destination_signature is None or signature(destination) == destination_signature)):
                try:
                    destination.unlink()
                except OSError:
                    self.emit(source, "Ошибка", f"{exc}. Удалите неполную копию: {destination}")
                    return
            detail = str(exc)
            if removed or completed:
                detail += f'. Файл сохранён в {destination}; запись истории не завершена.'
            self.emit(source, 'Ошибка', detail, destination=destination or '')
            if self.store and not removed and not completed:
                self.store.complete(operation_id)

    def undo_last(self, expected_id=None):
        with self.lock:
            record = self.last_success
            if not record or self.undo_done:
                raise ValueError('Нет доступной операции для отмены.')
            if expected_id and expected_id != record['id']:
                raise ValueError('Последняя операция изменилась. Проверьте журнал и повторите отмену.')
            destination, source = Path(record['destination']), Path(record['source'])
            restored = False
            restored_identity = None
            try:
                if (destination.is_symlink() or not destination.is_file()
                        or destination.parent.is_symlink()
                        or list(signature(destination.parent)[2:]) != record['destination_parent']
                        or list(signature(destination)) != record['signature']
                        or digest(destination) != record['digest']):
                    raise OSError('Копия отсутствует или изменена после обработки.')
                if self.mode == 'move':
                    if (source.parent.is_symlink() or not source.parent.is_dir()
                            or list(signature(source.parent)[2:]) != record['source_parent']):
                        raise OSError('Исходная папка недоступна.')
                if self.store:
                    self.store.prepare('undo-' + record['id'], dict(record, undo=True))
                if self.mode == 'move':
                    try:
                        target = source.open('xb')
                    except FileExistsError:
                        raise OSError('Исходное имя уже занято. Существующий файл сохранён.')
                    restored = True
                    stat = os.fstat(target.fileno())
                    restored_identity = (stat.st_dev, stat.st_ino)
                    with target, destination.open('rb') as original:
                        while block := original.read(1024 * 1024):
                            target.write(block)
                        target.flush()
                        os.fsync(target.fileno())
                    if digest(source) != record['digest']:
                        raise OSError('Восстановленная копия не прошла проверку.')
                    sync_directory(source.parent)
                if (list(signature(destination)) != record['signature']
                        or digest(destination) != record['digest']):
                    raise OSError('Файл проекта изменился во время отмены.')
                destination.unlink()
                self.undo_done = True
                if self.mode == 'move':
                    self.known[source.parent].add(source)
                    self.pending.pop(source, None)
                self.emit(source, 'Отменено', destination=destination,
                          category=record['category'], action='undo', related=record['id'])
                if self.store:
                    self.store.complete('undo-' + record['id'])
            except OSError as exc:
                if restored and destination.exists() and same_file(source, restored_identity):
                    source.unlink(missing_ok=True)
                self.emit(source, 'Ошибка', f'Отмена: {exc}', destination=destination,
                          action='undo', related=record['id'])
                if self.store and not self.undo_done:
                    self.store.complete('undo-' + record['id'])
                raise

    def summary(self):
        return dict(id=self.id, project=str(self.project), mode=self.mode,
                    started=self.started.isoformat() if self.started else None,
                    ended=self.ended.isoformat() if self.ended else None,
                    report=self.report())

    def stop(self):
        self.active = False
        self.pending.clear()
        self.ended = datetime.now().astimezone()
        if self.store and self.started:
            self.store.save_session(self.id, self.summary())

    def report(self):
        counts = Counter(op.status for op in self.operations)
        undone = {op.related for op in self.operations if op.status == 'Отменено'}
        successes = [op for op in self.operations
                     if op.status in ('Скопировано', 'Перемещено') and op.id not in undone]
        categories = Counter(op.category for op in successes)
        total = sum(op.size for op in successes)
        lines = ["# Отчёт SessionSort", "", 'Режим: ' + ('перемещение' if self.mode == 'move' else 'копирование'), "",
                 f"Начало: {self.started.isoformat(timespec='seconds') if self.started else '—'}",
                 f"Окончание: {self.ended.isoformat(timespec='seconds') if self.ended else 'сессия работает'}",
                 "", f"Скопировано: {sum(op.status == 'Скопировано' for op in successes)}",
                 f"Перемещено: {sum(op.status == 'Перемещено' for op in successes)}",
                 f"Отменено: {counts['Отменено']}",
                 f"Пропущено: {counts['Пропущено']}", f"Ошибок: {counts['Ошибка']}",
                 f"Объём: {total} байт", "", "## Категории", ""]
        lines += [f"- {name}: {count}" for name, count in sorted(categories.items())]
        return "\n".join(lines) + "\n"
