"""Создание отдельной сборки на текущей ОС: python tools/build.py."""

import os
from pathlib import Path
import sys
import subprocess
import shutil
import PyInstaller.__main__
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtCore import Qt

root = Path(__file__).resolve().parents[1]
os.chdir(root)
icons = root / 'build' / 'SessionSort.iconset'
icons.mkdir(parents=True, exist_ok=True)
renderer = QSvgRenderer(str(root / 'sessionsort/assets/icon.svg'))
def render(size, path):
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    renderer.render(painter)
    painter.end()
    if not image.save(str(path)):
        raise RuntimeError('Не удалось сохранить значок приложения.')

options = ['main.py', '--name', 'SessionSort', '--windowed', '--onedir',
           '--noconfirm', '--clean', '--add-data', 'sessionsort/mainwindow.ui:sessionsort',
           '--add-data', 'sessionsort/assets:sessionsort/assets']
if sys.platform == 'darwin':
    for size in (16, 32, 128, 256, 512):
        render(size, icons / f'icon_{size}x{size}.png')
        render(size * 2, icons / f'icon_{size}x{size}@2x.png')
    icon = root / 'build' / 'SessionSort.icns'
    subprocess.run(['iconutil', '-c', 'icns', '-o', str(icon), str(icons)], check=True)
    options += ['--osx-bundle-identifier', 'io.github.hidayatqurbanov.sessionsort']
else:
    icon = root / 'build' / 'SessionSort.ico'
    render(256, icon)
options += ['--icon', str(icon)]
PyInstaller.__main__.run(options)
if sys.platform == 'darwin':
    import plistlib
    plist = root / 'dist/SessionSort.app/Contents/Info.plist'
    metadata = plistlib.loads(plist.read_bytes())
    metadata.update(CFBundleShortVersionString=(root / 'VERSION').read_text().strip(),
                    CFBundleVersion=(root / 'VERSION').read_text().strip())
    plist.write_bytes(plistlib.dumps(metadata))
    subprocess.run(['codesign', '--force', '--deep', '--sign', '-', str(root / 'dist/SessionSort.app')], check=True)
if sys.platform == 'darwin':
    subprocess.run(['ditto', '-c', '-k', '--sequesterRsrc', '--keepParent',
                    str(root / 'dist/SessionSort.app'), str(root / 'dist/SessionSort-macOS.zip')], check=True)
else:
    shutil.make_archive(str(root / 'dist/SessionSort-Windows'), 'zip', root / 'dist', 'SessionSort')
