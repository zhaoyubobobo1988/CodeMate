"""Shared icons and controls for the floating toolbar."""
import sys
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QFont, QFontMetrics, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QStyle, QStyledItemDelegate,
    QStyleOptionButton, QStylePainter, QWidget,
)


def _svg_icon(body):
    svg = f'<svg width="24" height="24" viewBox="0 0 24 24" xmlns="http://www.w3.org/2000/svg">{body}</svg>'
    pixmap = QPixmap(72, 72)
    pixmap.fill(Qt.GlobalColor.transparent)
    with QPainter(pixmap) as painter:
        QSvgRenderer(svg.encode()).render(painter)
    pixmap.setDevicePixelRatio(3)
    return QIcon(pixmap)


@lru_cache(maxsize=64)
def icon(path, color):
    return _svg_icon(f'<path d="{path}" fill="none" stroke="{color}" stroke-width="1.8" '
                     'stroke-linecap="round" stroke-linejoin="round"/>')


def app_icon():
    return QIcon(str(Path(__file__).with_name("codemate.svg")))


class _ChoiceDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        # Keep the check on the saved choice while navigating other rows.
        if index.row() == self.parent().currentIndex():
            rect = option.rect
            icon("m5 12 4 4 10-10", option.palette.text().color().name()).paint(
                painter, QRect(rect.right() - 24, rect.center().y() - 7, 16, 16))


def style_quick_choice(box):
    view = box.view()
    view.setObjectName("quickChoices")
    view.setCursor(Qt.CursorShape.PointingHandCursor)
    view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    box.setItemDelegate(_ChoiceDelegate(box))
    box.setMaxVisibleItems(8)
    popup = view.window()
    popup.setWindowFlag(Qt.WindowType.FramelessWindowHint)
    popup.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)


class Brand(QWidget):
    def __init__(self):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(7)
        logo, name = QLabel(), QLabel("CodeMate")
        self.logo = logo
        self.name = name
        name.setObjectName("brand")
        for child in (logo, name):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            layout.addWidget(child)
        self.setToolTip("按住拖动悬浮窗")
        self.setCursor(Qt.CursorShape.SizeAllCursor)

    def tint(self, ink):
        mark = _svg_icon(
            f'<g stroke="{ink}" fill="none"><circle cx="12" cy="12" r="11" stroke-width="1.2"/>'
            '<path d="M8 9l-3 3 3 3m8-6 3 3-3 3m-2.6-7.5-2.8 9" stroke-width="1.5" '
            'stroke-linejoin="round" stroke-linecap="round"/></g>'
        )
        self.logo.setPixmap(mark.pixmap(QSize(28, 28), self.devicePixelRatioF()))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.window().windowHandle().startSystemMove()
        else:
            super().mousePressEvent(event)


def divider(vertical=False):
    line = QFrame()
    line.setObjectName("divider")
    if vertical:
        line.setFixedSize(1, 22)
    else:
        line.setFixedHeight(1)
    return line


class ActionButton(QPushButton):
    """Keep a native button's text, focus and clicks, with a secondary line for its shortcut."""
    paths = {
        "full": "M3 9V5a2 2 0 0 1 2-2h4m6 0h4a2 2 0 0 1 2 2v4m0 6v4a2 2 0 0 1-2 2h-4m-6 0H5a2 2 0 0 1-2-2v-4M7 12h10",
        "area": "M6 2v14a2 2 0 0 0 2 2h14M2 6h14a2 2 0 0 1 2 2v14M11 3h.2M21 13h.2",
        "solve": "M10 4c.8 6 2 7.2 8 8-6 .8-7.2 2-8 8-.8-6-2-7.2-8-8 6-.8 7.2-2 8-8ZM19 2v5m-2.5-2.5h5M19 17v4m-2-2h4",
        "follow": "m9 5-6 6 6 6M4 11h9a8 8 0 0 1 8 8v1",
    }

    def __init__(self, action):
        super().__init__()
        self.path = self.paths[action]
        self.setObjectName(action)
        self.setProperty("action", True)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(48)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, event):
        title, _, key = self.text().partition("\n")
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.text = ""
        with QStylePainter(self) as painter:
            painter.drawControl(QStyle.ControlElement.CE_PushButton, option)
            color = option.palette.buttonText().color()
            painter.setPen(color)
            shortcut = QFont(self.font()) if sys.platform == "darwin" else QFont("Segoe UI")
            shortcut.setPixelSize(12)
            metrics = QFontMetrics(shortcut)
            gap = 23
            if metrics.horizontalAdvance(key) > self.width() - gap - 6:
                shortcut.setPixelSize(11)
                metrics = QFontMetrics(shortcut)
            width = min(self.width() - gap - 6, max(self.fontMetrics().horizontalAdvance(title),
                                                   metrics.horizontalAdvance(key)))
            left = (self.width() - width - gap) // 2
            mid = self.height() // 2 + int(self.isDown())
            icon(self.path, color.name()).paint(painter, QRect(left, mid - 10, 19, 20))
            align = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
            painter.drawText(QRect(left + gap, mid - (18 if key else 10), width + 2, 20), align, title)
            if key:
                painter.setFont(shortcut)
                painter.setOpacity(0.82)
                key_left = min(left + gap, max(3, self.width() - metrics.horizontalAdvance(key) - 3))
                painter.drawText(QRect(key_left, mid + 1, self.width() - key_left, 17), align,
                                 metrics.elidedText(key, Qt.TextElideMode.ElideRight, self.width() - key_left))
