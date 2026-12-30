import ctypes
import sys
from ctypes import wintypes

from PySide6.QtCore import Qt, QKeyCombination, QTimer
from PySide6.QtGui import QGuiApplication, QKeySequence

# One source for the editor, dispatch and button hints.
ACTIONS = {
    "general": [
        ("toggleVisibility", "最小化 / 恢复", "Minimize / restore", "Ctrl+B"),
        ("resetView", "重新开始", "Start over", "Ctrl+R"),
        ("quitApp", "退出应用", "Quit", "Ctrl+Q"),
    ],
    "capture": [
        ("captureScreenshot", "截图", "Capture screenshot", "Ctrl+H"),
        ("processScreenshots", "独立解题", "Solve independently", "Ctrl+Enter"),
        ("continueScreenshots", "继续解题", "Continue solving", "Ctrl+D"),
        ("deleteLastScreenshot", "删除最后一张", "Remove last image", "Ctrl+L"),
    ],
    "navigation": [
        ("paginationPrevious", "解答上一页", "Page up", "Ctrl+,"),
        ("paginationNext", "解答下一页", "Page down", "Ctrl+."),
        ("scrollUp", "向上滚动", "Scroll up", "Ctrl+;"),
        ("scrollDown", "向下滚动", "Scroll down", "Ctrl+'"),
    ],
    "view": [
        ("moveWindowLeft", "窗口左移", "Move left", "Ctrl+Left"),
        ("moveWindowRight", "窗口右移", "Move right", "Ctrl+Right"),
        ("moveWindowUp", "窗口上移", "Move up", "Ctrl+Up"),
        ("moveWindowDown", "窗口下移", "Move down", "Ctrl+Down"),
        ("decreaseOpacity", "降低不透明度", "Decrease opacity", "Ctrl+["),
        ("increaseOpacity", "提高不透明度", "Increase opacity", "Ctrl+]"),
        ("zoomOut", "缩小文字", "Smaller text", "Ctrl+-"),
        ("resetZoom", "重置文字大小", "Reset text size", "Ctrl+0"),
        ("zoomIn", "放大文字", "Larger text", "Ctrl+="),
    ],
}
DEFAULTS = {name: key for group in ACTIONS.values() for name, _, _, key in group}
K = Qt.Key
M = Qt.KeyboardModifier
REPEATABLE = ("moveWindow", "scroll", "pagination", "zoom")


def _key_text(seq):
    text = seq.toString()
    return text.replace("Meta+", "Cmd+") if sys.platform == "darwin" else text


def _sequence(text):
    return QKeySequence(text.replace("Cmd+", "Meta+") if sys.platform == "darwin" else text)


def keystroke(event) -> str:
    key = event.key()
    if key in (K.Key_Control, K.Key_Alt, K.Key_Shift, K.Key_Meta, K.Key_AltGr,
               K.Key_unknown, K.Key_Escape, K.Key_Tab, K.Key_Backtab):
        return ""
    mods = event.modifiers() & (M.ControlModifier | M.AltModifier | M.ShiftModifier | M.MetaModifier)
    # Cocoa maps Command to Qt Control for standard clipboard shortcuts. Keep
    # the physical Control key for CodeMate so Cmd+H remains the system Hide.
    if QGuiApplication.platformName() == "cocoa":
        if bool(mods & M.ControlModifier) != bool(mods & M.MetaModifier):
            mods ^= M.ControlModifier | M.MetaModifier
    if key == K.Key_Return:
        key = K.Key_Enter
    if mods == M.NoModifier and key in (K.Key_Enter, K.Key_Delete, K.Key_Backspace, K.Key_Space):
        return ""
    return _key_text(QKeySequence(QKeyCombination(mods, K(key))))


def invalid_keys(mapping: dict[str, str]) -> set[str]:
    seen = {}
    invalid = set()
    for name in DEFAULTS:
        key = mapping.get(name, "")
        seq = _sequence(key)
        if not key or seq.count() != 1 or _key_text(seq) != key:
            invalid.add(name)
        if key in seen:
            invalid.update((name, seen[key]))
        seen[key] = name
    return invalid


def protected_ctrl(settings) -> bool:
    if not settings.protect_ctrl or sys.platform != "win32":
        return False
    state = ctypes.windll.user32.GetKeyState
    return bool((settings.left_ctrl and state(0xA2) & 0x8000)
                or (settings.right_ctrl and state(0xA3) & 0x8000))


def windows_key(text: str) -> tuple[int, int]:
    combo = QKeySequence(text)[0]
    mods = combo.keyboardModifiers()
    flags = sum(code for mod, code in ((M.AltModifier, 1), (M.ControlModifier, 2),
                                        (M.ShiftModifier, 4), (M.MetaModifier, 8)) if mods & mod)
    key = combo.key()
    if K.Key_F1 <= key <= K.Key_F24:
        return flags, 0x70 + key - K.Key_F1
    if not flags:
        raise ValueError(text)
    if K.Key_0 <= key <= K.Key_9 or K.Key_A <= key <= K.Key_Z:
        return flags, int(key)
    special = {K.Key_Left: 37, K.Key_Up: 38, K.Key_Right: 39, K.Key_Down: 40,
               K.Key_Enter: 13, K.Key_Space: 32, K.Key_Delete: 46, K.Key_Backspace: 8,
               K.Key_PageUp: 33, K.Key_PageDown: 34, K.Key_Home: 36, K.Key_End: 35}
    if key in special:
        return flags, special[key]
    if 32 < key < 127:
        vk = ctypes.windll.user32.VkKeyScanW(int(key))
        if vk != -1:
            return flags | ((vk >> 8 & 1) * 4), vk & 255
    raise ValueError(text)


class GlobalKeys:
    """Register each shortcut independently, retrying only occupied keys."""
    primary = {action for action, *_ in ACTIONS["capture"]} | {"toggleVisibility"}
    minimized = {"captureScreenshot", "toggleVisibility"}

    def __init__(self):
        self.hwnd = None
        self.mac = None
        self.active = {}
        self.pending = {}

    def clear(self, *, keep_minimized=False):
        for entries in (self.active, self.pending):
            for number, action in tuple(entries.items()):
                if keep_minimized and action in self.minimized:
                    continue
                if entries is self.active:
                    if self.mac:
                        self.mac.unregister(number)
                    else:
                        ctypes.windll.user32.UnregisterHotKey(self.hwnd, number)
                del entries[number]
        if not self.active and not self.pending:
            self.hwnd = None
            if self.mac:
                self.mac.close()
                self.mac = None

    def register(self, window, settings):
        self.clear()
        if sys.platform not in ("win32", "darwin"):
            return
        for number, action in enumerate(DEFAULTS, start=2101):
            if action in self.primary:
                enabled = settings.global_keys
            elif action.startswith("moveWindow"):
                enabled = settings.global_move_keys
            else:
                enabled = settings.global_extra_keys
            if enabled:
                self.pending[number] = action
        if self.pending:
            if sys.platform == "darwin":
                from .mac_hotkeys import MacHotKeys

                def dispatch(number, repeated):
                    action = self.active.get(number)
                    if action and (not repeated or action.startswith(REPEATABLE)):
                        # Let Carbon return before the action can unregister its own handler.
                        QTimer.singleShot(0, window, lambda: window.perform_global(action))

                try:
                    self.mac = MacHotKeys(dispatch)
                except ValueError:
                    self.pending.clear()
                    raise
            else:
                self.hwnd = wintypes.HWND(int(window.winId()))
            self.retry(settings.shortcuts)

    def _register_key(self, number, action, name):
        if self.mac:
            return self.mac.register(number, _sequence(name)[0])
        flags, key = windows_key(name)
        if not action.startswith(REPEATABLE):
            flags |= 0x4000  # MOD_NOREPEAT
        if ctypes.windll.user32.RegisterHotKey(self.hwnd, number, flags, key):
            return True
        if ctypes.GetLastError() == 1409:  # ERROR_HOTKEY_ALREADY_REGISTERED
            return False
        raise ValueError(name)

    def retry(self, shortcuts):
        failed = []
        for number, action in tuple(self.pending.items()):
            name = shortcuts[action]
            try:
                if not self._register_key(number, action, name):
                    continue
                self.active[number] = action
            except ValueError:
                failed.append(name)
            del self.pending[number]
        if failed:
            raise ValueError("、".join(failed))

    def action(self, message):
        if self.hwnd is not None:
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == 0x0312:  # WM_HOTKEY
                return self.active.get(msg.wParam)
        return None
