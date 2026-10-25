"""Окно и фоновый поток. Копирование не блокирует интерфейс."""

from pathlib import Path
from threading import Event
import json
import sys

from PySide6.QtCore import QThread, Signal, QStandardPaths, QUrl, QFile, QIODevice, Qt, QSize, QEvent
from PySide6.QtGui import QDesktopServices, QColor, QFontDatabase
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout,
    QLabel, QPushButton, QLineEdit, QListWidget, QFileDialog,
    QMessageBox, QTableWidget, QTableWidgetItem, QHeaderView,
    QDialog, QPlainTextEdit, QGraphicsDropShadowEffect,
    QToolButton, QFrame, QStyle, QStyledItemDelegate,
)
from .engine import Session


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
            self.session.stop()


class FolderDelegate(QStyledItemDelegate):
    """Показывает имена папок, сохраняя полные пути в модели."""

    def sizeHint(self, option, index):
        return QSize(0, 44)

    def paint(self, painter, option, index):
        path = Path(index.data())
        painter.save()
        if option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(option.rect, QColor("#e5edf4"))
        icon = option.widget.style().standardIcon(QStyle.StandardPixmap.SP_DirIcon)
        icon.paint(painter, option.rect.x() + 12, option.rect.y() + 9, 26, 26)
        text = option.rect.adjusted(50, 0, -12, 0)
        painter.setFont(option.font)
        painter.setPen(QColor("#383631"))
        painter.drawText(text, Qt.AlignmentFlag.AlignVCenter,
                         option.fontMetrics.elidedText(path.name or str(path), Qt.TextElideMode.ElideMiddle, text.width()))
        painter.restore()


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.worker = None
        self.session = None
        self.failure = False
        self.setWindowTitle("SessionSort")
        self.resize(760, 520)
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
        self.setMinimumSize(root.minimumSize())
        self.project = QLineEdit(self)
        self.project.hide()
        for name, kind in (("sources", QListWidget),
                           ("state", QLabel), ("stateHint", QLabel),
                           ("historyHint", QLabel), ("history", QTableWidget),
                           ("choose_project", QPushButton), ("add_source", QPushButton),
                           ("remove_source", QPushButton), ("toggle", QPushButton),
                           ("historyToggle", QToolButton), ("historyPanel", QFrame),
                           ("open_button", QPushButton)):
            setattr(self, name, root.findChild(kind, "open_project" if name == "open_button" else name))
        self.choose_project.clicked.connect(self.pick_project)
        self.open_button.clicked.connect(self.open_project)
        self.add_source.clicked.connect(self.pick_source)
        self.remove_source.clicked.connect(self.delete_source)
        self.toggle.clicked.connect(self.toggle_session)
        self.history.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.history.verticalHeader().setVisible(False)
        self.history.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.choose_project.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_DirIcon))
        self.choose_project.setIconSize(QSize(24, 24))
        self.sources.setItemDelegate(FolderDelegate(self.sources))
        self.empty_sources = QLabel("Добавьте папку с новыми файлами", self.sources.viewport())
        self.empty_sources.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_sources.setStyleSheet("color:#827e74; background:transparent;")
        self.empty_sources.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.sources.viewport().installEventFilter(self)
        self.project.textChanged.connect(self.refresh_controls)
        self.sources.model().rowsInserted.connect(self.refresh_controls)
        self.sources.model().rowsRemoved.connect(self.refresh_controls)
        self.sources.model().modelReset.connect(self.refresh_controls)
        self.sources.itemSelectionChanged.connect(self.refresh_controls)
        self.historyPanel.hide()
        self.historyToggle.toggled.connect(self.show_history)
        self.toggle.setDefault(True)
        self._compact_height = self.height()
        for name, blur, offset, alpha in (("folder", 16, 4, 45), ("paper", 7, 2, 30)):
            surface = root.findChild(QWidget, name)
            shadow = QGraphicsDropShadowEffect(surface)
            shadow.setBlurRadius(blur)
            shadow.setOffset(0, offset)
            shadow.setColor(QColor(63, 45, 17, alpha))
            surface.setGraphicsEffect(shadow)
        directory = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation))
        self.settings_file = directory / "settings.json"
        self.load_settings()
        self.refresh_controls()

    def eventFilter(self, watched, event):
        if watched is self.sources.viewport() and event.type() == QEvent.Type.Resize:
            self.empty_sources.setGeometry(self.sources.viewport().rect())
        return super().eventFilter(watched, event)

    def refresh_controls(self, *_):
        busy = self.worker is not None
        has_project = bool(self.project.text())
        has_sources = bool(self.sources.count())
        self.choose_project.setEnabled(not busy)
        self.add_source.setEnabled(not busy)
        self.remove_source.setEnabled(not busy and self.sources.currentRow() >= 0)
        self.open_button.setEnabled(has_project)
        self.toggle.setEnabled(not self.worker.stop_requested.is_set() if busy else has_project and has_sources)
        for index in range(self.sources.count()):
            self.sources.item(index).setToolTip(self.sources.item(index).text())
        self.empty_sources.setVisible(not has_sources)
        self.empty_sources.setGeometry(self.sources.viewport().rect())
        if has_project:
            path = Path(self.project.text())
            self.choose_project.setText((path.name or str(path)) + "  ▾")
            self.choose_project.setToolTip(str(path))
        else:
            self.choose_project.setText("Выбрать папку проекта…")
            self.choose_project.setToolTip("Папка, куда будут копироваться новые файлы")
        if not busy:
            self.state.setText("Готово к работе" if has_project and has_sources else "Выберите папки")
            self.stateHint.setText("Оригиналы останутся на месте.")

    def show_history(self, expanded):
        if expanded:
            self._compact_height = self.height()
        self.historyToggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self.historyPanel.setVisible(expanded)
        self.centralWidget().layout().activate()
        height = self._compact_height + 164 if expanded else self._compact_height
        self.resize(self.width(), max(height, self.minimumSizeHint().height()))

    def pick_project(self):
        folder = QFileDialog.getExistingDirectory(self, "Папка проекта")
        if folder:
            self.project.setText(folder)
            self.save_settings()

    def pick_source(self):
        folder = QFileDialog.getExistingDirectory(self, "Папка-источник")
        existing = [self.sources.item(i).text() for i in range(self.sources.count())]
        if folder and folder not in existing:
            self.sources.addItem(folder)
            self.save_settings()

    def delete_source(self):
        index = self.sources.currentRow()
        if index >= 0:
            self.sources.takeItem(index)
            self.save_settings()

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
                self.sources.addItems([p for p in sources if isinstance(p, str)])
        except (OSError, ValueError):
            pass

    def save_settings(self):
        data = {"project": self.project.text(),
                "sources": [self.sources.item(i).text() for i in range(self.sources.count())]}
        try:
            self.settings_file.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.settings_file.with_suffix(".tmp")
            temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            temporary.replace(self.settings_file)
        except OSError as exc:
            QMessageBox.warning(self, "Настройки не сохранены", str(exc))

    def toggle_session(self):
        if self.worker is not None:
            self.worker.stop_requested.set()
            self.toggle.setEnabled(False)
            self.state.setText("Завершаем копирование…")
            self.stateHint.setText("Текущий файл будет скопирован до конца.")
            return
        if not self.project.text() or not self.sources.count():
            QMessageBox.warning(self, "Не хватает папок", "Выберите проект и добавьте источник.")
            return
        self.save_settings()
        self.failure = False
        self.history.setRowCount(0)
        self.historyHint.setText("Ожидаем новые файлы")
        self.session = Session(self.project.text(),
                               [self.sources.item(i).text() for i in range(self.sources.count())])
        self.worker = Worker(self.session)
        self.worker.operation.connect(self.add_operation)
        self.worker.ready.connect(self.session_ready)
        self.worker.failed.connect(self.session_failed)
        self.worker.finished.connect(self.session_finished)
        for widget in (self.choose_project, self.add_source, self.remove_source):
            widget.setEnabled(False)
        self.state.setText("Подготовка…")
        self.stateHint.setText("Проверяем выбранные папки.")
        self.toggle.setText("Остановить")
        self.worker.start()

    def session_ready(self):
        if self.worker and not self.worker.stop_requested.is_set():
            self.state.setText("Сбор включён")
            self.stateHint.setText("Оригиналы остаются на месте.")
            self.style_session(True)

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
        row = self.history.rowCount()
        self.history.insertRow(row)
        values = [data["time"], Path(data["source"]).name, data["category"], data["status"]]
        for column, value in enumerate(values):
            item = QTableWidgetItem(value)
            item.setToolTip(data["source"] + "\n" + data["destination"] + "\n" + data["detail"])
            self.history.setItem(row, column, item)
        copied = sum(op.status == "Скопировано" for op in self.session.operations)
        errors = sum(op.status == "Ошибка" for op in self.session.operations)
        self.historyHint.setText(f"Скопировано: {copied}" + (f" · Ошибок: {errors}" if errors else ""))
        if data["status"] == "Ошибка":
            self.historyToggle.setChecked(True)
        self.history.scrollToBottom()

    def session_finished(self):
        worker = self.worker
        self.worker = None
        worker.deleteLater()
        self.state.setText("Сбор завершён")
        self.stateHint.setText("Оригиналы остались на месте.")
        self.style_session(False)
        self.toggle.setText("Начать сбор")
        self.toggle.setEnabled(True)
        self.refresh_controls()
        self.state.setText("Сбор завершён" if not self.failure else "Сессия не запущена")
        if not self.failure:
            self.show_report()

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
        close = QPushButton("Закрыть")
        close.clicked.connect(dialog.accept)
        layout.addWidget(close)
        dialog.exec()

    def closeEvent(self, event):
        if self.worker is not None:
            QMessageBox.information(self, "Сессия работает",
                                    "Сначала выключите сессию и дождитесь окончания копирования.")
            event.ignore()
        else:
            event.accept()


def run():
    app = QApplication(sys.argv)
    app.setApplicationName("SessionSort")
    app.setOrganizationName("SessionSort")
    window = Window()
    window.show()
    sys.exit(app.exec())
