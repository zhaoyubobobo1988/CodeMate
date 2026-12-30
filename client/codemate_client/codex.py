import json
from base64 import b64encode

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from . import MAC_APP, SERVER_DIR, SERVER_PYTHON


class CodexBridge(QObject):
    catalog = Signal(list, str, str)
    received = Signal(str, object)
    busy_changed = Signal(bool)

    def __init__(self, parent):
        super().__init__(parent)
        self.process = QProcess(self)
        self.process.setWorkingDirectory(str(SERVER_DIR))
        self.process.setProgram(str(SERVER_PYTHON))
        self.process.setArguments(["--codex-bridge"] if MAC_APP else ["-u", "-m", "codemate.codex"])
        self.process.setStandardErrorFile(QProcess.nullDevice())
        self.process.readyReadStandardOutput.connect(self._read)
        self.process.errorOccurred.connect(self._failed)
        self.process.finished.connect(self._failed)
        self.timeout = QTimer(self)
        self.timeout.setSingleShot(True)
        self.timeout.timeout.connect(self._expired)
        self.operation = ""
        self.buffer = bytearray()

    def detect(self):
        if not self.operation:
            self._request("models")

    def submit(self, screenshots, fields):
        if self.operation:
            self.received.emit("error", {"message": "正在检测 Codex，请稍后再提交。"})
            return
        self.busy_changed.emit(True)
        self._request("solve", fields=fields, images=[b64encode(s.content).decode("ascii") for s in screenshots])

    def _request(self, op, **payload):
        self.operation = op
        if self.process.state() == QProcess.ProcessState.NotRunning:
            self.buffer.clear()
            self.process.start()
        self.timeout.start(30_000 if op == "models" else 180_000)
        self.process.write(json.dumps({"op": op, **payload}).encode() + b"\n")

    def _read(self):
        self.buffer.extend(bytes(self.process.readAllStandardOutput()))
        while (end := self.buffer.find(b"\n")) != -1:
            data = json.loads(self.buffer[:end])
            del self.buffer[:end + 1]
            event = data.pop("event")
            if event == "delta":
                self.timeout.start()
            if event in ("done", "models", "error"):
                self._finish(event, data)
            elif self.operation == "solve":
                self.received.emit(event, data)

    def _finish(self, event, data):
        self.timeout.stop()
        op, self.operation = self.operation, ""
        if op == "models":
            self.catalog.emit(data.get("models", []), data.get("default", ""), data.get("message", ""))
        elif op == "solve":
            self.received.emit(event, data)
            self.busy_changed.emit(False)

    def _failed(self):
        if self.operation:
            self._finish("error", {"message": "本机 Codex 连接失败。请检查安装、登录和版本，再重新检测。"})

    def _expired(self):
        self._finish("error", {"message": "Codex 响应超时，请检查网络和登录状态。"})
        self.close()

    def close(self):
        self.operation = ""
        self.timeout.stop()
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.closeWriteChannel()
            if not self.process.waitForFinished(1500):
                self.process.kill()
                self.process.waitForFinished(1000)
