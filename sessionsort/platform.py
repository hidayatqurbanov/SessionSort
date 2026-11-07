"""Глобальная клавиша через API macOS и Windows, без перехвата ввода."""

import ctypes as C
import sys
import time
from PySide6.QtCore import QObject, Signal, QAbstractNativeEventFilter
from PySide6.QtWidgets import QApplication


def parse_hotkey(value):
    parts = value.upper().replace(' ', '').split('+')
    if len(parts) < 2 or len(parts[-1]) != 1 or parts[-1] not in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789':
        raise ValueError('Укажите модификаторы и латинскую букву или цифру: Ctrl+Alt+S.')
    modifiers = parts[:-1]
    if len(set(modifiers)) != len(modifiers) or any(m not in ('CTRL', 'ALT', 'SHIFT', 'META') for m in modifiers):
        raise ValueError('Допустимые модификаторы: Ctrl, Alt, Shift, Meta (Command).')
    if not set(modifiers) & {'CTRL', 'ALT', 'META'}:
        raise ValueError('Добавьте Ctrl, Alt или Meta, чтобы не занимать обычный ввод.')
    return modifiers, parts[-1]


class Hotkey(QObject):
    activated = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.value = ''
        self.backend = None
        self.last_activation = 0

    def trigger(self):
        now = time.monotonic()
        if now - self.last_activation > .5:
            self.last_activation = now
            self.activated.emit()

    def register(self, value):
        if value == self.value:
            return
        if not value:
            self.close()
            return
        modifiers, key = parse_hotkey(value)
        if self.value and parse_hotkey(self.value) == (modifiers, key):
            return
        backend = MacHotkey(self.trigger, modifiers, key) if sys.platform == 'darwin' else (
            WindowsHotkey(self.trigger, modifiers, key) if sys.platform == 'win32' else None)
        if backend is None:
            raise ValueError('Глобальная клавиша доступна в macOS и Windows.')
        # Новая регистрация должна удаться до освобождения прежней.
        old = self.backend
        self.backend, self.value = backend, value
        if old:
            old.close()

    def close(self):
        if self.backend:
            self.backend.close()
        self.backend, self.value = None, ''


class MacHotkey:
    class KeyID(C.Structure):
        _fields_ = [('signature', C.c_uint32), ('id', C.c_uint32)]

    class EventType(C.Structure):
        _fields_ = [('event_class', C.c_uint32), ('kind', C.c_uint32)]

    counter = 0

    def __init__(self, trigger, modifiers, key):
        self.lib = C.CDLL('/System/Library/Frameworks/Carbon.framework/Carbon')
        self.ref, self.handler = C.c_void_p(), C.c_void_p()
        self.lib.GetEventDispatcherTarget.restype = C.c_void_p
        self.lib.RegisterEventHotKey.argtypes = [C.c_uint32, C.c_uint32, self.KeyID, C.c_void_p, C.c_uint32, C.POINTER(C.c_void_p)]
        self.lib.RegisterEventHotKey.restype = C.c_int32
        self.lib.UnregisterEventHotKey.argtypes = [C.c_void_p]
        self.lib.RemoveEventHandler.argtypes = [C.c_void_p]
        callback_type = C.CFUNCTYPE(C.c_int32, C.c_void_p, C.c_void_p, C.c_void_p)
        self.lib.InstallEventHandler.argtypes = [C.c_void_p, callback_type, C.c_ulong, C.POINTER(self.EventType), C.c_void_p, C.POINTER(C.c_void_p)]
        self.lib.GetEventParameter.argtypes = [C.c_void_p, C.c_uint32, C.c_uint32, C.c_void_p, C.c_ulong, C.c_void_p, C.c_void_p]
        MacHotkey.counter += 1
        self.key_id = self.KeyID(int.from_bytes(b'SSort'[:4], 'big'), MacHotkey.counter)

        def receive(_, event, __):
            event_id = self.KeyID()
            status = self.lib.GetEventParameter(event, int.from_bytes(b'----', 'big'),
                                               int.from_bytes(b'hkid', 'big'), None,
                                               C.sizeof(event_id), None, C.byref(event_id))
            if status == 0 and event_id.signature == self.key_id.signature and event_id.id == self.key_id.id:
                trigger()
                return 0
            return -9874  # eventNotHandledErr

        self.callback = callback_type(receive)
        event_type = self.EventType(int.from_bytes(b'keyb', 'big'), 5)
        target = self.lib.GetEventDispatcherTarget()
        status = self.lib.InstallEventHandler(target, self.callback, 1, C.byref(event_type), None, C.byref(self.handler))
        if status:
            raise ValueError(f'Не удалось подключить горячую клавишу (macOS: {status}).')
        keys = {
            'A':0,'S':1,'D':2,'F':3,'H':4,'G':5,'Z':6,'X':7,'C':8,'V':9,'B':11,
            'Q':12,'W':13,'E':14,'R':15,'Y':16,'T':17,'1':18,'2':19,'3':20,'4':21,
            '6':22,'5':23,'9':25,'7':26,'8':28,'0':29,'O':31,'U':32,'I':34,
            'P':35,'L':37,'J':38,'K':40,'N':45,'M':46}
        mask = sum({'META':256, 'SHIFT':512, 'ALT':2048, 'CTRL':4096}[m] for m in modifiers)
        status = self.lib.RegisterEventHotKey(keys[key], mask, self.key_id, target, 1, C.byref(self.ref))
        if status:
            self.close()
            raise ValueError(f'Сочетание занято или недоступно (macOS: {status}). Выберите другое.')

    def close(self):
        if self.ref.value:
            self.lib.UnregisterEventHotKey(self.ref)
            self.ref = C.c_void_p()
        if self.handler.value:
            self.lib.RemoveEventHandler(self.handler)
            self.handler = C.c_void_p()


class WindowsHotkey(QAbstractNativeEventFilter):
    counter = 1000

    def __init__(self, trigger, modifiers, key):
        super().__init__()
        from ctypes import wintypes as W
        self.MSG = W.MSG
        self.lib = C.WinDLL('user32', use_last_error=True)
        self.lib.RegisterHotKey.argtypes = [W.HWND, C.c_int, W.UINT, W.UINT]
        self.lib.UnregisterHotKey.argtypes = [W.HWND, C.c_int]
        WindowsHotkey.counter += 1
        self.id = WindowsHotkey.counter
        self.trigger = trigger
        mask = 0x4000 | sum({'ALT':1, 'CTRL':2, 'SHIFT':4, 'META':8}[m] for m in modifiers)
        if not self.lib.RegisterHotKey(None, self.id, mask, ord(key)):
            raise ValueError(f'Сочетание занято или недоступно (Windows: {C.get_last_error()}).')
        QApplication.instance().installNativeEventFilter(self)

    def nativeEventFilter(self, event_type, message):
        if bytes(event_type) in (b'windows_generic_MSG', b'windows_dispatcher_MSG'):
            msg = self.MSG.from_address(int(message))
            if msg.message == 0x0312 and msg.wParam == self.id:
                self.trigger()
                return True, 0
        return False, 0

    def close(self):
        QApplication.instance().removeNativeEventFilter(self)
        self.lib.UnregisterHotKey(None, self.id)
