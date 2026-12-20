"""Компактное окно и фоновые файловые операции."""

from pathlib import Path
from threading import Event
import json
import sys
from dataclasses import asdict

from PySide6.QtCore import QThread, Signal, QStandardPaths, QUrl, QFile, QIODevice, Qt, QSize, QEvent, QTimer, QLockFile, QSignalBlocker, QCollator, QLocale
from PySide6.QtGui import QDesktopServices, QColor, QFontDatabase, QIcon, QPixmap, QPainter, QPalette, QFont, QAction, QKeySequence
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout,
    QLabel, QPushButton, QLineEdit, QListWidget, QFileDialog,
    QMessageBox, QTableWidget, QTableWidgetItem, QHeaderView,
    QDialog, QPlainTextEdit, QComboBox, QHBoxLayout, QSystemTrayIcon, QMenu,
    QListWidgetItem, QStyledItemDelegate,
    QToolButton, QToolBar, QFrame, QGroupBox, QStyle, QStyleOptionButton, QCheckBox, QButtonGroup, QSizePolicy,
)
from .engine import Session, CATEGORIES, validate_rules
from .storage import HistoryStore
from .platform import Hotkey
from .preferences import Preferences
from .report import SessionReportDialog


SOURCE_ROW_HEIGHT = 32


def source_background(palette, index):
    base = palette.color(QPalette.ColorRole.Base)
    if index % 2 == 0:
        return base
    alternate = palette.color(QPalette.ColorRole.AlternateBase)
    difference = abs(alternate.lightnessF() - base.lightnessF())
    # Некоторые палитры Qt возвращают белый AlternateBase даже в тёмной теме.
    # Сохраняем системный оттенок, если он даёт умеренное чередование.
    if 0.015 <= difference <= 0.12:
        return alternate
    text = palette.color(QPalette.ColorRole.Text)
    return QColor.fromRgbF(
        base.redF() * 0.96 + text.redF() * 0.04,
        base.greenF() * 0.96 + text.greenF() * 0.04,
        base.blueF() * 0.96 + text.blueF() * 0.04,
        base.alphaF())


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
        painter.fillRect(option.rect, source_background(option.palette, index.row()))

    def updateEditorGeometry(self, editor, option, index):
        editor.setGeometry(option.rect)

    def sizeHint(self, option, index):
        return QSize(0, SOURCE_ROW_HEIGHT)


class SourceRow(QWidget):
    def __init__(self, window, item):
        super().__init__()
        self.setObjectName('sourceRow')
        self.setAutoFillBackground(True)
        self.setBackgroundRole(QPalette.ColorRole.Base)
        self.list_widget = window.sources
        self.item = item
        self.path = Path(source_path(item))
        self.checkbox = QCheckBox()
        self.checkbox.setAccessibleName('Брать файлы из папки ' + self.path.name)
        self.checkbox.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.checkbox.setAccessibleDescription(str(self.path))
        self.remove = QPushButton('−')
        self.remove.setProperty('role', 'remove')
        self.remove.setFixedSize(24, 24)
        self.remove.setFlat(True)
        self.remove.setAccessibleName('Убрать папку из списка: ' + self.path.name)
        self.remove.setToolTip('Убрать из списка. Папка и файлы останутся на месте.')
        self.remove.setAutoDefault(False)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 0, 4, 1)
        layout.setSpacing(8)
        layout.addWidget(self.checkbox, 1)
        layout.addWidget(self.remove)
        self.setToolTip(str(self.path))
        self.checkbox.setChecked(item.checkState() == Qt.CheckState.Checked)
        self.checkbox.toggled.connect(lambda enabled: item.setCheckState(Qt.CheckState.Checked if enabled else Qt.CheckState.Unchecked))
        self.remove.clicked.connect(lambda: window.remove_source_item(item))

    def sync(self, item):
        with QSignalBlocker(self.checkbox):
            self.checkbox.setChecked(item.checkState() == Qt.CheckState.Checked)
        available = self.path.is_dir()
        self._label = (self.path.name or str(self.path)) + ('' if available else ' · Недоступна')
        self.update_label()
        self.setBackgroundRole(QPalette.ColorRole.Base)

    def background_color(self):
        return source_background(self.palette(), self.list_widget.row(self.item))

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.fillRect(self.rect(), self.background_color())
        painter.setPen(self.palette().color(QPalette.ColorRole.Mid))
        painter.drawLine(0, self.height() - 1, self.width() - 1, self.height() - 1)

    def update_label(self):
        text = self.checkbox.fontMetrics().elidedText(
            getattr(self, '_label', self.path.name), Qt.TextElideMode.ElideMiddle,
            max(0, self.checkbox.width() - 28))
        self.checkbox.setText(text.replace('&', '&&'))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.update_label()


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
        self.setWindowTitle("Сбор файлов")
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, False)
        self.setWindowFlag(Qt.WindowType.WindowFullscreenButtonHint, False)
        self.setWindowIcon(QIcon(str(Path(__file__).with_name('assets') / 'icon.svg')))
        self.resize(560, 360)
        self._source_count_for_size = None
        self._resize_pending = False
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
        command_bar = self.findChild(QFrame, 'commandBar')
        root.layout().removeWidget(command_bar)
        self.command_toolbar = QToolBar('Сбор', self)
        self.command_toolbar.setObjectName('collectionToolbar')
        self.command_toolbar.setMovable(False)
        self.command_toolbar.setFloatable(False)
        self.command_toolbar.setAllowedAreas(Qt.ToolBarArea.TopToolBarArea)
        self.command_toolbar.addWidget(command_bar)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self.command_toolbar)
        self.setMinimumSize(root.minimumSize())
        small = self.font()
        small.setPointSizeF(max(11, small.pointSizeF() - 2))
        for name in ('project_path', 'stateHint', 'source_count', 'source_help', 'historyHint'):
            self.findChild(QLabel, name).setFont(small)
        for name in ('projectCaption', 'modeCaption', 'sourceCaption', 'state'):
            label = self.findChild(QLabel, name)
            font = label.font()
            font.setWeight(QFont.Weight.Medium)
            label.setFont(font)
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
            setattr(self, name, self.findChild(kind, "open_project" if name == "open_button" else name))
        self.choose_project.clicked.connect(self.pick_project)
        self.choose_project.setFixedWidth(104)
        self.open_button.clicked.connect(self.open_project)
        self.open_button.installEventFilter(self)
        self.open_button.setFlat(False)
        self.open_button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.open_button.setMaximumWidth(16777215)
        self.open_button.setMinimumWidth(0)
        self.add_source.clicked.connect(self.pick_source)
        self.enable_all.clicked.connect(lambda: self.set_all_sources(True))
        self.disable_all.clicked.connect(lambda: self.set_all_sources(False))
        self.toggle.clicked.connect(self.toggle_session)
        self.mode = self.findChild(QComboBox, 'mode')
        self.mode.setFixedHeight(32)
        self.mode.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.mode.setItemData(0, 'copy')
        self.mode.setItemData(1, 'move')
        self.preferences_button = self.findChild(QPushButton, 'preferences_button')
        self.preferences_button.setIcon(QIcon())
        self.preferences_button.setText('Настройки…')
        self.preferences_button.setFixedSize(104, 32)
        self.preferences_button.setFlat(False)
        self.preferences_button.setToolTip('Горячая клавиша, уведомления и правила обработки файлов')
        self.preferences_button.clicked.connect(self.show_preferences)
        self.preferences_button.show()
        self.project_path = self.findChild(QLabel, 'project_path')
        self.project_path.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.project_path.installEventFilter(self)
        self.stateHint.setMinimumWidth(0)
        self.stateHint.setMinimumHeight(self.stateHint.fontMetrics().lineSpacing() * 3)
        self.stateHint.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.stateHint.setWordWrap(True)
        self.source_count = self.findChild(QLabel, 'source_count')
        self.sourceCaption = self.findChild(QLabel, 'sourceCaption')
        self.source_help = self.findChild(QLabel, 'source_help')
        self.undo_button = self.findChild(QPushButton, 'undo_button')
        self.undo_button.setText('Отменить действие')
        self.undo_button.setIcon(QIcon.fromTheme('arrow.uturn.backward', self.style().standardIcon(QStyle.StandardPixmap.SP_ArrowBack)))
        self.undo_button.setFixedSize(184, 32)
        self.undo_button.setFlat(False)
        self.undo_button.setToolTip('Отменить последнее копирование или перемещение файла (' + QKeySequence(QKeySequence.StandardKey.Undo).toString(QKeySequence.SequenceFormat.NativeText) + ')')
        self.undo_button.setAccessibleName('Отменить последнюю операцию')
        self.undo_button.clicked.connect(self.undo_last)
        app_menu = self.menuBar().addMenu('SessionSort')
        self.preferences_action = QAction('Настройки…', self)
        self.preferences_action.setMenuRole(QAction.MenuRole.PreferencesRole)
        self.preferences_action.setShortcut(QKeySequence.StandardKey.Preferences)
        self.preferences_action.triggered.connect(self.show_preferences)
        app_menu.addAction(self.preferences_action)
        quit_action = QAction('Завершить SessionSort', self)
        quit_action.setMenuRole(QAction.MenuRole.QuitRole)
        quit_action.setShortcut(QKeySequence.StandardKey.Quit)
        quit_action.triggered.connect(self.quit_app)
        app_menu.addAction(quit_action)
        collection_menu = self.menuBar().addMenu('Сбор')
        self.toggle_action = QAction('Начать сбор', self)
        self.toggle_action.triggered.connect(self.toggle_session)
        collection_menu.addAction(self.toggle_action)
        edit_menu = self.menuBar().addMenu('Правка')
        self.undo_action = QAction('Отменить последнюю операцию', self)
        self.undo_action.setShortcut(QKeySequence.StandardKey.Undo)
        self.undo_action.triggered.connect(self.undo_last)
        edit_menu.addAction(self.undo_action)
        self.findChild(QLabel, 'projectCaption').setBuddy(self.choose_project)
        self.findChild(QLabel, 'modeCaption').setBuddy(self.mode)
        self.mode.setAccessibleName('Действие с файлами')
        self.sources.setAccessibleDescription('Папки, в которых отслеживаются новые файлы')
        self.state.setAccessibleDescription('Состояние сбора')
        self.state.setWordWrap(True)
        self.history_scope = self.findChild(QComboBox, 'history_scope')
        self.history_scope.setAccessibleName('Сессия для просмотра')
        self.session_report = self.findChild(QPlainTextEdit, 'session_report')
        self.session_report.setReadOnly(True)
        self.history_scope.currentIndexChanged.connect(self.change_history_scope)
        self.mode.currentIndexChanged.connect(self.mode_changed)
        self.history.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.history.verticalHeader().setVisible(False)
        self.history.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.open_button.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_DirIcon))
        self.open_button.setIconSize(QSize(16, 16))
        self.sources.setSortingEnabled(True)
        self.sources.setAlternatingRowColors(True)
        self.sources.setUniformItemSizes(True)
        self.sources.setItemDelegate(SourceDelegate(self.sources))
        self.empty_sources = QLabel("Добавьте папку, из которой нужно брать файлы", self.sources.viewport())
        self.empty_sources.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_sources.setAutoFillBackground(False)
        self.empty_sources.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.sources.viewport().installEventFilter(self)
        self.project.textChanged.connect(self.refresh_controls)
        self.sources.model().rowsInserted.connect(self.refresh_controls)
        self.sources.model().rowsRemoved.connect(self.refresh_controls)
        self.sources.model().modelReset.connect(self.refresh_controls)
        self.sources.itemChanged.connect(self.source_changed)
        self.historyPanel.hide()
        self.historyToggle.setAutoRaise(True)
        self.historyToggle.setStyleSheet('QToolButton { border:0; background:transparent; padding:0; }')
        self.historyToggle.toggled.connect(self.show_history)
        self.toggle.setDefault(True)
        self.toggle.setFixedWidth(144)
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
            self.historyHint.setText('Ранее обработанные файлы')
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
        self.fit_content()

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
        item.setSizeHint(QSize(0, SOURCE_ROW_HEIGHT))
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
        self.tray.setToolTip('SessionSort — ' + ('отслеживание файлов включено' if active else 'отслеживание файлов выключено'))
        self.tray_status.setText('● Отслеживание файлов включено' if active else '■ Отслеживание файлов выключено')
        self.tray_toggle.setText('Остановить сбор' if active else 'Начать сбор')

    def reveal(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def quit_app(self):
        if self.worker or self.undo_worker:
            QMessageBox.information(self, 'Идёт обработка файлов', 'Нажмите «Остановить сбор» и дождитесь завершения обработки файла.')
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
        if watched is self.open_button and event.type() == QEvent.Type.Resize:
            self.update_project_name()
        if watched is self.project_path and event.type() == QEvent.Type.Resize:
            self.update_project_path()
        return super().eventFilter(watched, event)

    def refresh_controls(self, *_):
        busy = self.worker is not None or self.undo_worker is not None
        has_project = bool(self.project.text())
        has_sources = bool(self.active_sources())
        self.choose_project.setEnabled(not busy)
        self.add_source.setEnabled(not busy)
        count, enabled = self.sources.count(), len(self.active_sources())
        self.sourceCaption.setText('Откуда брать файлы')
        self.source_help.setText('Чтобы начать сбор, отметьте хотя бы одну папку.' if count and not enabled else
                                 'Новые файлы будут браться только из отмеченных папок.')
        if count != self._source_count_for_size:
            self._source_count_for_size = count
            self.sources.setFixedHeight(SOURCE_ROW_HEIGHT * max(2, min(count, 6)) + 2 * self.sources.frameWidth())
            if not self._resize_pending:
                self._resize_pending = True
                QTimer.singleShot(0, self.fit_content)
        self.source_count.setText(f'Выбрано папок: {enabled} из {count}')
        self.enable_all.setEnabled(not busy and enabled < count)
        self.disable_all.setEnabled(not busy and enabled > 0)
        self.open_button.setEnabled(has_project)
        available = has_project and Path(self.project.text()).is_dir() and any(Path(p).is_dir() for p in self.active_sources())
        self.toggle.setEnabled(not self.undo_worker and ((not self.worker.stop_requested.is_set()) if self.worker else available and not busy))
        self.toggle_action.setText(self.toggle.text())
        self.toggle_action.setEnabled(self.toggle.isEnabled())
        self.mode.setEnabled(not busy)
        self.sources.setEnabled(not busy)
        self.preferences_button.setEnabled(not busy)
        self.preferences_action.setEnabled(not busy)
        self.undo_button.setEnabled(bool(self.session and self.session.last_success and not self.session.undo_done)
                                   and not self.undo_worker and not (self.worker and self.worker.stop_requested.is_set()))
        self.undo_action.setEnabled(self.undo_button.isEnabled())
        self.undo_button.setToolTip(
            'Отменить последнее копирование или перемещение файла (' +
            QKeySequence(QKeySequence.StandardKey.Undo).toString(QKeySequence.SequenceFormat.NativeText) + ')'
            if self.undo_button.isEnabled() else
            'Пока нечего отменять. Кнопка станет доступна после копирования или перемещения файла.')
        if self.tray:
            self.tray_toggle.setEnabled(self.toggle.isEnabled())
        for index in range(self.sources.count()):
            item = self.sources.item(index)
            item.setToolTip(source_path(item))
            row = self.sources.itemWidget(item)
            if row:
                row.sync(item)
        focus_order = [self.toggle, self.preferences_button, self.undo_button,
                       self.open_button, self.choose_project, self.mode, self.add_source]
        for index in range(self.sources.count()):
            row = self.sources.itemWidget(self.sources.item(index))
            if row:
                focus_order.extend((row.checkbox, row.remove))
        focus_order.extend((self.enable_all, self.disable_all, self.historyToggle, self.history_scope, self.history))
        for before, after in zip(focus_order, focus_order[1:]):
            QWidget.setTabOrder(before, after)
        self.sources.viewport().update()
        self.empty_sources.setVisible(not self.sources.count())
        self.empty_sources.setGeometry(self.sources.viewport().rect())
        if has_project:
            path = Path(self.project.text())
            self.update_project_name()
            self.open_button.setToolTip(str(path))
            self.choose_project.setText("Изменить…")
            self.choose_project.setToolTip(str(path))
            self.update_project_path()
        else:
            self.choose_project.setText("Выбрать…")
            self.open_button.setText("Не выбрана")
            self.choose_project.setToolTip("Папка, в которой будут собраны новые файлы")
            self.project_path.clear()
        if not busy:
            if has_project and not Path(self.project.text()).is_dir():
                self.state.setText('Папка проекта недоступна')
            elif not has_project:
                self.state.setText('Выберите папку для файлов')
            elif not count:
                self.state.setText('Добавьте исходные папки')
            elif not has_sources:
                self.state.setText('Не выбраны папки для сбора')
            elif not any(Path(p).is_dir() for p in self.active_sources()):
                self.state.setText('Исходные папки недоступны')
            else:
                self.state.setText('Можно начать сбор файлов')
            self.stateHint.setText('Исходные файлы останутся в своих папках' if self.mode.currentData() == 'copy' else 'Исходный файл удаляется после проверки копии')

    def update_project_name(self):
        if self.project.text():
            path = Path(self.project.text())
            option = QStyleOptionButton()
            self.open_button.initStyleOption(option)
            contents = self.open_button.style().subElementRect(
                QStyle.SubElement.SE_PushButtonContents, option, self.open_button)
            icon_width = self.open_button.iconSize().width() + 4
            self.open_button.setText(self.open_button.fontMetrics().elidedText(
                path.name or str(path), Qt.TextElideMode.ElideMiddle,
                max(0, contents.width() - icon_width)))

    def update_project_path(self):
        path = self.project.text()
        self.project_path.setToolTip(path)
        self.project_path.setText(self.project_path.fontMetrics().elidedText(
            path, Qt.TextElideMode.ElideMiddle, max(0, self.project_path.width())))

    def fit_content(self):
        self._resize_pending = False
        self.setMinimumSize(0, 0)
        self.setMaximumSize(16777215, 16777215)
        self.centralWidget().setMinimumHeight(0)
        for group in self.centralWidget().findChildren(QGroupBox):
            group.setMinimumSize(0, 0)
            group.layout().invalidate()
            group.layout().activate()
            required = max(group.minimumSizeHint().height(),
                           group.layout().totalHeightForWidth(group.width()))
            group.setMinimumHeight(required)
            group.updateGeometry()
        body = self.findChild(QWidget, 'body')
        body.setMinimumHeight(0)
        body.layout().invalidate()
        body.layout().activate()
        body.updateGeometry()
        self.centralWidget().layout().invalidate()
        self.centralWidget().layout().activate()
        self.layout().invalidate()
        self.layout().activate()
        menu_height = 0 if self.menuBar().isNativeMenuBar() else self.menuBar().sizeHint().height()
        height = self.centralWidget().layout().minimumSize().height() + menu_height + self.command_toolbar.sizeHint().height()
        if not self.historyToggle.isChecked():
            self._compact_height = height
        self.setFixedSize(560, height)
        available = self.screen().availableGeometry()
        frame = self.frameGeometry()
        self.move(max(available.left(), min(frame.left(), available.right() - frame.width() + 1)),
                  max(available.top(), min(frame.top(), available.bottom() - frame.height() + 1)))

    def show_history(self, expanded):
        self.historyToggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self.historyPanel.setVisible(expanded)
        self.fit_content()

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
            self.toggle_action.setEnabled(False)
            self.state.setText("Завершаем обработку…")
            self.stateHint.setText("Текущая операция будет завершена.")
            return
        if not self.project.text() or not self.active_sources():
            QMessageBox.warning(self, "Не выбраны папки", "Выберите папку для сохранения и добавьте папку с исходными файлами.")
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
        self.state.setText("Проверяем папки…")
        self.stateHint.setText("Проверяем выбранные папки.")
        self.toggle.setText("Остановить сбор")
        self.worker.start()
        self.refresh_controls()

    def session_ready(self):
        if self.worker and not self.worker.stop_requested.is_set():
            self.state.setText("Отслеживаем новые файлы")
            self.stateHint.setText('Новые файлы копируются в выбранную папку.' if self.session.mode == 'copy' else 'Новые файлы перемещаются в выбранную папку.')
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
        QMessageBox.warning(self, "Ошибка при сборе файлов", message)

    def add_operation(self, data):
        self.render_operation(data)
        if not self.session:
            return
        successful = sum(op.status in ('Скопировано', 'Перемещено') for op in self.session.operations)
        errors = sum(op.status == 'Ошибка' for op in self.session.operations)
        self.historyHint.setText(f'Обработано файлов: {successful}' + (f' · Ошибок: {errors}' if errors else ''))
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
        self.undo_action.setEnabled(self.undo_button.isEnabled())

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
        self.state.setText("Сбор файлов остановлен")
        self.stateHint.setText("Обработка файлов завершена.")
        self.style_session(False)
        self.update_tray(False)
        self.populate_history_scopes()
        self.toggle.setText("Начать сбор")
        self.toggle.setEnabled(True)
        self.refresh_controls()
        self.state.setText("Сбор файлов остановлен" if not self.failure else "Ошибка при сборе файлов")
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
            self.history_scope.addItem('Недавно обработанные файлы', None)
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
        SessionReportDialog(self).exec()

    def closeEvent(self, event):
        if self.tray is not None and not self.quitting:
            self.hide()
            event.ignore()
        elif self.worker is not None or self.undo_worker is not None:
            QMessageBox.information(self, "Идёт обработка файлов",
                                    "Остановите сбор файлов и дождитесь завершения текущей операции.")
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
