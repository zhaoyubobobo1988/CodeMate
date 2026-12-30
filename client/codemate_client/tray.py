from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon, QImage, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QHBoxLayout, QLabel, QListView, QListWidget, QListWidgetItem,
    QPushButton, QVBoxLayout, QWidget,
)

from .capture import MAX_SCREENSHOTS, MAX_TOTAL_BYTES, Screenshot, encode_screenshot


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
        self.list.setWrapping(False)
        self.list.setIconSize(QSize(46, 27))
        self.list.setGridSize(QSize(58, 50))
        self.list.setFixedHeight(54)
        self.list.setUniformItemSizes(True)
        self.list.setSpacing(3)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.list.itemSelectionChanged.connect(self._update_buttons)
        self.list.itemDoubleClicked.connect(self.preview_selected)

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

        controls = QHBoxLayout()
        controls.setSpacing(8)
        controls.addWidget(self.preview_button)
        controls.addWidget(self.delete_button)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        layout.addWidget(self.list, 1)
        layout.addLayout(controls)
        self._update_buttons()

    @property
    def screenshots(self) -> tuple[Screenshot, ...]:
        return tuple(self._screenshots)

    @property
    def count(self) -> int:
        return len(self._screenshots)

    def set_language(self, english: bool) -> None:
        self._english = english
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
        self._update_buttons()
        self.changed.emit()

    def preview_selected(self) -> None:
        index = self.list.currentRow()
        if index < 0:
            return
        screenshot = self._screenshots[index]
        bounds = self.screen().availableGeometry()
        size = QSize(screenshot.width, screenshot.height).scaled(
            max(240, min(1100, bounds.width() - 120)),
            max(160, min(720, bounds.height() - 170)),
            Qt.AspectRatioMode.KeepAspectRatio,
        )
        dialog = QDialog(self)
        dialog.setObjectName("previewDialog")
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(16, 16, 16, 16)
        preview = QLabel()
        preview.setMinimumSize(size)
        preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(preview)
        close = QPushButton("Close" if self._english else "关闭")
        close.clicked.connect(dialog.accept)
        layout.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)
        # The application's Show event filter runs during open(). Keep the dialog empty until it returns.
        dialog.open()
        if self.window().property("excludedFromCapture") and not dialog.property("excludedFromCapture"):
            dialog.reject()
            return
        image = QPixmap()
        image.loadFromData(screenshot.content, "PNG")
        dialog.setWindowTitle(f"{self.list.item(index).text()} · {screenshot.width} × {screenshot.height}")
        preview.setAccessibleName(f"题图 {index + 1} 预览")
        preview.setPixmap(image.scaled(size, Qt.AspectRatioMode.KeepAspectRatio,
                                      Qt.TransformationMode.SmoothTransformation))
        close.setFocus()

    def _update_buttons(self) -> None:
        selected = self.list.currentRow() >= 0
        self.preview_button.setEnabled(selected)
        self.delete_button.setEnabled(selected and not self._locked)
