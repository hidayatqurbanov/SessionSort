"""Файловая логика без зависимости от графического интерфейса.

Версия 0.1 только копирует: оригиналы никогда не удаляются.
"""

from collections import Counter
from dataclasses import dataclass, asdict
from datetime import datetime
from pathlib import Path
import os
import time


CATEGORIES = {
    "Video": {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v"},
    "Audio": {".mp3", ".wav", ".aac", ".m4a", ".flac", ".ogg"},
    "Images": {".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".tiff", ".svg"},
    "Documents": {".pdf", ".doc", ".docx", ".txt", ".rtf", ".md", ".xls", ".xlsx", ".ppt", ".pptx"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz"},
}
IGNORED = {".tmp", ".part", ".crdownload", ".download"}


def category_for(path):
    return next((name for name, extensions in CATEGORIES.items()
                 if path.suffix.lower() in extensions), "Other")


def signature(path):
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns


@dataclass
class Operation:
    time: str
    source: str
    destination: str = ""
    category: str = ""
    status: str = ""
    detail: str = ""
    size: int = 0


class Session:
    def __init__(self, project, sources, ignored=None, stable_seconds=2.0,
                 clock=time.monotonic, on_operation=None):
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

    def emit(self, path, status, detail="", destination="", category="", size=0):
        op = Operation(datetime.now().strftime("%H:%M:%S"), str(path),
                       str(destination), category, status, detail, size)
        self.operations.append(op)
        if self.on_operation:
            self.on_operation(asdict(op))

    def tick(self, should_stop=lambda: False):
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
                if path.name.startswith(".") or path.suffix.lower() in self.ignored:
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
                    self.copy_file(path, actual)
            except OSError as exc:
                self.pending.pop(path, None)
                self.emit(path, "Ошибка", str(exc))

    def copy_file(self, source, expected):
        """Эксклюзивное создание исключает перезапись уже существующего имени."""
        destination = None
        created = False
        category = category_for(source)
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
                    break
                except FileExistsError:
                    number += 1
            with target, source.open("rb") as original:
                while block := original.read(1024 * 1024):
                    target.write(block)
                target.flush()
                os.fsync(target.fileno())
            if signature(source) != expected or destination.stat().st_size != expected[0]:
                raise OSError("Файл изменился во время копирования; копия отменена.")
            self.emit(source, "Скопировано", destination=destination,
                      category=category, size=expected[0])
        except OSError as exc:
            if created:
                try:
                    destination.unlink()
                except OSError:
                    self.emit(source, "Ошибка", f"{exc}. Удалите неполную копию: {destination}")
                    return
            self.emit(source, "Ошибка", str(exc))

    def stop(self):
        self.active = False
        self.pending.clear()
        self.ended = datetime.now().astimezone()

    def report(self):
        counts = Counter(op.status for op in self.operations)
        categories = Counter(op.category for op in self.operations if op.status == "Скопировано")
        total = sum(op.size for op in self.operations if op.status == "Скопировано")
        lines = ["# Отчёт SessionSort", "", "Режим: копирование", "",
                 f"Начало: {self.started.isoformat(timespec='seconds') if self.started else '—'}",
                 f"Окончание: {self.ended.isoformat(timespec='seconds') if self.ended else 'сессия работает'}",
                 "", f"Скопировано: {counts['Скопировано']}",
                 f"Пропущено: {counts['Пропущено']}", f"Ошибок: {counts['Ошибка']}",
                 f"Объём: {total} байт", "", "## Категории", ""]
        lines += [f"- {name}: {count}" for name, count in sorted(categories.items())]
        return "\n".join(lines) + "\n"
