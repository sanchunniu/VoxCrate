from __future__ import annotations

import threading
from datetime import datetime
from pathlib import Path
from typing import Callable

from .base import ProgressFn
from .models import (AudioArtifact, HistoryEntry, ProviderError, SynthesisRequest)
from .registry import ProviderRegistry
from .storage.history import HistoryStore
from .storage.paths import data_dir
from .storage.secrets import SecretStore
from .storage.settings import AppSettings, SettingsStore
from .textutil import safe_filename


class WorkbenchService:
    def __init__(self, registry: ProviderRegistry | None = None, secrets: SecretStore | None = None,
                 settings: SettingsStore | None = None, history: HistoryStore | None = None) -> None:
        self.registry = registry or ProviderRegistry(edge_cache_path=data_dir() / "edge_voices.json")
        self.secrets = secrets or SecretStore()
        self.settings_store = settings or SettingsStore()
        self.history = history or HistoryStore()
        self.settings: AppSettings = self.settings_store.load()
        self.last_history_error: str | None = None

    def save_settings(self) -> None:
        self.settings_store.save(self.settings)

    def credentials(self, provider_id: str) -> dict[str, str]:
        return self.secrets.values(self.registry.get(provider_id))

    def output_extension(self, request: SynthesisRequest) -> str:
        provider = self.registry.get(request.provider_id)
        model = provider.get_model(request.model_id)
        fmt = str(request.options.get("format", model.default_format)).lower()
        return ".ogg" if fmt == "ogg_opus" else "." + fmt

    def make_output_path(self, request: SynthesisRequest, prefix: str = "") -> Path:
        directory = Path(self.settings.output_dir).expanduser()
        if not directory.is_absolute():
            directory = Path.cwd() / directory
        directory.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        label = safe_filename(prefix or request.text)
        ext = self.output_extension(request)
        candidate = directory / f"{stamp}_{label}{ext}"
        counter = 2
        while candidate.exists():
            candidate = directory / f"{stamp}_{label}_{counter}{ext}"
            counter += 1
        return candidate

    def synthesize(self, request: SynthesisRequest, output_path: Path | None = None,
                   progress: ProgressFn | None = None, cancel: threading.Event | None = None,
                   record_history: bool = True, display_text: str | None = None) -> AudioArtifact:
        provider = self.registry.get(request.provider_id)
        path = Path(output_path) if output_path else self.make_output_path(request)
        artifact = provider.synthesize(request, path, self.credentials(request.provider_id), progress, cancel)
        if record_history and self.settings.save_history:
            try:
                try:
                    voice_name = provider.get_voice(request.voice_id).name
                except Exception:
                    voice_name = request.voice_id or "默认音色"
                entry = HistoryEntry.from_artifact(artifact, provider.name, voice_name, display_text)
                entry.options = dict(request.options)
                self.history.add(entry)
                self.last_history_error = None
            except (OSError, ValueError, TypeError) as exc:
                # Audio is already safely synthesized.  Report the metadata
                # problem separately instead of throwing away the result.
                self.last_history_error = str(exc)
        return artifact

    def saved_provider_voices(self) -> None:
        """Placeholder documenting that settings hold only non-secret UI preferences."""
