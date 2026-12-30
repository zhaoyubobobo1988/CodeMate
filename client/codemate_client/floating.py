"""Floating toolbar, panels and resize handles for the desktop client."""
import sys

from PySide6.QtCore import Qt, QSize, Signal
from PySide6.QtGui import QKeySequence, QPainter
from PySide6.QtWidgets import QFrame, QHBoxLayout, QMenu, QPushButton, QVBoxLayout, QWidget

from .controls import Brand, divider, icon
from .preferences import THEMES


class ThemePicker(QFrame):
    chosen = Signal(str)
    paths = {
        "light": "M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0M12 1v2m0 18v2M1 12h2m18 0h2M4 4l2 2m12 12 2 2M4 20l2-2M18 6l2-2",
        "dark": "M21 14a9.5 9.5 0 0 1-11-11A9.5 9.5 0 1 0 21 14Z",
        "transparent-black": "M5 3h14q2 0 2 2v14q0 2-2 2H5q-2 0-2-2V5q0-2 2-2Z",
        "transparent-white": "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0Z",
    }

    def __init__(self):
        super().__init__()
        self.setObjectName("themePicker")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(2)
        self.buttons = {}
        for name, label in THEMES.items():
            button = QPushButton()
            button.setAccessibleName(label)
            button.setToolTip(label)
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setIconSize(QSize(17, 17))
            button.clicked.connect(lambda checked, theme=name: self.chosen.emit(theme))
            layout.addWidget(button)
            self.buttons[name] = button

    def select(self, theme, dark):
        self.buttons[theme].setChecked(True)
        for name, button in self.buttons.items():
            color = ("#ffffff" if dark else "#171717") if theme == name else ("#cdcdcd" if dark else "#545454")
            button.setIcon(icon(self.paths[name], color))


class ResizeGrip(QWidget):
    """Drag inside the frame padding, leaving the editor and its scrollbar alone."""

    def __init__(self, parent, edges, cursor):
        super().__init__(parent)
        self.edges = edges
        self.drag = None
        self.setCursor(cursor)
        self.setToolTip("拖动调整大小，双击恢复默认尺寸")

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            window = self.window()
            self.drag = (event.globalPosition().toPoint(), window.geometry(), window.answer.height())

    def mouseMoveEvent(self, event):
        if self.drag:
            start, frame, height = self.drag
            self.window().resize_dock(self.edges, frame, height, event.globalPosition().toPoint() - start)

    def mouseReleaseEvent(self, event):
        if self.drag and event.button() == Qt.MouseButton.LeftButton:
            self.mouseMoveEvent(event)
            self.drag = None
            self.window()._save_home_preferences()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag = None
            self.window().reset_dock_size(self.edges)

    def paintEvent(self, event):
        if self.edges == Qt.Edge.BottomEdge or self.underMouse():
            ink = self.palette().windowText().color()
            ink.setAlpha(130 if self.underMouse() else 65)
            with QPainter(self) as painter:
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(ink)
                if self.edges == Qt.Edge.BottomEdge:
                    painter.drawRoundedRect(self.width() // 2 - 18, 3, 36, 3, 1.5, 1.5)
                elif not self.edges & Qt.Edge.BottomEdge:
                    painter.drawRoundedRect(2, self.height() // 2 - 12, 3, 24, 1.5, 1.5)


class FloatingPane(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.setObjectName("floatingPane")
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(0, 0, 0, 0)
        self.column.setSpacing(9)
        self.body = QWidget()
        self.content = QVBoxLayout(self.body)
        self.content.setContentsMargins(0, 0, 0, 0)
        self.content.setSpacing(9)
        self.film = QFrame()
        self.film.setObjectName("film")
        self.strip = QHBoxLayout(self.film)
        self.strip.setContentsMargins(16, 7, 12, 7)
        self.strip.setSpacing(8)
        self.content.addWidget(self.film)
        self.bar = QFrame()
        self.bar.setObjectName("floatingBar")
        line = QHBoxLayout(self.bar)
        line.setContentsMargins(17, 7, 13, 7)
        line.setSpacing(3)
        self.brand = Brand()
        line.addWidget(self.brand)
        line.addSpacing(6)
        line.addWidget(divider(vertical=True))
        line.addSpacing(2)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(3)
        line.addLayout(self.actions, 1)
        line.addSpacing(2)
        line.addWidget(divider(vertical=True))
        self.column.addWidget(self.bar)
        self.column.addWidget(self.body)

        self.summary = QPushButton()
        self.summary.setObjectName("dockSummary")
        self.summary.setCursor(Qt.CursorShape.PointingHandCursor)
        self.summary.setFixedWidth(68)
        self.summary.setIconSize(QSize(15, 15))
        self.summary.clicked.connect(owner.toggle_fold)
        line.addWidget(self.summary)
        self.icons = {}
        self.options = self._button(line, "快捷设置",
                                    "M4 7h6m4 0h6M4 17h10m4 0h2M10 4v6h4V4zM14 14v6h4v-6z")
        self.options.setCheckable(True)
        self.more = self._button(line, "更多操作",
                                 "M4 12h.2M12 12h.2M20 12h.2M4 11v2m8-2v2m8-2v2")
        menu = QMenu(self.more)
        self.settings = menu.addAction("模型与快捷键设置", owner.open_settings)
        if sys.platform == "darwin":
            self.paste = menu.addAction("粘贴题图", owner.paste_image)
            self.paste.setShortcut(QKeySequence.StandardKey.Paste)
            self.more.addAction(self.paste)
        self.reset = menu.addAction("重新开始", owner.reset_button.click)
        self.more.setMenu(menu)
        self._button(line, "最小化", "M5 12h14").clicked.connect(owner.showMinimized)
        close = self._button(line, "关闭", "M6 6l12 12M6 18L18 6")
        close.setProperty("close", True)
        close.clicked.connect(owner.close)
        left, right, bottom = Qt.Edge.LeftEdge, Qt.Edge.RightEdge, Qt.Edge.BottomEdge
        self.left_grip = ResizeGrip(self, left, Qt.CursorShape.SizeHorCursor)
        self.right_grip = ResizeGrip(self, right, Qt.CursorShape.SizeHorCursor)
        self.bottom_grip = ResizeGrip(self, bottom, Qt.CursorShape.SizeVerCursor)
        self.bottom_left = ResizeGrip(self, bottom | left, Qt.CursorShape.SizeBDiagCursor)
        self.bottom_right = ResizeGrip(self, bottom | right, Qt.CursorShape.SizeFDiagCursor)

    def resizeEvent(self, event):
        w, h = self.width(), self.height()
        self.left_grip.setGeometry(0, 0, 8, h)
        self.right_grip.setGeometry(w - 8, 0, 8, h)
        self.bottom_grip.setGeometry(20, h - 10, w - 40, 10)
        self.bottom_left.setGeometry(0, h - 18, 20, 18)
        self.bottom_right.setGeometry(w - 20, h - 18, 20, 18)
        super().resizeEvent(event)

    def _button(self, layout, label, path):
        button = QPushButton()
        button.setObjectName("dockTool")
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setFixedSize(29, 32)
        button.setAccessibleName(label)
        button.setToolTip(label)
        button.setIconSize(QSize(18, 18))
        self.icons[button] = path
        layout.addWidget(button)
        return button

    def tint_icons(self, dark, private):
        ink = "#f5f5f5" if dark else "#282828"
        self.brand.tint(ink)
        for button, path in self.icons.items():
            button.setIcon(icon(path, ink))
        if private:
            self.options.setIcon(icon("M12 2l8 3v6q0 7-8 11-8-4-8-11V5zM8 12l3 3 5-6", ink))
        label = "快捷设置" if sys.platform == "darwin" else "快捷设置与隐形模式"
        self.options.setToolTip("隐形模式已开启 · 点击打开快捷设置" if private else label)
        self.up_icon = icon("m6 15 6-6 6 6", ink)
        self.down_icon = icon("m6 9 6 6 6-6", ink)

    def set_expanded(self, expanded):
        self.body.setVisible(expanded)
        for grip in (self.bottom_grip, self.bottom_left, self.bottom_right):
            grip.setVisible(expanded and not self.window().answer_panel.isHidden())
        self.summary.setIcon(self.up_icon if expanded else self.down_icon)
        self.summary.setToolTip("收起题图和解答" if expanded else "展开题图和解答")
