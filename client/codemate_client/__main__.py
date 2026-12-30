from http.client import HTTPConnection, HTTPException
import socket
import subprocess
import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from . import MAC_APP, SERVER_DIR, SERVER_PYTHON
from .controls import app_icon
from .preferences import settings_file
from .transport import DEFAULT_SERVER_URL, SolveClient
from .window import MainWindow


def start_local_server(*, reuse=True):
    port = 8765
    # Old builds leave a server running after the window closes. Never send a
    # follow-up to one that does not persist the full input of every turn.
    with socket.socket() as listener:
        try:
            listener.bind(("127.0.0.1", port))
        except OSError:
            if reuse:
                probe = HTTPConnection("127.0.0.1", port, timeout=1)
                try:
                    probe.request("GET", "/health")
                    health = probe.getresponse()
                    if health.status == 200 and health.getheader("X-CodeMate-Context") == "1":
                        return DEFAULT_SERVER_URL, None
                except (OSError, HTTPException):
                    # An unrelated listener is not a CodeMate backend.
                    pass
                finally:
                    probe.close()
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
    args = (["--server", str(port)] if MAC_APP else
            ["-m", "uvicorn", "codemate.app:app", "--host", "127.0.0.1", "--port", str(port)])
    worker = subprocess.Popen(
        [SERVER_PYTHON, *args],
        cwd=SERVER_DIR, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    return f"http://127.0.0.1:{port}", worker


def main() -> int:
    packaged = "--app" in sys.argv
    app = QApplication(sys.argv)
    app.setApplicationName("CodeMate")
    app.setWindowIcon(app_icon())
    app.setStyle("Fusion")
    url, started = start_local_server(reuse=not packaged) if "--local-server" in sys.argv else (DEFAULT_SERVER_URL, None)
    try:
        return run_window(app, url, started, packaged)
    finally:
        owned = packaged or sys.platform == "darwin" or url != DEFAULT_SERVER_URL
        if started is not None and owned and started.poll() is None:
            started.terminate()
            try:
                started.wait(timeout=3)
            except subprocess.TimeoutExpired:
                started.kill()
                started.wait()


def run_window(app, url, started, packaged):
    service = SolveClient(url, parent=app)
    window = MainWindow(service)
    window.show()
    if packaged and not settings_file().exists():
        QTimer.singleShot(0, window.open_settings)
    if started is not None:
        timer = QTimer(app)

        def check_started():
            if service.capabilities or started.poll() is not None:
                timer.stop()
            else:
                service.check_health()

        timer.timeout.connect(check_started)
        timer.start(500)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
