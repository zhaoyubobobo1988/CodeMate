from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon, QImage, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QBoxLayout, QDialog, QFrame, QHBoxLayout, QLabel, QListView, QListWidget, QListWidgetItem,
    QPushButton, QStackedWidget, QVBoxLayout, QWidget,
)

from .capture import MAX_SCREENSHOTS, MAX_TOTAL_BYTES, Screenshot, encode_screenshot
from .controls import icon


THUMBNAIL_SIZE = QSize(86, 60)


class ScreenshotTray(QWidget):
    changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._screenshots: list[Screenshot] = []
        self._locked = False
        self._english = False

        self.list = QListWidget()
        self.list.setObjectName("shots")
        self.list.setAccessibleName("按提交顺序排列的题图")
        self.list.setViewMode(QListView.ViewMode.IconMode)
        self.list.setMovement(QListView.Movement.Static)
        self.list.setResizeMode(QListView.ResizeMode.Adjust)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setIconSize(THUMBNAIL_SIZE)
        self.list.setGridSize(QSize(102, 98))
        self.list.setUniformItemSizes(True)
        self.list.setSpacing(3)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.itemSelectionChanged.connect(self._update_buttons)
        self.list.itemDoubleClicked.connect(self.preview_selected)

        empty = QFrame()
        empty.setObjectName("queueEmpty")
        message = QVBoxLayout(empty)
        message.setContentsMargins(10, 10, 10, 10)
        message.setSpacing(8)
        picture = QLabel()
        picture.setPixmap(icon("M3 7V4h4m10 0h4v3M3 17v3h4m10 0h4v-3M3 12h18", "#858585").pixmap(34, 34))
        self.empty = QLabel()
        self.empty.setObjectName("fieldTitle")
        self.empty_hint = QLabel()
        self.empty_hint.setObjectName("hint")
        message.addStretch()
        for label in (picture, self.empty, self.empty_hint):
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            message.addWidget(label)
        message.addStretch()
        self._stack = QStackedWidget()
        self._stack.addWidget(empty)
        self._stack.addWidget(self.list)
        self._stack.setMinimumHeight(108)

        self.preview_button = QPushButton("预览")
        self.delete_button = QPushButton("删除")
        self.delete_button.setObjectName("deleteButton")
        self.preview_button.clicked.connect(self.preview_selected)
        self.delete_button.clicked.connect(self.delete_selected)
        self._delete_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Delete), self.list)
        self._delete_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._delete_shortcut.activated.connect(self.delete_selected)
        self._preview_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Return), self.list)
        self._preview_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._preview_shortcut.activated.connect(self.preview_selected)

        self.controls = controls = QHBoxLayout()
        controls.setSpacing(8)
        self.hint = QLabel()
        self.hint.setObjectName("hint")
        self.hint.setWordWrap(True)
        controls.addWidget(self.hint, 1)
        controls.addWidget(self.preview_button)
        controls.addWidget(self.delete_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        layout.addWidget(self._stack, 1)
        layout.addLayout(controls)
        self._update_buttons()

    def set_compact(self, compact):
        direction = QBoxLayout.Direction
        self.layout().setDirection(direction.LeftToRight if compact else direction.TopToBottom)
        self.hint.setVisible(not compact)
        self.list.setWrapping(not compact)
        self.list.setIconSize(QSize(46, 27) if compact else THUMBNAIL_SIZE)
        self.list.setGridSize(QSize(58, 50) if compact else QSize(102, 98))
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded if compact
                                               else Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._stack.setMinimumHeight(54 if compact else 108)
        self._stack.setMaximumHeight(54 if compact else 16777215)
        if self.count:
            self._renumber()
            self.list.scrollToItem(self.list.currentItem())

    @property
    def screenshots(self) -> tuple[Screenshot, ...]:
        return tuple(self._screenshots)

    @property
    def count(self) -> int:
        return len(self._screenshots)

    def set_language(self, english: bool) -> None:
        self._english = english
        self.empty.setText("Captured images will appear here" if english else "截图后，题图会显示在这里")
        self.empty_hint.setText("Press Esc to cancel" if english else "拖动框选或点两个对角，按 Esc 取消")
        self.preview_button.setText("Preview" if english else "预览")
        self.delete_button.setText("Delete" if english else "删除")
        self._renumber()

    def _renumber(self) -> None:
        for i, shot in enumerate(self._screenshots):
            item = self.list.item(i)
            item.setSizeHint(self.list.gridSize() - QSize(4, 4))
            item.setText(("Image " if self._english else "题图 ") + str(i + 1))
            item.setToolTip(f"{shot.width} × {shot.height} px")

    def add(self, image: QImage, *, new_batch: bool = False) -> None:
        if not new_batch and self.count >= MAX_SCREENSHOTS:
            raise ValueError("已有 9 张题图，请先删除一张")
        screenshot = encode_screenshot(image)
        if new_batch:
            self._screenshots.clear()
            self.list.clear()
        queued_bytes = sum(len(shot.content) for shot in self._screenshots)
        if queued_bytes + len(screenshot.content) > MAX_TOTAL_BYTES:
            raise ValueError("题图合计超过 30 MiB，请删除一张或缩小截图区域")
        self._screenshots.append(screenshot)
        thumbnail = QPixmap.fromImage(image).scaled(
            THUMBNAIL_SIZE, Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        preview = QIcon(thumbnail)
        preview.addPixmap(thumbnail, QIcon.Mode.Selected)
        item = QListWidgetItem(preview, "")
        self.list.addItem(item)
        self._renumber()
        self._stack.setCurrentIndex(1)
        self.list.setCurrentItem(item)
        self._update_buttons()
        self.changed.emit()

    def set_locked(self, locked: bool) -> None:
        self._locked = locked
        self._update_buttons()

    def delete_selected(self) -> None:
        index = self.list.currentRow()
        self._remove(index)

    def delete_last(self) -> None:
        self._remove(self.count - 1)

    def clear(self) -> None:
        if not self._locked:
            self.list.clear()
            self._screenshots.clear()
            self._stack.setCurrentIndex(0)
            self._update_buttons()
            self.changed.emit()

    def _remove(self, index: int) -> None:
        if self._locked or index < 0:
            return
        del self._screenshots[index]
        self.list.takeItem(index)
        self._renumber()
        if self.count:
            self.list.setCurrentRow(min(index, self.count - 1))
        self._stack.setCurrentIndex(int(bool(self.count)))
        self._update_buttons()
        self.changed.emit()

    def preview_selected(self) -> None:
        index = self.list.currentRow()
        if index < 0:
            return
        screenshot = self._screenshots[index]
        image = QPixmap()
        image.loadFromData(screenshot.content, "PNG")
        bounds = self.screen().availableGeometry()
        image = image.scaled(
            max(240, min(1100, bounds.width() - 120)),
            max(160, min(720, bounds.height() - 170)),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        dialog = QDialog(self)
        dialog.setObjectName("previewDialog")
        dialog.setWindowTitle(f"{self.list.item(index).text()} · {screenshot.width} × {screenshot.height}")
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(16, 16, 16, 16)
        preview = QLabel()
        preview.setAccessibleName(f"题图 {index + 1} 预览")
        preview.setPixmap(image)
        preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(preview)
        close = QPushButton("Close" if self._english else "关闭")
        close.clicked.connect(dialog.accept)
        layout.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)
        dialog.open()
        close.setFocus()

    def _update_buttons(self) -> None:
        selected = self.list.currentRow() >= 0
        self.preview_button.setEnabled(selected)
        self.delete_button.setEnabled(selected and not self._locked)
