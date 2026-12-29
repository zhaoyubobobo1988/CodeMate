import json
from collections.abc import Sequence

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtNetwork import (
    QHttpMultiPart, QHttpPart, QNetworkAccessManager, QNetworkProxy, QNetworkReply, QNetworkRequest,
)

from .capture import Screenshot
from .codex import CodexBridge

DEFAULT_SERVER_URL = "http://127.0.0.1:8765"
HTTP_STATUS = QNetworkRequest.Attribute.HttpStatusCodeAttribute


class ServerEvents:
    _required_text = {"delta": "text", "question": "problem_statement", "error": "message", "done": "id"}

    def __init__(self) -> None:
        self._buffer = bytearray()
        self._event = ""
        self._data: list[bytes] = []

    def feed(self, chunk: bytes) -> list[tuple[str, dict]]:
        self._buffer.extend(chunk)
        events = []
        while (end := self._buffer.find(b"\n")) != -1:
            line = bytes(self._buffer[:end]).removesuffix(b"\r")
            del self._buffer[:end + 1]
            if line.startswith(b"event:"):
                self._event = line[6:].strip().decode("ascii")
            elif line.startswith(b"data:"):
                self._data.append(line[5:].removeprefix(b" "))
            elif not line and self._data:
                payload = json.loads(b"\n".join(self._data))
                if not self._event or not isinstance(payload, dict):
                    raise ValueError("异常的 SSE 事件")
                field = self._required_text.get(self._event)
                if field and not isinstance(payload.get(field), str):
                    raise ValueError("SSE 事件缺少文本字段")
                events.append((self._event, payload))
                self._event = ""
                self._data.clear()
        return events


class SolveClient(QObject):
    received = Signal(str, object)
    busy_changed = Signal(bool)
    health_changed = Signal(str, str)

    def __init__(self, base_url: str = DEFAULT_SERVER_URL, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._base_url = base_url.rstrip("/")
        self._network = QNetworkAccessManager(self)
        self._network.setProxy(QNetworkProxy(QNetworkProxy.ProxyType.NoProxy))
        self._network.setRedirectPolicy(QNetworkRequest.RedirectPolicy.SameOriginRedirectPolicy)
        self._reply: QNetworkReply | None = None
        self._events = ServerEvents()
        self._error_body = bytearray()
        self._terminal = False
        self.profiles_supported = False
        self.capabilities = {}
        self.codex = CodexBridge(self)
        self.codex.received.connect(self.received)
        self.codex.busy_changed.connect(self.busy_changed)

    def check_health(self) -> None:
        request = QNetworkRequest(QUrl(f"{self._base_url}/health"))
        request.setTransferTimeout(2500)
        reply = self._network.get(request)
        reply.finished.connect(lambda: self._report_health(reply))

    def _report_health(self, reply: QNetworkReply) -> None:
        try:
            status = json.loads(bytes(reply.readAll()))
            if reply.attribute(HTTP_STATUS) != 200 or status["status"] != "ok":
                raise ValueError("health endpoint reported a failure")
            self.profiles_supported = bytes(reply.rawHeader("X-CodeMate-Profiles")) == b"1"
            self.capabilities = status
            if status["image_solver_configured"]:
                self.health_changed.emit("服务在线", "ready")
            else:
                self.health_changed.emit("服务在线 · 模型待配置", "pending")
        except (ValueError, KeyError, TypeError):
            self.profiles_supported = False
            self.capabilities = {}
            self.health_changed.emit("服务未连接", "offline")
        finally:
            reply.deleteLater()

    def submit(self, screenshots: Sequence[Screenshot], fields: dict[str, str]) -> None:
        if self._reply is not None:
            raise RuntimeError("A solution is already in progress")
        if "codex_model" in fields:
            self.codex.submit(screenshots, fields)
            return
        request = QNetworkRequest(QUrl(f"{self._base_url}/api/solutions"))
        request.setRawHeader(b"Accept", b"text/event-stream")
        request.setTransferTimeout(180_000)

        form = QHttpMultiPart(QHttpMultiPart.ContentType.FormDataType)
        for name, value in fields.items():
            part = QHttpPart()
            part.setRawHeader(b"Content-Disposition", f'form-data; name="{name}"'.encode("ascii"))
            part.setBody(value.encode("utf-8"))
            form.append(part)
        for index, screenshot in enumerate(screenshots, start=1):
            part = QHttpPart()
            part.setRawHeader(
                b"Content-Disposition",
                f'form-data; name="screenshots"; filename="shot-{index:02d}.png"'.encode("ascii"),
            )
            part.setRawHeader(b"Content-Type", b"image/png")
            part.setBody(screenshot.content)
            form.append(part)

        self._events = ServerEvents()
        self._error_body.clear()
        self._terminal = False
        reply = self._network.post(request, form)
        self._reply = reply
        form.setParent(reply)
        reply.readyRead.connect(self._read)
        reply.finished.connect(self._finish)
        self.busy_changed.emit(True)

    def _read(self) -> None:
        reply = self._reply
        if reply is None:
            return
        chunk = bytes(reply.readAll())
        if reply.attribute(HTTP_STATUS) != 200:
            self._error_body.extend(chunk)
            return
        if self._terminal:
            return
        try:
            for event, data in self._events.feed(chunk):
                self.received.emit(event, data)
                if event in {"done", "error"}:
                    self._terminal = True
                    break
        except ValueError:
            self._terminal = True
            self.received.emit("error", {"message": "服务端返回了无效的解题流"})
            if reply.isRunning():
                reply.abort()

    def _finish(self) -> None:
        reply = self._reply
        self._read()
        if not self._terminal:
            status = reply.attribute(HTTP_STATUS)
            if status == 200:
                message = "连接在答案完成前断开，已收到的内容会保留。"
            elif status is None:
                message = f"连不上本地解题服务，请检查 {QUrl(self._base_url).port()} 端口的服务状态。"
                self.health_changed.emit("服务未连接", "offline")
            else:
                message = f"服务端返回 HTTP {status}"
                try:
                    detail = json.loads(self._error_body)["detail"]
                except (ValueError, KeyError, TypeError):
                    detail = None
                if isinstance(detail, str):
                    message = detail
            self.received.emit("error", {"message": message})
        self._reply = None
        reply.deleteLater()
        self.busy_changed.emit(False)
