"""PyInstaller recipe. Only ship application code, styles, icons and dependency data."""
import subprocess
import tomllib
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, copy_metadata
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

root = Path(SPECPATH).parents[1]
client = root / "client"
assets = client / "codemate_client"
version = tomllib.loads((client / "pyproject.toml").read_text())["project"]["version"]

iconset = Path(workpath) / "CodeMate.iconset"
iconset.mkdir(parents=True, exist_ok=True)
icon = iconset.with_suffix(".icns")
svg = QSvgRenderer(str(assets / "codemate.svg"))
if not svg.isValid():
    raise ValueError("Invalid CodeMate icon")
for points in (16, 32, 128, 256, 512):
    for scale, suffix in ((1, ""), (2, "@2x")):
        size = points * scale
        image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        with QPainter(image) as painter:
            svg.render(painter)
        if not image.save(str(iconset / f"icon_{points}x{points}{suffix}.png")):
            raise ValueError("Cannot render CodeMate icon")
subprocess.run(["iconutil", "-c", "icns", "-o", icon, iconset], check=True)

data = [(str(assets / pattern), "codemate_client") for pattern in ("*.qss", "*.svg")]
for package in ("ziamath", "ziafont", "latex2mathml"):
    data += collect_data_files(package)
data += copy_metadata("latex2mathml")
analysis = Analysis(
    [str(Path(SPECPATH) / "launcher.py")],
    pathex=[str(client), str(root / "server")],
    datas=data,
    hiddenimports=["ziamath.fonts", "ziafont.fonts", "uvicorn.loops.asyncio",
                   "uvicorn.lifespan.on", "uvicorn.protocols.http.h11_impl"],
)
pyz = PYZ(analysis.pure)
exe = EXE(pyz, analysis.scripts, [], exclude_binaries=True, name="CodeMate", console=False)
files = COLLECT(exe, analysis.binaries, analysis.datas, name="CodeMate")
app = BUNDLE(
    files, name="CodeMate.app", icon=str(icon), version=version,
    bundle_identifier="io.github.zhaoyubobobo1988.codemate",
    info_plist={
        "CFBundleDisplayName": "CodeMate",
        "CFBundleVersion": version,
        "CFBundleShortVersionString": version,
        "CFBundleDevelopmentRegion": "zh_CN",
        "LSMinimumSystemVersion": "14.4",
        "NSHighResolutionCapable": True,
        "NSScreenCaptureUsageDescription": "在你点击截图时读取指定屏幕，以便选择练习题图。",
    },
)
