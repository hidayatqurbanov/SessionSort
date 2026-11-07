"""Поле записи одного сочетания клавиш, без текстового редактирования."""

import sys
from PySide6.QtCore import Qt, QEvent, Signal
from PySide6.QtWidgets import QPushButton, QSizePolicy


class ShortcutRecorder(QPushButton):
    changed = Signal(str)
    hint = Signal(str)

    def __init__(self, value='', parent=None):
        super().__init__(parent)
        self._value = value
        self.recording = False
        self.setAccessibleName('Горячая клавиша: нажмите для записи сочетания')
        self.setFixedHeight(32)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAutoDefault(False)
        self.clicked.connect(self.begin)
        self.refresh()

    def value(self):
        return self._value

    def refresh(self):
        if self.recording:
            self.setText('Нажмите сочетание…')
        elif self._value:
            parts = self._value.split('+')
            names = {'Ctrl': '⌃', 'Alt': '⌥', 'Shift': '⇧', 'Meta': '⌘'} if sys.platform == 'darwin' else {'Meta': 'Win'}
            self.setText('  '.join(names.get(p, p) for p in parts) if sys.platform == 'darwin'
                         else ' + '.join(names.get(p, p) for p in parts))
        else:
            self.setText('Записать сочетание…')

    def begin(self):
        self.recording = True
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        self.hint.emit('Нажмите клавиши вместе. Esc — отмена, Backspace — убрать сочетание.')
        self.refresh()

    def clear(self):
        self._value = ''
        self.recording = False
        self.refresh()
        self.changed.emit('')
        self.hint.emit('Горячая клавиша отключена.')

    def event(self, event):
        if self.recording and event.type() == QEvent.Type.ShortcutOverride:
            event.accept()
            return True
        if self.recording and event.type() == QEvent.Type.KeyPress:
            self.capture(event)
            event.accept()
            return True
        return super().event(event)

    def focusOutEvent(self, event):
        self.recording = False
        self.refresh()
        super().focusOutEvent(event)

    def capture(self, event):
        if event.isAutoRepeat():
            return
        key = event.key()
        if key in (Qt.Key.Key_Control, Qt.Key.Key_Meta, Qt.Key.Key_Alt, Qt.Key.Key_Shift, Qt.Key.Key_AltGr):
            return
        if key == Qt.Key.Key_Escape:
            self.recording = False
            self.refresh()
            self.hint.emit('Прежнее сочетание сохранено.')
            return
        if key in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete) and not event.modifiers():
            self.clear()
            return
        modifiers = event.modifiers()
        # Qt на Mac называет Command модификатором Control, а физический
        # Control — Meta. Хранилище и системная регистрация используют физические имена.
        control = Qt.KeyboardModifier.MetaModifier if sys.platform == 'darwin' else Qt.KeyboardModifier.ControlModifier
        meta = Qt.KeyboardModifier.ControlModifier if sys.platform == 'darwin' else Qt.KeyboardModifier.MetaModifier
        parts = [name for flag, name in ((control, 'Ctrl'), (Qt.KeyboardModifier.AltModifier, 'Alt'),
                  (Qt.KeyboardModifier.ShiftModifier, 'Shift'), (meta, 'Meta')) if modifiers & flag]
        letter = chr(key) if ord('A') <= key <= ord('Z') or ord('0') <= key <= ord('9') else ''
        if not letter and sys.platform == 'darwin' and (0x80 <= key < 0x01000000 or event.nativeVirtualKey() != 0):
            # Физические позиции остаются теми же при русской раскладке.
            from .platform import MAC_KEY_CODES
            letter = next((name for name, code in MAC_KEY_CODES.items() if code == event.nativeVirtualKey()), '')
        elif not letter and sys.platform == 'win32':
            code = event.nativeVirtualKey()
            letter = chr(code) if ord('A') <= code <= ord('Z') or ord('0') <= code <= ord('9') else ''
        if not letter or not set(parts) & {'Ctrl', 'Alt', 'Meta'}:
            self.hint.emit('Нужна буква или цифра вместе с Control, Option/Alt или Command/Win.')
            return
        self._value = '+'.join(parts + [letter])
        self.recording = False
        self.refresh()
        self.changed.emit(self._value)
        self.hint.emit('Сочетание записано. Нажмите «Сохранить», чтобы применить.')
