"""Компактное окно и фоновые файловые операции."""

from pathlib import Path
from threading import Event
import json
import sys
from dataclasses import asdict

from PySide6.QtCore import QThread, Signal, QStandardPaths, QUrl, QFile, QIODevice, Qt, QSize, QEvent, QTimer, QLockFile, QSignalBlocker, QCollator, QLocale
from PySide6.QtGui import QDesktopServices, QColor, QFontDatabase, QIcon, QPixmap, QPainter
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout,
    QLabel, QPushButton, QLineEdit, QListWidget, QFileDialog,
    QMessageBox, QTableWidget, QTableWidgetItem, QHeaderView,
    QDialog, QPlainTextEdit, QComboBox, QHBoxLayout, QSystemTrayIcon, QMenu,
    QListWidgetItem, QStyledItemDelegate,
    QToolButton, QFrame, QStyle, QCheckBox, QButtonGroup, QSizePolicy,
)
from .engine import Session, CATEGORIES, validate_rules
from .storage import HistoryStore
from .platform import Hotkey
from .preferences import Preferences


def source_path(item):
    return item.data(Qt.ItemDataRole.UserRole) or item.text()


class UndoWorker(QThread):
    failed = Signal(str)
    operation = Signal(dict)

    def __init__(self, session, expected_id):
        super().__init__()
        self.session = session
        self.expected_id = expected_id

    def run(self):
        try:
            with self.session.lock:
                previous = self.session.on_operation
                try:
                    self.session.on_operation = self.operation.emit
                    self.session.undo_last(self.expected_id)
                    if self.session.store:
                        self.session.store.save_session(self.session.id, self.session.summary())
                finally:
                    self.session.on_operation = previous
        except (ValueError, OSError) as exc:
            self.failed.emit(str(exc))


class Worker(QThread):
    operation = Signal(dict)
    ready = Signal()
    failed = Signal(str)

    def __init__(self, session):
        super().__init__()
        self.session = session
        self.stop_requested = Event()

    def run(self):
        self.session.on_operation = self.operation.emit
        try:
            self.session.start()
            if not self.stop_requested.is_set():
                self.ready.emit()
            while not self.stop_requested.is_set():
                self.session.tick(self.stop_requested.is_set)
                self.stop_requested.wait(0.5)
        except Exception as exc:
            self.failed.emit(str(exc))
        finally:
            try:
                self.session.stop()
            except Exception as exc:
                self.failed.emit('Не удалось сохранить итог сессии: ' + str(exc))


class SourceItem(QListWidgetItem):
    collator = QCollator(QLocale('ru_RU'))
    collator.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
    collator.setNumericMode(True)

    def __lt__(self, other):
        left, right = source_path(self), source_path(other)
        order = self.collator.compare(Path(left).name, Path(right).name)
        return order < 0 if order else left.casefold() < right.casefold()


class SourceDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        # Состояние хранится в модели, а галочка отображается виджетом строки.
        painter.fillRect(option.rect, QColor('#ffffff'))

    def updateEditorGeometry(self, editor, option, index):
        editor.setGeometry(option.rect)

    def sizeHint(self, option, index):
        return QSize(0, 40)


class SourceRow(QWidget):
    def __init__(self, window, item):
        super().__init__()
        self.setObjectName('sourceRow')
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.path = Path(source_path(item))
        self.checkbox = QCheckBox()
        self.checkbox.setAccessibleName('Собирать из ' + self.path.name)
        self.name = QLabel(self.path.name or str(self.path))
        self.name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.remove = QPushButton('−')
        self.remove.setProperty('role', 'remove')
        self.remove.setFixedSize(32, 32)
        self.remove.setAccessibleName('Убрать источник ' + self.path.name)
        self.remove.setToolTip('Убрать из списка. Папка и файлы останутся на месте.')
        self.remove.setAutoDefault(False)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 0, 0, 0)
        layout.setSpacing(10)
        layout.addWidget(self.checkbox)
        layout.addWidget(self.name, 1)
        layout.addWidget(self.remove)
        self.setToolTip(str(self.path))
        self.checkbox.setChecked(item.checkState() == Qt.CheckState.Checked)
        self.checkbox.toggled.connect(lambda enabled: item.setCheckState(Qt.CheckState.Checked if enabled else Qt.CheckState.Unchecked))
        self.remove.clicked.connect(lambda: window.remove_source_item(item))

    def sync(self, item):
        with QSignalBlocker(self.checkbox):
            self.checkbox.setChecked(item.checkState() == Qt.CheckState.Checked)
        available = self.path.is_dir()
        self.name.setText((self.path.name or str(self.path)) + ('' if available else ' · Недоступна'))
        if self.name.property('unavailable') != (not available):
            self.name.setProperty('unavailable', not available)
            self.name.style().unpolish(self.name)
            self.name.style().polish(self.name)


class Window(QMainWindow):
    def __init__(self, data_directory=None, integrations=True):
        super().__init__()
        self.worker = None
        self.session = None
        self.failure = False
        self.undo_worker = None
        self.integrations = integrations and not QStandardPaths.isTestModeEnabled()
        self.quitting = False
        self._loading = True
        self.options = dict(mode='copy', rules={k: sorted(v) for k, v in CATEGORIES.items()},
                            patterns=[], notifications=False, hotkey='Ctrl+Alt+S')
        self.setWindowTitle("SessionSort")
        self.setWindowIcon(QIcon(str(Path(__file__).with_name('assets') / 'icon.svg')))
        self.resize(760, 560)
        self.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.GeneralFont))
        ui_file = QFile(str(Path(__file__).with_name("mainwindow.ui")))
        if not ui_file.open(QIODevice.OpenModeFlag.ReadOnly):
            raise RuntimeError(ui_file.errorString())
        loader = QUiLoader()
        try:
            root = loader.load(ui_file, self)
        finally:
            ui_file.close()
        if root is None:
            raise RuntimeError(loader.errorString())
        self.setCentralWidget(root)
        chevron = (Path(__file__).with_name('assets') / 'chevron.svg').as_posix()
        root.setStyleSheet(root.styleSheet() + f'\nQComboBox::down-arrow {{ image:url("{chevron}"); width:10px; height:6px; }}')
        self.setMinimumSize(root.minimumSize())
        self.project = QLineEdit(self)
        self.project.hide()
        for name, kind in (("sources", QListWidget),
                           ("state", QLabel), ("stateHint", QLabel),
                           ("historyHint", QLabel), ("history", QTableWidget),
                           ("choose_project", QPushButton), ("add_source", QPushButton),
                           ("enable_all", QPushButton), ("disable_all", QPushButton),
                           ("toggle", QPushButton),
                           ("historyToggle", QToolButton), ("historyPanel", QFrame),
                           ("open_button", QPushButton)):
            setattr(self, name, root.findChild(kind, "open_project" if name == "open_button" else name))
        self.choose_project.clicked.connect(self.pick_project)
        self.choose_project.setFixedWidth(104)
        self.open_button.clicked.connect(self.open_project)
        self.add_source.clicked.connect(self.pick_source)
        self.enable_all.clicked.connect(lambda: self.set_all_sources(True))
        self.disable_all.clicked.connect(lambda: self.set_all_sources(False))
        self.toggle.clicked.connect(self.toggle_session)
        self.mode = QComboBox(self)
        self.mode.hide()
        self.mode.addItem('Копировать', 'copy')
        self.mode.addItem('Перемещать', 'move')
        self.copy_mode = root.findChild(QPushButton, 'copy_mode')
        self.move_mode = root.findChild(QPushButton, 'move_mode')
        self.mode_group = QButtonGroup(self)
        self.mode_group.addButton(self.copy_mode, 0)
        self.mode_group.addButton(self.move_mode, 1)
        self.mode_group.idClicked.connect(self.mode.setCurrentIndex)
        self.preferences_button = root.findChild(QPushButton, 'preferences_button')
        self.preferences_button.setIcon(QIcon(str(Path(__file__).with_name('assets') / 'settings.svg')))
        self.preferences_button.clicked.connect(self.show_preferences)
        self.project_path = root.findChild(QLabel, 'project_path')
        self.stateHint.setMinimumWidth(240)
        self.source_count = root.findChild(QLabel, 'source_count')
        self.sourceCaption = root.findChild(QLabel, 'sourceCaption')
        self.undo_button = root.findChild(QPushButton, 'undo_button')
        self.undo_button.clicked.connect(self.undo_last)
        self.history_scope = root.findChild(QComboBox, 'history_scope')
        self.session_report = root.findChild(QPlainTextEdit, 'session_report')
        self.session_report.setReadOnly(True)
        self.history_scope.currentIndexChanged.connect(self.change_history_scope)
        self.mode.currentIndexChanged.connect(self.mode_changed)
        self.history.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.history.verticalHeader().setVisible(False)
        self.history.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.open_button.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_DirIcon))
        self.open_button.setIconSize(QSize(24, 24))
        self.sources.setSortingEnabled(True)
        self.sources.setItemDelegate(SourceDelegate(self.sources))
        self.empty_sources = QLabel("Добавьте папку с новыми файлами", self.sources.viewport())
        self.empty_sources.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_sources.setStyleSheet("color:#818188; background:transparent;")
        self.empty_sources.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.sources.viewport().installEventFilter(self)
        self.project.textChanged.connect(self.refresh_controls)
        self.sources.model().rowsInserted.connect(self.refresh_controls)
        self.sources.model().rowsRemoved.connect(self.refresh_controls)
        self.sources.model().modelReset.connect(self.refresh_controls)
        self.sources.itemChanged.connect(self.source_changed)
        self.historyPanel.hide()
        self.historyToggle.toggled.connect(self.show_history)
        self.toggle.setDefault(True)
        self._compact_height = self.height()
        directory = Path(data_directory) if data_directory else Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation))
        self.settings_file = directory / "settings.json"
        self.store = HistoryStore(directory / 'history.sqlite3')
        self.hotkey = Hotkey(self)
        self.hotkey.activated.connect(self.hotkey_toggle, Qt.ConnectionType.QueuedConnection)
        self.tray = None
        self.load_settings()
        self._loading = False
        if self.integrations:
            self.setup_tray()
            try:
                self.hotkey.register(self.options['hotkey'])
            except (ValueError, OSError) as exc:
                QTimer.singleShot(0, lambda message=str(exc): QMessageBox.warning(self, 'Горячая клавиша недоступна', message))
        events = self.store.recent(100)
        for data in events:
            self.render_operation(data)
        if events:
            self.historyHint.setText('Предыдущие операции')
        unfinished = self.store.unfinished()
        if unfinished:
            message = '\n'.join(f"{r['source']} → {r['destination']}" for r in unfinished)
            QTimer.singleShot(0, lambda: QMessageBox.warning(self, 'Проверьте файлы после сбоя',
                'Есть незавершённые записи. Проверьте обе папки; приложение не удаляет эти файлы автоматически.\n' + message))
        self.source_timer = QTimer(self)
        self.source_timer.timeout.connect(self.refresh_controls)
        self.source_timer.start(2000)
        self.populate_history_scopes()
        self.refresh_controls()

    def add_source_path(self, path, enabled=True):
        if self.worker or self.undo_worker:
            return
        path = str(Path(path).expanduser())
        if any(Path(p).resolve() == Path(path).resolve() for p in self.all_sources()):
            return
        item = SourceItem(path)
        item.setData(Qt.ItemDataRole.UserRole, path)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(Qt.CheckState.Checked if enabled else Qt.CheckState.Unchecked)
        item.setSizeHint(QSize(0, 40))
        self.sources.addItem(item)
        self.sources.setItemWidget(item, SourceRow(self, item))
        self.refresh_controls()

    def source_changed(self, item):
        row = self.sources.itemWidget(item)
        if row:
            row.sync(item)
        self.refresh_controls()
        self.save_settings()

    def set_all_sources(self, enabled):
        if self.worker or self.undo_worker:
            return
        with QSignalBlocker(self.sources):
            for index in range(self.sources.count()):
                self.sources.item(index).setCheckState(Qt.CheckState.Checked if enabled else Qt.CheckState.Unchecked)
        self.refresh_controls()
        self.save_settings()

    def remove_source_item(self, item):
        if self.worker or self.undo_worker:
            return
        index = self.sources.row(item)
        if index >= 0:
            self.sources.takeItem(index)
            self.refresh_controls()
            self.save_settings()

    def active_sources(self):
        return [source_path(self.sources.item(i)) for i in range(self.sources.count())
                if self.sources.item(i).data(Qt.ItemDataRole.CheckStateRole) != Qt.CheckState.Unchecked.value]

    def mode_changed(self, *_):
        self.options['mode'] = self.mode.currentData()
        self.copy_mode.setChecked(self.mode.currentData() == 'copy')
        self.move_mode.setChecked(self.mode.currentData() == 'move')
        self.refresh_controls()
        if hasattr(self, 'settings_file'):
            self.save_settings()

    def show_preferences(self):
        Preferences(self).exec()

    def hotkey_toggle(self):
        if QApplication.activeModalWidget() is None:
            self.toggle_session()

    def setup_tray(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(self)
        self.tray_menu = QMenu(self)
        self.tray_status = self.tray_menu.addAction('Сессия выключена')
        self.tray_status.setEnabled(False)
        self.tray_menu.addAction('Показать окно', self.reveal)
        self.tray_toggle = self.tray_menu.addAction('Начать сбор', self.hotkey_toggle)
        self.tray_menu.addAction('Открыть папку проекта', self.open_project)
        self.tray_menu.addSeparator()
        self.tray_menu.addAction('Завершить работу', self.quit_app)
        self.tray.setContextMenu(self.tray_menu)
        self.tray.activated.connect(lambda reason: self.reveal() if reason == QSystemTrayIcon.ActivationReason.DoubleClick else None)
        self.update_tray(False)
        self.tray.show()

    def update_tray(self, active):
        if self.tray is None:
            return
        image = QPixmap(32, 32)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor('#167745' if active else '#6b6b72'))
        painter.drawRoundedRect(4, 8, 24, 19, 4, 4)
        painter.drawRoundedRect(4, 5, 12, 10, 3, 3)
        painter.setBrush(QColor('white'))
        painter.drawEllipse(13, 14, 7, 7) if active else painter.drawRect(13, 14, 7, 7)
        painter.end()
        self.tray.setIcon(QIcon(image))
        self.tray.setToolTip('SessionSort — ' + ('сбор включён' if active else 'сбор выключен'))
        self.tray_status.setText('● Сессия включена' if active else '■ Сессия выключена')
        self.tray_toggle.setText('Остановить' if active else 'Начать сбор')

    def reveal(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def quit_app(self):
        if self.worker or self.undo_worker:
            QMessageBox.information(self, 'Сессия работает', 'Сначала остановите сбор и дождитесь завершения операции.')
            self.reveal()
            return
        self.quitting = True
        self.close()
        QApplication.instance().quit()

    def eventFilter(self, watched, event):
        if watched is QApplication.instance() and event.type() == QEvent.Type.Quit and not self.quitting:
            self.quit_app()
            return True
        if watched is self.sources.viewport() and event.type() == QEvent.Type.Resize:
            self.empty_sources.setGeometry(self.sources.viewport().rect())
        return super().eventFilter(watched, event)

    def refresh_controls(self, *_):
        busy = self.worker is not None or self.undo_worker is not None
        has_project = bool(self.project.text())
        has_sources = bool(self.active_sources())
        self.choose_project.setEnabled(not busy)
        self.add_source.setEnabled(not busy)
        count, enabled = self.sources.count(), len(self.active_sources())
        self.sourceCaption.setText(f'Источники · {count}')
        self.source_count.setText(f'Включено {enabled} из {count}')
        self.enable_all.setEnabled(not busy and enabled < count)
        self.disable_all.setEnabled(not busy and enabled > 0)
        self.open_button.setEnabled(has_project)
        available = has_project and Path(self.project.text()).is_dir() and any(Path(p).is_dir() for p in self.active_sources())
        self.toggle.setEnabled(not self.undo_worker and ((not self.worker.stop_requested.is_set()) if self.worker else available and not busy))
        self.mode.setEnabled(not busy)
        self.copy_mode.setEnabled(not busy)
        self.move_mode.setEnabled(not busy)
        self.sources.setEnabled(not busy)
        self.preferences_button.setEnabled(not busy)
        self.undo_button.setEnabled(bool(self.session and self.session.last_success and not self.session.undo_done)
                                   and not self.undo_worker and not (self.worker and self.worker.stop_requested.is_set()))
        if self.tray:
            self.tray_toggle.setEnabled(self.toggle.isEnabled())
        for index in range(self.sources.count()):
            item = self.sources.item(index)
            item.setToolTip(source_path(item))
            row = self.sources.itemWidget(item)
            if row:
                row.sync(item)
        self.sources.viewport().update()
        self.empty_sources.setVisible(not self.sources.count())
        self.empty_sources.setGeometry(self.sources.viewport().rect())
        if has_project:
            path = Path(self.project.text())
            self.open_button.setText(path.name or str(path))
            self.choose_project.setText("Изменить…")
            self.choose_project.setToolTip(str(path))
            self.project_path.setText(str(path))
        else:
            self.choose_project.setText("Выбрать…")
            self.open_button.setText("Выберите папку проекта")
            self.choose_project.setToolTip("Папка, куда будут копироваться новые файлы")
            self.project_path.clear()
        if not busy:
            if has_project and not Path(self.project.text()).is_dir():
                self.state.setText('Папка проекта недоступна')
            elif has_sources and not any(Path(p).is_dir() for p in self.active_sources()):
                self.state.setText('Источники недоступны')
            else:
                self.state.setText('Готово к сбору' if available else 'Выберите папки')
            self.stateHint.setText('Оригиналы остаются на месте' if self.mode.currentData() == 'copy' else 'Оригиналы удаляются после проверки')

    def show_history(self, expanded):
        if expanded:
            self._compact_height = self.height()
        self.historyToggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self.historyPanel.setVisible(expanded)
        self.centralWidget().layout().activate()
        height = self._compact_height + 208 if expanded else self._compact_height
        self.resize(self.width(), max(height, self.minimumSizeHint().height()))

    def pick_project(self):
        folder = QFileDialog.getExistingDirectory(self, "Папка проекта")
        if folder:
            project = Path(folder).resolve()
            if any(project == Path(p).resolve() or project.is_relative_to(Path(p).resolve())
                   or Path(p).resolve().is_relative_to(project) for p in self.all_sources()):
                QMessageBox.warning(self, 'Папки пересекаются', 'Проект и источники должны находиться отдельно друг от друга.')
                return
            self.project.setText(folder)
            self.save_settings()

    def pick_source(self):
        folder = QFileDialog.getExistingDirectory(self, "Папка-источник")
        existing = self.all_sources()
        if folder and folder not in existing:
            path = Path(folder).resolve()
            if self.project.text():
                project = Path(self.project.text()).resolve()
                if path == project or path.is_relative_to(project) or project.is_relative_to(path):
                    QMessageBox.warning(self, 'Папки пересекаются', 'Проект и источник должны находиться отдельно друг от друга.')
                    return
            self.add_source_path(folder)
            self.save_settings()

    def all_sources(self):
        return [source_path(self.sources.item(i)) for i in range(self.sources.count())]

    def open_project(self):
        path = Path(self.project.text())
        if not self.project.text() or not path.is_dir():
            QMessageBox.warning(self, "Папка недоступна", "Сначала выберите доступную папку проекта.")
        elif not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            QMessageBox.warning(self, "Не удалось открыть", "ОС не смогла открыть эту папку.")

    def load_settings(self):
        try:
            data = json.loads(self.settings_file.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return
            if isinstance(data.get("project"), str):
                self.project.setText(data["project"])
            sources = data.get("sources", [])
            if isinstance(sources, list):
                for p in sources:
                    if isinstance(p, str):
                        self.add_source_path(p)
                    elif isinstance(p, dict) and isinstance(p.get('path'), str):
                        self.add_source_path(p['path'], p.get('enabled', True))
            options = data.get('options', {})
            if isinstance(options, dict):
                if options.get('mode') in ('copy', 'move'):
                    self.options['mode'] = options['mode']
                try:
                    if isinstance(options.get('rules'), dict):
                        self.options['rules'] = {k: sorted(v) for k, v in validate_rules(options['rules']).items()}
                except (ValueError, TypeError, AttributeError):
                    pass
                if isinstance(options.get('patterns'), list):
                    self.options['patterns'] = [p for p in options['patterns'] if isinstance(p, str)]
                if isinstance(options.get('hotkey'), str):
                    self.options['hotkey'] = options['hotkey']
                self.options['notifications'] = options.get('notifications') is True
            self.mode.setCurrentIndex(self.mode.findData(self.options['mode']))
        except (OSError, ValueError):
            pass

    def save_settings(self):
        if self._loading:
            return True
        data = {"project": self.project.text(),
                "sources": [dict(path=source_path(self.sources.item(i)), enabled=self.sources.item(i).data(Qt.ItemDataRole.CheckStateRole) != Qt.CheckState.Unchecked.value)
                            for i in range(self.sources.count())], 'options': self.options}
        try:
            self.settings_file.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.settings_file.with_suffix(".tmp")
            temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            temporary.replace(self.settings_file)
            return True
        except OSError as exc:
            QMessageBox.warning(self, "Настройки не сохранены", str(exc))
            return False

    def toggle_session(self):
        if self.undo_worker:
            return
        if self.worker is not None:
            self.worker.stop_requested.set()
            self.toggle.setEnabled(False)
            self.state.setText("Завершаем обработку…")
            self.stateHint.setText("Текущая операция будет завершена.")
            return
        if not self.project.text() or not self.active_sources():
            QMessageBox.warning(self, "Не хватает папок", "Выберите проект и добавьте источник.")
            return
        if not self.save_settings():
            return
        if self.mode.currentData() == 'move' and QMessageBox.question(self, 'Начать перемещение?',
                'Новые файлы будут удалены из источников после записи и проверки копии в проекте. Продолжить?',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        self.failure = False
        self.history_scope.setCurrentIndex(0)
        self.history.setRowCount(0)
        self.historyHint.setText("Ожидаем новые файлы")
        self.session = Session(self.project.text(),
                               self.active_sources(), mode=self.mode.currentData(),
                               rules=self.options['rules'], patterns=self.options['patterns'], store=self.store)
        self.populate_history_scopes()
        self.worker = Worker(self.session)
        self.worker.operation.connect(self.add_operation)
        self.worker.ready.connect(self.session_ready)
        self.worker.failed.connect(self.session_failed)
        self.worker.finished.connect(self.session_finished)
        for widget in (self.choose_project, self.add_source, self.enable_all, self.disable_all):
            widget.setEnabled(False)
        self.state.setText("Подготовка…")
        self.stateHint.setText("Проверяем выбранные папки.")
        self.toggle.setText("Остановить")
        self.worker.start()
        self.refresh_controls()

    def session_ready(self):
        if self.worker and not self.worker.stop_requested.is_set():
            self.state.setText("● Сбор включён")
            self.stateHint.setText('Копирование новых файлов.' if self.session.mode == 'copy' else 'Перемещение новых файлов.')
            self.style_session(True)
            self.update_tray(True)

    def style_session(self, active):
        for widget in (self.state, self.toggle):
            widget.setProperty("active", active)
            widget.style().unpolish(widget)
            widget.style().polish(widget)
            widget.update()

    def session_failed(self, message):
        self.failure = True
        QMessageBox.warning(self, "Сессия не запущена", message)

    def add_operation(self, data):
        self.render_operation(data)
        if not self.session:
            return
        successful = sum(op.status in ('Скопировано', 'Перемещено') for op in self.session.operations)
        errors = sum(op.status == 'Ошибка' for op in self.session.operations)
        self.historyHint.setText(f'Готово: {successful}' + (f' · Ошибок: {errors}' if errors else ''))
        if data['status'] == 'Ошибка':
            self.historyToggle.setChecked(True)
            self.stateHint.setText(Path(data['source']).name + ': ' + data['detail'])
            if self.tray:
                self.tray.showMessage('Ошибка SessionSort', data['source'] + '\n' + data['detail'], QSystemTrayIcon.MessageIcon.Warning)
            if not self.isVisible():
                self.reveal()
        elif self.options['notifications'] and self.tray and data['status'] in ('Скопировано', 'Перемещено'):
            self.tray.showMessage('SessionSort — ' + data['status'].lower(), Path(data['source']).name)
        self.history.scrollToBottom()
        self.undo_button.setEnabled(bool(self.session.last_success and not self.session.undo_done) and not self.undo_worker)

    def render_operation(self, data):
        row = self.history.rowCount()
        self.history.insertRow(row)
        values = [data["time"], Path(data["source"]).name, data["category"], data["status"]]
        for column, value in enumerate(values):
            item = QTableWidgetItem(value)
            item.setToolTip(data["source"] + "\n" + data["destination"] + "\n" + data["detail"])
            self.history.setItem(row, column, item)

    def session_finished(self):
        worker = self.worker
        self.worker = None
        worker.deleteLater()
        self.state.setText("Сбор завершён")
        self.stateHint.setText("Оригиналы остались на месте.")
        self.style_session(False)
        self.update_tray(False)
        self.populate_history_scopes()
        self.toggle.setText("Начать сбор")
        self.toggle.setEnabled(True)
        self.refresh_controls()
        self.state.setText("Сбор завершён" if not self.failure else "Сессия не запущена")
        if not self.failure:
            self.reveal()
            self.show_report()

    def undo_last(self):
        if self.undo_worker or not self.session or not self.session.last_success or self.session.undo_done:
            return
        record = self.session.last_success
        question = ('Удалить созданную копию из проекта? Оригинал останется на месте.'
                    if self.session.mode == 'copy' else 'Вернуть последний перемещённый файл в исходную папку?')
        if QMessageBox.question(self, 'Отмена последней операции', question + '\n' + record['destination'],
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        # Сигналы принадлежат рабочим потокам, сама сессия не зависит от Qt.
        self.undo_worker = UndoWorker(self.session, record['id'])
        self.undo_worker.operation.connect(self.add_operation)
        self.undo_worker.failed.connect(lambda message: QMessageBox.warning(self, 'Отмена не выполнена', message))
        self.undo_worker.finished.connect(self.undo_finished)
        self.undo_worker.start()
        self.refresh_controls()
        self.state.setText('Отменяем операцию…')

    def undo_finished(self):
        worker, self.undo_worker = self.undo_worker, None
        worker.deleteLater()
        self.refresh_controls()
        self.state.setText('Операция отменена' if self.session.undo_done else 'Отмена не выполнена')

    def populate_history_scopes(self):
        selected = self.history_scope.currentData()
        with QSignalBlocker(self.history_scope):
            self.history_scope.clear()
            self.history_scope.addItem('Последние операции', None)
            for session in self.store.sessions():
                if self.session and session['id'] == self.session.id:
                    continue
                self.history_scope.addItem((session['started'] or 'Без даты')[:16].replace('T', ' ') + ' · ' + Path(session['project']).name, session)
            if selected:
                for i in range(1, self.history_scope.count()):
                    if self.history_scope.itemData(i)['id'] == selected['id']:
                        self.history_scope.setCurrentIndex(i)
                        break
        self.change_history_scope()

    def change_history_scope(self, *_):
        session = self.history_scope.currentData()
        self.history.setVisible(not bool(session))
        self.session_report.setVisible(bool(session))
        self.session_report.setPlainText(session['report'] if session else '')

    def show_report(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Сессия завершена")
        dialog.resize(560, 440)
        dialog.setStyleSheet(self.centralWidget().styleSheet())
        layout = QVBoxLayout(dialog)
        text = QPlainTextEdit()
        text.setReadOnly(True)
        report = self.session.report()
        text.setPlainText(report)
        layout.addWidget(text)
        save = QPushButton("Сохранить отчёт")
        save.setFixedHeight(32)
        def save_report():
            name, _ = QFileDialog.getSaveFileName(dialog, "Сохранить отчёт",
                                                "SessionSort_report.md", "Markdown (*.md)")
            if name:
                try:
                    with Path(name).open("x", encoding="utf-8") as output:
                        output.write(report)
                except OSError as exc:
                    QMessageBox.warning(dialog, "Отчёт не сохранён",
                                        str(exc) + "\nВыберите новое свободное имя.")
        save.clicked.connect(save_report)
        layout.addWidget(save)
        open_project = QPushButton('Открыть папку проекта')
        open_project.setFixedHeight(32)
        open_project.clicked.connect(self.open_project)
        layout.addWidget(open_project)
        close = QPushButton("Закрыть")
        close.setFixedHeight(32)
        close.clicked.connect(dialog.accept)
        layout.addWidget(close)
        dialog.exec()

    def closeEvent(self, event):
        if self.tray is not None and not self.quitting:
            self.hide()
            event.ignore()
        elif self.worker is not None or self.undo_worker is not None:
            QMessageBox.information(self, "Сессия работает",
                                    "Сначала выключите сессию и дождитесь окончания копирования.")
            event.ignore()
        else:
            self.hotkey.close()
            if self.tray:
                self.tray.hide()
            event.accept()


def run():
    app = QApplication(sys.argv)
    app.setApplicationName("SessionSort")
    app.setOrganizationName("SessionSort")
    directory = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation))
    directory.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(directory / 'application.lock'))
    if not lock.tryLock(0):
        QMessageBox.information(None, 'SessionSort уже работает', 'Откройте окно через значок SessionSort в строке меню или системном трее.')
        return
    try:
        window = Window()
    except OSError as exc:
        QMessageBox.critical(None, 'Не удалось открыть SessionSort', str(exc) + '\nПроверьте доступ к папке данных приложения.')
        return
    app.installEventFilter(window)
    app.setQuitOnLastWindowClosed(window.tray is None)
    app.aboutToQuit.connect(window.hotkey.close)
    window.show()
    exit_code = app.exec()
    lock.unlock()
    sys.exit(exit_code)
