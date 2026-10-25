"""Окно и фоновый поток. Копирование не блокирует интерфейс."""

from pathlib import Path
from threading import Event
import json
import sys

from PySide6.QtCore import QThread, Signal, QStandardPaths, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QLineEdit, QListWidget, QFileDialog,
    QMessageBox, QTableWidget, QTableWidgetItem, QHeaderView,
    QDialog, QPlainTextEdit,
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
        self.setWindowTitle("SessionSort · первый прототип")
        self.resize(900, 720)
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(14)
        title = QLabel("SessionSort")
        title.setObjectName("title")
        layout.addWidget(title)
        layout.addWidget(QLabel("Новые материалы — в папку текущего проекта"))
        layout.addWidget(QLabel("ПАПКА ПРОЕКТА"))
        row = QHBoxLayout()
        self.project = QLineEdit()
        self.project.setReadOnly(True)
        self.project.setPlaceholderText("Выберите папку назначения")
        self.choose_project = QPushButton("Выбрать")
        self.choose_project.clicked.connect(self.pick_project)
        open_button = QPushButton("Открыть")
        open_button.clicked.connect(self.open_project)
        row.addWidget(self.project, 1)
        row.addWidget(self.choose_project)
        row.addWidget(open_button)
        layout.addLayout(row)
        layout.addWidget(QLabel("ИСТОЧНИКИ · только новые файлы верхнего уровня"))
        self.sources = QListWidget()
        self.sources.setMaximumHeight(105)
        layout.addWidget(self.sources)
        row = QHBoxLayout()
        self.add_source = QPushButton("Добавить источник")
        self.add_source.clicked.connect(self.pick_source)
        self.remove_source = QPushButton("Удалить выбранный")
        self.remove_source.clicked.connect(self.delete_source)
        row.addWidget(self.add_source)
        row.addWidget(self.remove_source)
        row.addStretch()
        layout.addLayout(row)
        layout.addWidget(QLabel("Режим прототипа: копирование · оригиналы остаются на месте"))
        layout.addWidget(QLabel("Video · Audio · Images · Documents · Archives · Other"))
        layout.addWidget(QLabel("Пропускаются скрытые файлы, .tmp, .part, .crdownload, .download"))
        self.state = QLabel("СЕССИЯ ВЫКЛЮЧЕНА")
        self.state.setObjectName("state")
        layout.addWidget(self.state)
        self.toggle = QPushButton("Включить сессию")
        self.toggle.setObjectName("toggle")
        self.toggle.clicked.connect(self.toggle_session)
        layout.addWidget(self.toggle)
        layout.addWidget(QLabel("ПОСЛЕДНИЕ ДЕЙСТВИЯ"))
        self.history = QTableWidget(0, 4)
        self.history.setHorizontalHeaderLabels(["Время", "Файл", "Категория", "Результат"])
        self.history.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.history.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        layout.addWidget(self.history, 1)
        self.setStyleSheet("""
            QMainWindow { background: #f3f5fa; }
            QWidget { color: #202c43; font-size: 13px; }
            QLabel#title { font-size: 30px; font-weight: 700; }
            QLabel#state { padding: 12px; background: #e5eaf4; border-radius: 8px;
                           font-weight: 700; }
            QLineEdit, QListWidget, QTableWidget { background: white; border: 1px solid #d5ddeb;
                                                 padding: 6px; border-radius: 6px; }
            QPushButton { background: #e3e9f4; padding: 9px 15px; border: none;
                          border-radius: 6px; }
            QPushButton:hover { background: #d2ddef; }
            QPushButton:disabled { color: #8c95a5; }
            QPushButton#toggle { background: #315ce7; color: white; font-size: 16px;
                                 font-weight: 600; padding: 13px; }
        """)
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
            return
        if not self.project.text() or not self.sources.count():
            QMessageBox.warning(self, "Не хватает папок", "Выберите проект и добавьте источник.")
            return
        self.save_settings()
        self.failure = False
        self.history.setRowCount(0)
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
        self.toggle.setText("Выключить сессию")
        self.worker.start()

    def session_ready(self):
        if self.worker and not self.worker.stop_requested.is_set():
            self.state.setText("СЕССИЯ ВКЛЮЧЕНА · КОПИРОВАНИЕ")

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
        self.history.scrollToBottom()

    def session_finished(self):
        worker = self.worker
        self.worker = None
        worker.deleteLater()
        self.state.setText("СЕССИЯ ВЫКЛЮЧЕНА")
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
