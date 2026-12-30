import json
import os
import sys
from base64 import b64decode, b64encode
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import ClassVar

from PySide6.QtCore import QIODevice, QSaveFile

from .shortcuts import DEFAULTS, invalid_keys

LANGUAGES = ("Python3", "JavaScript", "Java", "TypeScript", "C++", "C", "C#", "Go",
             "Rust", "PHP", "Swift", "Kotlin", "Dart", "Bash", "Ruby", "SQL", "R",
             "MATLAB", "Solidity", "CUDA", "Verilog", "SystemVerilog")
THEMES = {"light": "半透明白", "dark": "深色", "transparent-black": "透明黑字", "transparent-white": "透明白字"}
MODELS_FIELD = "models_keychain" if sys.platform == "darwin" else "models_dpapi"


def settings_file() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/CodeMate/settings.json"
    return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "CodeMate" / "settings.json"


def _mac_cipher(*, create: bool):
    # Keep only the random encryption key in Keychain. Transcripts can be large.
    from cryptography.fernet import Fernet
    from keyring.backends.macOS import Keyring
    from keyring.errors import KeyringError

    try:
        store = Keyring()
        key = store.get_password("CodeMate", "local-encryption-v1")
        if not key:
            if not create:
                raise ValueError("未找到 CodeMate 加密密钥，请检查当前用户的登录钥匙串。")
            key = Fernet.generate_key().decode("ascii")
            store.set_password("CodeMate", "local-encryption-v1", key)
        return Fernet(key)
    except KeyringError as exc:
        raise ValueError("无法访问 macOS 钥匙串，请解锁并允许 CodeMate 访问。") from exc


def protect(models: dict) -> str:
    data = json.dumps(models, ensure_ascii=False, allow_nan=False).encode()
    if sys.platform == "darwin":
        return _mac_cipher(create=True).encrypt(data).decode("ascii")
    if sys.platform != "win32":
        raise ValueError("当前系统不支持加密保存。")
    import pywintypes
    import win32crypt

    try:
        encrypted = win32crypt.CryptProtectData(data, "CodeMate", None, None, None, 1)
        return b64encode(encrypted).decode("ascii")
    except pywintypes.error as exc:
        raise ValueError("Windows 无法加密模型配置") from exc


def unprotect(encoded: str) -> dict:
    if sys.platform == "darwin":
        from cryptography.fernet import InvalidToken

        try:
            return json.loads(_mac_cipher(create=False).decrypt(encoded))
        except InvalidToken as exc:
            raise ValueError("无法解密 CodeMate 数据，请检查登录钥匙串和原始配置。") from exc
    if sys.platform != "win32":
        raise ValueError("当前系统不支持解密。")
    import pywintypes
    import win32crypt

    try:
        _, data = win32crypt.CryptUnprotectData(b64decode(encoded), None, None, None, 1)
        return json.loads(data)
    except pywintypes.error as exc:
        raise ValueError("无法解密模型配置，请使用原 Windows 账户") from exc


@dataclass
class Preferences:
    ui_language: ClassVar[str] = "zh"
    answer_language: ClassVar[str] = "简体中文"
    language: str = "JavaScript"
    screenshot_mode: str = "fullscreen"
    display: str = ""
    theme: str = "light"
    exclude_from_capture: bool = False
    width: int = 100
    height: int = 100
    dock_width: int = 0
    answer_height: int = 0
    region: str = "cn"
    provider: str = "api"
    codex_model: str = ""
    input_mode: str = "image"
    instructions: str = ""
    models: dict = field(default_factory=dict, repr=False)
    solver_id: str = ""
    extractor_id: str = ""
    shortcuts: dict = field(default_factory=DEFAULTS.copy)
    global_keys: bool = False
    global_move_keys: bool = False
    global_extra_keys: bool = False
    protect_ctrl: bool = False
    left_ctrl: bool = False
    right_ctrl: bool = False

    def say(self, zh: str, en: str) -> str:
        return en if self.ui_language == "en" else zh

    def context_key(self) -> list:
        if self.provider == "codex":
            return ["codex", self.codex_model]
        keys = [self.solver_id]
        if self.input_mode == "text":
            keys.append(self.extractor_id)
        return ["api", self.input_mode, *[
            [key, self.models[key]["base_url"], self.models[key]["model"]] if key else ["default"]
            for key in keys
        ]]

    def form(self, *, previous_id: str = "") -> dict[str, str]:
        parts = [f"编程题优先使用 {self.language}，题目另有要求时遵循题目。"]
        if self.instructions:
            parts.append(self.instructions)
        instructions = "\n".join(parts)
        if len(instructions) > 2000:
            raise ValueError(self.say("编程语言和解题要求合计超过 2000 字，请缩短后提交。",
                                      "Shorten the language preference and instructions to 2,000 characters combined."))
        fields = {"answer_language": self.answer_language, "instructions": instructions, "previous_id": previous_id}
        if self.provider == "codex":
            if not self.codex_model:
                raise ValueError("请先在解题模型中选择本机 Codex 的看图模型。")
            fields.update(input_mode="image", codex_model=self.codex_model)
        else:
            fields.update(input_mode=self.input_mode, solver_id=self.solver_id,
                          extractor_id=self.extractor_id if self.input_mode == "text" else "")
        return {k: v for k, v in fields.items() if v}

    @classmethod
    def load(cls, path: Path):
        if not path.exists():
            return cls()
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("配置格式错误")
        # Older clients saved these independently of the programming language.
        raw.pop("ui_language", None)
        raw.pop("answer_language", None)
        encoded = raw.pop(MODELS_FIELD, "")
        prefs = cls(**raw, models=unprotect(encoded) if encoded else {})
        keys = prefs.shortcuts
        if isinstance(keys, dict):
            keys.pop("toggleKnowledgePanel", None)
            if "captureFullscreen" in keys and "captureRegion" in keys:
                # Keep Ctrl+H on its previous mode, or preserve the custom full-screen key.
                full, area = keys.pop("captureFullscreen"), keys.pop("captureRegion")
                if area == DEFAULTS["captureScreenshot"]:
                    prefs.screenshot_mode = "area"
                keys["captureScreenshot"] = area if prefs.screenshot_mode == "area" else full
        if (prefs.language not in LANGUAGES or prefs.theme not in THEMES
                or prefs.provider not in ("api", "codex") or not isinstance(prefs.codex_model, str)
                or prefs.input_mode not in ("image", "text")
                or prefs.screenshot_mode not in ("fullscreen", "area")
                or not isinstance(prefs.exclude_from_capture, bool)
                or not all(isinstance(value, bool) for value in
                           (prefs.global_keys, prefs.global_move_keys, prefs.global_extra_keys))
                or prefs.region not in ("cn", "global")
                or not 70 <= prefs.width <= 160 or not 50 <= prefs.height <= 140
                or any(type(px) is not int or px < 0 for px in (prefs.dock_width, prefs.answer_height))
                or not isinstance(prefs.shortcuts, dict) or invalid_keys(prefs.shortcuts)
                or any(k and k not in prefs.models for k in (prefs.solver_id, prefs.extractor_id))):
            raise ValueError("设置值或快捷键无效")
        return prefs

    def save(self, path: Path) -> None:
        raw = asdict(self)
        models = raw.pop("models")
        if models:
            raw[MODELS_FIELD] = protect(models)
        save_bytes(path, json.dumps(raw, indent=2, ensure_ascii=False).encode())


def save_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    file = QSaveFile(str(path))
    if (not file.open(QIODevice.OpenModeFlag.WriteOnly)
            or file.write(data) != len(data) or not file.commit()):
        raise OSError(file.errorString())
