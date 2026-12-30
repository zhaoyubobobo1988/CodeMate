"""Build a self-contained CodeMate.app and ZIP for the current Mac architecture."""
import os
import platform
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "dist"
BUILD = ROOT / "build/macos"


def run(*args, **options):
    subprocess.run(args, cwd=ROOT, check=True, **options)


def build():
    if sys.platform != "darwin":
        raise SystemExit("Build on macOS.")
    OUT.mkdir(exist_ok=True)
    BUILD.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=BUILD) as work:
        staging = Path(work)
        python = staging / "venv/bin/python"
        run("uv", "venv", "--python", "3.12", python.parents[1])
        requirements = staging / "requirements.txt"
        with requirements.open("wb") as file:
            for project in ("client", "server"):
                groups = ["--group", "mac-build"] if project == "client" else []
                run("uv", "export", "--project", project, "--locked", "--no-emit-project",
                    "--no-dev", "--no-header", *groups, stdout=file)
        run("uv", "pip", "install", "--python", python, "--only-binary", ":all:",
            "--require-hashes", "--link-mode", "copy", "-r", requirements)
        run(python, "-I", "-m", "PyInstaller", "--distpath", staging,
            "--workpath", staging / "work", ROOT / "tools/macos/CodeMate.spec",
            env={**os.environ, "PYINSTALLER_CONFIG_DIR": str(BUILD / "cache")})
        app = staging / "CodeMate.app"
        run("codesign", "--verify", "--deep", "--strict", app)
        for path in app.rglob("*"):
            if (path.name.startswith(".env") or ".sqlite3" in path.name or
                    path.name in {"settings.json", "settings.session", "auth.json", "config.toml"} or
                    path.suffix in {".key", ".db", ".log"}):
                raise ValueError(f"Unexpected local file in app: {path.relative_to(app)}")
        archive = staging / f"CodeMate-macOS-{platform.machine()}.zip"
        run("ditto", "-c", "-k", "--keepParent", app, archive)
        with zipfile.ZipFile(archive) as data:
            if bad := data.testzip():
                raise ValueError(bad)
        target = OUT / app.name
        if target.exists():
            target.rename(staging / "previous.app")
        app.rename(target)
        archive.replace(OUT / archive.name)
        print(target)
        print(OUT / archive.name)


if __name__ == "__main__":
    build()
