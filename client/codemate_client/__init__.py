"""CodeMate desktop screenshot workspace."""

from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parents[2] / "server"
SERVER_PYTHON = SERVER_DIR / ".venv/Scripts/python.exe"
if not SERVER_PYTHON.is_file():
    SERVER_PYTHON = SERVER_DIR.parent / "runtime/python.exe"
