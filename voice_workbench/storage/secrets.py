"""API credentials: environment variables first, then the OS credential vault.

Plain-text fallback is deliberately not provided.
"""

from __future__ import annotations

import os
from typing import Iterable

from ..base import TTSProvider

SERVICE_NAME = "ClassroomVoiceStudio"


class SecretStoreError(Exception):
    pass


class SecretStore:
    def __init__(self, service_name: str = SERVICE_NAME) -> None:
        self.service_name = service_name
        self._memory_fallback: dict[str, str] = {}

    @staticmethod
    def _username(provider_id: str, key: str) -> str:
        return f"{provider_id}:{key}"

    @staticmethod
    def _keyring():
        try:
            import keyring
            return keyring
        except ImportError as exc:
            raise SecretStoreError(
                "缺少 keyring 依赖，无法写入系统凭据库。请安装 keyring；当前仍可使用环境变量。"
            ) from exc

    def _env_names(self, provider: TTSProvider, key: str) -> Iterable[str]:
        for field in provider.credential_fields:
            if field.key == key and field.env:
                yield field.env
        yield f"VOICE_WORKBENCH_{provider.id.upper()}_{key.upper()}"

    def get(self, provider: TTSProvider, key: str) -> str:
        for name in self._env_names(provider, key):
            value = os.environ.get(name, "").strip()
            if value:
                return value
        username = self._username(provider.id, key)
        if username in self._memory_fallback:
            return self._memory_fallback[username]
        try:
            return (self._keyring().get_password(self.service_name, username) or "").strip()
        except Exception:
            return ""

    def set(self, provider: TTSProvider, key: str, value: str) -> None:
        value = value.strip()
        if not value:
            return
        username = self._username(provider.id, key)
        try:
            self._keyring().set_password(self.service_name, username, value)
            self._memory_fallback[username] = value
        except SecretStoreError:
            raise
        except Exception as exc:
            raise SecretStoreError(
                f"系统凭据库暂时不可用，{provider.name} 的凭据未保存。"
                "请确认系统凭据服务可用，或改用环境变量配置。"
            ) from exc

    def delete(self, provider: TTSProvider, key: str) -> None:
        username = self._username(provider.id, key)
        self._memory_fallback.pop(username, None)
        try:
            keyring = self._keyring()
            if keyring.get_password(self.service_name, username) is not None:
                keyring.delete_password(self.service_name, username)
        except SecretStoreError:
            raise
        except Exception as exc:
            raise SecretStoreError("无法从系统凭据库删除该凭据。") from exc

    def values(self, provider: TTSProvider) -> dict[str, str]:
        return {field.key: self.get(provider, field.key) for field in provider.credential_fields}

    def status(self, provider: TTSProvider) -> dict[str, bool]:
        return {field.key: bool(self.get(provider, field.key)) for field in provider.credential_fields}
