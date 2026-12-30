import ctypes
import sys
from ctypes import wintypes
from dataclasses import dataclass
from math import ceil, floor

from PySide6.QtCore import QBuffer, QIODevice, QObject, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPen, QScreen
from PySide6.QtWidgets import QDialog, QWidget


MAX_SCREENSHOTS = 9
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_TOTAL_BYTES = 30 * 1024 * 1024
MAX_IMAGE_PIXELS = 40_000_000
WDA_EXCLUDEFROMCAPTURE = 0x11
WDA_NONE = 0


def mac_capture_access() -> bool:
    # Only prompt in response to an explicit capture, never at startup.
    graphics = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    graphics.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
    graphics.CGRequestScreenCaptureAccess.restype = ctypes.c_bool
    return graphics.CGPreflightScreenCaptureAccess() or graphics.CGRequestScreenCaptureAccess()


def supports_capture_exclusion() -> bool:
    return (sys.platform == "win32" and sys.getwindowsversion().build >= 19041
            and QGuiApplication.platformName() == "windows")


def set_capture_exclusion(window: QWidget, enabled: bool) -> None:
    """Change only the display affinity of a CodeMate top-level window."""
    affinity = WDA_EXCLUDEFROMCAPTURE if enabled else WDA_NONE
    if not ctypes.windll.user32.SetWindowDisplayAffinity(wintypes.HWND(int(window.winId())), affinity):
        raise ctypes.WinError()


@dataclass(frozen=True, slots=True)
class Screenshot:
    content: bytes
    width: int
    height: int


def encode_screenshot(image: QImage) -> Screenshot:
    if image.isNull():
        raise ValueError("没有捕获到画面")
    if image.width() * image.height() > MAX_IMAGE_PIXELS:
        raise ValueError("画面像素数超过服务端限制，请缩小截图区域")
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "PNG"):
        raise ValueError("截图编码失败")
    data = bytes(buffer.data())
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError("单张截图超过 10 MiB，请缩小截图区域")
    return Screenshot(data, image.width(), image.height())


def image_rectangle(selection: QRect, viewport: QSize, pixels: QSize) -> QRect:
    """Convert the selection's logical coordinates to the captured image's pixels."""
    selection = selection.normalized().intersected(QRect(QPoint(), viewport))
    if selection.isEmpty() or viewport.isEmpty() or pixels.isEmpty():
        return QRect()
    scale_x = pixels.width() / viewport.width()
    scale_y = pixels.height() / viewport.height()
    left = floor(selection.x() * scale_x)
    top = floor(selection.y() * scale_y)
    right = ceil((selection.x() + selection.width()) * scale_x)
    bottom = ceil((selection.y() + selection.height()) * scale_y)
    return QRect(left, top, right - left, bottom - top).intersected(QRect(QPoint(), pixels))


class RegionOverlay(QDialog):
    def __init__(self, screen: QScreen, source: QImage, english: bool = False) -> None:
        super().__init__(None, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint |
                         Qt.WindowType.WindowStaysOnTopHint)
        self._source = source
        self._english = english
        self.setMouseTracking(True)
        self._origin: QPoint | None = None
        self._selection = QRect()
        self.cropped: QImage | None = None
        self.setAccessibleName("局部截图选区")
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setGeometry(screen.geometry())
        self.winId()
        self.windowHandle().setScreen(screen)
        self.setGeometry(screen.geometry())

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.drawImage(self.rect(), self._source)
        painter.fillRect(self.rect(), QColor(16, 16, 16, 124))
        if not self._selection.isEmpty():
            painter.save()
            painter.setClipRect(self._selection)
            painter.drawImage(self.rect(), self._source)
            painter.restore()
            painter.setPen(QPen(QColor("#ffffff"), 2))
            painter.drawRect(self._selection.adjusted(0, 0, -1, -1))
        hint = QRect((self.width() - 380) // 2, 22, 380, 40)
        painter.fillRect(hint, QColor(28, 28, 28, 219))
        painter.setPen(QColor("#ffffff"))
        if self._origin is None:
            text = "Drag or click two corners" if self._english else "拖动框选，或依次点击两个对角点"
        else:
            text = "Select the opposite corner" if self._english else "选择第二个角"
        painter.drawText(hint, Qt.AlignmentFlag.AlignCenter,
                         text + ("   ·   Esc to cancel" if self._english else "   ·   Esc 取消"))
        painter.end()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            if self._origin is None:
                self._origin = event.position().toPoint()
            self._selection = QRect()
            self.update()
        elif event.button() == Qt.MouseButton.RightButton:
            self.reject()

    def mouseMoveEvent(self, event) -> None:
        if self._origin is not None:
            self._selection = self._bounds(event.position().toPoint())
            self.update()

    def _bounds(self, end: QPoint) -> QRect:
        # Order the inclusive corners before constructing QRect, even for a reverse drag.
        x1, x2 = sorted((self._origin.x(), end.x()))
        y1, y2 = sorted((self._origin.y(), end.y()))
        return QRect(QPoint(x1, y1), QPoint(x2, y2)).intersected(self.rect())

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self._origin is None:
            return
        selection = self._bounds(event.position().toPoint())
        if selection.width() < 8 or selection.height() < 8:
            self._selection = QRect()
            self.update()
            return
        self._origin = None
        pixels = image_rectangle(selection, self.size(), self._source.size())
        self.cropped = self._source.copy(pixels)
        self.accept()


class ScreenCapture(QObject):
    image_ready = Signal(QImage)
    failed = Signal(str)
    active_changed = Signal(bool)

    def __init__(self, owner: QWidget) -> None:
        super().__init__(owner)
        self._owner = owner
        self._overlay: RegionOverlay | None = None
        self.english = False

    def start(self, screen: QScreen, *, region: bool) -> None:
        # Qt may keep its last active widget while another process owns the foreground.
        self._background = False
        if sys.platform == "win32":
            from win32gui import GetForegroundWindow

            self._background = GetForegroundWindow() != int(self._owner.winId())
        elif sys.platform == "darwin":
            self._background = QGuiApplication.applicationState() != Qt.ApplicationState.ApplicationActive
            if not mac_capture_access():
                self.failed.emit("请在「系统设置 → 隐私与安全性 → 屏幕与系统音频录制」中允许 CodeMate"
                                 "（源码版可能显示为终端或 Python），再重新打开应用。也可用 ⌘V 粘贴题图。")
                return
        self.active_changed.emit(True)
        self._owner.hide()
        # Give the compositor time to remove the workspace before the capture.
        QTimer.singleShot(150, self, lambda: self._grab(screen, region))

    def _grab(self, screen: QScreen, region: bool) -> None:
        if screen not in QGuiApplication.screens():
            self._finish(error="所选显示器已断开，请重新选择")
            return
        image = screen.grabWindow(0).toImage()
        if image.isNull():
            self._finish(error="无法读取所选显示器的画面")
            return
        image.setDevicePixelRatio(1)
        if not region:
            self._finish(image=image)
            return
        overlay = RegionOverlay(screen, image, self.english)
        self._overlay = overlay
        overlay.finished.connect(self._selection_finished)
        if sys.platform == "darwin":
            # A native full-screen transition would move the frozen selection to a new Space.
            overlay.show()
        else:
            overlay.showFullScreen()
        overlay.raise_()
        overlay.activateWindow()

    def _selection_finished(self, result: int) -> None:
        overlay = self._overlay
        self._overlay = None
        image = overlay.cropped if result == int(QDialog.DialogCode.Accepted) else None
        overlay.deleteLater()
        self._finish(image=image)

    def _finish(self, *, image: QImage | None = None, error: str = "") -> None:
        if self._background:
            self._owner.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self._owner.show()
        if self._background:
            self._owner.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
        else:
            self._owner.raise_()
            self._owner.activateWindow()
        self.active_changed.emit(False)
        if error:
            self.failed.emit(error)
        elif image is not None:
            self.image_ready.emit(image)
