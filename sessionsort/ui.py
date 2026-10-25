"""Окно и фоновый поток. Копирование не блокирует интерфейс."""

from pathlib import Path
from threading import Event
import json
import sys

from PySide6.QtCore import QThread, Signal, QStandardPaths, QUrl, QFile, QIODevice
from PySide6.QtGui import QDesktopServices, QColor
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QLineEdit, QListWidget, QFileDialog,
    QMessageBox, QTableWidget, QTableWidgetItem, QHeaderView,
    QDialog, QPlainTextEdit, QGraphicsDropShadowEffect,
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


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.worker = None
        self.session = None
        self.failure = False
        self.setWindowTitle("SessionSort")
        self.resize(960, 780)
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
        for name, kind in (("project", QLineEdit), ("sources", QListWidget),
                           ("state", QLabel), ("stateHint", QLabel),
                           ("historyHint", QLabel), ("history", QTableWidget),
                           ("choose_project", QPushButton), ("add_source", QPushButton),
                           ("remove_source", QPushButton), ("toggle", QPushButton)):
            setattr(self, name, root.findChild(kind, name))
        self.choose_project.clicked.connect(self.pick_project)
        root.findChild(QPushButton, "open_project").clicked.connect(self.open_project)
        self.add_source.clicked.connect(self.pick_source)
        self.remove_source.clicked.connect(self.delete_source)
        self.toggle.clicked.connect(self.toggle_session)
        self.history.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.history.verticalHeader().setVisible(False)
        self.history.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        for name, blur, offset, alpha in (("folder", 22, 6, 65), ("paper", 10, 3, 42)):
            surface = root.findChild(QWidget, name)
            shadow = QGraphicsDropShadowEffect(surface)
            shadow.setBlurRadius(blur)
            shadow.setOffset(0, offset)
            shadow.setColor(QColor(63, 45, 17, alpha))
            surface.setGraphicsEffect(shadow)
        directory = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation))
        self.settings_file = directory / "settings.json"
        self.load_settings()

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
            self.state.setText("ЗАВЕРШАЕМ ТЕКУЩУЮ ОПЕРАЦИЮ…")
            self.stateHint.setText("Дожидаемся окончания копирования.")
            return
        if not self.project.text() or not self.sources.count():
            QMessageBox.warning(self, "Не хватает папок", "Выберите проект и добавьте источник.")
            return
        self.save_settings()
        self.failure = False
        self.history.setRowCount(0)
        self.historyHint.setText("Ожидаем новые материалы")
        self.session = Session(self.project.text(),
                               [self.sources.item(i).text() for i in range(self.sources.count())])
        self.worker = Worker(self.session)
        self.worker.operation.connect(self.add_operation)
        self.worker.ready.connect(self.session_ready)
        self.worker.failed.connect(self.session_failed)
        self.worker.finished.connect(self.session_finished)
        for widget in (self.choose_project, self.add_source, self.remove_source):
            widget.setEnabled(False)
        self.state.setText("ПОДГОТОВКА СЕССИИ…")
        self.stateHint.setText("Запоминаем файлы, которые уже есть в источниках.")
        self.toggle.setText("Выключить сессию")
        self.worker.start()

    def session_ready(self):
        if self.worker and not self.worker.stop_requested.is_set():
            self.state.setText("СЕССИЯ ВКЛЮЧЕНА · КОПИРОВАНИЕ")
            self.stateHint.setText("Новые материалы отправятся в папку проекта.")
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
        self.historyHint.setText(f"Записей: {self.history.rowCount()}")
        self.history.scrollToBottom()

    def session_finished(self):
        worker = self.worker
        self.worker = None
        worker.deleteLater()
        self.state.setText("СЕССИЯ ВЫКЛЮЧЕНА")
        self.stateHint.setText("Материалы на месте. Можно начать новую сессию.")
        self.style_session(False)
        self.toggle.setText("Включить сессию")
        self.toggle.setEnabled(True)
        for widget in (self.choose_project, self.add_source, self.remove_source):
            widget.setEnabled(True)
        if not self.failure:
            self.show_report()

    def show_report(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Сессия завершена")
        dialog.resize(560, 440)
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
