from pathlib import Path

from PySide6.QtCore import QEvent, QSize, QTimer, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QLineEdit, QMainWindow, QPlainTextEdit, QPushButton, QSplitter, QStackedWidget, QVBoxLayout, QWidget,
)

from .answer import AnswerView
from .capture import MAX_SCREENSHOTS, ScreenCapture, set_capture_exclusion, supports_capture_exclusion
from .controls import ActionButton, Brand, app_icon, divider, icon
from .floating import FloatingPane, ThemePicker
from .preferences import LANGUAGES, Preferences, protect, save_bytes, settings_file, unprotect
from .settings_dialog import SettingsDialog, screenshot_mode_picker
from .shortcuts import GlobalKeys, keystroke, protected_ctrl
from .transport import SolveClient
from .tray import ScreenshotTray


class MainWindow(QMainWindow):
    def __init__(self, service: SolveClient, settings_path: Path | None = None) -> None:
        super().__init__()
        self._service = service
        self._solving = False
        self._capturing = False
        self._last_id = ""
        self._transcript = ""
        self._reviewing = False
        self._font_size = 15
        self._floating = False
        self._folded = False
        self._reflow = QTimer(self)
        self._reflow.setSingleShot(True)
        self._reflow.timeout.connect(self._fit_dock)
        self._global = GlobalKeys()
        self._key_retry = QTimer(self)
        self._key_retry.setInterval(3000)
        self._key_retry.timeout.connect(self._retry_global_keys)
        self._path = settings_path or settings_file()
        self._session_path = self._path.with_suffix(".session")
        self._load_error = ""
        try:
            self.prefs = Preferences.load(self._path)
        except (ValueError, OSError, TypeError) as exc:
            self.prefs = Preferences()
            self._load_error = f"设置读取失败，已使用默认值。原文件未覆盖。{exc}"
        self.setMinimumWidth(790)
        self.setWindowIcon(app_icon())
        self.tray = ScreenshotTray()
        self.full_button = ActionButton("full")
        self.area_button = ActionButton("area")
        self.solve_button = ActionButton("solve")
        self.continue_button = ActionButton("follow")
        self.reset_button = QPushButton()
        self.settings_button = QPushButton()
        self.knowledge_button = QPushButton()
        self.count_label = QLabel()
        self.count_label.setObjectName("countLabel")
        self.capture_notice = QLabel()
        self.capture_notice.setObjectName("captureNotice")
        self.capture_notice.setWordWrap(True)
        self.capture_notice.hide()
        self.health_label = QLabel()
        self.health_label.setObjectName("connectionState")
        self.answer_status = QLabel()
        self.answer_status.setObjectName("answerStatus")
        self.answer_notice = QLabel()
        self.answer_notice.setObjectName("answerNotice")
        self.answer_notice.setWordWrap(True)
        self.answer_notice.hide()
        self.answer = AnswerView()
        self._make_workspace()
        self.answer.rendered.connect(self._answer_rendered)
        self.answer.document().documentLayout().documentSizeChanged.connect(self._schedule_fit)
        self.capture = ScreenCapture(self)
        self.full_button.clicked.connect(lambda: self._start_capture(region=False))
        self.area_button.clicked.connect(lambda: self._start_capture(region=True))
        self.solve_button.clicked.connect(lambda: self._submit(False))
        self.continue_button.clicked.connect(lambda: self._submit(True))
        self.followup_input.returnPressed.connect(self.continue_button.click)
        self.reset_button.clicked.connect(self._reset)
        self.settings_button.clicked.connect(self.open_settings)
        self.knowledge_button.clicked.connect(self._toggle_notes)
        self.tray.changed.connect(self._update_controls)
        self.capture.image_ready.connect(self._queue_capture)
        self.capture.failed.connect(self._show_capture_notice)
        self.capture.active_changed.connect(self._set_capturing)
        self._service.received.connect(self._apply_event)
        self._service.busy_changed.connect(self._set_solving)
        self._service.health_changed.connect(self._show_health)
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.timeout.connect(self._save_home_preferences)
        self.theme_picker.chosen.connect(self._change_theme)
        self.screenshot_mode.currentIndexChanged.connect(self._change_screenshot_mode)
        self.language_picker.currentTextChanged.connect(self._change_language)
        self.instructions.textChanged.connect(self._edit_instructions)
        app = QApplication.instance()
        app.screenAdded.connect(self._refresh_screens)
        app.screenRemoved.connect(self._refresh_screens)
        app.primaryScreenChanged.connect(self._refresh_screens)
        self._apply_preferences()
        if self._load_error:
            self._show_capture_notice(self._load_error)
        elif self._session_path.exists():
            self._restore_session()
        app.installEventFilter(self)
        if self.prefs.provider == "api":
            self._service.check_health()

    def _make_workspace(self):
        host = QWidget()
        views = QVBoxLayout(host)
        views.setContentsMargins(0, 0, 0, 0)
        self.home = workspace = QWidget()
        workspace.setObjectName("workspace")
        root = QVBoxLayout(workspace)
        root.setContentsMargins(22, 17, 22, 14)
        root.setSpacing(14)
        header = QHBoxLayout()
        header.setSpacing(10)
        self.purpose = QLabel()
        self.purpose.setObjectName("caption")
        header.addWidget(Brand())
        header.addWidget(divider(vertical=True))
        header.addWidget(self.purpose)
        header.addStretch()
        header.addWidget(self.health_label)
        header.addWidget(self.knowledge_button)
        self.float_button = QPushButton("悬浮窗")
        self.float_button.clicked.connect(lambda: self.set_floating(True))
        header.addWidget(self.float_button)
        header.addWidget(self.settings_button)
        root.addLayout(header)
        panels = QSplitter(Qt.Orientation.Horizontal)
        panels.setChildrenCollapsible(False)
        panels.setHandleWidth(14)
        self.capture_panel = self._make_capture_panel()
        panels.addWidget(self.capture_panel)
        right = QWidget()
        self.column = column = QVBoxLayout(right)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(14)
        self.options_panel = self._make_solve_options()
        self.answer_panel = self._make_answer_panel()
        column.addWidget(self.options_panel)
        column.addWidget(self.answer_panel, 1)
        panels.addWidget(right)
        panels.setStretchFactor(0, 0)
        panels.setStretchFactor(1, 1)
        panels.setSizes([378, 698])
        root.addWidget(panels, 1)
        self.common_shortcuts = QLabel()
        self.common_shortcuts.setObjectName("hint")
        self.common_shortcuts.setWordWrap(True)
        root.addWidget(self.common_shortcuts)
        views.addWidget(workspace)
        self.dock = FloatingPane(self)
        views.addWidget(self.dock)
        self.dock.hide()
        self.setCentralWidget(host)

    def _make_capture_panel(self):
        panel = QFrame()
        panel.setObjectName("panel")
        panel.setMinimumWidth(332)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(17, 16, 17, 16)
        layout.setSpacing(12)
        self.capture_header = header = QHBoxLayout()
        self.shot_title = QLabel()
        self.shot_title.setObjectName("panelHeading")
        header.addWidget(self.shot_title)
        header.addStretch()
        header.addWidget(self.count_label)
        layout.addLayout(header)
        self.capture_buttons = capture_buttons = QHBoxLayout()
        for button in (self.full_button, self.area_button):
            button.setProperty("capture", True)
            capture_buttons.addWidget(button, 1)
        layout.addLayout(capture_buttons)
        layout.addWidget(self.tray, 1)
        layout.addWidget(self.capture_notice)
        self.solve_buttons = solve_buttons = QHBoxLayout()
        for button in (self.solve_button, self.continue_button):
            button.setProperty("solve", True)
            solve_buttons.addWidget(button, 1)
        layout.addLayout(solve_buttons)
        return panel

    def _make_solve_options(self):
        panel = QFrame()
        panel.setObjectName("panel")
        form = QGridLayout(panel)
        form.setContentsMargins(18, 14, 18, 16)
        form.setHorizontalSpacing(11)
        form.setVerticalSpacing(7)
        self.screenshot_mode = screenshot_mode_picker(self.prefs.screenshot_mode)
        self.theme_picker = ThemePicker()
        self.privacy_toggle = QCheckBox("隐形模式")
        self.privacy_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.privacy_toggle.setEnabled(supports_capture_exclusion())
        if self.privacy_toggle.isEnabled():
            self.privacy_toggle.setToolTip("本机仍可见，支持此功能的共享和录屏会排除 CodeMate。请先预览确认。")
        else:
            self.privacy_toggle.setToolTip("隐形模式需要 Windows 10 2004 或更高版本。")
            self.prefs.exclude_from_capture = False
        self.privacy_toggle.setChecked(self.prefs.exclude_from_capture)
        self.privacy_toggle.toggled.connect(self._change_privacy)
        self.language_picker = QComboBox()
        self.language_picker.addItems(LANGUAGES)
        self.language_picker.setCurrentText(self.prefs.language)
        self.language_picker.setAccessibleName("编程语言")
        for col, (label, widget) in enumerate((("快捷键截图模式", self.screenshot_mode),
                                               ("编程语言", self.language_picker), ("外观", self.theme_picker),
                                               ("共享与录屏", self.privacy_toggle))):
            title = QLabel(label)
            title.setObjectName("fieldTitle")
            title.setBuddy(widget)
            form.addWidget(title, 0, col)
            form.addWidget(widget, 1, col)
        form.setColumnStretch(0, 1)
        form.setColumnStretch(1, 1)
        form.setRowMinimumHeight(2, 1)
        self.model_label = QLabel()
        self.model_label.setObjectName("hint")
        self.model_label.setWordWrap(True)
        self.model_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        extra = QHBoxLayout()
        extra_title = QLabel("解题额外要求")
        extra_title.setObjectName("fieldTitle")
        extra.addWidget(extra_title)
        extra.addWidget(self.model_label, 1)
        form.addLayout(extra, 3, 0, 1, 4)
        self.instructions = QPlainTextEdit(self.prefs.instructions)
        extra_title.setBuddy(self.instructions)
        self.instructions.setPlaceholderText("例如，先说明思路，再给出代码和复杂度。")
        self.instructions.setFixedHeight(56)
        self.instructions.setTabChangesFocus(True)
        form.addWidget(self.instructions, 4, 0, 1, 4)
        self.save_notice = QLabel()
        self.save_notice.setObjectName("warning")
        self.save_notice.setWordWrap(True)
        self.save_notice.hide()
        form.addWidget(self.save_notice, 5, 0, 1, 4)
        return panel

    def _make_answer_panel(self):
        panel = QFrame()
        panel.setObjectName("panel")
        panel.setMinimumWidth(364)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(18, 12, 18, 14)
        layout.setSpacing(10)
        header = QHBoxLayout()
        header.setSpacing(6)
        self.answer_title = QLabel()
        self.answer_title.setObjectName("panelHeading")
        self.answer_status.setWordWrap(True)
        header.addWidget(self.answer_title)
        header.addSpacing(4)
        header.addWidget(self.answer_status, 1)
        self.page_up = QPushButton()
        self.page_down = QPushButton()
        self.copy_code = QPushButton("复制代码")
        self.copy_code.setObjectName("copyCode")
        self.reset_button.setObjectName("resetAnswer")
        self.copy_code.clicked.connect(self._copy_code)
        self.copy_code.hide()
        self.page_up.clicked.connect(lambda: self._perform("paginationPrevious"))
        self.page_down.clicked.connect(lambda: self._perform("paginationNext"))
        for button in (self.page_up, self.page_down):
            button.setObjectName("pageButton")
            button.setFixedSize(28, 30)
            header.addWidget(button)
        header.addWidget(self.copy_code)
        header.addWidget(self.reset_button)
        layout.addLayout(header)
        self.context_label = QLabel()
        self.context_label.setObjectName("hint")
        self.context_label.setWordWrap(True)
        self.context_label.hide()
        layout.addWidget(self.context_label)
        layout.addWidget(divider())
        self.stack = QStackedWidget()
        self.stack.addWidget(self.answer)
        reference = QWidget()
        refs = QVBoxLayout(reference)
        refs.setContentsMargins(0, 0, 0, 0)
        self.notes_tip = QLabel()
        self.notes_tip.setObjectName("hint")
        self.notes_tip.setWordWrap(True)
        refs.addWidget(self.notes_tip)
        self.notes = QPlainTextEdit()
        refs.addWidget(self.notes, 1)
        self.attach_notes = QCheckBox()
        self.attach_notes.toggled.connect(self._reference_label)
        refs.addWidget(self.attach_notes)
        buttons = QHBoxLayout()
        self.import_button = QPushButton()
        self.import_button.clicked.connect(self._import_notes)
        self.save_notes = QPushButton()
        self.save_notes.clicked.connect(self._save_notes)
        buttons.addWidget(self.import_button)
        buttons.addWidget(self.save_notes)
        refs.addLayout(buttons)
        self.stack.addWidget(reference)
        layout.addWidget(self.stack, 1)
        layout.addWidget(self.answer_notice)
        self.compact_retry = QCheckBox("本次追问精简早期回答，保留题图、所有提问、最新代码和上次解答")
        self.compact_retry.hide()
        layout.addWidget(self.compact_retry)
        self.followup_input = QLineEdit()
        self.followup_input.setMaxLength(2000)
        layout.addWidget(self.followup_input)
        return panel

    def set_floating(self, enabled):
        """Move the same controls, queue and answer between the two layouts."""
        if self._floating == enabled or self._capturing:
            return
        was_visible = self.isVisible()
        show_notice = not self.capture_notice.isHidden()
        self._global.clear()
        self._floating = enabled
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, enabled)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, enabled)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, enabled)
        self.setMinimumSize(0, 0)
        self.setMaximumSize(16777215, 16777215)
        self.tray.set_compact(enabled)
        if enabled:
            self.home.hide()
            self.stack.setFixedHeight(94)
            self.dock.strip.addWidget(self.count_label, alignment=Qt.AlignmentFlag.AlignVCenter)
            self.dock.strip.addWidget(self.tray, 1)
            for button in (self.full_button, self.area_button, self.solve_button, self.continue_button):
                self.dock.actions.addWidget(button, 1)
            self.dock.content.addWidget(self.capture_notice)
            self.dock.content.addWidget(self.options_panel)
            self.dock.content.addWidget(self.answer_panel)
            self.dock.show()
        else:
            self.dock.hide()
            self.setMinimumWidth(790)
            self.stack.setMinimumHeight(0)
            self.stack.setMaximumHeight(16777215)
            self.capture_header.addWidget(self.count_label)
            self.capture_buttons.addWidget(self.full_button, 1)
            self.capture_buttons.addWidget(self.area_button, 1)
            self.solve_buttons.addWidget(self.solve_button, 1)
            self.solve_buttons.addWidget(self.continue_button, 1)
            self.capture_panel.layout().insertWidget(2, self.tray, 1)
            self.capture_panel.layout().insertWidget(3, self.capture_notice)
            self.column.addWidget(self.options_panel)
            self.column.addWidget(self.answer_panel, 1)
            self.options_panel.show()
            self.answer_panel.show()
            self.home.show()
        self.capture_notice.setVisible(show_notice)
        self._update_controls()
        self._fit_screen()
        if was_visible:
            self.show()

    def show_options(self):
        if self._floating:
            if self._folded:
                self._folded = False
                self.dock.options.setChecked(True)
            self._refresh_dock()

    def toggle_fold(self):
        self._folded = not self._folded
        self._refresh_dock()

    def _schedule_fit(self):
        if self._floating and not self._reflow.isActive():
            self._reflow.start(0)

    def _set_dock_width(self, width, bounds):
        width = min(bounds.width(), max(716, width))
        self.setFixedWidth(width)
        self.dock.brand.name.setVisible(width >= 780)

    def resize_dock(self, edges, frame, height, delta):
        bounds = self.screen().availableGeometry()
        if edges & Qt.Edge.BottomEdge and delta.y():
            room = height + bounds.bottom() - frame.bottom()
            self.prefs.answer_height = max(94, min(height + delta.y(), room))
        if edges & (Qt.Edge.LeftEdge | Qt.Edge.RightEdge) and delta.x():
            left = bool(edges & Qt.Edge.LeftEdge)
            room = frame.right() - bounds.left() + 1 if left else bounds.right() - frame.left() + 1
            width = frame.width() + (-delta.x() if left else delta.x())
            self._set_dock_width(min(width, room), bounds)
            self.prefs.dock_width = self.width()
            if left:
                self.move(frame.right() + 1 - self.width(), frame.top())
        self._fit_dock()

    def reset_dock_size(self, edges):
        if edges & Qt.Edge.BottomEdge:
            self.prefs.answer_height = 0
        if edges & (Qt.Edge.LeftEdge | Qt.Edge.RightEdge):
            self.prefs.dock_width = 0
            bounds = self.screen().availableGeometry()
            right = self.geometry().right()
            self._set_dock_width(round(800 * self.prefs.width / 100), bounds)
            x = right + 1 - self.width() if edges & Qt.Edge.LeftEdge else self.x()
            self.move(max(bounds.left(), min(x, bounds.right() + 1 - self.width())), self.y())
        self._fit_dock()
        self._save_home_preferences()

    def _fit_dock(self):
        if not self._floating:
            return
        bounds = self.screen().availableGeometry()
        self.dock.content.activate()
        self.dock.column.activate()
        height = self.dock.sizeHint().height()
        if not self._folded and not self.answer_panel.isHidden():
            desired = self.prefs.answer_height
            if not desired:
                content = 230 if self.stack.currentIndex() else int(self.answer.document().size().height()) + 8
                desired = min(content, round(440 * self.prefs.height / 100))
            # Leave room for whichever toolbar, screenshots, settings and footer are visible.
            overhead = height - self.stack.minimumHeight()
            self.stack.setFixedHeight(max(94, min(desired, bounds.height() - overhead)))
            height = overhead + self.stack.minimumHeight()
        self.setFixedHeight(height)
        if self.geometry().bottom() > bounds.bottom():
            self.move(self.x(), max(bounds.top(), bounds.bottom() + 1 - self.height()))

    def _refresh_dock(self):
        if not self._floating:
            return
        self.dock.film.setVisible(bool(self.tray.count))
        self.options_panel.setVisible(self.dock.options.isChecked() or not self.save_notice.isHidden())
        self.answer_panel.setVisible(bool(self._solving or self._last_id or self.answer.source
                                          or self.stack.currentIndex() or not self.answer_notice.isHidden()))
        self.dock.settings.setEnabled(self.settings_button.isEnabled())
        self.dock.reset.setEnabled(self.reset_button.isEnabled())
        self.dock.notes.setText(self.knowledge_button.text())
        has_content = not self.dock.film.isHidden() or not self.answer_panel.isHidden() or not self.capture_notice.isHidden()
        self.dock.summary.setVisible(has_content)
        if not has_content:
            self._folded = False
        if self.stack.currentIndex():
            status = "知识库"
        elif self._solving:
            status = "生成中"
        elif not self.answer_notice.isHidden() or not self.capture_notice.isHidden():
            status = "请查看"
        elif self._reviewing:
            status = "已解答"
        else:
            status = self.count_label.text() if self._folded else "待解题"
        self.dock.summary.setText(status)
        self.dock.set_expanded(not self._folded and not self.dock.content.isEmpty())
        self._schedule_fit()

    def _answer_rendered(self):
        self.copy_code.setVisible(bool(self.answer.code) and not self._solving and not self.stack.currentIndex())
        self._schedule_fit()

    def _copy_code(self):
        QApplication.clipboard().setText(self.answer.code)
        self.copy_code.setText("已复制")
        QTimer.singleShot(1400, self, lambda: self.copy_code.setText("复制代码"))

    def _toggle_notes(self):
        self._folded = False
        if not self.stack.currentIndex() and not self.notes.document().isModified():
            path = self._path.with_name("notes.txt")
            if path.exists():
                try:
                    self.notes.setPlainText(path.read_text(encoding="utf-8"))
                except (OSError, ValueError) as exc:
                    self._answer_error(str(exc))
        self.stack.setCurrentIndex(1 - self.stack.currentIndex())
        self._reference_label()

    def _reference_label(self):
        s = self.prefs.say
        show_notes = self.stack.currentIndex() == 1
        name = s("知识库", "References")
        title = s("上题解答", "Previous answer") if self._pending_batch() else s("解答", "Answer")
        self.answer_title.setText(name if show_notes else title)
        self.followup_input.setVisible(bool(self._last_id) and not show_notes)
        self.knowledge_button.setText(s("返回解答", "Back to answer") if show_notes else
                                      name + (s(" · 已附加", " · On") if self.attach_notes.isChecked() else ""))
        self._answer_rendered()
        self._refresh_dock()

    def _import_notes(self):
        options = QFileDialog.Option.DontUseNativeDialog if self.prefs.exclude_from_capture else QFileDialog.Option(0)
        path, _ = QFileDialog.getOpenFileName(self, self.import_button.text(), "", "Text (*.txt *.md)", options=options)
        if path:
            try:
                self.notes.appendPlainText(Path(path).read_text(encoding="utf-8-sig"))
            except (OSError, ValueError) as exc:
                self._answer_error(str(exc))

    def _save_notes(self):
        try:
            self._path.parent.mkdir(exist_ok=True, parents=True)
            self._path.with_name("notes.txt").write_text(self.notes.toPlainText(), encoding="utf-8")
        except OSError as exc:
            self._answer_error(str(exc))
            return
        self.notes.document().setModified(False)
        self.stack.setCurrentIndex(0)
        self._reference_label()

    def _apply_preferences(self, previous=None):
        p = self.prefs
        s, keys = p.say, p.shortcuts
        self._bindings = {v: k for k, v in keys.items()}
        self.capture.english = p.ui_language == "en"
        self.tray.set_language(self.capture.english)
        self.setWindowTitle(s("CodeMate · 笔试截图解题", "CodeMate · Screenshot solver"))
        self.purpose.setText(s("笔试截图解题", "Screenshot solver"))
        self.settings_button.setText(s("设置", "Settings"))
        self.shot_title.setText(s("题图", "Images"))
        self.followup_input.setAccessibleName(s("追问要求", "Follow-up request"))
        self.reset_button.setText(s("重新开始", "Start over"))
        self.page_up.setToolTip("上一页  " + keys["paginationPrevious"])
        self.page_down.setToolTip("下一页  " + keys["paginationNext"])
        self.page_up.setAccessibleName("上一页")
        self.page_down.setAccessibleName("下一页")
        self._ready_placeholder = s("点击独立解题后，答案将在这里逐段显示", "Start solving to see the answer appear here.")
        self.answer.setPlaceholderText(self._ready_placeholder)
        self.answer.setAccessibleName(s("模型解答", "Solution"))
        self.answer_status.setText(s("解题完成 · 已保存", "Saved") if self._last_id else s("等待解题", "Ready"))
        self.health_label.setText(s("连接服务中", "Connecting"))
        self.notes_tip.setText(s("勾选后将笔记加入本轮，合计最多 2000 字。取消勾选不会撤回历史轮次的资料，清空上下文请重新开始。",
                                 "Local reference notes. Send only when checked, within the combined 2,000 character limit."))
        self.import_button.setText(s("导入 TXT / MD", "Import TXT / MD"))
        self.save_notes.setText(s("保存到本机", "Save locally"))
        self.attach_notes.setText(s("本次会话解题时附加这些资料", "Include these notes in this session"))
        self._reference_label()
        for button, action in ((self.knowledge_button, "toggleKnowledgePanel"), (self.reset_button, "resetView")):
            button.setToolTip(keys[action])
        self.screenshot_mode.setCurrentIndex(self.screenshot_mode.findData(p.screenshot_mode))
        self._update_capture_labels()
        self.solve_button.setText(f"独立解题\n{keys['processScreenshots']}")
        self.continue_button.setText(f"继续解题\n{keys['continueScreenshots']}")
        self.solve_button.setToolTip("只使用当前题图，独立生成解答")
        self.continue_button.setToolTip("带上本题的问答和新增截图，继续解题")
        moves = " / ".join(keys["moveWindow" + direction] for direction in ("Left", "Right", "Up", "Down"))
        self.common_shortcuts.setText(
            f"常用快捷键      最小化  {keys['toggleVisibility']}      重新开始  {keys['resetView']}"
            f"      退出  {keys['quitApp']}      移动窗口  {moves}")
        model = p.models.get(p.solver_id, {}).get("name", s("服务端默认", "Server default"))
        route = s("直接看图", "Image") if p.input_mode == "image" else s("先提取题干", "Extract text")
        if p.provider == "codex":
            self.model_label.setText(f"本机 Codex  ·  {p.codex_model}")
            self._show_health("", "")
        else:
            self.model_label.setText(f"{model}  ·  {route}")
        self._refresh_screens()
        self._apply_theme()
        if previous is None or (p.width, p.height, p.display, p.dock_width) != (
                previous.width, previous.height, previous.display, previous.dock_width):
            self._fit_screen()

    def _fit_screen(self):
        if self._capture_screen is None:
            return
        target = self._capture_screen.availableGeometry()
        if self._floating:
            self._set_dock_width(self.prefs.dock_width or round(800 * self.prefs.width / 100), target)
            width = self.width()
            self.move(target.right() - width - min(32, target.width() - width) + 1, target.top() + 42)
            self._schedule_fit()
            return
        self.resize(min(target.width(), int(1140 * self.prefs.width / 100)),
                    min(target.height(), int(740 * self.prefs.height / 100)))
        self.move(target.center() - self.rect().center())

    def _change_theme(self, theme):
        if theme != self.prefs.theme:
            self.prefs.theme = theme
            self._apply_theme()
            self._save_home_preferences()

    def _change_privacy(self, enabled):
        if enabled == self.prefs.exclude_from_capture:  # Restoring a failed change.
            return
        if not self._apply_privacy(self, enabled):
            self.privacy_toggle.setChecked(self.prefs.exclude_from_capture)
            return
        self.prefs.exclude_from_capture = enabled
        self.dock.tint_icons(self.answer.colors.dark, enabled)
        self._save_home_preferences()

    def _apply_privacy(self, window, enabled):
        try:
            set_capture_exclusion(window, enabled)
        except OSError as exc:
            state = "开启" if enabled else "关闭"
            self._show_capture_notice(f"此窗口无法{state}隐形模式，请检查共享预览。{exc}")
            return False
        window.setProperty("excludedFromCapture", enabled)
        return True

    def _apply_theme(self):
        folder = Path(__file__).parent
        theme = self.prefs.theme
        dark = theme in ("dark", "transparent-white")
        style = (folder / "theme.qss").read_text(encoding="utf-8")
        if dark:
            style += (folder / "dark.qss").read_text(encoding="utf-8")
        self.dock.setProperty("theme", theme)
        self.setStyleSheet(style.replace("chevron.svg", (folder / "chevron.svg").as_posix()))
        transparent = theme.startswith("transparent")
        self.dock.setStyleSheet((folder / "transparent.qss").read_text(encoding="utf-8") if transparent else "")
        self.theme_picker.select(theme, dark)
        self.dock.tint_icons(dark, self.prefs.exclude_from_capture)
        ink = "#ededed" if dark else "#383838"
        for button, path in (
            (self.page_up, "m15 6-6 6 6 6"), (self.page_down, "m9 6 6 6-6 6"),
            (self.reset_button, "M3 4v6h6M4 10a8.5 8.5 0 1 1 1.5 8"),
            (self.copy_code, "M9 9h12v12H9zM5 15H3V3h12v2"),
            (self.knowledge_button, "M12 6q-4-3-10-1v14q6-2 10 1 4-3 10-1V5q-6-2-10 1v14"),
            (self.float_button, "M21 10V4H3v15h6M12 12h9v8h-9z"),
            (self.settings_button, "M3 7h3m4 0h11M3 17h11m4 0h3M6 4v6h4V4zM14 14v6h4v-6z"),
            (self.tray.preview_button, "M2 12q10-16 20 0-10 16-20 0ZM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0"),
            (self.tray.delete_button, "M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7"),
        ):
            button.setIcon(icon(path, ink))
            button.setIconSize(QSize(16, 16))
            button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.answer.colors.dark = dark
        self.answer.setStyleSheet(f"font-size: {self._font_size}px;")
        if self.answer.source:
            self.answer.render()
        self._refresh_dock()

    def _zoom(self, step):
        self._font_size = max(10, min(36, self._font_size + step)) if step else 15
        self.answer.setStyleSheet(f"font-size: {self._font_size}px;")
        if self.answer.source:
            self.answer.render()
        self._schedule_fit()

    def _refresh_screens(self):
        self._capture_screen = next(
            (screen for screen in QGuiApplication.screens() if screen.name() == self.prefs.display),
            QGuiApplication.primaryScreen(),
        )
        self._update_controls()

    def _update_capture_labels(self):
        key = self.prefs.shortcuts["captureScreenshot"]
        area = self.prefs.screenshot_mode == "area"
        self.full_button.setText("全屏截图" if area else f"全屏截图\n{key}")
        self.area_button.setText(f"局部截图\n{key}" if area else "局部截图")
        for button, active in ((self.full_button, not area), (self.area_button, area)):
            button.setProperty("activeMode", active)
            button.style().unpolish(button)
            button.style().polish(button)

    def _change_screenshot_mode(self):
        mode = self.screenshot_mode.currentData()
        if mode != self.prefs.screenshot_mode:
            self.prefs.screenshot_mode = mode
            self._update_capture_labels()
            self._save_home_preferences()

    def _change_language(self, language):
        self.prefs.language = language
        self._save_home_preferences()

    def _edit_instructions(self):
        self.prefs.instructions = self.instructions.toPlainText().strip()
        self._save_timer.start(450)

    def _save_home_preferences(self):
        self._save_timer.stop()
        if not self._load_error:
            try:
                self.prefs.form()
                self.prefs.save(self._path)
            except (ValueError, OSError) as exc:
                self.save_notice.setText(f"首页设置未保存，{exc}")
                self.save_notice.show()
            else:
                self.save_notice.hide()
            self._refresh_dock()

    def open_settings(self):
        self._key_retry.stop()
        self._global.clear()
        dialog = SettingsDialog(self, self.prefs)
        if not dialog.exec():
            self._restore_global_keys()
        dialog.deleteLater()

    def showEvent(self, event):
        super().showEvent(event)
        if not self._capturing:
            self._restore_global_keys()

    def hideEvent(self, event):
        if not self._capturing:
            self._global.clear(keep_minimized=True)
            self._update_key_hint(self.prefs)
        super().hideEvent(event)

    def _retry_global_keys(self):
        try:
            self._global.retry(self.prefs.shortcuts)
        except ValueError as exc:
            self._show_capture_notice(f"全局快捷键 {exc} 不可用，请在设置中更换。")
        self._update_key_hint(self.prefs)

    def _update_key_hint(self, prefs):
        pending = "、".join(prefs.shortcuts[action] for action in self._global.pending.values())
        if pending:
            self._key_retry.start()
        else:
            self._key_retry.stop()
        hint = f"全局快捷键 {pending} 已被占用，释放后会自动生效。" if pending else ""
        self.dock.brand.name.setText("CodeMate •" if pending else "CodeMate")
        self.dock.brand.setToolTip(hint or "按住拖动悬浮窗")
        self.common_shortcuts.setToolTip(hint)

    def _restore_global_keys(self):
        try:
            self._global.register(self, self.prefs, floating=self._floating)
        except ValueError as exc:
            self._show_capture_notice(f"全局快捷键 {exc} 不可用，仅在 CodeMate 内生效。")
        self._update_key_hint(self.prefs)

    def save_settings(self, draft):
        try:
            self._global.register(self, draft, floating=self._floating)
        except ValueError as exc:
            self._global.clear()
            raise ValueError(f"无法注册全局快捷键 {exc}，请改键或关闭对应的全局选项。") from exc
        try:
            draft.save(self._path)
        except (OSError, ValueError):
            self._global.clear()
            raise
        previous, self.prefs = self.prefs, draft
        self._update_key_hint(draft)
        self._save_timer.stop()
        self._load_error = ""
        self.save_notice.hide()
        self.capture_notice.hide()
        changed = previous.context_key() != draft.context_key()
        if changed and self._last_id:
            self._discard_session()
            self._last_id = ""
            self._transcript = ""
            self.followup_input.clear()
            self._show_capture_notice("已切换解题来源或模型。请用独立解题开始新会话。")
            self._update_controls()
        self._apply_preferences(previous)
        if draft.provider == "api":
            self._service.codex.close()
            self._service.check_health()

    def _pending_batch(self):
        return bool(self._last_id and not self._reviewing and self.tray.count)

    def _update_controls(self):
        s = self.prefs.say
        count = self.tray.count
        self.count_label.setText(f"{count} / {MAX_SCREENSHOTS}")
        unlocked = not self._solving and not self._capturing
        can_capture = (unlocked and (count < MAX_SCREENSHOTS or self._reviewing)
                       and self._capture_screen is not None)
        self.full_button.setEnabled(can_capture)
        self.area_button.setEnabled(can_capture)
        self.screenshot_mode.setEnabled(unlocked)
        self.language_picker.setEnabled(unlocked)
        self.instructions.setEnabled(unlocked)
        self.settings_button.setEnabled(unlocked)
        self.reset_button.setEnabled(unlocked and bool(count or self._last_id or self.answer.source))
        self.tray.set_locked(not unlocked)
        self.solve_button.setEnabled(unlocked and count > 0)
        self.continue_button.setEnabled(unlocked and bool(self._last_id))
        self.followup_input.setEnabled(unlocked)
        self._reference_label()
        keys = self.prefs.shortcuts
        ask = keys["continueScreenshots"]
        new = keys["processScreenshots"]
        if not count:
            if self._last_id:
                self.tray.empty.setText("历史题图已保留，当前没有新增截图")
                self.tray.empty_hint.setText(f"可直接按 {ask} 追问，或截图后补充")
            else:
                self.tray.set_language(self.capture.english)
        pending = self._pending_batch()
        self.followup_input.setPlaceholderText(
            "输入追问，按回车将新图补给上题" if pending else "输入追问后按回车，留空则复核上轮解答")
        if pending:
            tip = s(f"{new} 独立解新题。仅 {ask} 将新图补给上题。",
                    f"{new} starts fresh. Only {ask} adds images to the previous question.")
        elif self._last_id:
            tip = s(f"下一次截图开始新题。按 {ask} 可直接复核本题。",
                    f"Next capture starts a new question. {ask} reviews this answer.")
        elif count == MAX_SCREENSHOTS:
            tip = s("已满 9 张，请先删除一张或提交解题。", "9 images queued. Remove one or submit.")
        else:
            tip = "每次最多 9 张截图" if not count else f"双击预览    ·    {keys['deleteLastScreenshot']} 删末张"
        self.tray.hint.setText(tip)

    def _start_capture(self, *, region: bool):
        self.capture_notice.hide()
        self.capture.start(self._capture_screen, region=region)

    def _set_capturing(self, active):
        self._capturing = active
        self._update_controls()

    def _set_solving(self, active):
        self._solving = active
        self._update_controls()

    def _queue_capture(self, image):
        try:
            self.tray.add(image, new_batch=self._reviewing)
            self._reviewing = False
            self._update_controls()
            self.capture_notice.hide()
        except ValueError as exc:
            self._show_capture_notice(str(exc))

    def _show_capture_notice(self, message):
        self.capture_notice.setText(message)
        self.capture_notice.show()
        self._refresh_dock()

    def _show_health(self, text, state):
        p, s = self.prefs, self.prefs.say
        caps = self._service.capabilities
        if p.provider == "codex":
            text, state = f"本机 Codex · {p.codex_model}", "ready"
        elif state == "offline":
            text = s("服务未连接", "Offline")
        else:
            ready = p.solver_id or caps.get(p.input_mode + "_solver_configured")
            if p.input_mode == "text":
                ready = ready and (p.extractor_id or caps.get("extractor_configured"))
            state = "ready" if ready else "pending"
            text = s("服务在线", "Online") if ready else s("服务在线 · 模型待配置", "Model not configured")
            if (p.solver_id or (p.input_mode == "text" and p.extractor_id)) and not self._service.profiles_supported:
                state, text = "pending", s("请更新本机服务", "Update local server")
        self.health_label.setText(text)
        self.dock.more.setToolTip(f"{text} · 设置与工作台")
        self.health_label.setProperty("state", state)
        self.health_label.style().unpolish(self.health_label)
        self.health_label.style().polish(self.health_label)

    def _answer_error(self, message):
        self.answer_notice.setText(message)
        self.answer_notice.show()
        self._refresh_dock()

    def _restore_session(self):
        # Restoring the display never starts Codex or sends a request to a model.
        try:
            saved = unprotect(self._session_path.read_text(encoding="ascii"))
            if saved["source"] != self.prefs.context_key():
                self._discard_session()
                return
            self._last_id = saved["id"]
            self._transcript = saved["transcript"]
            self.answer.set_source(self._transcript)
            self._reviewing = True
            self._folded = True
            self._show_context(saved)
            self.answer_status.setText("已恢复上次解题")
            self._update_controls()
        except (OSError, ValueError, KeyError) as exc:
            self._clear_context()
            self._answer_error(f"未能恢复上一次解题，请独立解题。{exc}")

    def _show_context(self, data):
        text = f"本题第 {data['rounds']} 轮   ·   累计 {data['images']} 张题图"
        if data.get("compacted"):
            text += "   ·   模型已压缩上下文，本机保留完整记录"
        elif data["rounds"] > 1:
            text += f"   ·   已关联前 {data['rounds'] - 1} 轮"
        self.context_label.setText(text)
        self.context_label.show()

    def _save_session(self, data):
        self._show_context(data)
        # Keep pictures and the model's input history in the existing archive.
        # Only the last successfully displayed transcript is cached under Windows DPAPI.
        saved = {**data, "source": self.prefs.context_key(), "transcript": self._transcript}
        try:
            save_bytes(self._session_path, protect(saved).encode("ascii"))
        except (OSError, ValueError) as exc:
            self._answer_error(f"本轮已归档，重启后可能无法恢复。{exc}")

    def _discard_session(self):
        self.context_label.hide()
        self.compact_retry.hide()
        try:
            self._session_path.unlink(missing_ok=True)
        except OSError as exc:
            self._answer_error(f"未能清除上次解题的恢复记录。{exc}")

    def _clear_context(self):
        self._last_id = ""
        self._transcript = ""
        self._reviewing = False
        self.followup_input.clear()
        self.answer.clear()

    def _reset(self):
        self._folded = False
        self.dock.options.setChecked(False)
        self._clear_context()
        self._discard_session()
        self._service.codex.close()
        self.stack.setCurrentIndex(0)
        self._reference_label()
        self.capture_notice.hide()
        self.answer_notice.hide()
        self.answer.setPlaceholderText(self._ready_placeholder)
        self.answer_status.setText(self.prefs.say("等待解题", "Ready"))
        self.tray.clear()

    def _submit(self, followup):
        s = self.prefs.say
        images = () if followup and self._reviewing else self.tray.screenshots
        feedback = self.followup_input.text().strip() if followup else ""
        try:
            fields = self.prefs.form(self.notes.toPlainText() if self.attach_notes.isChecked() else "",
                                     self._last_id if followup else "")
        except ValueError as exc:
            self._answer_error(str(exc))
            return
        if self.prefs.provider == "api":
            self._service.check_health()
        if ("solver_id" in fields or "extractor_id" in fields) and not self._service.profiles_supported:
            self._answer_error(s("尚未连接支持自定义模型的本机服务，请确认服务已更新并启动。",
                                 "Connect to an updated local service before submitting custom profiles."))
            return
        self.stack.setCurrentIndex(0)
        self._folded = False
        if followup and self.compact_retry.isVisible() and self.compact_retry.isChecked():
            fields["compact"] = "true"
        self.compact_retry.hide()
        self.compact_retry.setChecked(False)
        if followup:
            if feedback:
                fields["followup"] = feedback
            label = s("补图追问", "With images") if images else s("追问", "Follow-up")
            request = feedback or (s("结合补图完善解答", "Review with additional images") if images else
                                   s("复核并完善上一轮解答", "Review the previous answer"))
            self.answer.set_source(f"{self._transcript}\n\n── {label} · {request} ──\n\n")
        else:
            self._discard_session()
            self._clear_context()
        self._reference_label()
        self.answer_notice.hide()
        self.answer.setPlaceholderText("正在处理截图…" if not followup else "正在复核本题…")
        self.answer_status.setText(s("正在追问", "Following up") if followup else s("正在提交截图", "Submitting"))
        self._service.submit(images, fields)

    def _apply_event(self, event, data):
        s = self.prefs.say
        if event == "started":
            extracting = data.get("input_mode", self.prefs.input_mode) == "text" and not self._reviewing and self.tray.count
            self.answer_status.setText(s("正在提取题干", "Extracting") if extracting
                                       else s("等待模型回答", "Waiting for model"))
            if data.get("restored"):
                self.answer_status.setText("已恢复历史，正在追问")
        elif event == "question":
            self.answer.append_chunk("## 提取的题干\n\n" + data["problem_statement"] + "\n\n## 解答\n\n")
        elif event == "delta":
            self.answer_status.setText(s("正在接收解答", "Streaming"))
            self.answer.append_chunk(data["text"])
        elif event == "done":
            self.answer.render()
            self._last_id = data["id"]
            self._transcript = self.answer.source
            self._reviewing = True
            self.followup_input.clear()
            self.answer_status.setText(s("解题完成 · 已保存", "Saved"))
            if "rounds" in data:
                self._save_session(data)
        elif event == "error":
            if data.get("stage") == "context_limit" and self._last_id:
                self.compact_retry.show()
            self.answer.render()
            self.answer.setPlaceholderText("请检查设置后重试")
            self.answer_status.setText(s("解题失败", "Failed"))
            self._answer_error(data["message"])

    def eventFilter(self, watched, event):
        # Qt creates separate top-level windows for previews, menus and the region selector.
        if event.type() == QEvent.Type.Show and isinstance(watched, QWidget) and watched.isWindow():
            enabled = self.prefs.exclude_from_capture
            if enabled or watched.property("excludedFromCapture"):
                if not self._apply_privacy(watched, enabled) and watched is self:
                    self.prefs.exclude_from_capture = False
                    self.privacy_toggle.setChecked(False)
                    self.dock.tint_icons(self.answer.colors.dark, False)
        if (event.type() not in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress)
                or not isinstance(watched, QWidget) or watched.window() is not self
                or QApplication.activeModalWidget() is not None):
            return False
        key = keystroke(event)
        action = self._bindings.get(key)
        if watched in (self.notes, self.followup_input, self.instructions) and not event.modifiers():
            return False
        if not action and not (event.modifiers() & Qt.KeyboardModifier.ControlModifier
                               and protected_ctrl(self.prefs)):
            return False
        event.accept()
        if action and event.type() == QEvent.Type.KeyPress:
            if not event.isAutoRepeat() or action.startswith(("moveWindow", "scroll", "pagination", "zoom")):
                self._perform(action)
        return True

    def nativeEvent(self, event_type, message):
        action = self._global.action(message)
        if action:
            if not self._capturing and QApplication.activeModalWidget() is None:
                self._perform(action)
            return True, 0
        return super().nativeEvent(event_type, message)

    def _perform(self, action):
        if self._capturing:
            return
        if action == "toggleVisibility":
            if self.isMinimized():
                self.showNormal()
                self.raise_()
                self.activateWindow()
            else:
                self.showMinimized()
        elif action == "quitApp":
            self.close()
        elif action == "toggleKnowledgePanel":
            self.knowledge_button.click()
        elif action == "captureScreenshot":
            button = self.area_button if self.prefs.screenshot_mode == "area" else self.full_button
            button.click()
        elif action == "processScreenshots":
            self.solve_button.click()
        elif action == "continueScreenshots":
            self.continue_button.click()
        elif action == "deleteLastScreenshot":
            self.tray.delete_last()
        elif action == "resetView":
            self.reset_button.click()
        elif action.startswith(("pagination", "scroll")):
            editor = self.notes if self.stack.currentIndex() else self.answer
            bar = editor.verticalScrollBar()
            step = bar.pageStep() if action.startswith("pagination") else max(1, bar.singleStep() * 3)
            bar.setValue(bar.value() + (-step if action in ("paginationPrevious", "scrollUp") else step))
        elif action.startswith("moveWindow"):
            dx, dy = {"moveWindowLeft": (-32, 0), "moveWindowRight": (32, 0),
                      "moveWindowUp": (0, -32), "moveWindowDown": (0, 32)}[action]
            frame = self.frameGeometry().translated(dx, dy)
            if any(screen.availableGeometry().intersected(frame).width() >= 100
                   and screen.availableGeometry().contains(frame.center().x(), frame.top() + 16)
                   for screen in QGuiApplication.screens()):
                self.move(frame.topLeft())
        elif action.endswith("Opacity"):
            step = 0.1 if action == "increaseOpacity" else -0.1
            self.setWindowOpacity(max(0.3, min(1, self.windowOpacity() + step)))
        else:
            self._zoom({"zoomIn": 1, "zoomOut": -1, "resetZoom": 0}[action])

    def closeEvent(self, event):
        self._service.codex.close()
        self._key_retry.stop()
        if self._save_timer.isActive():
            self._save_home_preferences()
        self._global.clear()
        QApplication.instance().removeEventFilter(self)
        super().closeEvent(event)
