"""Qt thread adapters.  All network / process work stays off the GUI thread."""

from __future__ import annotations

import tempfile
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from PyQt6.QtCore import QThread, pyqtSignal

from ..dialogue import DialogueRole, synthesize_dialogue
from ..models import CancelledError, ProviderError, SynthesisRequest
from ..service import WorkbenchService
from ..textutil import safe_filename


class SynthesisWorker(QThread):
    progress = pyqtSignal(int, str)
    succeeded = pyqtSignal(object)
    failed = pyqtSignal(str, str)
    cancelled = pyqtSignal()

    def __init__(self, service: WorkbenchService, request: SynthesisRequest,
                 preview: bool = False, parent=None) -> None:
        super().__init__(parent)
        self.service = service
        self.request = request
        self.preview = preview
        self.cancel_event = threading.Event()
        self.preview_dir = Path(tempfile.gettempdir()) / "voice_workbench_previews"

    def cancel(self) -> None:
        self.cancel_event.set()

    def run(self) -> None:
        try:
            if self.preview:
                self.preview_dir.mkdir(parents=True, exist_ok=True)
                ext = self.service.output_extension(self.request)
                stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                output_path = self.preview_dir / f"试听_{stamp}{ext}"
            else:
                output_path = None
            artifact = self.service.synthesize(
                self.request, output_path=output_path, progress=lambda p, m: self.progress.emit(p, m),
                cancel=self.cancel_event, record_history=not self.preview, display_text=self.request.text.strip(),
            )
            self.succeeded.emit(artifact)
        except CancelledError:
            self.cancelled.emit()
        except ProviderError as exc:
            self.failed.emit(exc.message, exc.hint)
        except Exception as exc:  # keep the UI alive; do not expose credential values
            self.failed.emit("合成时发生未预期的错误。", f"{type(exc).__name__}: {exc}")


class VoiceRefreshWorker(QThread):
    succeeded = pyqtSignal(object)
    failed = pyqtSignal(str, str)

    def __init__(self, provider, parent=None) -> None:
        super().__init__(parent)
        self.provider = provider

    def run(self) -> None:
        try:
            self.succeeded.emit(self.provider.refresh_voices())
        except ProviderError as exc:
            self.failed.emit(exc.message, exc.hint)
        except Exception as exc:
            self.failed.emit("刷新音色列表失败。", f"{type(exc).__name__}: {exc}")


class BatchWorker(QThread):
    progress = pyqtSignal(int, int, str)
    done = pyqtSignal(object)

    def __init__(self, service: WorkbenchService, requests: list[SynthesisRequest], directory: Path,
                 parent=None) -> None:
        super().__init__(parent)
        self.service = service
        self.requests = requests
        self.directory = Path(directory)
        self.cancel_event = threading.Event()

    def cancel(self) -> None:
        self.cancel_event.set()

    def run(self) -> None:
        artifacts: list[Any] = []
        failures: list[tuple[int, str, str]] = []
        was_cancelled = False
        total = len(self.requests)
        self.directory.mkdir(parents=True, exist_ok=True)
        try:
            for index, request in enumerate(self.requests):
                if self.cancel_event.is_set():
                    was_cancelled = True
                    break
                self.progress.emit(index, total, f"正在合成第 {index + 1} / {total} 条…")
                ext = self.service.output_extension(request)
                filename = f"{index + 1:03d}_{safe_filename(request.text, 20)}{ext}"
                output = self.directory / filename
                try:
                    artifact = self.service.synthesize(
                        request, output_path=output,
                        progress=lambda p, m, i=index: self.progress.emit(i, total, f"第 {i + 1} / {total} 条 · {m}"),
                        cancel=self.cancel_event, display_text=request.text.strip(),
                    )
                    artifacts.append(artifact)
                except CancelledError:
                    was_cancelled = True
                    break
                except ProviderError as exc:
                    failures.append((index + 1, exc.message, exc.hint))
                    if "还没有配置" in exc.message:
                        break
                except Exception as exc:
                    failures.append((index + 1, "发生未预期的错误。", f"{type(exc).__name__}: {exc}"))
                self.progress.emit(index + 1, total, f"已完成 {len(artifacts)} / {total} 条")
        finally:
            self.done.emit({
                "artifacts": artifacts, "failures": failures, "cancelled": was_cancelled,
                "total": total, "directory": str(self.directory),
            })


class DialogueWorker(QThread):
    progress = pyqtSignal(int, str)
    succeeded = pyqtSignal(object)
    failed = pyqtSignal(str, str)
    cancelled = pyqtSignal()

    def __init__(self, service: WorkbenchService, roles: list[DialogueRole], script: str,
                 output_path: Path, parent=None) -> None:
        super().__init__(parent)
        self.service = service
        self.roles = roles
        self.script = script
        self.output_path = Path(output_path)
        self.cancel_event = threading.Event()

    def cancel(self) -> None:
        self.cancel_event.set()

    def run(self) -> None:
        try:
            # Individual turns are transient; only the merged WAV enters history.
            artifact = synthesize_dialogue(
                self.service, self.roles, self.script, self.output_path,
                progress=lambda p, m: self.progress.emit(p, m), cancel=self.cancel_event,
            )
            self.succeeded.emit(artifact)
        except CancelledError:
            self.cancelled.emit()
        except ProviderError as exc:
            self.failed.emit(exc.message, exc.hint)
        except Exception as exc:
            self.failed.emit("生成多角色音频时发生未预期的错误。", f"{type(exc).__name__}: {exc}")
