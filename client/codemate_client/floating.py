"""Compact controls for the desktop client. All actions use the workspace's session."""
from PySide6.QtCore import Qt, QSize, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QVBoxLayout, QWidget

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
        self.brand = Brand(compact=True)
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

        self.demo = QPushButton("演示")
        self.demo.setObjectName("demo")
        self.demo.setCursor(Qt.CursorShape.PointingHandCursor)
        self.demo.setFixedWidth(62)
        self.demo.setToolTip("用本地样例播放解题过程，不调用模型")
        self.demo.clicked.connect(owner.toggle_demo)
        line.addWidget(self.demo)
        self.summary = QPushButton()
        self.summary.setObjectName("dockSummary")
        self.summary.setCursor(Qt.CursorShape.PointingHandCursor)
        self.summary.setFixedWidth(68)
        self.summary.setIconSize(QSize(15, 15))
        self.summary.clicked.connect(owner.toggle_fold)
        line.addWidget(self.summary)
        self.icons = {}
        self.options = self._button(line, "快捷设置与隐形模式",
                                    "M4 7h6m4 0h6M4 17h10m4 0h2M10 4v6h4V4zM14 14v6h4v-6z")
        self.options.setCheckable(True)
        self.options.toggled.connect(owner.show_options)
        self.more = self._button(line, "设置与工作台",
                                 "M4 12h.2M12 12h.2M20 12h.2M4 11v2m8-2v2m8-2v2")
        menu = QMenu(self.more)
        self.settings = menu.addAction("模型与快捷键设置", owner.settings_button.click)
        self.notes = menu.addAction("知识库", owner.knowledge_button.click)
        self.reset = menu.addAction("重新开始", owner.reset_button.click)
        menu.addSeparator()
        menu.addAction("打开完整工作台", lambda: owner.set_floating(False))
        self.more.setMenu(menu)
        self._button(line, "最小化", "M5 12h14").clicked.connect(owner.showMinimized)
        close = self._button(line, "关闭", "M6 6l12 12M6 18L18 6")
        close.setProperty("close", True)
        close.clicked.connect(owner.close)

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
        self.options.setToolTip("隐形模式已开启 · 点击打开快捷设置" if private else "快捷设置与隐形模式")
        self.demo.setIconSize(QSize(13, 13))
        self.play_icon = icon("M7 4v16l13-8z", ink)
        self.up_icon = icon("m6 15 6-6 6 6", ink)
        self.down_icon = icon("m6 9 6 6 6-6", ink)

    def set_expanded(self, expanded):
        self.body.setVisible(expanded)
        self.summary.setIcon(self.up_icon if expanded else self.down_icon)
        self.summary.setToolTip("收起面板，保留本题" if expanded else "查看面板")


# This fixed example never passes through the model client or solution archive.
DEMO_ANSWER = """## 解题思路

遍历数组，若前一段的和为负，就**从当前元素重新开始**，否则接着累加。保留沿途的最大值。

示例中 `4, -1, 2, 1` 相加得到 **6**。用首元素初始化，避免全负数组误返回 0。

### 复杂度分析

时间复杂度 `O(n)`，额外空间复杂度 `O(1)`。

### 代码 · JavaScript

```javascript
function maxSubArray(nums) {
  let ending = nums[0];
  let best = ending;

  for (let i = 1; i < nums.length; i++) {
    ending = Math.max(nums[i], ending + nums[i]);
    best = Math.max(best, ending);
  }
  return best;
}
```"""


def demo_images():
    for heading, text in (
        ("最大连续子数组和", "给定一个非空整数数组 nums，找出和最大的连续子数组。<br>"
                         "返回它的和。子数组必须至少包含一个元素。"),
        ("输入与输出", "输入　[−2, 1, −3, 4, −1, 2, 1, −5, 4]<br>输出　6<br>"
                     "请用 JavaScript 实现 maxSubArray(nums)。"),
    ):
        card = QLabel(f"<h2>{heading}</h2><p>{text}</p>")
        card.setStyleSheet("background:white;color:#292929;padding:26px;font:20px 'Microsoft YaHei UI';")
        card.resize(720, 240)
        yield card.grab().toImage()
