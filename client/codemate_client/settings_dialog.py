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
    QTabBar, QTabWidget, QVBoxLayout, QWidget,
)

from .preferences import THEMES, Preferences
from .shortcuts import ACTIONS, DEFAULTS, invalid_keys, keystroke


CODEX, OFFICIAL, THIRD_PARTY = range(3)
SOURCES = ("本机 Codex", "官方 API", "第三方 LLM 服务")
API_PRESETS = {
    OFFICIAL: {
        "deepseek": "DeepSeek 官方",
        "qwen": "通义千问 Qwen · 阿里云百炼",
        "official": "其他官方 API · OpenAI 兼容",
    },
    THIRD_PARTY: {
        "custom": "自定义平台 · OpenAI 兼容",
        "bailian": "阿里云百炼 · 其他厂商模型",
    },
}


def api_preset(profile):
    if "preset" in profile:
        return profile["preset"]
    # Older profiles only recorded the endpoint and model ID.
    host = QUrl(profile.get("base_url", "")).host()
    if host == "api.deepseek.com":
        return "deepseek"
    if host == "api.openai.com":
        return "official"
    if (host in ("dashscope.aliyuncs.com", "dashscope-intl.aliyuncs.com", "dashscope-us.aliyuncs.com")
            or host.endswith((".maas.aliyuncs.com", ".dashscope.aliyuncs.com"))):
        return "qwen" if profile["model"].lower().startswith("qwen") else "bailian"
    return "custom"


def api_source(profile):
    return OFFICIAL if api_preset(profile) in API_PRESETS[OFFICIAL] else THIRD_PARTY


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
        source = parent.provider.currentIndex()
        self.setWindowTitle(("编辑" if model else "添加") + SOURCES[source])
        self.setMinimumWidth(580)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        form = QFormLayout()
        form.setSpacing(10)
        layout.addLayout(form)
        presets = API_PRESETS[source]
        self.preset = choice([(title, key) for key, title in presets.items()],
                             api_preset(model) if model else next(iter(presets)))
        self.url = QLineEdit()
        self.url.setPlaceholderText("https://example.com/v1")
        self.api_hint = hint("")
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.model = QLineEdit()
        self.vision = QCheckBox("模型支持图片理解，可直接读题图")
        self.vision_hint = hint("")
        form.addRow("模型厂商" if source == OFFICIAL else "服务平台", self.preset)
        form.addRow("基础地址", self.url)
        form.addRow("", self.api_hint)
        form.addRow("API Key", self.key)
        form.addRow("模型 ID", self.model)
        form.addRow("图片输入", self.vision)
        form.addRow("", self.vision_hint)
        self.advanced = QPushButton()
        self.advanced.setCheckable(True)
        self.advanced.setAutoDefault(False)
        form.addRow("", self.advanced)
        self.name = QLineEdit()
        self.name.setPlaceholderText("可选，留空使用模型 ID")
        form.addRow("显示名称", self.name)
        self.headers = QPlainTextEdit()
        self.extra = QPlainTextEdit()
        for box, label, example in (
            (self.headers, s("请求头", "Headers"), '{"X-Org": "demo"}'),
            (self.extra, s("额外请求体", "Extra body"), '{"temperature": 0.2}'),
        ):
            box.setFixedHeight(64)
            box.setPlaceholderText(example)
            form.addRow(label + " (JSON)", box)

        def show_advanced(visible):
            self.advanced.setText("收起高级设置" if visible else "高级设置  ·  显示名称、请求头和额外参数")
            for widget in (self.name, self.headers, self.extra):
                form.setRowVisible(widget, visible)
            self.adjustSize()

        self.advanced.toggled.connect(show_advanced)
        self.error = hint("")
        self.error.setObjectName("warning")
        self.error.hide()
        layout.addWidget(self.error)
        cancel = QPushButton(s("取消", "Cancel"))
        apply = QPushButton(s("确定", "Apply"))
        apply.setObjectName("primary")
        apply.setDefault(True)
        cancel.clicked.connect(self.reject)
        apply.clicked.connect(self.accept)
        footer = QHBoxLayout()
        storage = ("密钥和参数在本机加密保存，加密密钥由 macOS 钥匙串保管。"
                   if sys.platform == "darwin" else "密钥和参数由当前 Windows 账户加密保存。")
        footer.addWidget(hint(storage), 1)
        footer.addWidget(cancel)
        footer.addWidget(apply)
        layout.addLayout(footer)
        self.preset.currentIndexChanged.connect(self._apply_preset)
        self.model.textChanged.connect(self._model_changed)
        self.vision.toggled.connect(self._explain_vision)
        self._apply_preset()
        if model:
            if model["name"] != model["model"]:
                self.name.setText(model["name"])
            self.url.setText(model["base_url"])
            self.model.setText(model["model"])
            self.key.setText(model.get("api_key", ""))
            self.vision.setChecked(model["vision"])
            for box, field in ((self.headers, "headers"), (self.extra, "extra_body")):
                if model.get(field):
                    box.setPlainText(json.dumps(model[field], ensure_ascii=False, indent=2))
        else:
            (self.key if self.url.text() else self.url).setFocus()
        self._explain_vision()
        show_advanced(False)

    def _apply_preset(self):
        preset = self.preset.currentData()
        if preset in ("qwen", "bailian"):
            mainland = self.parent().region.currentData() == "cn"
            host = "dashscope" if mainland else "dashscope-intl"
            region = "北京" if mainland else "新加坡"
            url = f"https://{host}.aliyuncs.com/compatible-mode/v1"
            self.recommended = "qwen3-vl-plus" if preset == "qwen" else ""
            self.api_hint.setText(f"默认使用百炼{region}地址。其他地域或专属空间请填 OpenAI 兼容地址，"
                                  "以 /compatible-mode/v1 结尾。")
            self.key.setPlaceholderText("填写与地址同地域的百炼 API Key")
        elif preset == "deepseek":
            url = "https://api.deepseek.com"
            self.recommended = "deepseek-flash"
            self.api_hint.setText("使用 DeepSeek 开放平台的密钥。通过百炼调用 DeepSeek，请选「第三方 LLM 服务」。")
            self.key.setPlaceholderText("填写 DeepSeek 官方 API Key")
        else:
            url = self.recommended = ""
            self.api_hint.setText("填写平台提供的 OpenAI 兼容基础地址。CodeMate 会自动补上 /chat/completions。")
            self.key.setPlaceholderText("填写服务商的 API Key，无需密钥的本机服务可留空")
        self.model.setPlaceholderText("填写百炼控制台中的模型或部署 ID" if preset == "bailian"
                                      else "填写服务商提供的模型 ID")
        self.url.setText(url)
        self.model.setText(self.recommended)
        self.vision.setChecked(bool(self.recommended))
        self.key.clear()
        self.name.clear()
        self.headers.clear()
        self.extra.clear()
        self.error.hide()

    def _model_changed(self, model):
        self.vision.setChecked(bool(self.recommended) and model.strip() == self.recommended)

    def _explain_vision(self):
        if self.vision.isChecked():
            self.vision_hint.setText("截图会直接发给这个模型。更换模型 ID 后，请按服务商说明确认它能看图。")
        else:
            self.vision_hint.setText("如果模型能看图，请勾选。纯文字模型还需要另选一个看图模型，先从截图提取题干。")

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
            if not model:
                raise ValueError("请填写模型 ID。")
            target = QUrl(url, QUrl.ParsingMode.StrictMode)
            local = target.host() in ("127.0.0.1", "localhost", "::1")
            if (not target.isValid() or not target.host() or target.userInfo() or target.hasQuery()
                    or target.hasFragment() or not (target.scheme() == "https"
                    or (target.scheme() == "http" and local))):
                raise ValueError(s("请输入 HTTPS 基础地址，本机可使用 HTTP。", "Use HTTPS or local HTTP."))
            if target.path().rstrip("/").endswith("/chat/completions"):
                raise ValueError("请删掉地址末尾的 /chat/completions，CodeMate 会自动补上。")
            if self.preset.currentData() in ("qwen", "bailian") and target.path().rstrip("/") == "/api/v1":
                raise ValueError("请选择百炼的 OpenAI 兼容地址，将 /api/v1 改为 /compatible-mode/v1。")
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
            if self.headers.toPlainText() or self.extra.toPlainText():
                self.advanced.setChecked(True)
            self.error.setText(str(exc))
            self.error.show()
            return
        self.profile = {"preset": self.preset.currentData(), "name": name or model,
                        "base_url": url.rstrip("/"), "model": model,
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
        if sys.platform == "darwin":
            # The floating parent is usually near the menu bar. Center on its
            # display instead of letting Qt center a tall dialog on the bar.
            bounds = parent.screen().availableGeometry()
            self.resize(min(760, bounds.width() - 32), min(660, bounds.height() - 64))
            self.move(bounds.center() - self.rect().center())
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
        self.provider = QTabBar()
        self.provider.setAccessibleName("解题来源")
        self.provider.setDrawBase(False)
        for title in SOURCES:
            self.provider.addTab(title)
        self._api_scope = (api_source(d.models.get(d.solver_id, {})), d.region)
        self._api_selections = {}
        self.provider.setCurrentIndex(CODEX if d.provider == "codex" else self._api_scope[0])
        form.addRow("解题来源", self.provider)
        self.source_hint = hint("")
        form.addRow("", self.source_hint)
        self.region = choice([(s("中国大陆", "Mainland China"), "cn"),
                              (s("其他地区", "Other regions"), "global")], d.region)
        form.addRow(s("模型地区", "Region"), self.region)
        self.solver = QComboBox()
        self.solver.setPlaceholderText("尚未添加官方 API")
        self.extractor = QComboBox()
        self.route = choice([(s("直接发送图片", "Direct image input"), "image"),
                             (s("先提取题干，再发文字", "Extract text first"), "text")], d.input_mode)
        form.addRow(s("解题模型", "Solver"), self.solver)
        self.add_model = QPushButton()
        self.add_model.setObjectName("primary")
        self.edit_model = QPushButton(s("编辑", "Edit"))
        self.remove_model = QPushButton(s("删除", "Remove"))
        self.add_model.clicked.connect(lambda: self._edit_model(""))
        self.edit_model.clicked.connect(lambda: self._edit_model(self.solver.currentData()))
        self.remove_model.clicked.connect(self._remove_model)
        self.add_model.setEnabled(sys.platform in ("win32", "darwin"))
        form.addRow("", row(self.add_model, self.edit_model, self.remove_model))
        form.addRow(s("图片输入", "Image handling"), self.route)
        form.addRow(s("题干提取模型", "Extractor"), self.extractor)
        self.route_hint = hint("")
        form.addRow("", self.route_hint)
        self.codex_start = form.rowCount()
        self.use_codex = QPushButton("自动配置本机 Codex")
        self.use_codex.setObjectName("primary")
        self.use_codex.setToolTip("读取本机 Codex 的登录状态和模型偏好，自动选择可用的看图模型")
        self.use_codex.clicked.connect(self._use_local_codex)
        self._prefer_local = False
        self.codex_model = QComboBox()
        self.refresh_codex = QPushButton("重新检测")
        self.codex_status = hint("")
        form.addRow("", hint("先用自己的 ChatGPT 账号登录本机 Codex，无需 API Key。题图和追问会发给 OpenAI，使用该账号的 Codex 额度。"))
        form.addRow("看图模型", self.codex_model)
        form.addRow("", row(self.use_codex, self.refresh_codex))
        form.addRow("", self.codex_status)
        form.addRow("", hint("自动配置会优先匹配本机偏好，只列出支持图片的模型。可手动改选，点「保存设置」后生效。切换模型后请用独立解题开始新会话。"))
        self.codex = self.parent()._service.codex
        self.codex.catalog.connect(self._catalog)
        self.refresh_codex.clicked.connect(self._detect_codex)
        self.provider.currentChanged.connect(self._source)
        self._fill_models(d.solver_id, d.extractor_id, route=d.input_mode)
        self._source()
        self.region.currentIndexChanged.connect(self._source)
        self.solver.currentIndexChanged.connect(lambda: self._sync_route(select_solver=True))
        self.route.currentIndexChanged.connect(self._sync_route)
        self.extractor.currentIndexChanged.connect(self._sync_route)

    def _source(self):
        source = self.provider.currentIndex()
        codex = source == CODEX
        for index in range(1, self.model_form.rowCount()):
            self.model_form.setRowVisible(index, (index >= self.codex_start) == codex)
        if codex:
            if not self.codex_model.count():
                self._detect_codex()
            return
        if source == OFFICIAL:
            self.source_hint.setText("使用模型厂商发放的密钥。选择 DeepSeek 或通义千问后，系统会填好基础地址和看图模型 ID。")
            self.add_model.setText("添加官方 API")
        else:
            self.source_hint.setText("通过其他平台调用模型，如用阿里云百炼调用 DeepSeek。请使用平台提供的地址、密钥和模型 ID。")
            self.add_model.setText("添加第三方服务")
        scope = (source, self.region.currentData())
        if scope != self._api_scope:
            self._api_selections[self._api_scope] = (
                self.solver.currentData(), self.extractor.currentData(), self.route.currentData())
            self._api_scope = scope
            solver, extractor, route = self._api_selections.get(scope, (None, "", None))
            self._fill_models(solver, extractor, route=route)
        else:
            self._sync_route()

    def _use_local_codex(self):
        self._prefer_local = True
        self._detect_codex()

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

    def _fill_models(self, solver, extractor, *, route=None):
        source, region = self._api_scope
        for box in (self.solver, self.extractor):
            box.blockSignals(True)
            box.clear()
        self.extractor.addItem("服务端默认", "")
        for key, model in self.draft.models.items():
            if model["region"] != region:
                continue
            label = model["model"]
            if model["name"] != label:
                label = f"{model['name']}  ·  {label}"
            category = api_source(model)
            if category == source:
                capability = "可看图" if model["vision"] else "纯文字"
                self.solver.addItem(f"{label}  ·  {capability}", key)
            if model["vision"]:
                self.extractor.addItem(f"{SOURCES[category]}  ·  {label}", key)
        if source == THIRD_PARTY:
            self.solver.addItem("服务端默认", "")
        for box, selected in ((self.solver, solver), (self.extractor, extractor)):
            box.setCurrentIndex(max(0, box.findData(selected)))
            box.blockSignals(False)
        if route:
            self.route.setCurrentIndex(self.route.findData(route))
        self._sync_route(select_solver=not route)

    def _sync_route(self, *, select_solver=False):
        model = self.draft.models.get(self.solver.currentData())
        self.solver.setEnabled(bool(self.solver.count()))
        self.edit_model.setEnabled(bool(model))
        self.remove_model.setEnabled(bool(model))
        vision = not model or model["vision"]
        if not vision:
            self.route.setCurrentIndex(1)
        elif select_solver:
            self.route.setCurrentIndex(0)
        self.route.setEnabled(vision)
        text = self.route.currentData() == "text"
        active = self.provider.currentIndex() != CODEX and self.solver.count() > 0
        self.model_form.setRowVisible(self.route, active)
        self.model_form.setRowVisible(self.extractor, active and text)
        if not self.solver.count():
            tip = "推荐选择支持图片理解的模型，直接发送题图。"
        elif (text and not self.extractor.currentData()
                and self.parent()._service.capabilities.get("extractor_configured") is False):
            tip = "服务端未配置题干提取模型。请在上方选择一个能看图的提取模型，或直接使用看图模型解题。"
        elif text:
            tip = "请选择能看图的模型提取题干。只有提取模型会收到截图，解题模型只接收文字。"
        elif model:
            tip = "截图将按顺序直接发给解题模型，无需另配题干提取模型。"
        else:
            tip = "「服务端默认」沿用本机服务的模型配置。使用自己的平台密钥时，请添加支持图片理解的模型。"
        self.route_hint.setText(tip)

    def _edit_model(self, key):
        editor = ModelDialog(self, self.draft.models.get(key, {}))
        if editor.exec():
            keep_route = bool(key) and self.draft.models[key]["vision"] == editor.profile["vision"]
            key = key or str(uuid4())
            self.draft.models[key] = {**editor.profile, "region": self.region.currentData()}
            self._fill_models(key, self.extractor.currentData(), route=self.route.currentData() if keep_route else None)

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
        self.global_extra_keys = QCheckBox("全局翻页、滚动、缩放、透明度、重新开始和退出")
        self.global_extra_keys.setChecked(d.global_extra_keys)
        self.global_move_keys = QCheckBox("全局移动窗口（仅悬浮条可见时）")
        self.global_move_keys.setChecked(d.global_move_keys)
        for option in (self.global_keys, self.global_extra_keys, self.global_move_keys):
            option.setEnabled(sys.platform in ("win32", "darwin"))
            layout.addWidget(option)
        layout.addWidget(hint("全局快捷键会占用浏览器等应用的同名组合键。最小化后只保留截图和恢复。"))
        if sys.platform == "darwin":
            layout.addWidget(hint("Ctrl 是 Control (⌃)，Cmd 是 Command (⌘)，Alt 是 Option (⌥)。"
                                  "若与系统快捷键冲突，请更换组合。"))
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
        if sys.platform == "darwin":
            form.addRow("", hint("截图需要屏幕录制权限。也可以按 ⇧⌃⌘4 将选区复制到剪贴板，然后回到悬浮窗按 ⌘V 粘贴题图。"))
            return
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
        d.provider = "codex" if self.provider.currentIndex() == CODEX else "api"
        if d.provider == "codex":
            if not self.codex_model.isEnabled() or not self.codex_model.currentText():
                self.tabs.setCurrentIndex(0)
                self.use_codex.setFocus()
                return
            d.codex_model = self.codex_model.currentText()
        elif self.solver.currentIndex() < 0:
            self.tabs.setCurrentIndex(0)
            self.route_hint.setText("请先添加官方 API，或选择其他解题来源。")
            self.add_model.setFocus()
            return
        d.display = self.display.currentData() or ""
        d.theme = self.theme.currentData()
        d.width, d.height = self.width_slider.value() * 10, self.height_slider.value() * 10
        d.region, d.input_mode = self.region.currentData(), self.route.currentData()
        d.solver_id, d.extractor_id = self.solver.currentData() or "", self.extractor.currentData()
        d.shortcuts = {name: field.text() for name, field in self.keys.items()}
        d.screenshot_mode = self.screenshot_mode.currentData()
        d.global_keys = self.global_keys.isChecked()
        d.global_extra_keys = self.global_extra_keys.isChecked()
        d.global_move_keys = self.global_move_keys.isChecked()
        if sys.platform != "darwin":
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
