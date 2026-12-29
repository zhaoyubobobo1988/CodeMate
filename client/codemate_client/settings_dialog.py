import json
import re
import sys
from copy import deepcopy
from uuid import uuid4

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFormLayout, QGridLayout, QHBoxLayout, QLabel,
    QLineEdit, QPlainTextEdit, QPushButton, QScrollArea, QSlider,
    QTabWidget, QVBoxLayout, QWidget,
)

from .preferences import THEMES, Preferences
from .shortcuts import ACTIONS, DEFAULTS, invalid_keys, keystroke


def choice(items, selected):
    box = QComboBox()
    for label, value in items:
        box.addItem(label, value)
    box.setCurrentIndex(max(0, box.findData(selected)))
    return box


def screenshot_mode_picker(mode):
    box = choice((("全屏截图", "fullscreen"), ("局部截图", "area")), mode)
    box.setAccessibleName("快捷键截图模式")
    box.setToolTip("选择按截图快捷键时使用的方式。两个截图按钮仍可直接点击。")
    return box


def row(*widgets):
    layout = QHBoxLayout()
    layout.setSpacing(8)
    for widget in widgets:
        layout.addWidget(widget)
    return layout


def hint(text):
    label = QLabel(text)
    label.setObjectName("hint")
    label.setWordWrap(True)
    return label


def form_page(tabs, title):
    pane = QWidget()
    form = QFormLayout(pane)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    form.setContentsMargins(20, 18, 20, 16)
    form.setSpacing(12)
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setWidget(pane)
    tabs.addTab(scroll, title)
    return form


class KeyEdit(QLineEdit):
    def __init__(self, key):
        super().__init__(key)
        self.setReadOnly(True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setObjectName("keyEdit")
        self.setMinimumWidth(120)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.clearFocus()
        elif event.key() == Qt.Key.Key_Backspace and not event.modifiers():
            self.clear()
        elif key := keystroke(event):
            self.setText(key)
        event.accept()


class ModelDialog(QDialog):
    def __init__(self, parent, model):
        super().__init__(parent)
        s = self.say = parent.say
        self.setWindowTitle(s("自定义 API", "Custom API"))
        self.resize(580, 560)
        layout = QVBoxLayout(self)
        layout.addWidget(hint(s("填写 OpenAI 兼容的基础地址。密钥和参数由当前 Windows 账户加密保存。",
                                "Use an OpenAI-compatible base URL. Windows encrypts this profile for your account.")))
        form = QFormLayout()
        form.setSpacing(10)
        layout.addLayout(form)
        self.name = QLineEdit(model.get("name", ""))
        self.url = QLineEdit(model.get("base_url", ""))
        self.url.setPlaceholderText("https://example.com/v1")
        self.key = QLineEdit(model.get("api_key", ""))
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setPlaceholderText(s("无需密钥的本地服务可留空", "Optional for local services"))
        self.model = QLineEdit(model.get("model", ""))
        self.vision = QCheckBox(s("支持多模态图片输入", "Accepts images"))
        self.vision.setChecked(model.get("vision", False))
        form.addRow(s("显示名称", "Display name"), self.name)
        form.addRow(s("基础地址", "Base URL"), self.url)
        form.addRow("API Key", self.key)
        form.addRow(s("模型名称", "Model ID"), self.model)
        form.addRow("", self.vision)
        self.headers = QPlainTextEdit()
        self.extra = QPlainTextEdit()
        for box, field, label, example in (
            (self.headers, "headers", s("请求头", "Headers"), '{"X-Org": "demo"}'),
            (self.extra, "extra_body", s("额外请求体", "Extra body"), '{"temperature": 0.2}'),
        ):
            box.setMaximumHeight(82)
            box.setPlaceholderText(example)
            if model.get(field):
                box.setPlainText(json.dumps(model[field], ensure_ascii=False, indent=2))
            form.addRow(label + " (JSON)", box)
        self.error = hint("")
        self.error.setObjectName("warning")
        self.error.hide()
        layout.addWidget(self.error)
        layout.addStretch()
        cancel = QPushButton(s("取消", "Cancel"))
        apply = QPushButton(s("确定", "Apply"))
        apply.setObjectName("primary")
        cancel.clicked.connect(self.reject)
        apply.clicked.connect(self.accept)
        layout.addLayout(row(cancel, apply))

    def _object(self, box, label):
        try:
            value = json.loads(box.toPlainText().strip() or "{}")
            json.dumps(value, allow_nan=False)
        except ValueError:
            value = None
        if not isinstance(value, dict):
            raise ValueError(label + self.say("需要有效的 JSON 对象", " must be a JSON object"))
        return value

    def accept(self):
        s = self.say
        name, url, model, key = (w.text().strip() for w in (self.name, self.url, self.model, self.key))
        try:
            if not name or not model:
                raise ValueError(s("请填写显示名称和模型名称", "Enter a display name and model ID"))
            target = QUrl(url, QUrl.ParsingMode.StrictMode)
            local = target.host() in ("127.0.0.1", "localhost", "::1")
            if (not target.isValid() or not target.host() or target.userInfo() or target.hasQuery()
                    or target.hasFragment() or not (target.scheme() == "https"
                    or (target.scheme() == "http" and local))):
                raise ValueError(s("请输入 HTTPS 基础地址，本机可使用 HTTP。", "Use HTTPS or local HTTP."))
            if (not key and not local) or (key and not re.fullmatch(r"[!-~]+", key)):
                raise ValueError(s("请填写有效的 API Key", "Enter a valid API key"))
            headers = self._object(self.headers, s("请求头", "Headers"))
            body = self._object(self.extra, s("额外请求体", "Extra body"))
            forbidden = {"host", "content-length", "transfer-encoding", "connection",
                         "content-type", "accept", "authorization"}
            for k, v in headers.items():
                if (not re.fullmatch(r"[\w.-]+", k, re.ASCII) or k.lower() in forbidden
                        or not isinstance(v, str) or not re.fullmatch(r"[ -~]*", v) or v.strip() != v):
                    raise ValueError(s("请检查请求头名称和值，不能覆盖鉴权或传输字段。",
                                       "Check header names and string values. Reserved headers are not editable."))
            if body.keys() & {"model", "stream", "messages"}:
                raise ValueError(s("不能覆盖 model、stream 或 messages", "Cannot override model, stream or messages"))
        except ValueError as exc:
            self.error.setText(str(exc))
            self.error.show()
            return
        self.profile = {"name": name, "base_url": url.rstrip("/"), "model": model,
                        "vision": self.vision.isChecked(), "headers": headers, "extra_body": body}
        if key:
            self.profile["api_key"] = key
        super().accept()


class SettingsDialog(QDialog):
    def __init__(self, parent, prefs: Preferences):
        super().__init__(parent)
        self.draft = deepcopy(prefs)
        s = self.say = prefs.say
        self.setWindowTitle(s("CodeMate 设置", "CodeMate settings"))
        self.setObjectName("settings")
        self.resize(760, 660)
        self.setMinimumSize(620, 490)
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)
        title = QLabel(s("偏好设置", "Preferences"))
        title.setObjectName("panelHeading")
        root.addWidget(title)
        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)
        self._models()
        self._keys()
        self._window()
        self.notice = hint("")
        self.notice.setObjectName("warning")
        self.notice.hide()
        root.addWidget(self.notice)
        cancel = QPushButton(s("取消", "Cancel"))
        cancel.clicked.connect(self.reject)
        self.save_button = QPushButton(s("保存设置", "Save settings"))
        self.save_button.setObjectName("primary")
        self.save_button.clicked.connect(self.accept)
        footer = QHBoxLayout()
        footer.addStretch()
        footer.addWidget(cancel)
        footer.addWidget(self.save_button)
        root.addLayout(footer)
        self._check_keys()

    def _models(self):
        d, s = self.draft, self.say
        form = self.model_form = form_page(self.tabs, s("解题模型", "Models"))
        self.provider = choice([("自定义 API / 服务端默认", "api"), ("本机 Codex（ChatGPT 登录）", "codex")], d.provider)
        self.use_codex = QPushButton("使用本机 Codex")
        self.use_codex.setFixedWidth(158)
        self.use_codex.setObjectName("primary")
        self.use_codex.setToolTip("读取本机 Codex 的登录状态和模型偏好，自动选择可用的看图模型")
        self.use_codex.clicked.connect(self._use_local_codex)
        self._prefer_local = False
        form.addRow("解题来源", row(self.provider, self.use_codex))
        self.region = choice([(s("中国大陆", "Mainland China"), "cn"),
                              (s("其他地区", "Other regions"), "global")], d.region)
        form.addRow(s("模型地区", "Region"), self.region)
        form.addRow("", hint(s("按地区管理本机模型列表。服务端默认模型沿用 .env，切换地区不会修改其地址。",
                               "Region filters local profiles. The server default keeps its .env endpoint.")))
        self.solver = QComboBox()
        self.extractor = QComboBox()
        self.route = choice([(s("直接发送图片", "Direct image input"), "image"),
                             (s("先提取题干，再发文字", "Extract text first"), "text")], d.input_mode)
        form.addRow(s("解题模型", "Solver"), self.solver)
        self.add_model = QPushButton(s("添加 API", "Add API"))
        self.edit_model = QPushButton(s("编辑", "Edit"))
        self.remove_model = QPushButton(s("删除", "Remove"))
        self.add_model.clicked.connect(lambda: self._edit_model(""))
        self.edit_model.clicked.connect(lambda: self._edit_model(self.solver.currentData()))
        self.remove_model.clicked.connect(self._remove_model)
        self.add_model.setEnabled(sys.platform == "win32")
        form.addRow("", row(self.add_model, self.edit_model, self.remove_model))
        form.addRow(s("图片输入", "Image handling"), self.route)
        form.addRow(s("题干提取模型", "Extractor"), self.extractor)
        self.route_hint = hint("")
        form.addRow("", self.route_hint)
        self.codex_start = form.rowCount()
        self.codex_model = QComboBox()
        self.refresh_codex = QPushButton("重新检测")
        self.refresh_codex.setFixedWidth(112)
        self.codex_status = hint("")
        form.addRow("看图模型", row(self.codex_model, self.refresh_codex))
        form.addRow("", self.codex_status)
        form.addRow("", hint("在这台电脑的 Codex 中用自己的 ChatGPT 账号登录。题图和追问会发给 OpenAI，使用该账号的 Codex 额度。无需填写 API 密钥。"))
        form.addRow("", hint("只列出支持图片的模型。切换解题来源或 Codex 模型后，请用独立解题开始新会话。"))
        self.codex = self.parent()._service.codex
        self.codex.catalog.connect(self._catalog)
        self.refresh_codex.clicked.connect(self._detect_codex)
        self.provider.currentIndexChanged.connect(self._source)
        self._source()
        self._fill_models(d.solver_id, d.extractor_id)
        self.region.currentIndexChanged.connect(lambda: self._fill_models("", ""))
        self.solver.currentIndexChanged.connect(self._sync_route)
        self.route.currentIndexChanged.connect(self._sync_route)

    def _source(self):
        codex = self.provider.currentData() == "codex"
        for index in range(1, self.model_form.rowCount()):
            self.model_form.setRowVisible(index, (index >= self.codex_start) == codex)
        if codex and not self.codex_model.count():
            self._detect_codex()

    def _use_local_codex(self):
        self._prefer_local = True
        if self.provider.currentData() == "codex":
            self._detect_codex()
        else:
            self.codex_model.clear()
            self.provider.setCurrentIndex(self.provider.findData("codex"))

    def _detect_codex(self):
        self.codex_status.setText("正在检测本机 Codex 和可用模型…")
        self.use_codex.setEnabled(False)
        self.refresh_codex.setEnabled(False)
        self.codex_model.setEnabled(False)
        self.codex.detect()

    def _catalog(self, models, default, message):
        selected = default if self._prefer_local else (self.codex_model.currentText() or self.draft.codex_model or default)
        self._prefer_local = False
        self.codex_model.clear()
        self.codex_model.addItems(models)
        self.codex_model.setCurrentIndex(self.codex_model.findText(selected))
        self.codex_model.setEnabled(bool(models))
        self.use_codex.setEnabled(True)
        self.refresh_codex.setEnabled(True)
        if not models:
            self.codex_status.setText(message)
        elif selected not in models:
            self.codex_status.setText("原模型当前不可用，请重新选择看图模型。")
        else:
            self.codex_status.setText(f"已通过 ChatGPT 登录，检测到 {len(models)} 个看图模型。{message}")

    def _fill_models(self, solver, extractor):
        s = self.say
        for box in (self.solver, self.extractor):
            box.blockSignals(True)
            box.clear()
            box.addItem(s("服务端默认", "Server default"), "")
        for key, model in self.draft.models.items():
            if model["region"] == self.region.currentData():
                label = f"{model['name']}  ·  {model['model']}"
                self.solver.addItem(label, key)
                if model["vision"]:
                    self.extractor.addItem(label, key)
        for box, selected in ((self.solver, solver), (self.extractor, extractor)):
            box.setCurrentIndex(max(0, box.findData(selected)))
            box.blockSignals(False)
        self._sync_route()

    def _sync_route(self):
        s = self.say
        model = self.draft.models.get(self.solver.currentData())
        self.edit_model.setEnabled(bool(model))
        self.remove_model.setEnabled(bool(model))
        vision = not model or model["vision"]
        if not vision:
            self.route.setCurrentIndex(1)
        self.route.setEnabled(vision)
        text = self.route.currentData() == "text"
        self.extractor.setEnabled(text)
        if text:
            tip = s("仅题干提取模型接收截图。解题模型接收提取的文字。提取模型必须支持图片。",
                    "Only the vision extractor receives images. Text goes to the solver.")
        else:
            tip = s("截图按顺序发给解题模型。请确认模型支持图片输入。", "Images go directly to the solver in order. It must support vision.")
        self.route_hint.setText(tip)

    def _edit_model(self, key):
        editor = ModelDialog(self, self.draft.models.get(key, {}))
        if editor.exec():
            key = key or str(uuid4())
            self.draft.models[key] = {**editor.profile, "region": self.region.currentData()}
            self._fill_models(key, self.extractor.currentData())

    def _remove_model(self):
        key = self.solver.currentData()
        if key:
            del self.draft.models[key]
            self._fill_models("", self.extractor.currentData())

    def _keys(self):
        d, s = self.draft, self.say
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(14, 14, 14, 14)
        self.tabs.addTab(page, s("快捷键", "Shortcuts"))
        layout.addWidget(hint(s("选中输入框后直接按新组合。Backspace 清空，Esc 退出录入。所有动作都需要不同的键位。",
                                "Click a field and press a combination. Backspace clears and Esc leaves. Use unique shortcuts.")))
        self.groups = QTabWidget()
        layout.addWidget(self.groups, 1)
        self.keys = {}
        for group, title in zip(ACTIONS.values(), (s("通用", "General"), s("截图与处理", "Capture"),
                                                  s("导航", "Navigation"), s("窗口与显示", "Window"))):
            grid = QGridLayout()
            grid.setContentsMargins(14, 18, 14, 18)
            grid.setSpacing(10)
            pane = QWidget()
            pane.setLayout(grid)
            for i, (action, zh, en, _) in enumerate(group):
                field = KeyEdit(d.shortcuts[action])
                field.setAccessibleName(s(zh, en))
                field.textChanged.connect(self._check_keys)
                self.keys[action] = field
                col = 2 * (i // 5)
                grid.addWidget(QLabel(s(zh, en)), i % 5, col)
                if action == "captureScreenshot":
                    self.screenshot_mode = screenshot_mode_picker(d.screenshot_mode)
                    grid.addLayout(row(field, self.screenshot_mode), i % 5, col + 1)
                else:
                    grid.addWidget(field, i % 5, col + 1)
            grid.setRowStretch(5, 1)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setWidget(pane)
            self.groups.addTab(scroll, title)
        self.global_keys = QCheckBox("全局截图、独立解题、继续解题、删图和最小化 / 恢复")
        self.global_keys.setChecked(d.global_keys)
        self.global_extra_keys = QCheckBox("全局翻页、滚动、缩放、透明度、知识库、重新开始和退出")
        self.global_extra_keys.setChecked(d.global_extra_keys)
        self.global_move_keys = QCheckBox("全局移动窗口（仅悬浮条可见时）")
        self.global_move_keys.setChecked(d.global_move_keys)
        for option in (self.global_keys, self.global_extra_keys, self.global_move_keys):
            option.setEnabled(sys.platform == "win32")
            layout.addWidget(option)
        layout.addWidget(hint("全局快捷键会占用浏览器等应用的同名组合键。最小化后只保留截图和恢复。"))
        self.restore = QPushButton(s("恢复全部默认键位", "Reset all shortcuts"))
        self.restore.clicked.connect(self._restore_keys)
        layout.addWidget(self.restore, alignment=Qt.AlignmentFlag.AlignLeft)

    def _restore_keys(self):
        for action, field in self.keys.items():
            field.blockSignals(True)
            field.setText(DEFAULTS[action])
            field.blockSignals(False)
        self._check_keys()

    def _check_keys(self):
        invalid = invalid_keys({k: w.text() for k, w in self.keys.items()})
        for k, w in self.keys.items():
            w.setProperty("invalid", k in invalid)
            w.style().unpolish(w)
            w.style().polish(w)
        self.save_button.setEnabled(not invalid)
        self.notice.setVisible(bool(invalid))
        if invalid:
            self.notice.setText(self.say("键位重复或为空，请修改　", "Duplicate or empty keys: ") +
                                " / ".join(w.accessibleName() for k, w in self.keys.items() if k in invalid))

    def _window(self):
        d, s = self.draft, self.say
        form = form_page(self.tabs, s("窗口与键盘", "Window & keyboard"))
        screens = []
        for index, screen in enumerate(QGuiApplication.screens(), start=1):
            size = screen.size() * screen.devicePixelRatio()
            name = "主显示器" if screen == QGuiApplication.primaryScreen() else f"显示器 {index}"
            screens.append((f"{name}  ·  {size.width()} × {size.height()}", screen.name()))
        self.display = choice(screens, d.display)
        form.addRow("截图显示器", self.display)
        self.theme = choice(((label, name) for name, label in THEMES.items()), d.theme)
        form.addRow(s("主题", "Theme"), self.theme)
        self.width_slider, self.height_slider = QSlider(Qt.Orientation.Horizontal), QSlider(Qt.Orientation.Horizontal)
        for slider, lo, hi, value, label in ((self.width_slider, 7, 16, d.width, s("窗口宽度", "Width")),
                                            (self.height_slider, 5, 14, d.height, s("窗口高度", "Height"))):
            slider.setRange(lo, hi)
            slider.setValue(value // 10)
            percent = QLabel(f"{value}%")
            percent.setMinimumWidth(48)
            slider.valueChanged.connect(lambda v, target=percent: target.setText(f"{v * 10}%"))
            form.addRow(label, row(slider, percent))
        self.width_slider.valueChanged.connect(lambda: setattr(d, "dock_width", 0))
        self.height_slider.valueChanged.connect(lambda: setattr(d, "answer_height", 0))
        reset = QPushButton(s("恢复 100%", "Reset to 100%"))

        def reset_size():
            d.dock_width = d.answer_height = 0
            self.width_slider.setValue(10)
            self.height_slider.setValue(10)

        reset.clicked.connect(reset_size)
        form.addRow("", reset)
        form.addRow("", hint(s("悬浮窗可拖动左右边框和底边调整大小。双击边框或调整对应滑杆可恢复按比例显示。缩放快捷键单独控制答案文字。",
                               "Size respects the display and minimum workspace. Zoom changes answer text.")))
        self.protect = QCheckBox(s("键盘防护（仅 CodeMate 主窗口）", "Protect Ctrl keys in CodeMate only"))
        self.left = QCheckBox(s("左 Ctrl", "Left Ctrl"))
        self.right = QCheckBox(s("右 Ctrl", "Right Ctrl"))
        self.protect.setEnabled(sys.platform == "win32")
        for box, checked in ((self.left, d.left_ctrl), (self.right, d.right_ctrl)):
            box.setChecked(checked)
            box.setEnabled(d.protect_ctrl)
            self.protect.toggled.connect(box.setEnabled)
        self.protect.setChecked(d.protect_ctrl)
        form.addRow("", self.protect)
        form.addRow("", row(self.left, self.right))
        form.addRow("", hint(s("在主窗口内忽略所选 Ctrl 的未绑定组合，包括复制等常用操作。不拦截其他软件的按键。",
                               "Ignore unassigned Ctrl combinations, including Copy, in this workspace only.")))

    def accept(self):
        d = self.draft
        d.provider = self.provider.currentData()
        if d.provider == "codex":
            if not self.codex_model.isEnabled() or not self.codex_model.currentText():
                self.notice.setText("请先检测并选择可用的 Codex 看图模型，或切回自定义 API。")
                self.notice.show()
                return
            d.codex_model = self.codex_model.currentText()
        d.display = self.display.currentData() or ""
        d.theme = self.theme.currentData()
        d.width, d.height = self.width_slider.value() * 10, self.height_slider.value() * 10
        d.region, d.input_mode = self.region.currentData(), self.route.currentData()
        d.solver_id, d.extractor_id = self.solver.currentData(), self.extractor.currentData()
        d.shortcuts = {name: field.text() for name, field in self.keys.items()}
        d.screenshot_mode = self.screenshot_mode.currentData()
        d.global_keys = self.global_keys.isChecked()
        d.global_extra_keys = self.global_extra_keys.isChecked()
        d.global_move_keys = self.global_move_keys.isChecked()
        d.protect_ctrl = self.protect.isChecked()
        d.left_ctrl, d.right_ctrl = self.left.isChecked(), self.right.isChecked()
        try:
            d.form()
            self.parent().save_settings(d)
        except (OSError, ValueError) as exc:
            self.notice.setText(str(exc))
            self.notice.show()
            return
        super().accept()
