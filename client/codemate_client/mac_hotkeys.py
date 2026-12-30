"""Register individual shortcuts with Carbon, without monitoring keyboard input."""
import ctypes as ct

from PySide6.QtCore import Qt

K = Qt.Key
M = Qt.KeyboardModifier
# macOS virtual key codes (Events.h), using the ANSI letter and punctuation layout.
KEYS = {
    **dict(zip(map(ord, "ABCDEFGHIJKLMNOPQRSTUVWXYZ"),
               (0, 11, 8, 2, 14, 3, 5, 4, 34, 38, 40, 37, 46, 45, 31, 35, 12, 15, 1, 17, 32, 9, 13, 7, 16, 6))),
    **dict(zip(map(ord, "0123456789-=[]\\;',./\x60"),
               (29, 18, 19, 20, 21, 23, 22, 26, 28, 25, 27, 24, 33, 30, 42, 41, 39, 43, 47, 44, 50))),
    K.Key_Left: 123, K.Key_Right: 124, K.Key_Down: 125, K.Key_Up: 126,
    K.Key_Enter: 36, K.Key_Space: 49, K.Key_Backspace: 51, K.Key_Delete: 117,
    K.Key_PageUp: 116, K.Key_PageDown: 121, K.Key_Home: 115, K.Key_End: 119,
}
FUNCTIONS = (122, 120, 99, 118, 96, 97, 98, 100, 101, 109, 103, 111, 105, 107, 113, 106, 64, 79, 80, 90)


def mac_key(combo) -> tuple[int, int]:
    mods = combo.keyboardModifiers()
    flags = sum(bit for mod, bit in ((M.MetaModifier, 256), (M.ShiftModifier, 512),
                                     (M.AltModifier, 2048), (M.ControlModifier, 4096)) if mods & mod)
    key = combo.key()
    if K.Key_F1 <= key <= K.Key_F20:
        return FUNCTIONS[key - K.Key_F1], flags
    if not flags or key not in KEYS:
        raise ValueError("不支持的全局快捷键")
    return KEYS[key], flags


class HotKeyID(ct.Structure):
    _fields_ = [("signature", ct.c_uint32), ("number", ct.c_uint32)]


class EventType(ct.Structure):
    _fields_ = [("category", ct.c_uint32), ("kind", ct.c_uint32)]


SIGNATURE = int.from_bytes(b"Cmte", "big")
KEYBOARD = int.from_bytes(b"keyb", "big")
PRESSED, RELEASED = 5, 6
HANDLER = ct.CFUNCTYPE(ct.c_int32, ct.c_void_p, ct.c_void_p, ct.c_void_p)


def _carbon():
    lib = ct.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
    ptr, uint = ct.c_void_p, ct.c_uint32
    lib.GetApplicationEventTarget.restype = ptr
    lib.InstallEventHandler.argtypes = [ptr, HANDLER, uint, ct.POINTER(EventType), ptr, ct.POINTER(ptr)]
    lib.RemoveEventHandler.argtypes = [ptr]
    lib.RegisterEventHotKey.argtypes = [uint, uint, HotKeyID, ptr, uint, ct.POINTER(ptr)]
    lib.UnregisterEventHotKey.argtypes = [ptr]
    lib.GetEventParameter.argtypes = [ptr, uint, uint, ptr, ct.c_size_t, ptr, ptr]
    lib.GetEventKind.argtypes = [ptr]
    return lib


class MacHotKeys:
    def __init__(self, dispatch):
        self.lib = _carbon()
        self.target = self.lib.GetApplicationEventTarget()
        self.refs = {}
        self.down = set()
        self.dispatch = dispatch
        self.callback = HANDLER(self._event)  # Retain the C callback until RemoveEventHandler.
        self.handler = ct.c_void_p()
        events = (EventType * 2)(EventType(KEYBOARD, PRESSED), EventType(KEYBOARD, RELEASED))
        if self.lib.InstallEventHandler(self.target, self.callback, 2, events, None, ct.byref(self.handler)):
            raise ValueError("macOS 无法接收全局快捷键")

    def register(self, number, combo):
        key, flags = mac_key(combo)
        ref = ct.c_void_p()
        # kEventHotKeyExclusive reports conflicts, so other shortcuts can remain active.
        status = self.lib.RegisterEventHotKey(key, flags, HotKeyID(SIGNATURE, number), self.target, 1, ct.byref(ref))
        if status == -9878:  # eventHotKeyExistsErr
            return False
        if status:
            raise ValueError("macOS 拒绝注册快捷键")
        self.refs[number] = ref
        return True

    def unregister(self, number):
        self.lib.UnregisterEventHotKey(self.refs.pop(number))
        self.down.discard(number)

    def close(self):
        self.lib.RemoveEventHandler(self.handler)

    def _event(self, next_handler, event, context):
        hotkey = HotKeyID()
        status = self.lib.GetEventParameter(event, int.from_bytes(b"----", "big"), int.from_bytes(b"hkid", "big"),
                                            None, ct.sizeof(hotkey), None, ct.byref(hotkey))
        if status or hotkey.signature != SIGNATURE or hotkey.number not in self.refs:
            return -9874  # eventNotHandledErr
        if self.lib.GetEventKind(event) == RELEASED:
            self.down.discard(hotkey.number)
        else:
            repeated = hotkey.number in self.down
            self.down.add(hotkey.number)
            self.dispatch(hotkey.number, repeated)
        return 0
