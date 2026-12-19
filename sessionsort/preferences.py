"""Настройки с постоянной панелью разделов и компактными формами."""

from PySide6.QtCore import Qt, QSize, QTimer
from PySide6.QtGui import QAction, QActionGroup, QIcon, QPalette, QFont
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QFormLayout, QLineEdit,
    QCheckBox, QPlainTextEdit, QLabel, QDialogButtonBox, QMessageBox,
    QWidget, QHBoxLayout, QPushButton, QToolBar, QStackedWidget, QStyle,
    QSizePolicy, QFrame, QGroupBox)
from .engine import validate_rules
from .shortcut import ShortcutRecorder


class Preferences(QDialog):
    PANES = (
        ('Основные', 'slider.horizontal.3', QStyle.StandardPixmap.SP_FileDialogDetailedView),
        ('Сортировка', 'folder', QStyle.StandardPixmap.SP_DirIcon),
        ('Исключения', 'line.3.horizontal.decrease.circle', QStyle.StandardPixmap.SP_DialogCancelButton),
    )

    def __init__(self, window):
        super().__init__(window)
        self.owner = window
        self._previous_hotkey = window.hotkey.value
        self._applied = False
        window.hotkey.close()
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.CustomizeWindowHint |
                            Qt.WindowType.WindowTitleHint | Qt.WindowType.WindowCloseButtonHint)
        self.setFont(window.font())
        self.setMinimumWidth(560)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.toolbar = QToolBar('Разделы настроек', self)
        self.toolbar.setMovable(False)
        self.toolbar.setFloatable(False)
        self.toolbar.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)
        self.toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        self.toolbar.setIconSize(QSize(24, 24))
        self.pane_group = QActionGroup(self)
        self.pane_group.setExclusive(True)
        self.pane_actions = []
        for index, (title, symbol, fallback) in enumerate(self.PANES):
            action = QAction(QIcon.fromTheme(symbol, self.style().standardIcon(fallback)), title, self)
            action.setCheckable(True)
            action.setToolTip(title)
            self.pane_group.addAction(action)
            self.toolbar.addAction(action)
            action.toggled.connect(lambda checked, i=index: self.select_pane(i) if checked else None)
            self.pane_actions.append(action)
        layout.addWidget(self.toolbar)
        self.stack = QStackedWidget()
        layout.addWidget(self.stack)
        self._build_general()
        self._build_rules()
        self._build_ignored()
        divider = self._divider()
        layout.addWidget(divider)
        footer = QWidget()
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(20, 12, 20, 12)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setText('Сохранить')
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText('Отмена')
        for button in self.buttons.buttons():
            button.setFixedHeight(32)
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setDefault(True)
        self.buttons.accepted.connect(self.apply)
        self.buttons.rejected.connect(self.reject)
        footer_layout.addWidget(self.buttons)
        layout.addWidget(footer)
        # Панель навигации не должна меняться между разделами.
        last = getattr(window, '_preferences_pane', 0)
        self.select_pane(last if isinstance(last, int) and 0 <= last < len(self.PANES) else 0)

    def _page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)
        self.stack.addWidget(page)
        return page, layout

    def _section(self, parent_layout, name, title):
        group = QGroupBox()
        group.setObjectName(name)
        group.setAccessibleName(title)
        layout = QVBoxLayout(group)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)
        layout.addWidget(self._heading(title))
        parent_layout.addWidget(group)
        return layout

    def _update_hotkey_hint(self, text):
        self.hotkey_hint.setText(text)
        QTimer.singleShot(0, self._fit_pane)

    def _divider(self):
        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setFrameShadow(QFrame.Shadow.Plain)
        palette = line.palette()
        palette.setColor(QPalette.ColorRole.WindowText, palette.color(QPalette.ColorRole.Mid))
        line.setPalette(palette)
        return line

    def _heading(self, text):
        label = QLabel(text)
        font = label.font()
        font.setWeight(QFont.Weight.DemiBold)
        label.setFont(font)
        return label

    def _note(self, text):
        label = QLabel(text)
        label.setWordWrap(True)
        font = label.font()
        font.setPointSizeF(max(11, font.pointSizeF() - 2))
        label.setFont(font)
        label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        return label

    def _form(self):
        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(8)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        return form

    def _build_general(self):
        page, layout = self._page()
        general_layout = layout
        layout = self._section(general_layout, 'shortcutGroup', 'Горячая клавиша')
        form = self._form()
        self.hotkey = ShortcutRecorder(self.owner.options['hotkey'])
        self.hotkey.setMinimumWidth(170)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        row.addWidget(self.hotkey, 1)
        self.clear_hotkey = QPushButton('Отключить')
        self.clear_hotkey.setFixedHeight(32)
        self.clear_hotkey.setAutoDefault(False)
        self.clear_hotkey.setAccessibleName('Убрать горячую клавишу')
        self.clear_hotkey.clicked.connect(self.hotkey.clear)
        self.hotkey.changed.connect(lambda value: self.clear_hotkey.setEnabled(bool(value)))
        self.clear_hotkey.setEnabled(bool(self.hotkey.value()))
        row.addWidget(self.clear_hotkey)
        label = QLabel('Сбор файлов:')
        label.setBuddy(self.hotkey)
        form.addRow(label, row)
        self.hotkey_hint = self._note('Нажмите на сочетание, затем зажмите нужные клавиши. Во время настройки сочетание временно отключено.')
        self.hotkey.hint.connect(self._update_hotkey_hint)
        form.addRow(self.hotkey_hint)
        layout.addLayout(form)
        layout = self._section(general_layout, 'notificationsGroup', 'Уведомления')
        self.notifications = QCheckBox('Уведомлять после копирования или перемещения')
        self.notifications.setChecked(self.owner.options['notifications'])
        layout.addWidget(self.notifications)
        layout.addWidget(self._note('Сообщения об ошибках показываются независимо от этой галочки.'))

    def _build_rules(self):
        page, page_layout = self._page()
        layout = self._section(page_layout, 'fileTypesGroup', 'Распределение файлов по папкам')
        layout.addWidget(self._note('Укажите расширения файлов для каждой категории через пробел. Например: .mp4 .mov.'))
        form = self._form()
        self.extensions = {}
        names = {'Video': 'Видео', 'Audio': 'Аудио', 'Images': 'Изображения',
                 'Documents': 'Документы', 'Archives': 'Архивы'}
        for category, extensions in self.owner.options['rules'].items():
            field = QLineEdit(' '.join(extensions))
            field.setMinimumHeight(28)
            field.setPlaceholderText('Например: .mp4 .mov')
            field.setAccessibleName('Расширения: ' + names[category])
            field.setToolTip('Папка в проекте: ' + category)
            field.textChanged.connect(lambda text, f=field: f.setAccessibleDescription(text))
            self.extensions[category] = field
            form.addRow(names[category] + ':', field)
        layout.addLayout(form)
        layout.addWidget(self._note('Для каждой категории создаётся папка: Video, Audio, Images, Documents или Archives. Файлы с другими расширениями попадают в Other.'))

    def _build_ignored(self):
        page, page_layout = self._page()
        layout = self._section(page_layout, 'customExclusionsGroup', 'Ваши исключения')
        label = QLabel('Пропускать файлы, подходящие под эти правила:')
        layout.addWidget(label)
        self.patterns = QPlainTextEdit('\n'.join(self.owner.options['patterns']))
        self.patterns.setAccessibleName('Файлы, которые нужно пропускать')
        self.patterns.setPlaceholderText('*.bak\nчерновик*\n.log')
        self.patterns.setFixedHeight(132)
        self.patterns.setTabChangesFocus(True)
        label.setBuddy(self.patterns)
        layout.addWidget(self.patterns)
        layout.addWidget(self._note('По одному правилу на строку. Например: *.bak — все файлы .bak; черновик* — имена, начинающиеся с «черновик». Заглавные и строчные буквы не различаются.'))
        layout = self._section(page_layout, 'automaticExclusionsGroup', 'Автоматические исключения')
        layout.addWidget(self._note('Автоматически пропускаются скрытые файлы, временные загрузки, Thumbs.db и desktop.ini.'))

    def select_pane(self, index):
        self.stack.setCurrentIndex(index)
        self.pane_actions[index].setChecked(True)
        self.setWindowTitle(self.PANES[index][0])
        self.owner._preferences_pane = index
        self._fit_pane()

    def _fit_pane(self):
        page = self.stack.currentWidget()
        for index in range(self.stack.count()):
            self.stack.widget(index).setSizePolicy(QSizePolicy.Policy.Preferred,
                QSizePolicy.Policy.Preferred if self.stack.widget(index) is page else QSizePolicy.Policy.Ignored)
        for group in page.findChildren(QGroupBox):
            group.setMinimumSize(0, 0)
            group.layout().invalidate()
            group.layout().activate()
            group.updateGeometry()
        page.layout().invalidate()
        page.layout().activate()
        self.stack.setFixedHeight(page.sizeHint().height())
        self.layout().invalidate()
        self.layout().activate()
        self.setFixedSize(560, self.layout().sizeHint().height())
        # При росте раздела всё окно, включая кнопки, остаётся на экране.
        available = self.screen().availableGeometry()
        frame = self.frameGeometry()
        x = max(available.left(), min(frame.left(), available.right() - frame.width() + 1))
        y = max(available.top(), min(frame.top(), available.bottom() - frame.height() + 1))
        self.move(x, y)
        self.update()
        QTimer.singleShot(0, self.repaint)

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self._fit_pane)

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
