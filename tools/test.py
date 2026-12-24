"""Полный прогон: python tools/test.py. Отчёты: build/test-results/."""
from datetime import datetime
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import time
import unittest
import coverage

for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, 'reconfigure'):
        stream.reconfigure(encoding='utf-8', errors='backslashreplace')

root = Path(__file__).resolve().parents[1]
os.chdir(root)
sys.path.insert(0, str(root))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
out = root / 'build/test-results'
out.mkdir(parents=True, exist_ok=True)
cov = coverage.Coverage(data_file=str(out / '.coverage'), config_file=str(root / '.coveragerc'))
cov.start()
started = time.monotonic()
with (out / 'tests.txt').open('w', encoding='utf-8') as log:
    suite = unittest.defaultTestLoader.discover(str(root / 'tests'))
    result = unittest.TextTestRunner(stream=log, verbosity=2).run(suite)
cov.stop()
cov.save()
cov.json_report(outfile=str(out / 'coverage.json'))
cov.xml_report(outfile=str(out / 'coverage.xml'))
cov.html_report(directory=str(out / 'html'))
cov.report()
data = json.loads((out / 'coverage.json').read_text())
files = {name.replace('\\', '/'): entry for name, entry in data['files'].items()}
limits = {'total': 90, 'sessionsort/engine.py': 90, 'sessionsort/storage.py': 95}
violations = []
for name, minimum in limits.items():
    summary = data['totals'] if name == 'total' else files[name]['summary']
    if summary['percent_covered'] < minimum:
        violations.append(f'{name}: {summary["percent_covered"]:.2f}% < {minimum}%')
try:
    revision = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()
    modified = bool(subprocess.check_output(['git', 'status', '--porcelain'], text=True).strip())
except (OSError, subprocess.SubprocessError):
    revision, modified = None, None
summary = dict(tested_at=datetime.now().astimezone().isoformat(), platform=platform.platform(),
               python=platform.python_version(), revision=revision, working_tree_modified=modified,
               tests=result.testsRun, failures=len(result.failures), errors=len(result.errors),
               skipped=len(result.skipped), unexpected_successes=len(result.unexpectedSuccesses),
               expected_failures=len(result.expectedFailures), elapsed_seconds=time.monotonic()-started,
               coverage_limits=limits, coverage_violations=violations, coverage_totals=data['totals'])
(out / 'results.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
print((out / 'tests.txt').read_text(encoding='utf-8'))
print(json.dumps(summary, ensure_ascii=False, indent=2))
if not result.wasSuccessful() or violations:
    raise SystemExit(1)
