import os
import sys
from base64 import b64decode
from json import loads
from pathlib import Path
from typing import Any
from uuid import UUID

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

SERVER_DIR = Path(__file__).resolve().parent.parent


def desktop_dir() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/CodeMate"
    return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "CodeMate"


class ModelEndpoint(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    base_url: AnyHttpUrl | None = None
    model: str = ""
    api_key: SecretStr | None = None
    headers: dict[str, str] = Field(default_factory=dict, repr=False)
    extra_body: dict[str, Any] = Field(default_factory=dict, repr=False)
    vision: bool = True

    @model_validator(mode="after")
    def check_overrides(self):
        if self.extra_body.keys() & {"messages", "model", "stream"}:
            raise ValueError("Reserved Chat Completions fields")
        forbidden = {"host", "content-length", "transfer-encoding", "connection",
                     "content-type", "accept", "authorization"}
        if forbidden.intersection(k.lower() for k in self.headers):
            raise ValueError("Reserved HTTP headers")
        return self

    @property
    def configured(self) -> bool:
        return self.base_url is not None and bool(self.model)


def _desktop_models(raw: dict) -> dict:
    if sys.platform == "darwin":
        from cryptography.fernet import Fernet, InvalidToken
        from keyring.backends.macOS import Keyring
        from keyring.errors import KeyringError

        try:
            encoded = raw["models_keychain"]
            key = Keyring().get_password("CodeMate", "local-encryption-v1")
            if not key:
                raise ValueError("Missing CodeMate key")
            return loads(Fernet(key).decrypt(encoded))
        except (InvalidToken, KeyringError) as exc:
            raise ValueError("Cannot decrypt desktop models") from exc
    if os.name == "nt":
        import pywintypes
        import win32crypt

        try:
            _, blob = win32crypt.CryptUnprotectData(b64decode(raw["models_dpapi"]), None, None, None, 1)
            return loads(blob)
        except pywintypes.error as exc:
            raise ValueError("Cannot decrypt desktop models") from exc
    raise ValueError("Unsupported desktop platform")


def local_profile(profile_id: UUID) -> ModelEndpoint:
    """Resolve only profiles saved by the desktop user. Never accept URLs from forms."""
    path = desktop_dir() / "settings.json"
    try:
        profile = _desktop_models(loads(path.read_text(encoding="utf-8")))[str(profile_id)]
        endpoint = ModelEndpoint.model_validate(profile)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise ValueError("Cannot load desktop model") from exc
    if not endpoint.configured:
        raise ValueError("Incomplete desktop model")
    return endpoint


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="CODEMATE_",
        env_nested_delimiter="__",
        env_file=(desktop_dir() if getattr(sys, "frozen", False) else SERVER_DIR) / ".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )

    data_dir: Path = (desktop_dir() if sys.platform == "darwin" else SERVER_DIR) / "data"
    solver: ModelEndpoint = Field(default_factory=ModelEndpoint)
    text_solver: ModelEndpoint | None = None
    extractor: ModelEndpoint = Field(default_factory=ModelEndpoint)
