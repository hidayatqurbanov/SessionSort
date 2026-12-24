"""Измерения QR-01–QR-06 на временных данных: python tools/performance.py."""
import argparse
import ctypes
from datetime import datetime
import json
import os
from pathlib import Path
import platform
import sys
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch
for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, 'reconfigure'):
        stream.reconfigure(encoding='utf-8', errors='backslashreplace')

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QStandardPaths
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from sessionsort.ui import Window
from sessionsort.engine import Session

def peak_memory_bytes():
    if sys.platform == 'win32':
        from ctypes import wintypes as W

        class Counters(ctypes.Structure):
            _fields_ = [('cb', W.DWORD), ('PageFaultCount', W.DWORD)] + [(name, ctypes.c_size_t) for name in ('PeakWorkingSetSize', 'WorkingSetSize', 'QuotaPeakPagedPoolUsage', 'QuotaPagedPoolUsage', 'QuotaPeakNonPagedPoolUsage', 'QuotaNonPagedPoolUsage', 'PagefileUsage', 'PeakPagefileUsage')]
        counters = Counters()
        counters.cb = ctypes.sizeof(counters)
        kernel = ctypes.WinDLL('kernel32')
        kernel.GetCurrentProcess.restype = W.HANDLE
        api = ctypes.WinDLL('psapi')
        api.GetProcessMemoryInfo.argtypes = [W.HANDLE, ctypes.c_void_p, W.DWORD]
        if not api.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
            raise OSError('Не удалось измерить память')
        return counters.PeakWorkingSetSize
    import resource
    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return value if sys.platform == 'darwin' else value * 1024

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--idle-seconds', type=float, default=300)
    parser.add_argument('--output', type=Path, default=root / 'build/test-results/performance.json')
    args = parser.parse_args()
    if args.idle_seconds < 0:
        parser.error('Время ожидания не может быть отрицательным')
    app = QApplication.instance() or QApplication([])
    QStandardPaths.setTestModeEnabled(True)
    measurements = {}
    failures = []
    with TemporaryDirectory(prefix='SessionSort-performance-') as directory:
        base = Path(directory).resolve()
        source = base / 'source'
        project = base / 'project'
        source.mkdir()
        project.mkdir()
        w = Window(base / 'data', integrations=False)
        w.project.setText(str(project))
        w.add_source_path(source)
        diagnostics = {}
        try:
            w.show_report = lambda: None
            w.show()
            app.processEvents()
            switches = []
            completed_switches = []
            for _ in range(10):
                begin = time.perf_counter()
                w.toggle_session()
                app.processEvents()
                switches.append(time.perf_counter() - begin)
                if w.state.text() not in ('Проверяем папки…', 'Отслеживаем новые файлы'):
                    raise RuntimeError('Интерфейс не отразил запуск')
                deadline = time.monotonic() + 10
                while w.worker and (not w.session.active or w.state.text() != 'Отслеживаем новые файлы') and time.monotonic() < deadline:
                    QTest.qWait(1)
                if not w.worker or not w.session.active:
                    raise RuntimeError('Сбор не запустился')
                completed_switches.append(time.perf_counter() - begin)
                begin = time.perf_counter()
                w.toggle_session()
                app.processEvents()
                switches.append(time.perf_counter() - begin)
                if w.worker and w.state.text() != 'Завершаем обработку…':
                    raise RuntimeError('Интерфейс не отразил остановку')
                deadline = time.monotonic() + 10
                while w.worker and time.monotonic() < deadline:
                    QTest.qWait(1)
                if w.worker:
                    raise RuntimeError('Сбор не остановился')
                completed_switches.append(time.perf_counter() - begin)
            measurements['QR-01'] = {'samples_seconds': switches, 'limit_seconds': 0.5,
                                     'method': 'Команда → обновление состояния виджета и обработка событий Qt. Завершение фонового перехода измерено отдельно.'}
            diagnostics['complete_switch_seconds'] = completed_switches
            saves = []
            for _ in range(10):
                begin = time.perf_counter()
                if not w.save_settings():
                    raise RuntimeError('Настройки не сохранены')
                saves.append(time.perf_counter() - begin)
            measurements['QR-04'] = {'samples_seconds': saves, 'limit_seconds': 1}
            session = Session(project, [source])
            session.start()
            for index in range(100):
                session.emit(source / f'{index}.txt', 'Пропущено', 'Измерение отчёта')
            begin = time.perf_counter()
            session.report()
            elapsed = time.perf_counter() - begin
            measurements['QR-05'] = {'samples_seconds': [elapsed], 'limit_seconds': 1, 'operations': 100}
            w.toggle_session()
            deadline = time.monotonic() + 10
            while w.worker and not w.session.active and time.monotonic() < deadline:
                QTest.qWait(1)
            if not w.worker or not w.session.active:
                raise RuntimeError('Сбор для измерения не запустился')
            detection = {}
            starts = {}
            created = {}
            original = w.session.copy_file

            def copy_file(path, expected):
                starts[path] = time.monotonic()
                return original(path, expected)
            with patch.object(w.session, 'copy_file', side_effect=copy_file):
                for index in range(20):
                    path = source / f'new-{index}.txt'
                    created[path] = time.monotonic()
                    path.write_bytes(b'performance')
                deadline = time.monotonic() + 15
                while len(starts) < 20 and time.monotonic() < deadline:
                    with w.session.lock:
                        for path, (_, since) in w.session.pending.items():
                            detection.setdefault(path, since)
                    QTest.qWait(1)
                if len(starts) != 20 or len(detection) != 20:
                    raise RuntimeError('Не все файлы измерены')
            measurements['QR-02'] = {'samples_seconds': [detection[p] - created[p] for p in created], 'limit_seconds': 2}
            first = min(starts, key=starts.get)
            measurements['QR-03'] = {'samples_seconds': [starts[first] - (detection[first] + 2)], 'limit_seconds': 1,
                                     'method': 'Первый файл при свободном обработчике: начало copy_file минус обнаружение и 2 секунды стабильности. Все интервалы пакета, включая очередь, сохранены отдельно.'}
            diagnostics['stability_deadline_to_start_seconds'] = [starts[p] - (detection[p] + 2) for p in created]
            w.toggle_session()
            deadline = time.monotonic() + 10
            while w.worker and time.monotonic() < deadline:
                QTest.qWait(1)
            if w.worker:
                raise RuntimeError('Сбор после измерения не остановился')
            idle_start = time.monotonic()
            while time.monotonic() - idle_start < args.idle_seconds:
                QTest.qWait(100)
            memory = peak_memory_bytes()
            measurements['QR-06'] = {'idle_seconds': time.monotonic() - idle_start, 'peak_rss_bytes': memory, 'limit_bytes': 250000000, 'method': 'Пиковый RSS процесса, верхняя оценка памяти в ожидании; МБ = 1000000 байт', 'full_duration': args.idle_seconds >= 300}
            for key, data in measurements.items():
                passed = max(data['samples_seconds']) <= data['limit_seconds'] if 'samples_seconds' in data else data['peak_rss_bytes'] <= data['limit_bytes'] and data['full_duration']
                data['passed'] = passed
                if not passed:
                    failures.append(key)
        finally:
            if w.worker:
                w.worker.stop_requested.set()
                w.worker.wait(10000)
                app.processEvents()
            w.close()
    out = args.output
    out.parent.mkdir(parents=True, exist_ok=True)
    result = {'tested_at': datetime.now().astimezone().isoformat(), 'platform': platform.platform(), 'python': platform.python_version(), 'qt_platform': os.environ['QT_QPA_PLATFORM'], 'measurements': measurements, 'diagnostics': diagnostics, 'failures': failures, 'scope': 'Исходники, изолированные временные папки, без системного трея; не измерение готовой сборки и не полного диапазона ОС.'}
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return bool(failures)
if __name__ == '__main__':
    raise SystemExit(main())
