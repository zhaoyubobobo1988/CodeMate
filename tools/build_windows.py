"""Build the Windows x64 installer and portable ZIP from the same clean staging tree."""
import os
import shutil
import struct
import subprocess
import tempfile
import zipfile
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "dist"
WINDOWS = ROOT / "tools/windows"


def write_icon(target):
    svg = QSvgRenderer(str(ROOT / "client/codemate_client/codemate.svg"))
    if not svg.isValid():
        raise ValueError("Invalid application icon")
    sizes = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)
    directory = bytearray(struct.pack("<HHH", 0, 1, len(sizes)))
    pixels = bytearray()
    for size in sizes:
        image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        with QPainter(image) as painter:
            svg.render(painter)
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        if not image.save(buffer, "PNG"):
            raise ValueError("Could not encode application icon")
        png = buffer.data()
        # ICO uses zero for a 256 px dimension.
        directory += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32,
                                 len(png), 6 + 16 * len(sizes) + len(pixels))
        pixels.extend(bytes(png))
    target.write_bytes(directory + pixels)


def compile_launcher(folder):
    tmp = folder.parent
    write_icon(tmp / "CodeMate.ico")
    vswhere = Path(os.environ["ProgramFiles(x86)"]) / "Microsoft Visual Studio/Installer/vswhere.exe"
    vs = subprocess.check_output(
        [vswhere, "-latest", "-products", "*", "-requires", "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
         "-property", "installationPath", "-utf8"], encoding="utf-8").strip()
    vcvars = Path(vs) / "VC/Auxiliary/Build/vcvars64.bat"
    env = subprocess.check_output(f'cmd.exe /d /u /c call "{vcvars}" >nul && set', encoding="utf-16-le")
    os.environ.update(line.split("=", 1) for line in env.splitlines() if "=" in line and not line.startswith("="))
    subprocess.run(["rc.exe", "/nologo", "/fo", "launcher.res", WINDOWS / "launcher.rc"], cwd=tmp, check=True)
    subprocess.run(["cl.exe", "/nologo", "/utf-8", "/std:c++17", "/O2", "/MT", "/EHsc", WINDOWS / "launcher.cpp",
                    "launcher.res", "user32.lib", "/link", "/SUBSYSTEM:WINDOWS", "/OUT:CodeMate/CodeMate.exe",
                    "/MANIFEST:EMBED", f"/MANIFESTINPUT:{WINDOWS / 'launcher.manifest'}"],
                   cwd=tmp, check=True)


def build_installer(folder):
    cached = Path(os.environ["LOCALAPPDATA"]) / "electron-builder/Cache"
    compiler = shutil.which("makensis") or next(cached.glob("nsis-*/*/makensis.exe"), None)
    if not compiler:
        raise SystemExit("Add NSIS 3 makensis.exe to PATH.")
    # Uninstall only files shipped by this build, never a user's data directory.
    with (folder.parent / "remove-files.nsh").open("w", encoding="utf-8-sig") as manifest:
        for path in sorted(folder.rglob("*"), reverse=True):
            relative = str(path.relative_to(folder)).replace("$", "$$")
            operation = "RMDir" if path.is_dir() else "Delete"
            print(f'{operation} "$INSTDIR\\{relative}"', file=manifest)
    subprocess.run([compiler, "/V2", "/INPUTCHARSET", "UTF8", "/NOCD", WINDOWS / "setup.nsi"],
                   cwd=folder.parent, check=True)
    installer = folder.parent / "CodeMate-Setup-x64.exe"
    installer.replace(OUT / installer.name)
    print(OUT / installer.name)


def stage(folder):
    python = Path(subprocess.check_output(
        ["uv", "python", "find", "--managed-python", "3.12"], text=True).strip())
    runtime = folder / "runtime"
    runtime.mkdir(parents=True)
    for pattern in ("python*.exe", "*.dll", "LICENSE.txt"):
        for source in python.parent.glob(pattern):
            shutil.copyfile(source, runtime / source.name)
    for name in ("DLLs", "Lib"):
        shutil.copytree(python.parent / name, runtime / name,
                        ignore=shutil.ignore_patterns("site-packages", "__pycache__", "*.pyc"))
    requirements = folder.parent / "requirements.txt"
    with requirements.open("wb") as file:
        for project, package in (("client", "codemate_client"), ("server", "codemate")):
            source = ROOT / project / package
            target = folder / project / package
            target.mkdir(parents=True)
            for item in source.iterdir():
                if item.suffix in {".py", ".svg", ".qss"}:
                    shutil.copyfile(item, target / item.name)
            subprocess.run(["uv", "export", "--locked", "--no-dev", "--no-emit-project", "--no-header"],
                           cwd=source.parent, stdout=file, check=True)
    packages = runtime / "Lib/site-packages"
    subprocess.run(["uv", "pip", "install", "--python", runtime / "python.exe", "--require-hashes",
                    "--only-binary", ":all:", "--link-mode", "copy", "--target", packages,
                    "-r", requirements],
                   check=True)
    # uv's generated CLI launchers embed the absolute staging path. CodeMate
    # imports the packages and starts uvicorn as a module, never via these stubs.
    for stub in (packages / "bin").glob("*.exe"):
        stub.unlink()
    # Some wheels ship bytecode for the build machine's Python version.
    for cache in packages.rglob("__pycache__"):
        for bytecode in cache.glob("*.pyc"):
            bytecode.unlink()
        cache.rmdir()
    compile_launcher(folder)
    shutil.copyfile(ROOT / "tools/试用说明.txt", folder / "使用说明.txt")


def build():
    if os.name != "nt":
        raise SystemExit("Build on Windows x64.")
    OUT.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        folder = Path(tmp) / "CodeMate"
        stage(folder)
        name = "CodeMate-Windows-x64.zip"
        archive = folder.parent / name
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=5) as output:
            for path in sorted(folder.rglob("*")):
                if not path.is_file():
                    continue
                relative = path.relative_to(folder)
                name_lower = path.name.lower()
                if (name_lower.startswith(".env") or ".sqlite3" in name_lower
                        or name_lower in {"auth.json", "settings.json", "settings.session", "notes.txt", "config.toml"}
                        or path.suffix.lower() in {".db", ".log", ".pyc", ".key"}
                        or "__pycache__" in relative.parts):
                    raise ValueError(f"Private or generated file in Windows payload: {relative}")
                output.write(path, path.relative_to(folder.parent))
        with zipfile.ZipFile(archive) as z:
            bad = z.testzip()
            if bad:
                raise ValueError(bad)
            print(len(z.namelist()), "files. Archive verified.")
        build_installer(folder)
        archive.replace(OUT / name)
        print(OUT / name)


if __name__ == "__main__":
    build()
