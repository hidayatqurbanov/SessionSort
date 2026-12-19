"""Просмотр и сохранение итогового отчёта."""

from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QGroupBox,
    QLabel, QPlainTextEdit, QPushButton, QDialogButtonBox, QFileDialog, QMessageBox)
from PySide6.QtGui import QFont


class SessionReportDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.owner = window
        self.report = window.session.report()
        self.setWindowTitle('Результаты сбора файлов')
        self.setFont(window.font())
        self.resize(560, 440)
        self.setMinimumSize(560, 320)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(12)
        group = QGroupBox()
        group.setObjectName('reportGroup')
        group.setAccessibleName('Отчёт о сборе файлов')
        content = QVBoxLayout(group)
        content.setContentsMargins(12, 12, 12, 12)
        content.setSpacing(8)
        heading = QLabel('Отчёт о сборе файлов')
        font = heading.font()
        font.setWeight(QFont.Weight.Medium)
        heading.setFont(font)
        content.addWidget(heading)
        self.text = QPlainTextEdit(self.report)
        self.text.setReadOnly(True)
        self.text.setAccessibleName('Содержимое отчёта')
        content.addWidget(self.text)
        layout.addWidget(group, 1)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.save_button = QPushButton('Сохранить отчёт…')
        self.save_button.setAutoDefault(False)
        self.save_button.clicked.connect(self.save_report)
        self.open_button = QPushButton('Открыть папку')
        self.open_button.setToolTip('Открыть папку с собранными файлами')
        self.open_button.setAutoDefault(False)
        self.open_button.clicked.connect(window.open_project)
        for button in (self.save_button, self.open_button):
            button.setFixedHeight(32)
            actions.addWidget(button)
        actions.addStretch(1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close = self.buttons.button(QDialogButtonBox.StandardButton.Close)
        close.setText('Закрыть')
        close.setFixedHeight(32)
        self.buttons.rejected.connect(self.accept)
        actions.addWidget(self.buttons)
        layout.addLayout(actions)

    def save_report(self):
        name, _ = QFileDialog.getSaveFileName(self, 'Сохранить отчёт',
                                             'SessionSort_report.md', 'Markdown (*.md)')
        if name:
            try:
                with open(name, 'x', encoding='utf-8') as output:
                    output.write(self.report)
            except OSError as exc:
                QMessageBox.warning(self, 'Отчёт не сохранён',
                                    str(exc) + '\nВыберите новое свободное имя.')
