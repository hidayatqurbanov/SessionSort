"""Настоящая регистрация и освобождение глобального сочетания."""

import sys
import unittest
from PySide6.QtWidgets import QApplication
from sessionsort.platform import Hotkey


@unittest.skipUnless(sys.platform in ('darwin', 'win32'), 'Только macOS и Windows')
class HotkeyTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == 'darwin', 'Доставка событий Carbon в macOS')
    def test_carbon_event_reaches_callback(self):
        import ctypes as C
        self.app = QApplication.instance() or QApplication([])
        binding = Hotkey()
        received = []
        binding.activated.connect(lambda: received.append(True))
        event = C.c_void_p()
        try:
            binding.register('Ctrl+Alt+7')
            backend = binding.backend
            lib = backend.lib
            lib.CreateEvent.argtypes = [C.c_void_p, C.c_uint32, C.c_uint32, C.c_double, C.c_uint32, C.POINTER(C.c_void_p)]
            lib.SetEventParameter.argtypes = [C.c_void_p, C.c_uint32, C.c_uint32, C.c_ulong, C.c_void_p]
            lib.SendEventToEventTarget.argtypes = [C.c_void_p, C.c_void_p]
            lib.ReleaseEvent.argtypes = [C.c_void_p]
            self.assertEqual(lib.CreateEvent(None, int.from_bytes(b'keyb','big'), 5, 0, 0, C.byref(event)), 0)
            self.assertEqual(lib.SetEventParameter(event, int.from_bytes(b'----','big'), int.from_bytes(b'hkid','big'), C.sizeof(backend.key_id), C.byref(backend.key_id)), 0)
            self.assertEqual(lib.SendEventToEventTarget(event, lib.GetEventDispatcherTarget()), 0)
            self.assertEqual(received, [True])
        finally:
            if event.value:
                binding.backend.lib.ReleaseEvent(event)
            binding.close()

    def test_conflict_retains_old_binding_and_release_allows_reuse(self):
        self.app = QApplication.instance() or QApplication([])
        first, second = Hotkey(), Hotkey()
        try:
            first.register('Ctrl+Alt+9')
            second.register('Ctrl+Alt+8')
            with self.assertRaises(ValueError):
                second.register('Ctrl+Alt+9')
            self.assertEqual(second.value, 'Ctrl+Alt+8')
            first.close()
            second.register('Ctrl+Alt+9')
            self.assertEqual(second.value, 'Ctrl+Alt+9')
        finally:
            first.close()
            second.close()
