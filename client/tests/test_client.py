import ctypes
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread
from types import SimpleNamespace
from uuid import uuid4

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QElapsedTimer, QPoint, QRect, QSize, Qt, QUrl
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QTextCursor, QTextDocument
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QLabel, QPushButton

from codemate_client.answer import AnswerView
from codemate_client.capture import RegionOverlay, image_rectangle
from codemate_client.preferences import Preferences
from codemate_client.settings_dialog import CODEX, OFFICIAL, THIRD_PARTY, ModelDialog, SettingsDialog
from codemate_client.shortcuts import DEFAULTS
from codemate_client.transport import ServerEvents, SolveClient
from codemate_client.tray import ScreenshotTray
from codemate_client.window import MainWindow


@pytest.fixture(scope="session")
def qt_app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def desktop_storage(monkeypatch):
    if sys.platform == "darwin":
        # Mock only Keychain I/O. Exercise the real encryption and Qt storage.
        from keyring.backends.macOS import Keyring

        entries = {}
        monkeypatch.setattr(Keyring, "get_password", lambda self, name, account: entries.get((name, account)))
        monkeypatch.setattr(Keyring, "set_password",
                            lambda self, name, account, key: entries.update({(name, account): key}))
        return entries
    if os.name != "nt":
        pytest.skip("No desktop credential store")


def shot():
    image = QImage(160, 100, QImage.Format.Format_RGB32)
    image.fill(QColor("#e8f4eb"))
    return image


def wait_until(condition, timeout=3000):
    elapsed = QElapsedTimer()
    elapsed.start()
    while not condition() and elapsed.elapsed() < timeout:
        QTest.qWait(20)
    assert condition()


def event(name, **data):
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode("utf-8")


def test_queue_holds_nine_images_and_previews_and_deletes(qt_app):
    tray = ScreenshotTray()
    tray.show()
    for _ in range(9):
        tray.add(shot())
    assert tray.count == 9
    with pytest.raises(ValueError, match="9 张"):
        tray.add(shot())

    tray.list.setCurrentRow(1)
    tray.preview_button.click()
    dialog = tray.findChild(QDialog, "previewDialog")
    assert dialog.isVisible()
    assert dialog.windowTitle().startswith("题图 2")
    dialog.reject()

    tray.delete_button.click()
    assert tray.count == 8
    assert tray.list.item(1).text() == "题图 2"
    tray.add(shot())
    assert tray.count == 9
    tray.close()


def test_logical_area_maps_to_high_dpi_pixels():
    assert image_rectangle(QRect(10, 20, 30, 40), QSize(100, 100), QSize(150, 200)) == QRect(
        15, 40, 45, 80
    )
    assert image_rectangle(QRect(-10, 30, 30, 70), QSize(50, 50), QSize(100, 100)) == QRect(
        0, 60, 40, 40
    )


def test_region_drag_crops_frozen_pixels_and_escape_cancels(qt_app):
    image = QImage(400, 300, QImage.Format.Format_RGB32)
    image.fill(QColor("black"))
    painter = QPainter(image)
    painter.fillRect(QRect(50, 50, 100, 90), QColor("red"))
    painter.end()
    screen = QGuiApplication.primaryScreen()
    overlay = RegionOverlay(screen, image)
    overlay.resize(200, 150)
    overlay.show()
    QTest.mousePress(overlay, Qt.MouseButton.LeftButton, pos=QPoint(25, 25))
    QTest.mouseMove(overlay, QPoint(74, 69))
    QTest.mouseRelease(overlay, Qt.MouseButton.LeftButton, pos=QPoint(74, 69))
    assert overlay.result() == QDialog.DialogCode.Accepted
    assert overlay.cropped.size() == QSize(100, 90)
    assert overlay.cropped.pixelColor(99, 89) == QColor("red")

    cancelled = RegionOverlay(screen, image)
    cancelled.show()
    QTest.keyClick(cancelled, Qt.Key.Key_Escape)
    assert cancelled.cropped is None
    assert cancelled.result() == QDialog.DialogCode.Rejected


def test_sse_parser_handles_split_utf8_and_partial_frames():
    parser = ServerEvents()
    stream = event("delta", text="一步") + event("done", id="result")
    split = stream.index("一".encode("utf-8")) + 1
    assert parser.feed(stream[:split]) == []
    assert parser.feed(stream[split:]) == [
        ("delta", {"text": "一步"}),
        ("done", {"id": "result"}),
    ]


def test_window_sends_nine_screenshots_and_displays_deltas_before_done(qt_app, tmp_path):
    release = Event()
    received = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_GET(self):
            body = b'{"status":"ok","image_solver_configured":true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            received.append((self.path, self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(event("started", id="result") + event("delta", text="先分析题干"))
            self.wfile.flush()
            if release.wait(5):
                self.wfile.write(event("delta", text="\n再给出解法") + event("done", id="result"))
                self.wfile.flush()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    service = SolveClient(f"http://127.0.0.1:{server.server_port}")
    window = MainWindow(service, tmp_path / "settings.json")
    window.show()
    try:
        wait_until(lambda: window.dock.more.toolTip().startswith("服务在线 ·"))
        for _ in range(9):
            window.tray.add(shot())
        assert not window.full_button.isEnabled()
        assert not window.area_button.isEnabled()
        window.solve_button.click()
        wait_until(lambda: window.answer.toPlainText() == "先分析题干")
        assert window.answer_status.text() == "正在接收解答"
        assert not window.solve_button.isEnabled()
        assert received[0][0] == "/api/solutions"
        assert received[0][1].count(b'name="screenshots"') == 9
        assert b'name="input_mode"\r\n\r\nimage' in received[0][1]
        release.set()
        wait_until(lambda: window.answer_status.text() == "解题完成 · 已保存")
        assert window.answer.toPlainText() == "先分析题干\n再给出解法"
        assert window.solve_button.isEnabled()
    finally:
        release.set()
        window.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_floating_toolbar_is_the_only_window_layout(qt_app, tmp_path, monkeypatch):
    window = MainWindow(SolveClient("http://127.0.0.1:1"), tmp_path / "settings.json")
    window.show()
    try:
        assert window.centralWidget() is window.dock
        assert window.windowFlags() & Qt.WindowType.FramelessWindowHint
        expected = ["模型与快捷键设置", "重新开始"]
        if sys.platform == "darwin":
            expected.insert(1, "粘贴题图")
        assert [a.text() for a in window.dock.more.menu().actions()] == expected
        opened = []
        monkeypatch.setattr(SettingsDialog, "exec", lambda dialog: opened.append(dialog))
        window.dock.settings.trigger()
        assert len(opened) == 1
        window._queue_capture(shot())
        window.dock.reset.trigger()
        assert window.tray.count == 0 and window.dock.isVisible()
    finally:
        window.close()


def test_floating_session_preserves_code_and_draft(qt_app, tmp_path, monkeypatch):
    service = SolveClient("http://127.0.0.1:1")
    calls = []
    monkeypatch.setattr(service, "submit", lambda images, fields: calls.append((images, fields)))
    window = MainWindow(service, tmp_path / "settings.json")
    window.show()
    try:
        wait_until(lambda: window.height() < 110)
        assert window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
        assert not window.dock.film.isVisible() and not window.answer_panel.isVisible()
        window.dock.options.click()
        assert window.language_picker.isVisible()
        window.instructions.setPlainText("检查边界")
        window.dock.options.click()
        window._queue_capture(shot())
        window._queue_capture(shot())
        assert window.dock.film.isVisible() and not window.tray.list.isWrapping()
        window.solve_button.click()
        assert len(calls[0][0]) == 2 and "检查边界" in calls[0][1]["instructions"]
        service.busy_changed.emit(True)
        assert window.answer_panel.isVisible()
        code = "def solve():\n\treturn 42"
        raw = f"## 代码\n\n```python\n{code}\n```\n```text\n42\n```"
        service.received.emit("delta", {"text": raw})
        wait_until(lambda: "def solve" in window.answer.toPlainText())
        assert not window.copy_code.isVisible()
        service.received.emit("done", {"id": "first"})
        service.busy_changed.emit(False)
        assert window.copy_code.isVisible() and window.answer.code == code
        if qt_app.platformName() == "offscreen":
            window.copy_code.click()
            assert qt_app.clipboard().text() == code
        window.followup_input.setText("换个思路")
        window.dock.options.click()
        assert window.instructions.isVisible() and window.tray.count == 2
        window.dock.options.click()
        assert window.dock.isVisible() and window.answer.source == raw
        assert window.dock.actions.count() == 4
        QTest.keyClick(window.followup_input, Qt.Key.Key_D, Qt.KeyboardModifier.ControlModifier)
        images, fields = calls[-1]
        assert images == () and fields["previous_id"] == "first" and fields["followup"] == "换个思路"
        assert window.answer.source.startswith(raw)
    finally:
        window.close()


def test_settings_and_solution_fold_independently_during_and_after_stream(qt_app, tmp_path):
    service = SolveClient("http://127.0.0.1:1")
    window = MainWindow(service, tmp_path / "settings.json")
    window.show()
    try:
        wait_until(lambda: window.height() < 100)
        bar_size = window.size()
        assert window.dock.options.isVisible() and not window.dock.summary.isVisible()
        assert all(button.text() != "演示" for button in window.dock.bar.findChildren(QPushButton))
        window.dock.options.click()
        wait_until(lambda: window.options_panel.isVisible() and window.height() > bar_size.height())
        settings_size = window.size()
        assert not window.dock.summary.isVisible()
        window.dock.options.click()
        wait_until(lambda: window.size() == bar_size)
        window.dock.options.click()
        window._queue_capture(shot())
        assert window.dock.summary.isVisible() and window.dock.summary.text() == "待解题"
        service.busy_changed.emit(True)
        service.received.emit("delta", {"text": "第一部分"})
        wait_until(lambda: window.answer_panel.isVisible() and window.answer.toPlainText() == "第一部分")
        window.dock.summary.click()
        wait_until(lambda: window.size() == settings_size)
        assert window.options_panel.isVisible() and not window.dock.body.isVisible()
        assert not window.dock.bottom_grip.isVisible()
        assert window.dock.summary.text() == "生成中"
        assert window.full_button.isVisible() and not window.full_button.isEnabled()
        service.received.emit("delta", {"text": "\n\n```python\nprint(42)\n```"})
        service.received.emit("done", {"id": "saved"})
        service.busy_changed.emit(False)
        qt_app.processEvents()
        assert window.size() == settings_size and window.dock.summary.text() == "已解答"
        assert window.continue_button.isVisible() and window.continue_button.isEnabled()
        window.dock.summary.click()
        wait_until(lambda: window.answer_panel.isVisible() and window.height() > settings_size.height())
        assert window.options_panel.isVisible() and window.dock.film.isVisible()
        assert window.answer.code == "print(42)" and window._last_id == "saved"
        window.followup_input.setText("换成循环")
        window.dock.options.click()
        assert not window.options_panel.isVisible() and window.answer_panel.isVisible()
        window.dock.summary.click()
        wait_until(lambda: window.size() == bar_size)
        window.dock.options.click()
        wait_until(lambda: window.size() == settings_size)
        assert not window.answer_panel.isVisible() and not window.dock.film.isVisible()
        window.dock.options.click()
        wait_until(lambda: window.size() == bar_size)
        window.dock.summary.click()
        assert window.answer_panel.isVisible() and not window.options_panel.isVisible()
        assert window.followup_input.text() == "换成循环" and window.tray.count == 1
        window.dock.options.click()
        window.reset_button.click()
        wait_until(lambda: window.size() == settings_size)
        assert not window.dock.summary.isVisible() and window.options_panel.isVisible()
    finally:
        window.close()


def test_drag_dock_and_keep_answer_size_during_stream_and_reopen(qt_app, tmp_path):
    def drag(grip, dx, dy):
        origin = grip.rect().center()
        target = grip.mapToGlobal(origin) + QPoint(dx, dy)
        QTest.mousePress(grip, Qt.MouseButton.LeftButton, pos=origin)
        QTest.mouseMove(grip, grip.mapFromGlobal(target))
        QTest.mouseRelease(grip, Qt.MouseButton.LeftButton, pos=grip.mapFromGlobal(target))
        qt_app.processEvents()

    path = tmp_path / "settings.json"
    window = MainWindow(SolveClient("http://127.0.0.1:1"), path)
    window.show()
    try:
        wait_until(lambda: window.height() < 100)
        assert not window.dock.bottom_grip.isVisible()
        window._queue_capture(shot())
        window._set_solving(True)
        window._apply_event("delta", {"text": "题意与思路\n\n```cpp\n" + "int x;\n" * 60})
        wait_until(lambda: window.answer.height() == 440 and window.height() > 600)
        before = window.geometry()
        drag(window.dock.bottom_left, 54, -120)
        assert window.geometry().right() == before.right()
        assert window.width() == before.width() - 54 and window.answer.height() == 320
        assert window.height() == before.height() - 120
        window._apply_event("delta", {"text": "return 0;\n```"})
        window._apply_event("done", {"id": "first"})
        window._set_solving(False)
        window.dock.summary.click()
        wait_until(lambda: window.height() < 100)
        window.dock.summary.click()
        wait_until(lambda: window.height() > 400)
        assert window.answer.height() == 320
        assert window.answer.verticalScrollBar().value() == 0
        assert window.followup_input.y() > window.answer.geometry().bottom()
        saved = Preferences.load(path)
        assert (saved.dock_width, saved.answer_height) == (window.width(), 320)
    finally:
        window.close()

    reopened = MainWindow(SolveClient("http://127.0.0.1:1"), path)
    reopened.show()
    try:
        reopened._set_solving(True)
        wait_until(lambda: reopened.answer.height() == 320)
        assert reopened.width() == saved.dock_width
        QTest.mouseDClick(reopened.dock.bottom_grip, Qt.MouseButton.LeftButton)
        wait_until(lambda: reopened.answer.height() < 320)
        assert Preferences.load(path).answer_height == 0
    finally:
        reopened.close()


def test_code_line_gutter_wraps_marks_and_keeps_source_clean(qt_app):
    view = AnswerView()
    view.resize(350, 520)
    view.show()
    try:
        code = "def f():\n\n\treturn '" + "a" * 80 + "'"
        source = f"先理解题意\n\n```python\n{code}\n```\n\n```text\noutput\n```"
        view.set_source(source)
        qt_app.processEvents()
        (start, end), (out, last) = view._code_blocks
        assert end.blockNumber() - start.blockNumber() == 2 and out == last
        assert end.layout().lineCount() > 1 and view.code == code
        assert view.document().firstBlock().blockFormat().leftMargin() == 0
        assert start.blockFormat().leftMargin() > view._gutter
        pos = QPoint(14, view.cursorRect(QTextCursor(end)).center().y())
        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=pos)
        assert view._marked_block == end.blockNumber()
        assert view.source == source and view.code == code and "1 def" not in view.toPlainText()
        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=pos)
        assert view._marked_block is None
    finally:
        view.close()


def test_hj113_streams_equations_and_keeps_source_for_followups(qt_app):
    view = AnswerView()
    start = r"恰好出现 \(i\) 次正面的概率为" + "\n" + r"\[P_i=\frac{\binom{k}{i}}"
    end = r"{2^k}\]" + "\n至少出现 i 次的概率为\n" + r"$$T_i=1-\sum_{j=0}^{i-1}P_j$$"
    view.append_chunk(start)
    wait_until(lambda: "…" in view.toPlainText())
    assert r"\frac" not in view.toPlainText()
    view.append_chunk(end)
    view.render()
    assert view.source == start + end
    assert view.toPlainText().count("\ufffc") == 3
    assert r"\sum" not in view.toPlainText()
    doc = view.document()
    equation = doc.find("\ufffc", doc.find("\ufffc"))
    assert equation.block().text() == "\ufffc"
    assert equation.blockFormat().alignment() & Qt.AlignmentFlag.AlignHCenter
    url = QUrl(equation.charFormat().toImageFormat().name())
    image = doc.resource(QTextDocument.ResourceType.ImageResource, url)
    assert not image.isNull() and image.height() > 2 * view.fontMetrics().height()
    view.selectAll()
    copied = view.createMimeDataFromSelection().text()
    assert r"P_i=\frac{\binom{k}{i}}{2^k}" in copied and r"\sum" in copied and "\ufffc" not in copied
    view.clear()
    assert doc.resource(QTextDocument.ResourceType.ImageResource, url).isNull()
    view.set_source(start + end)
    assert view.toPlainText().count("\ufffc") == 3
    view.close()


def test_math_respects_code_prices_and_image_loading_policy(qt_app):
    view = AnswerView()
    code = r'print(r"\[x_i\]", "$a$", "$$b$$")'
    source = r"价格 $10 和 $20。行内 $x_i$，代码 `\(y\)`。" + f"\n\n```python\n{code}\n"
    view.set_source(source)
    assert view.toPlainText().count("\ufffc") == 1
    assert r"\(y\)" in view.toPlainText() and code in view.toPlainText()
    view.append_chunk("```\n\n" + r"\[\frac{1}\]")
    view.render()
    assert view.code == code and len(view._code_blocks) == 1
    assert r"\frac{1}" in view.toPlainText()
    for address in ("file:///local.png", "https://example.test/remote.png"):
        assert view.loadResource(QTextDocument.ResourceType.ImageResource, QUrl(address)).isNull()
    view.close()


def test_click_two_corners_as_well_as_drag(qt_app):
    overlay = RegionOverlay(QGuiApplication.primaryScreen(), shot())
    overlay.resize(160, 100)
    overlay.show()
    QTest.mouseClick(overlay, Qt.MouseButton.LeftButton, pos=QPoint(90, 75))
    assert overlay.cropped is None
    QTest.mouseClick(overlay, Qt.MouseButton.LeftButton, pos=QPoint(21, 16))
    assert overlay.cropped.size() == QSize(70, 60)


@pytest.mark.parametrize("full,region,mode,shared", [
    ("Ctrl+H", "Ctrl+Shift+H", "fullscreen", "Ctrl+H"),
    ("Ctrl+Shift+H", "Ctrl+H", "area", "Ctrl+H"),
    ("Ctrl+F7", "Ctrl+F8", "fullscreen", "Ctrl+F7"),
])
def test_merge_split_capture_shortcuts(tmp_path, full, region, mode, shared):
    path = tmp_path / "settings.json"
    old = {k: v for k, v in DEFAULTS.items() if k != "captureScreenshot"}
    old["captureFullscreen"] = full
    old["captureRegion"] = region
    old["resetView"] = "Ctrl+F9"
    path.write_text(json.dumps({"shortcuts": old}), encoding="utf-8")
    prefs = Preferences.load(path)
    assert prefs.screenshot_mode == mode
    assert prefs.shortcuts["captureScreenshot"] == shared
    assert prefs.shortcuts["resetView"] == "Ctrl+F9"
    assert prefs.shortcuts.keys() == DEFAULTS.keys()
    prefs.save(path)
    assert Preferences.load(path) == prefs


def test_capture_exclusion_follows_visible_windows_and_reopens(qt_app, tmp_path, monkeypatch):
    from codemate_client import window as ui

    path = tmp_path / "settings.json"
    calls = {}
    monkeypatch.setattr(ui, "supports_capture_exclusion", lambda: True)
    monkeypatch.setattr(ui, "set_capture_exclusion", lambda widget, enabled: calls.update({widget: enabled}))
    window = MainWindow(SolveClient("http://127.0.0.1:1"), path)
    window.show()
    try:
        assert not window.privacy_toggle.isChecked() and not calls
        window.dock.options.click()
        # Windows UI Automation's Toggle action changes state without a click.
        window.privacy_toggle.toggle()
        assert calls[window] and Preferences.load(path).exclude_from_capture
        assert window.isVisible() and window.windowOpacity() == 1
        window._queue_capture(shot())
        window.tray.preview_selected()
        preview = window.tray.findChild(QDialog, "previewDialog")
        assert calls[preview] and preview.isVisible()
        assert not preview.findChild(QLabel).pixmap().isNull()
        preview.reject()
        overlay = RegionOverlay(window.screen(), shot())
        overlay.show()
        assert calls[overlay]
        overlay.reject()
        assert window.privacy_toggle.isChecked() and window.tray.count == 1
    finally:
        window.close()

    reopened = MainWindow(SolveClient("http://127.0.0.1:1"), path)
    reopened.show()
    try:
        assert calls[reopened] and reopened.privacy_toggle.isChecked()
        dialog = SettingsDialog(reopened, reopened.prefs)
        dialog.show()
        assert calls[dialog]
        dialog.hide()
        reopened.privacy_toggle.click()
        assert not calls[reopened] and not Preferences.load(path).exclude_from_capture
        dialog.show()
        assert not calls[dialog]
        dialog.close()
    finally:
        reopened.close()


@pytest.mark.parametrize("trigger", ["button", "double_click", "return"])
def test_rejected_preview_never_displays_image(qt_app, tmp_path, monkeypatch, trigger):
    from codemate_client import window as ui

    images_at_request = []

    def refuse_preview(widget, enabled):
        if enabled and widget.objectName() == "previewDialog":
            images_at_request.append(any(not label.pixmap().isNull() for label in widget.findChildren(QLabel)))
            raise OSError("preview unavailable")

    monkeypatch.setattr(ui, "supports_capture_exclusion", lambda: True)
    monkeypatch.setattr(ui, "set_capture_exclusion", refuse_preview)
    window = MainWindow(SolveClient("http://127.0.0.1:1"), tmp_path / "settings.json")
    window.show()
    try:
        window.privacy_toggle.click()
        window._queue_capture(shot())
        tray = window.tray
        before = tray.screenshots
        tray.list.setFocus()
        wait_until(lambda: tray.list.hasFocus())
        if trigger == "button":
            tray.preview_button.click()
        elif trigger == "double_click":
            point = tray.list.visualItemRect(tray.list.currentItem()).center()
            QTest.mouseClick(tray.list.viewport(), Qt.MouseButton.LeftButton, pos=point)
            assert not images_at_request
            QTest.mouseDClick(tray.list.viewport(), Qt.MouseButton.LeftButton, pos=point)
        else:
            QTest.keyClick(tray.list, Qt.Key.Key_Return)
        assert images_at_request == [False]
        assert not any(d.isVisible() for d in tray.findChildren(QDialog, "previewDialog"))
        assert window.capture_notice.isVisible() and "已取消" in window.capture_notice.text()
        assert tray.screenshots == before and window.privacy_toggle.isChecked()
    finally:
        window.close()


def test_capture_exclusion_failure_does_not_claim_success(qt_app, tmp_path, monkeypatch):
    from codemate_client import window as ui

    def refuse(widget, enabled):
        raise OSError("unavailable")

    monkeypatch.setattr(ui, "supports_capture_exclusion", lambda: True)
    monkeypatch.setattr(ui, "set_capture_exclusion", refuse)
    path = tmp_path / "settings.json"
    window = MainWindow(SolveClient("http://127.0.0.1:1"), path)
    window.show()
    try:
        window.privacy_toggle.click()
        assert not window.privacy_toggle.isChecked() and not Preferences.load(path).exclude_from_capture
        assert window.capture_notice.isVisible() and "无法开启隐形模式" in window.capture_notice.text()
    finally:
        window.close()


def test_theme_picker_keeps_text_opaque_and_syncs_with_settings(qt_app, tmp_path):
    path = tmp_path / "settings.json"
    window = MainWindow(SolveClient("http://127.0.0.1:1"), path)
    window.show()
    try:
        window.dock.options.click()
        window._queue_capture(shot())
        window.answer.set_source("```python\nprint(42)\n```")
        window._zoom(1)
        picker = window.theme_picker
        assert picker.isVisible() and picker.buttons["light"].isChecked()
        for name in ("dark", "transparent-black", "transparent-white", "light"):
            picker.buttons[name].click()
            qt_app.processEvents()
            assert Preferences.load(path).theme == name
            assert [key for key, button in picker.buttons.items() if button.isChecked()] == [name]
            assert window.windowOpacity() == 1
            surface = window.grab().toImage()
            bar = surface.pixelColor(7, window.dock.bar.height() // 2)
            assert (bar.alpha() < 100) == name.startswith("transparent")
            if name == "light":
                panel = surface.pixelColor(7, window.dock.film.mapTo(window, window.dock.film.rect().center()).y())
                for tint in (bar, panel):
                    assert tint.getRgb()[:3] == (255, 255, 255) and 135 <= tint.alpha() <= 210
            white = name in ("dark", "transparent-white")
            for box in (window.language_picker, window.screenshot_mode):
                box.showPopup()
                popup = box.view().window().grab().toImage()
                box.hidePopup()
                background = popup.pixelColor(popup.width() * 2 // 3, popup.height() // 2)
                assert (background.lightness() < 100) == white
                if name.startswith("transparent"):
                    assert 70 <= background.alpha() <= 110
                else:
                    assert 135 <= background.alpha() <= 185
                ink = box.view().palette().text().color()
                assert ink.alpha() == 255 and (ink.lightness() > 180) == white
            for color in (window.full_button.palette().buttonText().color(),
                          window.area_button.palette().buttonText().color(),
                          window.solve_button.palette().buttonText().color(),
                          window.language_picker.palette().text().color(),
                          window.screenshot_mode.palette().text().color(),
                          window.answer.palette().text().color()):
                assert color.alpha() == 255 and (color.lightness() > 180) == white
                assert color.red() == color.green() == color.blue()
            assert window.answer.code == "print(42)" and window._font_size == 16
        dialog = SettingsDialog(window, window.prefs)
        dialog.theme.setCurrentIndex(dialog.theme.findData("transparent-white"))
        dialog.accept()
        assert picker.buttons["transparent-white"].isChecked()
        assert picker.isVisible() and window.prefs.theme == "transparent-white"
    finally:
        window.close()


def test_shared_capture_mode_on_floating_toolbar(qt_app, tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    window = MainWindow(SolveClient("http://127.0.0.1:1"), path)
    window.show()
    captures = []
    monkeypatch.setattr(window.capture, "start", lambda screen, region: captures.append(region))
    ctrl = Qt.KeyboardModifier.ControlModifier
    try:
        QTest.keyClick(window.full_button, Qt.Key.Key_H, ctrl)
        window.dock.options.click()
        assert window.screenshot_mode.isVisible()
        window.screenshot_mode.setCurrentText("局部截图")
        assert captures == [False]
        assert Preferences.load(path).screenshot_mode == "area"
        assert window.area_button.text() == "局部截图\nCtrl+H"
        assert window.full_button.text() == "全屏截图"
        window.dock.options.click()
        QTest.keyClick(window.area_button, Qt.Key.Key_H, ctrl)
        window.full_button.click()
        window.dock.options.click()
        assert window.screenshot_mode.currentText() == "局部截图"
        QTest.keyClick(window.area_button, Qt.Key.Key_H, ctrl)
        window.screenshot_mode.setCurrentText("全屏截图")
        window.area_button.click()
        QTest.keyClick(window.full_button, Qt.Key.Key_H, ctrl)
        assert captures == [False, True, False, True, True, False]
        assert Preferences.load(path).screenshot_mode == "fullscreen"
    finally:
        window.close()


def test_settings_capture_rebind_conflict_restore_and_cancel(qt_app, tmp_path, monkeypatch):
    path = tmp_path / "prefs.json"
    window = MainWindow(SolveClient("http://127.0.0.1:1"), path)
    window.show()
    captures = []
    monkeypatch.setattr(window.capture, "start", lambda screen, region: captures.append(region))
    ctrl = Qt.KeyboardModifier.ControlModifier
    shift_ctrl = ctrl | Qt.KeyboardModifier.ShiftModifier
    QTest.keyClick(window.full_button, Qt.Key.Key_H, ctrl)
    QTest.keyClick(window.full_button, Qt.Key.Key_H, shift_ctrl)
    assert captures == [False]
    assert "Ctrl+H" in window.full_button.text() and window.area_button.text() == "局部截图"
    assert window.solve_button.isVisible() and window.solve_button.text() == "独立解题\nCtrl+Enter"
    assert not window.continue_button.isVisible() and not window.continue_button.isEnabled()
    window.dock.options.click()
    window.language_picker.setCurrentText("Python3")
    window.instructions.setPlainText("  请给出用例  ")
    dialog = SettingsDialog(window, window.prefs)
    dialog.show()
    assert [dialog.tabs.tabText(i) for i in range(dialog.tabs.count())] == ["解题模型", "快捷键", "窗口与键盘"]
    assert dialog.tabs.widget(2).isAncestorOf(dialog.display)
    assert dialog.display.currentData() == QGuiApplication.primaryScreen().name()
    dialog.tabs.setCurrentIndex(1)
    dialog.groups.setCurrentIndex(1)
    assert len(dialog.keys) == len(DEFAULTS) == len(set(DEFAULTS.values())) == 20
    field = dialog.keys["captureScreenshot"]
    assert dialog.screenshot_mode.isVisible()
    dialog.screenshot_mode.setCurrentText("局部截图")
    QTest.keyClick(field, Qt.Key.Key_R, ctrl)
    assert not dialog.save_button.isEnabled()
    assert dialog.keys["resetView"].property("invalid")
    QTest.keyClick(field, Qt.Key.Key_Backspace)
    assert not field.text() and not dialog.save_button.isEnabled()
    QTest.keyClick(field, Qt.Key.Key_Control)
    assert not field.text()
    dialog.restore.click()
    assert field.text() == "Ctrl+H"
    QTest.keyClick(field, Qt.Key.Key_F7, ctrl)
    assert dialog.save_button.isEnabled()
    dialog.theme.setCurrentIndex(1)
    dialog.width_slider.setValue(13)
    dialog.save_button.click()
    assert dialog.result() == QDialog.DialogCode.Accepted
    prefs = Preferences.load(path)
    assert prefs == window.prefs
    assert prefs.language == "Python3" and prefs.theme == "dark"
    assert prefs.display == dialog.display.currentData() and prefs.width == 130
    assert prefs.instructions == "请给出用例"
    assert prefs.answer_language == "简体中文" and window.dock.settings.text() == "模型与快捷键设置"
    assert prefs.shortcuts["captureScreenshot"] == "Ctrl+F7"
    assert prefs.screenshot_mode == window.screenshot_mode.currentData() == "area"
    assert "Ctrl+F7" in window.area_button.text() and window.full_button.text() == "全屏截图"
    previous = path.read_bytes()
    editor = SettingsDialog(window, prefs)
    editor.restore.click()
    editor.screenshot_mode.setCurrentText("全屏截图")
    editor.reject()
    assert path.read_bytes() == previous and window.screenshot_mode.currentData() == "area"
    window.close()
    reopened = MainWindow(SolveClient("http://127.0.0.1:1"), path)
    reopened.show()
    captures.clear()
    monkeypatch.setattr(reopened.capture, "start", lambda screen, region: captures.append(region))
    reopened.dock.options.click()
    QTest.keyClick(reopened.area_button, Qt.Key.Key_H, ctrl)
    QTest.keyClick(reopened.area_button, Qt.Key.Key_H, shift_ctrl)
    QTest.keyClick(reopened.area_button, Qt.Key.Key_F7, ctrl)
    reopened.screenshot_mode.setCurrentText("全屏截图")
    QTest.keyClick(reopened.area_button, Qt.Key.Key_F7, ctrl)
    assert captures == [True, False]
    reopened.close()


def test_quick_choices_scroll_and_commit_only_on_selection(qt_app, tmp_path):
    path = tmp_path / "settings.json"
    window = MainWindow(SolveClient("http://127.0.0.1:1"), path)
    window.show()
    window.dock.options.click()
    try:
        box = window.language_picker
        original = box.currentText()
        box.showPopup()
        view = box.view()
        assert view.verticalScrollBar().isVisible()
        assert view.viewport().height() <= 8 * view.sizeHintForRow(0)
        QTest.keyClick(view, Qt.Key.Key_End)
        assert view.currentIndex().row() == box.count() - 1
        QTest.keyClick(view, Qt.Key.Key_Escape)
        assert not view.isVisible() and box.currentText() == original
        box.showPopup()
        QTest.keyClick(view, Qt.Key.Key_End)
        QTest.keyClick(view, Qt.Key.Key_Return)
        assert Preferences.load(path).language == box.itemText(box.count() - 1)
        mode = window.screenshot_mode
        mode.showPopup()
        assert not mode.view().verticalScrollBar().isVisible()
        mode.hidePopup()
    finally:
        window.close()


def test_quick_options_apply_immediately_and_remember_chinese_defaults(qt_app, tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"ui_language": "en", "answer_language": "English",
                                "language": "TypeScript", "instructions": "旧要求"}), encoding="utf-8")
    service = SolveClient("http://127.0.0.1:1")
    window = MainWindow(service, path)
    window.show()
    assert not window.options_panel.isVisible()
    window.dock.options.click()
    assert window.language_picker.currentText() == "TypeScript" and window.language_picker.count() == 22
    assert window.instructions.toPlainText() == "旧要求"
    assert "简体中文" not in window.model_label.text() and "English" not in window.model_label.text()
    assert set(window.findChildren(QComboBox)) == {window.screenshot_mode, window.language_picker}
    assert all(control.isVisible() for control in (window.full_button, window.area_button,
               window.language_picker, window.instructions))
    window.language_picker.setCurrentText("Java")
    assert Preferences.load(path).language == "Java"
    window.instructions.setPlainText("检查边界条件")
    wait_until(lambda: Preferences.load(path).instructions == "检查边界条件")
    calls = []
    monkeypatch.setattr(service, "submit", lambda shots, fields: calls.append(fields))
    window._queue_capture(shot())
    QTest.keyClick(window.instructions, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    assert calls[0]["answer_language"] == "简体中文"
    assert "Java" in calls[0]["instructions"] and "检查边界条件" in calls[0]["instructions"]
    service.received.emit("delta", {"text": "第一版"})
    service.received.emit("done", {"id": "first"})
    service.busy_changed.emit(False)
    window.language_picker.setCurrentText("C++")
    window.instructions.setPlainText("输出可运行代码")
    window.continue_button.click()
    assert calls[1]["previous_id"] == "first" and calls[1]["answer_language"] == "简体中文"
    assert "C++" in calls[1]["instructions"] and "输出可运行代码" in calls[1]["instructions"]
    window.close()
    saved = Preferences.load(path)
    assert saved.instructions == "输出可运行代码"


def test_hotkeys_limit_review_new_batch_followup_and_reset(qt_app, tmp_path, monkeypatch):
    service = SolveClient("http://127.0.0.1:1")
    window = MainWindow(service, tmp_path / "settings.json")
    window.show()
    calls = []
    monkeypatch.setattr(service, "submit", lambda shots, fields: calls.append((shots, fields)))
    monkeypatch.setattr(window.capture, "start", lambda screen, region: window._queue_capture(shot()))
    key = lambda k: QTest.keyClick(window.full_button, k, Qt.KeyboardModifier.ControlModifier)
    window.prefs.input_mode = "text"
    window.prefs.instructions = "show tests"
    window.prefs.language = "Java"
    for _ in range(10):
        key(Qt.Key.Key_H)
    assert window.tray.count == 9
    window.tray.list.setCurrentRow(0)
    first = window.tray.screenshots[0]
    key(Qt.Key.Key_L)
    assert window.tray.count == 8 and window.tray.screenshots[0] is first
    key(Qt.Key.Key_H)
    key(Qt.Key.Key_D)
    assert not calls and not window.continue_button.isVisible()
    key(Qt.Key.Key_Return)
    images, form = calls[0]
    assert len(images) == 9 and form["input_mode"] == "text" and "previous_id" not in form
    assert form["answer_language"] == "简体中文"
    assert "Java" in form["instructions"] and "show tests" in form["instructions"]
    service.busy_changed.emit(True)
    key(Qt.Key.Key_L)
    key(Qt.Key.Key_R)
    key(Qt.Key.Key_Return)
    assert len(calls) == 1 and window.tray.count == 9
    service.received.emit("question", {"problem_statement": "test problem"})
    service.received.emit("delta", {"text": "answer"})
    assert not window.continue_button.isVisible()
    service.received.emit("done", {"id": "first"})
    service.busy_changed.emit(False)
    assert "test problem" in window.answer.toPlainText()
    assert window.continue_button.isVisible() and window.continue_button.isEnabled()
    assert window.followup_input.isVisible()
    key(Qt.Key.Key_D)
    assert calls[-1][0] == () and calls[-1][1]["previous_id"] == "first"
    assert "followup" not in calls[-1][1]
    service.received.emit("delta", {"text": "second reply"})
    service.received.emit("done", {"id": "second"})
    service.busy_changed.emit(False)
    transcript = window.answer.toPlainText()
    assert "test problem" in transcript and "answer" in transcript and "second reply" in transcript
    window.followup_input.setText("检查边界条件")
    QTest.keyClick(window.followup_input, Qt.Key.Key_Return)
    assert calls[-1][0] == () and calls[-1][1]["previous_id"] == "second"
    assert calls[-1][1]["followup"] == "检查边界条件"
    service.received.emit("delta", {"text": "partial response"})
    service.received.emit("error", {"message": "network error"})
    service.busy_changed.emit(False)
    assert window.followup_input.text() == "检查边界条件"
    key(Qt.Key.Key_H)
    assert window.tray.count == 1 and window.continue_button.isEnabled()
    key(Qt.Key.Key_D)
    assert len(calls[-1][0]) == 1 and calls[-1][1]["previous_id"] == "second"
    assert "partial response" not in window.answer.toPlainText()
    assert transcript in window.answer.toPlainText()
    service.received.emit("error", {"message": "network error"})
    key(Qt.Key.Key_D)
    assert calls[-1][1]["previous_id"] == "second"
    key(Qt.Key.Key_R)
    assert window.tray.count == 0 and not window.answer.toPlainText()
    assert not window.followup_input.text()
    key(Qt.Key.Key_H)
    assert not window.continue_button.isVisible() and not window.continue_button.isEnabled()
    key(Qt.Key.Key_Return)
    assert "previous_id" not in calls[-1][1]
    window.close()


def test_ctrl_arrows_move_folded_and_expanded_toolbar(qt_app, tmp_path):
    window = MainWindow(SolveClient("http://127.0.0.1:1"), tmp_path / "settings.json")
    window.show()
    try:
        for expanded in (False, True):
            window.dock.options.setChecked(expanded)
            wait_until(lambda: (window.height() > 100) == expanded)
            origin = window.screen().availableGeometry().topLeft() + QPoint(64, 80)
            window.move(origin)
            for key, delta in ((Qt.Key.Key_Left, QPoint(-32, 0)), (Qt.Key.Key_Right, QPoint(32, 0)),
                               (Qt.Key.Key_Up, QPoint(0, -32)), (Qt.Key.Key_Down, QPoint(0, 32))):
                before = window.pos()
                QTest.keyClick(window.dock.options, key, Qt.KeyboardModifier.ControlModifier)
                assert window.pos() == before + delta
            assert window.pos() == origin and window.options_panel.isVisible() == expanded
    finally:
        window.close()


@pytest.mark.skipif(os.name != "nt", reason="Windows global hotkeys")
def test_global_movement_only_while_toolbar_visible(qt_app, tmp_path, monkeypatch):
    registered = {}

    def register(hwnd, number, flags, key):
        registered[number] = (flags, key)
        return True

    monkeypatch.setattr(ctypes.windll.user32, "RegisterHotKey", register)
    monkeypatch.setattr(ctypes.windll.user32, "UnregisterHotKey", lambda hwnd, number: registered.pop(number))
    path = tmp_path / "settings.json"
    window = MainWindow(SolveClient("http://127.0.0.1:1"), path)
    window.show()
    try:
        dialog = SettingsDialog(window, window.prefs)
        dialog.global_move_keys.setChecked(True)
        dialog.accept()
        assert Preferences.load(path).global_move_keys and not window.prefs.global_keys
        assert set(registered.values()) == {(2, vk) for vk in (37, 38, 39, 40)}
        window.hide()
        assert not registered
        window.show()
        assert len(registered) == 4
    finally:
        window.close()
    assert not registered


@pytest.mark.skipif(os.name != "nt", reason="Windows global hotkeys")
def test_move_key_conflict_keeps_capture_and_recovers_after_release(qt_app, tmp_path, monkeypatch):
    busy = True
    registered = set()

    def register(hwnd, number, flags, key):
        if busy and key == 38:
            return False
        registered.add(number)
        return True

    monkeypatch.setattr(ctypes.windll.user32, "RegisterHotKey", register)
    monkeypatch.setattr(ctypes.windll.user32, "UnregisterHotKey", lambda hwnd, number: registered.remove(number))
    monkeypatch.setattr(ctypes, "GetLastError", lambda: 1409)
    path = tmp_path / "settings.json"
    Preferences(global_keys=True, global_move_keys=True).save(path)
    window = MainWindow(SolveClient("http://127.0.0.1:1"), path)
    window.show()
    try:
        assert window._key_retry.isActive()
        assert list(window._global.pending.values()) == ["moveWindowUp"]
        assert "Ctrl+Up" in window.dock.brand.toolTip()
        assert set(window._global.active.values()) == window._global.primary | {
            "moveWindowLeft", "moveWindowRight", "moveWindowDown"}
        busy = False
        window._key_retry.timeout.emit()
        assert not window._key_retry.isActive()
        assert len(registered) == 9
        window.hide()
        assert set(window._global.active.values()) == window._global.minimized
    finally:
        window.close()
    assert not registered


@pytest.mark.skipif(os.name != "nt", reason="Windows global hotkeys")
def test_global_keys_dispatch_from_another_window(qt_app, tmp_path, monkeypatch):
    registered = {}
    busy = True

    def register(hwnd, number, flags, key):
        if busy and key == ord("L"):
            return False
        assert number not in registered
        registered[number] = (flags, key)
        return True

    monkeypatch.setattr(ctypes.windll.user32, "RegisterHotKey", register)
    monkeypatch.setattr(ctypes.windll.user32, "UnregisterHotKey", lambda hwnd, number: registered.pop(number))
    monkeypatch.setattr(ctypes, "GetLastError", lambda: 1409)
    path = tmp_path / "settings.json"
    service = SolveClient("http://127.0.0.1:1")
    window = MainWindow(service, path)
    window.show()
    calls = []
    monkeypatch.setattr(service, "submit", lambda shots, fields: calls.append((len(shots), fields.get("previous_id"))))
    monkeypatch.setattr(window.capture, "start", lambda screen, region: window._queue_capture(shot()))

    def send(key):
        number = next(n for n, combo in registered.items() if combo == (0x4002, key))
        msg = ctypes.wintypes.MSG(message=0x0312, wParam=number, lParam=2 | key << 16)
        assert window.nativeEvent(b"windows_generic_MSG", ctypes.addressof(msg)) == (True, 0)

    other = QDialog()
    try:
        dialog = SettingsDialog(window, window.prefs)
        dialog.global_keys.setChecked(True)
        dialog.global_move_keys.setChecked(True)
        dialog.global_extra_keys.setChecked(True)
        dialog.accept()
        other.show()
        other.activateWindow()
        qt_app.processEvents()
        assert not window.isActiveWindow()
        assert Preferences.load(path) == window.prefs
        assert set(window._global.active.values()) == DEFAULTS.keys() - {"deleteLastScreenshot"}
        assert "Ctrl+L" in window.dock.brand.toolTip()
        send(13)
        send(ord("D"))
        assert not calls
        send(ord("H"))
        send(13)
        service.busy_changed.emit(True)
        send(13)
        send(ord("H"))
        assert calls == [(1, None)] and window.tray.count == 1
        service.received.emit("done", {"id": "first"})
        service.busy_changed.emit(False)
        send(ord("D"))
        assert calls[-1] == (0, "first")
        service.received.emit("done", {"id": "second"})
        busy = False
        window._key_retry.timeout.emit()
        assert set(window._global.active.values()) == DEFAULTS.keys()
        assert not window._key_retry.isActive()
        send(ord("H"))
        send(ord("H"))
        send(ord("L"))
        send(ord("D"))
        assert calls[-1] == (1, "second")
        other.setModal(True)
        other.hide()
        other.show()
        send(ord("H"))
        assert window.tray.count == 1
        other.close()
        editor = SettingsDialog(window, window.prefs)
        editor.keys["continueScreenshots"].setText("Ctrl+F8")
        editor.global_extra_keys.setChecked(False)
        editor.global_move_keys.setChecked(False)
        editor.accept()
        assert set(window._global.active.values()) == window._global.primary
        assert (0x4002, ord("D")) not in registered.values()
        assert (0x4002, 0x77) in registered.values()
    finally:
        other.close()
        window.close()
    assert not registered


def test_default_submit_after_capture_starts_an_independent_question(qt_app, tmp_path, monkeypatch):
    service = SolveClient("http://127.0.0.1:1")
    window = MainWindow(service, tmp_path / "settings.json")
    window.show()
    calls = []
    monkeypatch.setattr(service, "submit", lambda shots, fields: calls.append((shots, fields)))
    window._queue_capture(shot())
    window.solve_button.click()
    service.received.emit("delta", {"text": "previous answer"})
    service.received.emit("done", {"id": "first"})
    service.busy_changed.emit(False)
    window.followup_input.setText("old draft")
    window._queue_capture(shot())
    window._queue_capture(shot())
    assert window.tray.count == 2 and window.solve_button.text() == "独立解题\nCtrl+Enter"
    assert window.continue_button.isEnabled() and window.continue_button.text() == "继续解题\nCtrl+D"
    QTest.keyClick(window.answer, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    images, fields = calls[-1]
    assert len(images) == 2 and "previous_id" not in fields and "followup" not in fields
    assert not window.answer.toPlainText() and not window.followup_input.text()
    assert not window.continue_button.isVisible()
    service.received.emit("delta", {"text": "new answer"})
    service.received.emit("done", {"id": "new"})
    service.busy_changed.emit(False)
    QTest.keyClick(window.followup_input, Qt.Key.Key_D, Qt.KeyboardModifier.ControlModifier)
    assert calls[-1][0] == () and calls[-1][1]["previous_id"] == "new"
    assert "previous answer" not in window.answer.toPlainText()
    window.close()


def test_remove_legacy_knowledge_shortcut_without_changing_other_settings(qt_app, tmp_path):
    path = tmp_path / "settings.json"
    old = dict(DEFAULTS, toggleKnowledgePanel="Ctrl+F8", resetView="Ctrl+F9")
    Preferences(shortcuts=old, instructions="检查边界条件").save(path)
    notes = tmp_path / "notes.txt"
    notes.write_text("private notes", encoding="utf-8")
    window = MainWindow(SolveClient("http://127.0.0.1:1"), path)
    try:
        assert window.prefs.shortcuts == dict(DEFAULTS, resetView="Ctrl+F9")
        assert "Ctrl+F8" not in window._bindings and "Ctrl+K" not in window._bindings
        assert all("知识库" not in action.text() for action in window.dock.more.menu().actions())
        assert all("知识库" not in button.text() for button in window.findChildren(QPushButton))
        assert window.prefs.form()["instructions"] == "编程题优先使用 JavaScript，题目另有要求时遵循题目。\n检查边界条件"
        window.prefs.save(path)
        assert "toggleKnowledgePanel" not in path.read_text(encoding="utf-8")
        assert notes.read_text(encoding="utf-8") == "private notes"
    finally:
        window.close()


def test_answer_navigation_and_zoom(qt_app, tmp_path):
    window = MainWindow(SolveClient("http://127.0.0.1:1"), tmp_path / "settings.json")
    window.show()
    ctrl = Qt.KeyboardModifier.ControlModifier
    window._set_solving(True)
    window._apply_event("delta", {"text": "line\n" * 400})
    window._apply_event("done", {"id": "long-answer"})
    window._set_solving(False)
    wait_until(lambda: window.answer.verticalScrollBar().maximum() > 0)
    QTest.keyClick(window.answer, Qt.Key.Key_Period, ctrl)
    offset = window.answer.verticalScrollBar().value()
    assert offset > 0
    QTest.keyClick(window.answer, Qt.Key.Key_Semicolon, ctrl)
    assert window.answer.verticalScrollBar().value() < offset
    QTest.keyClick(window.answer, Qt.Key.Key_Equal, ctrl)
    assert window._font_size == 16
    QTest.keyClick(window.answer, Qt.Key.Key_0, ctrl)
    assert window._font_size == 15
    window.close()


def test_language_counts_towards_instructions_limit():
    with pytest.raises(ValueError, match="2000"):
        Preferences(instructions="a" * 2000).form()


@pytest.mark.parametrize("provider", ["api", "codex"])
def test_resume_completed_only_no_resubmit_after_reset(qt_app, tmp_path, monkeypatch, provider, desktop_storage):
    path = tmp_path / "preferences.json"
    Preferences(provider=provider, codex_model="test-vision").save(path)
    def start():
        win = MainWindow(SolveClient("http://127.0.0.1:1"), path)
        win.show()
        return win
    win = start()
    win._apply_event("delta", {"text": "上次程序 print(42)"})
    win._apply_event("done", {"id":"last","context_id":"root","rounds":2,"images":3})
    win._apply_event("delta", {"text": "未完成的回答"})
    win._apply_event("error", {"message": "断线"})
    win.close()
    assert b"print(42)" not in path.with_suffix(".session").read_bytes()
    win = start()
    calls = []
    monkeypatch.setattr(win._service, "submit", lambda imgs, fields:calls.append((imgs,fields)))
    assert win._last_id == "last" and win._folded and not win.tray.count
    assert win.continue_button.isVisible() and win.continue_button.isEnabled()
    assert "第 2 轮" in win.context_label.text() and "3 张" in win.context_label.text()
    assert "未完成" not in win.answer.source and "print(42)" in win.answer.source
    win.dock.options.click()
    assert win.options_panel.isVisible() and not win.answer_panel.isVisible()
    win.language_picker.setCurrentText("C++")
    assert win._folded and not win.answer_panel.isVisible() and not calls
    win.dock.options.click()
    assert not win.options_panel.isVisible() and not win.answer_panel.isVisible()
    QTest.keyClick(win.answer, Qt.Key.Key_D, Qt.KeyboardModifier.ControlModifier)
    assert not win._folded and calls[-1][0] == () and calls[-1][1]["previous_id"] == "last"
    win._apply_event("error", {"stage":"context_limit","message":"长度超限"})
    assert win.compact_retry.isVisible()
    win.compact_retry.setChecked(True)
    win.continue_button.click()
    assert calls[-1][1]["compact"] == "true"
    win._reset()
    win.close()
    win = start()
    assert not win._last_id and not win.continue_button.isEnabled() and not win.answer.source
    win.close()


def test_use_local_codex_matches_model_without_overwriting_manual_choice(qt_app, tmp_path):
    path = tmp_path / "settings.json"
    Preferences(codex_model="manual").save(path)
    service = SolveClient("http://127.0.0.1:1")
    window = MainWindow(service, path)
    service.codex.detect = lambda: service.codex.catalog.emit(["manual", "mine"], "mine", "已匹配本机配置。")
    dialog = SettingsDialog(window, window.prefs)
    try:
        dialog.provider.setCurrentIndex(CODEX)
        assert dialog.codex_model.currentText() == "manual" and dialog.add_model.isHidden()
        dialog.use_codex.click()
        assert dialog.codex_model.currentText() == "mine"
        assert Preferences.load(path).provider == "api" and "已匹配" in dialog.codex_status.text()
        dialog.codex_model.setCurrentText("manual")
        dialog.refresh_codex.click()
        assert dialog.codex_model.currentText() == "manual"
        dialog.use_codex.click()
        dialog.accept()
        prefs = Preferences.load(path)
        assert (prefs.provider, prefs.codex_model) == ("codex", "mine")
    finally:
        window.close()


def test_codex_switch_and_no_api_fallback(qt_app, tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    Preferences(input_mode="text").save(path)
    service = SolveClient("http://127.0.0.1:1")
    window = MainWindow(service, path)
    service.codex.detect = lambda: service.codex.catalog.emit(["vision"], "vision", "")
    dialog = SettingsDialog(window, window.prefs)
    dialog.provider.setCurrentIndex(CODEX)
    assert dialog.codex_model.currentText() == "vision" and dialog.add_model.isHidden()
    dialog.accept()
    assert Preferences.load(path).provider == "codex"
    calls = []
    monkeypatch.setattr(service.codex, "submit", lambda shots, fields: calls.append(fields))
    window._queue_capture(shot())
    window.solve_button.click()
    assert calls[0]["codex_model"] == "vision" and calls[0]["input_mode"] == "image"
    assert "extractor_id" not in calls[0] and "solver_id" not in calls[0]
    service.codex.received.emit("delta", {"text": "已答"})
    service.codex.received.emit("done", {"id": "answer"})
    service.codex.busy_changed.emit(False)
    service.codex.detect = lambda: service.codex.catalog.emit([], "", "未登录")
    change = SettingsDialog(window, window.prefs)
    change.accept()
    assert not change.result() and change.codex_status.text() == "未登录"
    change.provider.setCurrentIndex(THIRD_PARTY)
    change.accept()
    assert not window.continue_button.isEnabled() and window.tray.count == 1
    assert window.answer.source == "已答"
    restored = Preferences.load(path)
    assert restored.provider == "api" and restored.input_mode == "text"
    assert restored.codex_model == "vision" and "codex_model" not in restored.form()
    window.close()


def test_api_presets_are_editable_and_keep_credentials_separate(qt_app, tmp_path):
    window = MainWindow(SolveClient("http://127.0.0.1:1"), tmp_path / "settings.json")
    dialog = SettingsDialog(window, window.prefs)
    dialog.provider.setCurrentIndex(OFFICIAL)
    assert dialog.solver.currentIndex() == -1
    dialog.accept()
    assert not dialog.result() and "先添加官方 API" in dialog.route_hint.text()
    editor = ModelDialog(dialog, {})
    assert editor.preset.currentData() == "deepseek" and editor.preset.findData("custom") == -1
    editor.preset.setCurrentIndex(editor.preset.findData("qwen"))
    assert editor.url.text() == "https://dashscope.aliyuncs.com/compatible-mode/v1"
    assert editor.model.text() == "qwen3-vl-plus" and editor.vision.isChecked()
    assert editor.headers.isHidden() and editor.extra.isHidden()
    editor.key.setText("example-key")
    editor.url.setText("https://demo.cn-beijing.maas.aliyuncs.com/api/v1")
    editor.accept()
    assert not editor.result() and "/compatible-mode/v1" in editor.error.text()
    editor.url.setText("https://demo.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/chat/completions")
    editor.accept()
    assert not editor.result() and "/chat/completions" in editor.error.text()
    editor.url.setText("https://demo.cn-beijing.maas.aliyuncs.com/compatible-mode/v1")
    editor.model.setText("my-vision-endpoint")
    assert not editor.vision.isChecked() and "纯文字" in editor.vision_hint.text()
    editor.vision.setChecked(True)
    editor.headers.setPlainText('{"X-Org":"example"}')
    editor.accept()
    assert editor.result() and editor.profile["name"] == "my-vision-endpoint"
    edit = ModelDialog(dialog, editor.profile)
    assert edit.preset.currentData() == "qwen" and edit.vision.isChecked()
    assert edit.url.text() == editor.url.text() and edit.key.text() == "example-key"
    assert edit.headers.toPlainText()
    edit.preset.setCurrentIndex(edit.preset.findData("deepseek"))
    assert not edit.key.text() and not edit.headers.toPlainText()
    assert edit.model.text() == "deepseek-flash" and edit.vision.isChecked()
    assert edit.url.text() == "https://api.deepseek.com"
    edit.model.setText("deepseek-v4-pro")
    assert not edit.vision.isChecked()
    dialog.region.setCurrentIndex(dialog.region.findData("global"))
    overseas = ModelDialog(dialog, {})
    overseas.preset.setCurrentIndex(overseas.preset.findData("qwen"))
    assert overseas.url.text() == "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"
    window.close()


def test_official_and_third_party_profiles_survive_switch_and_reopen(qt_app, tmp_path, desktop_storage):
    path = tmp_path / "settings.json"
    official, qwen, third = (str(uuid4()) for _ in range(3))
    base = {"region": "cn", "name": "DeepSeek", "model": "deepseek-flash", "vision": True}
    workspace = "https://demo.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"
    original = Preferences(solver_id=third, models={
        official: {**base, "base_url": "https://api.deepseek.com", "api_key": "official-example"},
        qwen: {**base, "base_url": workspace, "name": "Qwen", "model": "qwen3-vl-plus"},
        third: {**base, "base_url": workspace, "api_key": "third-example"},
    })
    original.save(path)
    window = MainWindow(SolveClient("http://127.0.0.1:1"), path)
    dialog = SettingsDialog(window, window.prefs)
    assert dialog.provider.count() == 3 and dialog.provider.currentIndex() == THIRD_PARTY
    assert dialog.solver.currentData() == third and dialog.solver.findData(official) == -1
    existing = ModelDialog(dialog, dialog.draft.models[third])
    assert existing.preset.currentData() == "bailian" and existing.key.text() == "third-example"
    editor = ModelDialog(dialog, {})
    assert editor.preset.findData("deepseek") == -1 and not editor.key.text() and not editor.url.text()
    editor.preset.setCurrentIndex(editor.preset.findData("bailian"))
    assert editor.url.text().endswith("/compatible-mode/v1") and not editor.model.text()
    assert not editor.vision.isChecked()
    dialog.provider.setCurrentIndex(OFFICIAL)
    assert dialog.solver.findData(third) == -1 and dialog.solver.findData(qwen) >= 0
    dialog.solver.setCurrentIndex(dialog.solver.findData(official))
    assert ModelDialog(dialog, dialog.draft.models[official]).key.text() == "official-example"
    dialog.provider.setCurrentIndex(THIRD_PARTY)
    assert dialog.solver.currentData() == third
    dialog.accept()
    assert Preferences.load(path).context_key() == original.context_key()
    change = SettingsDialog(window, window.prefs)
    change.provider.setCurrentIndex(OFFICIAL)
    change.solver.setCurrentIndex(change.solver.findData(official))
    change.accept()
    saved = Preferences.load(path)
    assert saved.models == original.models and saved.form()["solver_id"] == official
    assert saved.context_key() != original.context_key()
    reopened = SettingsDialog(window, saved)
    assert reopened.provider.currentIndex() == OFFICIAL and reopened.solver.currentData() == official
    window.close()


def test_switch_between_text_and_image_solvers(qt_app, tmp_path, monkeypatch):
    service = SolveClient("http://127.0.0.1:1")
    service.capabilities = {"extractor_configured": False}
    window = MainWindow(service, tmp_path / "settings.json")
    dialog = SettingsDialog(window, window.prefs)
    dialog.provider.setCurrentIndex(OFFICIAL)

    def add_preset(editor):
        editor.preset.setCurrentIndex(editor.preset.findData("qwen"))
        editor.key.setText("example-key")
        editor.accept()
        return editor.result()

    monkeypatch.setattr(ModelDialog, "exec", add_preset)
    dialog.draft.models["text"] = {"name": "文字", "model": "text-only", "vision": False, "region": "cn",
                                   "preset": "official"}
    dialog._fill_models("text", "")
    assert not dialog.route.isEnabled() and "未配置" in dialog.route_hint.text()
    dialog._edit_model("")
    image = dialog.solver.currentData()
    assert dialog.draft.models[image]["model"] == "qwen3-vl-plus"
    assert dialog.route.currentData() == "image" and dialog.extractor.isHidden()
    dialog.solver.setCurrentIndex(dialog.solver.findData("text"))
    assert dialog.route.currentData() == "text" and not dialog.extractor.isHidden()
    dialog.extractor.setCurrentIndex(dialog.extractor.findData(image))
    assert "未配置" not in dialog.route_hint.text()
    dialog.solver.setCurrentIndex(dialog.solver.findData(image))
    assert dialog.route.currentData() == "image" and dialog.extractor.isHidden()
    dialog.draft.solver_id = image
    dialog.draft.input_mode = "text"
    restored = SettingsDialog(window, dialog.draft)
    assert restored.route.currentData() == "text" and not restored.extractor.isHidden()
    window.close()


def test_custom_model_profile_protected_and_routed(qt_app, tmp_path, desktop_storage):
    path = tmp_path / "settings.json"
    window = MainWindow(SolveClient("http://127.0.0.1:1"), path)
    dialog = SettingsDialog(window, window.prefs)
    editor = ModelDialog(dialog, {})
    editor.preset.setCurrentIndex(editor.preset.findData("custom"))
    editor.advanced.click()
    assert not editor.headers.isHidden() and not editor.extra.isHidden()
    editor.url.setText("https://example.test/v1")
    editor.key.setText("unit-test-private-value")
    editor.name.setText("Test")
    editor.model.setText("model-1")
    editor.headers.setPlainText('{"X-Org": 42}')
    editor.accept()
    assert not editor.result()
    editor.headers.setPlainText('{"X-Org":"test-header"}')
    editor.extra.setPlainText('{"messages": []}')
    editor.accept()
    assert not editor.result()
    editor.extra.setPlainText('{"temperature": 0.2}')
    editor.accept()
    assert editor.result()
    uid = str(uuid4())
    dialog.draft.models[uid] = {**editor.profile, "region": "cn"}
    dialog._fill_models(uid, "")
    assert not dialog.route.isEnabled() and dialog.route.currentData() == "text"
    assert dialog.extractor.count() == 1
    dialog.region.setCurrentIndex(1)
    assert dialog.solver.count() == 1
    dialog.region.setCurrentIndex(0)
    dialog.solver.setCurrentIndex(dialog.solver.findData(uid))
    dialog.accept()
    saved = path.read_text(encoding="utf-8")
    assert "unit-test-private-value" not in saved and "test-header" not in saved
    loaded = Preferences.load(path)
    assert loaded.models[uid]["api_key"] == "unit-test-private-value"
    assert loaded.form()["solver_id"] == uid
    assert "unit-test-private-value" not in str(loaded.form())
    window.close()


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS Keychain")
def test_mac_keychain_failure_never_writes_plaintext(tmp_path, desktop_storage, monkeypatch):
    from keyring.backends.macOS import Keyring
    from keyring.errors import KeyringLocked
    from codemate_client.preferences import settings_file

    monkeypatch.setenv("HOME", str(tmp_path))
    path = settings_file()
    assert path == tmp_path / "Library/Application Support/CodeMate/settings.json"
    prefs = Preferences(models={"test": {"api_key": "example-secret"}})
    prefs.save(path)
    saved = path.read_bytes()
    assert b"models_keychain" in saved and b"example-secret" not in saved
    assert Preferences.load(path).models == prefs.models
    desktop_storage.clear()
    with pytest.raises(ValueError, match="钥匙串"):
        Preferences.load(path)
    assert not desktop_storage

    def denied(*args):
        raise KeyringLocked()

    monkeypatch.setattr(Keyring, "set_password", denied)
    with pytest.raises(ValueError, match="钥匙串"):
        prefs.save(path)
    assert path.read_bytes() == saved


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS screen capture")
def test_mac_denied_capture_then_clipboard(qt_app, tmp_path, monkeypatch):
    from codemate_client import capture

    requests = []
    monkeypatch.setattr(capture, "mac_capture_access", lambda: requests.append(True))
    window = MainWindow(SolveClient("http://127.0.0.1:1"), tmp_path / "settings.json")
    window.show()
    try:
        assert not requests
        window.dock.options.click()
        assert not window.privacy_toggle.isVisible()
        window.area_button.click()
        assert requests == [True] and "录制" in window.capture_notice.text()
        assert window.isVisible() and not window._capturing and not window.tray.count
        monkeypatch.setattr(QApplication, "clipboard", lambda: SimpleNamespace(image=shot))
        window.dock.paste.trigger()
        assert window.tray.count == 1 and window.capture_notice.isHidden()
        window._set_solving(True)
        assert not window.dock.paste.isEnabled()
        assert len(requests) == 1
    finally:
        window.close()


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS shortcut translation")
def test_mac_modifier_translation_and_global_bindings(qt_app, monkeypatch):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QKeyEvent
    from codemate_client.mac_hotkeys import mac_key
    from codemate_client.shortcuts import _sequence, invalid_keys, keystroke

    monkeypatch.setattr(QGuiApplication, "platformName", lambda: "cocoa")
    ctrl = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_H, Qt.KeyboardModifier.MetaModifier)
    cmd = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_H, Qt.KeyboardModifier.ControlModifier)
    assert keystroke(ctrl) == "Ctrl+H" and keystroke(cmd) == "Cmd+H"
    assert not invalid_keys(dict(DEFAULTS, captureScreenshot="Cmd+H"))
    assert mac_key(_sequence("Ctrl+H")[0]) == (4, 4096)
    assert mac_key(_sequence("Cmd+H")[0]) == (4, 256)
    assert len({mac_key(_sequence(key)[0]) for key in DEFAULTS.values()}) == len(DEFAULTS)
    with pytest.raises(ValueError):
        mac_key(_sequence("X")[0])


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS global shortcuts")
def test_mac_global_retry_cleanup_and_held_key(qt_app, tmp_path, monkeypatch):
    from codemate_client import mac_hotkeys

    registered = {}
    busy = True

    class FakeHotKeys:
        def __init__(self, dispatch):
            self.dispatch = dispatch

        def register(self, number, combo):
            if busy and combo.key() == Qt.Key.Key_Left:
                return False
            assert number not in registered
            registered[number] = combo
            return True

        def unregister(self, number):
            del registered[number]

        def close(self):
            assert not registered

    monkeypatch.setattr(mac_hotkeys, "MacHotKeys", FakeHotKeys)
    path = tmp_path / "settings.json"
    Preferences(global_keys=True, global_move_keys=True).save(path)
    window = MainWindow(SolveClient("http://127.0.0.1:1"), path)
    calls = []
    monkeypatch.setattr(window, "_perform", calls.append)
    window.show()
    try:
        keys = window._global
        assert list(keys.pending.values()) == ["moveWindowLeft"]
        busy = False
        window._retry_global_keys()
        assert not keys.pending and len(registered) == 9
        press = next(n for n, name in keys.active.items() if name == "processScreenshots")
        keys.mac.dispatch(press, False)
        keys.mac.dispatch(press, True)
        wait_until(lambda: calls)
        assert calls == ["processScreenshots"]
        window.hide()
        assert set(keys.active.values()) == keys.minimized
        window.show()
        assert len(registered) == 9
    finally:
        window.close()
    assert not registered
