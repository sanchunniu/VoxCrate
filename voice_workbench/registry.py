"""Provider registry and credential resolution."""

from __future__ import annotations

from pathlib import Path

from .base import TTSProvider
from .providers.baidu import BaiduProvider
from .providers.deepseek import DeepSeekProvider
from .providers.edge import EdgeProvider
from .providers.system import SystemProvider
from .providers.volc import VolcProvider
from .providers.xfyun import XfyunProvider


class ProviderRegistry:
    def __init__(self, edge_cache_path: Path | None = None) -> None:
        self._providers: dict[str, TTSProvider] = {
            provider.id: provider for provider in (
                VolcProvider(), DeepSeekProvider(), BaiduProvider(),
                XfyunProvider(), EdgeProvider(edge_cache_path), SystemProvider(),
            )
        }

    def all(self) -> list[TTSProvider]:
        return list(self._providers.values())

    def get(self, provider_id: str) -> TTSProvider:
        try:
            return self._providers[provider_id]
        except KeyError as exc:
            raise KeyError(f"未知语音供应商：{provider_id}") from exc
