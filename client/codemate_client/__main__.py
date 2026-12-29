from http.client import HTTPConnection, HTTPException
import socket
import subprocess
import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from . import SERVER_DIR, SERVER_PYTHON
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
    worker = subprocess.Popen(
        [SERVER_PYTHON, "-m", "uvicorn", "codemate.app:app",
         "--host", "127.0.0.1", "--port", str(port)],
        cwd=SERVER_DIR, creationflags=subprocess.CREATE_NO_WINDOW,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    return f"http://127.0.0.1:{port}", worker


def main() -> int:
    packaged = "--app" in sys.argv
    url, started = start_local_server(reuse=not packaged) if "--local-server" in sys.argv else (DEFAULT_SERVER_URL, None)
    app = QApplication(sys.argv)
    app.setApplicationName("CodeMate")
    app.setWindowIcon(app_icon())
    app.setStyle("Fusion")
    service = SolveClient(url, parent=app)
    window = MainWindow(service)
    if "--workspace" not in sys.argv:
        window.set_floating(True)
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
    result = app.exec()
    if started is not None and (packaged or url != DEFAULT_SERVER_URL) and started.poll() is None:
        started.terminate()
        started.wait()
    return result


if __name__ == "__main__":
    raise SystemExit(main())
