"""Настройки правил и системных функций."""

from PySide6.QtWidgets import (QDialog, QVBoxLayout, QFormLayout, QLineEdit,
    QCheckBox, QPlainTextEdit, QLabel, QDialogButtonBox, QMessageBox, QTabWidget,
    QWidget, QHBoxLayout, QPushButton)
from .engine import validate_rules
from .shortcut import ShortcutRecorder


class Preferences(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.owner = window
        self._previous_hotkey = window.hotkey.value
        self._applied = False
        window.hotkey.close()
        self.setWindowTitle('Настройки SessionSort')
        self.setStyleSheet(window.centralWidget().styleSheet())
        self.resize(540, 440)
        layout = QVBoxLayout(self)
        tabs = QTabWidget()
        general = QWidget()
        form = QFormLayout(general)
        self.hotkey = ShortcutRecorder(window.options['hotkey'])
        hotkey_row = QHBoxLayout()
        hotkey_row.addWidget(self.hotkey, 1)
        clear = QPushButton('Убрать')
        clear.setFixedHeight(32)
        clear.setAutoDefault(False)
        clear.clicked.connect(self.hotkey.clear)
        hotkey_row.addWidget(clear)
        form.addRow('Глобальная клавиша', hotkey_row)
        hint = QLabel('Нажмите на сочетание и зажмите новые клавиши вместе.\nВо время настройки глобальная клавиша временно отключена.')
        hint.setWordWrap(True)
        hint.setMinimumHeight(42)
        self.hotkey.hint.connect(hint.setText)
        form.addRow(hint)
        self.notifications = QCheckBox('Уведомлять об успешной обработке')
        self.notifications.setChecked(window.options['notifications'])
        form.addRow(self.notifications)
        form.addRow(QLabel('Ошибки показываются независимо от этой настройки.'))
        tabs.addTab(general, 'Основные')
        rules = QWidget()
        rules_form = QFormLayout(rules)
        self.extensions = {}
        for category, extensions in window.options['rules'].items():
            field = QLineEdit(' '.join(extensions))
            self.extensions[category] = field
            rules_form.addRow(category, field)
        rules_form.addRow(QLabel('Расширения через пробел: .mp4 .mov\nНеизвестные типы направляются в Other.'))
        tabs.addTab(rules, 'Сортировка')
        ignored = QWidget()
        ignored_layout = QVBoxLayout(ignored)
        ignored_layout.addWidget(QLabel('Имя, расширение или маска — каждое правило с новой строки.'))
        self.patterns = QPlainTextEdit('\n'.join(window.options['patterns']))
        self.patterns.setPlaceholderText('*.bak\nчерновик*\n.log')
        ignored_layout.addWidget(self.patterns)
        footer = QLabel('Временные загрузки, скрытые файлы, Thumbs.db и desktop.ini\nпропускаются всегда. Маски не учитывают регистр.')
        footer.setWordWrap(True)
        ignored_layout.addWidget(footer)
        tabs.addTab(ignored, 'Игнорирование')
        layout.addWidget(tabs)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setText('Сохранить')
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText('Отмена')
        for button in self.buttons.buttons():
            button.setFixedHeight(32)
        self.buttons.accepted.connect(self.apply)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

    def apply(self):
        try:
            rules = validate_rules({k: v.text().replace(',', ' ').split() for k, v in self.extensions.items()})
            patterns = [p.strip() for p in self.patterns.toPlainText().splitlines() if p.strip()]
            patterns = ['*' + p if p.startswith('.') else p for p in patterns]
            if any('/' in p or '\\' in p for p in patterns):
                raise ValueError('Укажите маску имени файла, без пути к папке.')
            value = self.hotkey.value()
            self.owner.hotkey.register(value)
            previous = self.owner.options.copy()
            self.owner.options.update(rules={k: sorted(v) for k, v in rules.items()},
                                      patterns=patterns, hotkey=value,
                                      notifications=self.notifications.isChecked())
            if not self.owner.save_settings():
                self.owner.options = previous
                self.owner.hotkey.register(previous['hotkey'])
                return
            self._applied = True
            self.accept()
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, 'Настройки не применены', str(exc))

    def done(self, result):
        if not self._applied:
            try:
                self.owner.hotkey.register(self._previous_hotkey)
            except (ValueError, OSError) as exc:
                QMessageBox.warning(self.owner, 'Горячая клавиша недоступна', str(exc))
        super().done(result)
