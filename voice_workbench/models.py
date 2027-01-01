"""Shared data models.  No Qt imports: the synthesis core is independently testable."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4


@dataclass(frozen=True)
class CredentialField:
    key: str
    label: str
    secret: bool = True
    placeholder: str = ""
    env: str = ""
    help: str = ""
    optional: bool = False


@dataclass(frozen=True)
class OptionSpec:
    key: str
    label: str
    kind: str  # select | check | int | float | text
    default: Any = ""
    choices: tuple[tuple[Any, str], ...] = ()
    minimum: float | None = None
    maximum: float | None = None
    step: float = 1.0
    help: str = ""
    suffix: str = ""


@dataclass(frozen=True)
class VoiceSpec:
    id: str
    name: str
    language: str = "zh-CN"
    gender: str = ""
    description: str = ""
    tags: tuple[str, ...] = ()
    needs_entitlement: bool = False
    source: str = "官方列表 / 控制台"


@dataclass(frozen=True)
class ModelSpec:
    id: str
    name: str
    description: str = ""
    max_chars: int = 10000
    max_bytes: int | None = None
    encoding: str = "gbk"
    default_format: str = "wav"
    formats: tuple[str, ...] = ("wav",)
    sample_rates: tuple[int, ...] = ()
    default_sample_rate: int = 0
    option_specs: tuple[OptionSpec, ...] = ()


@dataclass
class SynthesisRequest:
    provider_id: str
    text: str
    voice_id: str
    model_id: str = ""
    options: dict[str, Any] = field(default_factory=dict)


@dataclass
class AudioArtifact:
    path: Path
    provider_id: str
    voice_id: str
    model_id: str
    audio_format: str
    sample_rate: int
    channels: int
    duration_seconds: float
    text: str
    source: str = ""
    segment_count: int = 1
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def size_bytes(self) -> int:
        return self.path.stat().st_size if self.path.exists() else 0


@dataclass
class HistoryEntry:
    id: str
    created_at: str
    provider_id: str
    provider_name: str
    voice_id: str
    voice_name: str
    model_id: str
    text_preview: str
    text: str
    path: str
    audio_format: str
    duration_seconds: float
    favorite: bool = False
    options: dict[str, Any] = field(default_factory=dict)
    sample_rate: int = 24000
    channels: int = 1

    @property
    def size_bytes(self) -> int:
        """Current file size on disk; history stays useful if the file moved."""
        try:
            return Path(self.path).stat().st_size
        except OSError:
            return 0

    @staticmethod
    def from_artifact(artifact: AudioArtifact, provider_name: str, voice_name: str,
                      display_text: str | None = None) -> "HistoryEntry":
        text = artifact.text
        return HistoryEntry(
            id=uuid4().hex,
            created_at=datetime.now().isoformat(timespec="seconds"),
            provider_id=artifact.provider_id,
            provider_name=provider_name,
            voice_id=artifact.voice_id,
            voice_name=voice_name,
            model_id=artifact.model_id,
            text_preview=(" ".join(text.split())[:100] + ("…" if len(" ".join(text.split())) > 100 else "")),
            text=display_text if display_text is not None else text,
            path=str(artifact.path),
            audio_format=artifact.audio_format,
            duration_seconds=artifact.duration_seconds,
            options=dict(artifact.metadata.get("options", {})),
            sample_rate=artifact.sample_rate,
            channels=artifact.channels,
        )

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "HistoryEntry":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in data.items() if k in known})


class ProviderError(Exception):
    """A user-presentable synthesis error with an optional recovery hint."""

    def __init__(self, message: str, hint: str = "", *, code: str = "",
                 retryable: bool = False, status: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.code = code
        self.retryable = retryable
        self.status = status


class CancelledError(Exception):
    pass
