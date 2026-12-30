"""CodeMate desktop screenshot workspace."""

import sys
from pathlib import Path

MAC_APP = sys.platform == "darwin" and getattr(sys, "frozen", False)
SERVER_DIR = Path(__file__).resolve().parents[2] / "server"
if MAC_APP:
    # The same signed executable dispatches the GUI and both private workers.
    SERVER_DIR = Path(sys.executable).parent
    SERVER_PYTHON = Path(sys.executable)
elif sys.platform == "win32":
    SERVER_PYTHON = SERVER_DIR / ".venv/Scripts/python.exe"
    if not SERVER_PYTHON.is_file():
        SERVER_PYTHON = SERVER_DIR.parent / "runtime/python.exe"
else:
    SERVER_PYTHON = SERVER_DIR / ".venv/bin/python"
