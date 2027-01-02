"""Batch synthesis: one complete lesson script per line, one audio file per line."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFileDialog, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QProgressBar, QVBoxLayout, QWidget,
)

from ...models import SynthesisRequest
from ...service import WorkbenchService
from ..controls import TouchComboBox as QComboBox, TouchScrollArea as QScrollArea
from ..widgets import (
    Card, Notice, PageHeader, PlayerBar, ResponsiveColumns, TOUCH_TARGET,
    button, enable_touch_scroll, fill_model_combo, fill_provider_combo,
    fill_voice_combo, label, open_folder,
)
from ..workers import BatchWorker


SAMPLE_BATCH = (
    "第一课：春天来了。小草从泥土里探出头来，柳树抽出了嫩绿的新芽。\n"
    "第二课：声音是怎样产生的？声音由物体振动产生，并通过空气传到我们的耳朵。\n"
    "第三课：请同学们翻开课本第十二页，默读课文，并圈出不认识的生字。"
)


class BatchPage(QWidget):
    history_changed = pyqtSignal()

    def __init__(self, service: WorkbenchService, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.service = service
        self.worker: BatchWorker | None = None
        self.directory: Path | None = Path(service.settings.output_dir).expanduser()
        self.last_directory: Path | None = None
        self._busy = False
        self._build_ui()
        self._load_selection()
        self._on_text_changed()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 20, 28, 14)
        root.setSpacing(12)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        enable_touch_scroll(scroll)
        root.addWidget(scroll, 1)
        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 4, 2)
        content_layout.setSpacing(12)
        content_layout.addWidget(PageHeader("批量合成", "每一行是一段独立音频。适合按课、按段落或按要点快速生成一组朗读材料。"))

        left = Card(margins=(24, 20, 24, 18), spacing=9)
        top = QHBoxLayout()
        top.addWidget(label("脚本清单", "SectionTitle"))
        top.addStretch(1)
        self.count_label = label("0 条", "Tiny")
        top.addWidget(self.count_label)
        left.layout_.addLayout(top)
        self.editor = QPlainTextEdit()
        self.editor.setObjectName("ScriptEditor")
        self.editor.setPlaceholderText("每行输入一条要合成的文本…\n\n例如：\n第一课：春天来了。小草从泥土里探出头来。\n第二课：请同学们翻开课本第十二页。")
        self.editor.setMinimumHeight(190)
        self.editor.textChanged.connect(self._on_text_changed)
        left.layout_.addWidget(self.editor, 1)
        tools = QHBoxLayout()
        tools.setSpacing(8)
        for text, slot in (("示例", self._load_sample), ("从文本文件导入", self._import_file),
                           ("每行去重", self._deduplicate), ("清空", lambda: self.editor.clear())):
            item = button(text, "ChipButton")
            item.clicked.connect(slot)
            self._text_buttons = getattr(self, "_text_buttons", [])
            self._text_buttons.append(item)
            tools.addWidget(item)
        tools.addStretch(1)
        left.layout_.addLayout(tools)
        self.hint_label = label("生成时沿用「合成工作台」所选引擎、模型、音色的参数。每行会单独保存为一个音频文件。", "Tiny", wrap=True)
        left.layout_.addWidget(self.hint_label)

        right = Card(margins=(22, 20, 22, 18), spacing=9)
        right.layout_.addWidget(label("批量任务设置", "SectionTitle"))
        for text in ("语音引擎", "模型", "音色"):
            right.layout_.addWidget(label(text, "FieldLabel"))
            combo = QComboBox()
            combo.setMinimumHeight(TOUCH_TARGET)
            if text == "语音引擎":
                self.provider_combo = combo
            elif text == "模型":
                self.model_combo = combo
            else:
                self.voice_combo = combo
            right.layout_.addWidget(combo)
        right.layout_.addWidget(label("输出文件夹", "FieldLabel"))
        dir_row = QHBoxLayout()
        # A read-only single-line field cannot collapse to zero width when a
        # long CJK folder name has to wrap inside a horizontal row.
        self.dir_label = label(str(self.directory), "PathDisplay", wrap=True)
        self.dir_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.dir_label.setMinimumHeight(TOUCH_TARGET)
        self.dir_label.setToolTip(str(self.directory))
        dir_row.addWidget(self.dir_label, 1)
        choose = button("更改…", "GhostButton")
        choose.clicked.connect(self._choose_directory)
        dir_row.addWidget(choose)
        right.layout_.addLayout(dir_row)
        self.start_button = button("开始批量合成", "PrimaryButton")
        self.start_button.clicked.connect(self._start)
        right.layout_.addWidget(self.start_button)
        cancel_row = QHBoxLayout()
        self.cancel_button = button("停止", "DangerButton")
        self.cancel_button.clicked.connect(self._cancel)
        self.cancel_button.setEnabled(False)
        cancel_row.addWidget(self.cancel_button)
        self.open_button = button("打开输出文件夹", "GhostButton")
        self.open_button.clicked.connect(self._open_folder)
        self.open_button.setEnabled(True)
        cancel_row.addWidget(self.open_button)
        right.layout_.addLayout(cancel_row)
        self.error_notice = Notice("", "error")
        right.layout_.addWidget(self.error_notice)
        self.error_notice.hide()
        right.layout_.addStretch(1)

        bottom = Card(margins=(18, 14, 18, 14), spacing=7)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(8)
        bottom.layout_.addWidget(self.progress)
        self.status_label = label("等待开始。", "Tiny", wrap=True)
        bottom.layout_.addWidget(self.status_label)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setFixedHeight(76)
        self.log.setPlaceholderText("批量进度和失败原因会显示在这里。")
        bottom.layout_.addWidget(self.log)
        self.columns = ResponsiveColumns(left, right, stretches=(5, 3),
                                         compact_below=880, spacing=18, compact_spacing=14)
        content_layout.addWidget(self.columns, 1)
        content_layout.addWidget(bottom)
        scroll.setWidget(content)
        self.scroll = scroll
        self.player = PlayerBar()
        root.addWidget(self.player)

        self.provider_combo.currentIndexChanged.connect(self._on_provider_changed)
        self.model_combo.currentIndexChanged.connect(self._on_model_changed)
        self.voice_combo.currentIndexChanged.connect(self._on_voice_changed)

    def _load_selection(self) -> None:
        providers = self.service.registry.all()
        fill_provider_combo(self.provider_combo, providers, self.service.settings.provider_id)
        self._load_provider()

    def _provider_id(self) -> str:
        return str(self.provider_combo.currentData() or "")

    def _load_provider(self) -> None:
        provider = self.service.registry.get(self._provider_id())
        fill_model_combo(self.model_combo, provider, self.service.settings.models.get(provider.id, ""))
        fill_voice_combo(self.voice_combo, provider, self.service.settings.voices.get(provider.id, ""))
        self._remember_selection()

    def _on_provider_changed(self, _index: int) -> None:
        self._load_provider()

    def _on_model_changed(self, _index: int) -> None:
        self._remember_selection()

    def _on_voice_changed(self, _index: int) -> None:
        self._remember_selection()

    def _remember_selection(self) -> None:
        pid = self._provider_id()
        if not pid:
            return
        settings = self.service.settings
        settings.provider_id = pid
        if self.model_combo.currentData():
            settings.models[pid] = str(self.model_combo.currentData())
        if self.voice_combo.currentData():
            settings.voices[pid] = str(self.voice_combo.currentData())
        try:
            self.service.save_settings()
        except OSError:
            pass

    def _lines(self) -> list[str]:
        return [line.strip() for line in self.editor.toPlainText().splitlines() if line.strip()]

    def _on_text_changed(self) -> None:
        self.count_label.setText(f"{len(self._lines()):,} 条")
        self._refresh_actions()

    def _refresh_actions(self) -> None:
        self.start_button.setEnabled(bool(self._lines()) and not self._busy and bool(self.voice_combo.currentData()))
        self.cancel_button.setEnabled(self._busy)
        for widget in (self.editor, self.provider_combo, self.model_combo, self.voice_combo):
            widget.setEnabled(not self._busy)
        for widget in getattr(self, "_text_buttons", []):
            widget.setEnabled(not self._busy)

    def _load_sample(self) -> None:
        self.editor.setPlainText(SAMPLE_BATCH)

    def _import_file(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(self, "选择文本文件", "", "文本文件 (*.txt *.md *.csv);;所有文件 (*)")
        if not filename:
            return
        try:
            raw = Path(filename).read_bytes()
            for encoding in ("utf-8-sig", "utf-8", "gb18030"):
                try:
                    text = raw.decode(encoding)
                    break
                except UnicodeDecodeError:
                    continue
            else:
                raise ValueError("无法识别文件编码")
        except (OSError, ValueError) as exc:
            self.log.appendPlainText(f"导入失败：{exc}")
            return
        self.editor.setPlainText(text)

    def _deduplicate(self) -> None:
        seen: set[str] = set()
        unique: list[str] = []
        for line in self._lines():
            if line not in seen:
                seen.add(line)
                unique.append(line)
        self.editor.setPlainText("\n".join(unique))

    def _choose_directory(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "选择批量音频输出文件夹", self.dir_label.text() or self.service.settings.output_dir)
        if chosen:
            self.directory = Path(chosen)
            self.dir_label.setText(str(self.directory))
            self.open_button.setEnabled(True)

    def _open_folder(self) -> None:
        target = self.directory or self.last_directory or Path(self.service.settings.output_dir)
        open_folder(target, self)

    def _start(self) -> None:
        if self._busy:
            return
        lines = self._lines()
        if not lines:
            return
        pid = self._provider_id()
        model_id = str(self.model_combo.currentData() or "")
        voice_id = str(self.voice_combo.currentData() or "")
        if not model_id or not voice_id:
            self._show_error("当前配置缺少模型或音色。", "请检查所选语音引擎。")
            return
        provider = self.service.registry.get(pid)
        options = provider.options_for(model_id)
        options.update(self.service.settings.options_for(pid, model_id))
        requests = [SynthesisRequest(pid, line, voice_id, model_id, dict(options)) for line in lines]
        if self.directory is None:
            base = Path(self.service.settings.output_dir) / ("批量合成_" + datetime.now().strftime("%Y%m%d_%H%M%S"))
            candidate, number = base, 2
            while candidate.exists():
                candidate = base.with_name(f"{base.name}_{number}")
                number += 1
            self.directory = candidate
        self.dir_label.setText(str(self.directory))
        self.dir_label.setToolTip(str(self.directory))
        self.last_directory = self.directory
        self.start_button.setEnabled(False)
        self._busy = True
        self.error_notice.hide()
        self.log.clear()
        self.progress.setValue(0)
        self.status_label.setText(f"准备合成 {len(requests)} 条…")
        worker = BatchWorker(self.service, requests, self.directory, parent=self)
        worker.progress.connect(self._on_progress)
        worker.done.connect(self._on_done)
        worker.finished.connect(worker.deleteLater)
        self.worker = worker
        self._refresh_actions()
        worker.start()

    def _on_progress(self, index: int, total: int, message: str) -> None:
        self.status_label.setText(message)
        self.progress.setValue(int(index * 100 / max(1, total)))
        if index < total:
            self.log.appendPlainText(message)

    def _on_done(self, result: object) -> None:
        data = result if isinstance(result, dict) else {}
        artifacts = data.get("artifacts", [])
        failures = data.get("failures", [])
        self.worker = None
        self._busy = False
        self._refresh_actions()
        self.open_button.setEnabled(True)
        self.progress.setValue(100 if not data.get("cancelled") else self.progress.value())
        for number, message, hint in failures:
            self.log.appendPlainText(f"第 {number} 条失败：{message} {hint}".strip())
        self.status_label.setText(
            f"完成 {len(artifacts)} 条，失败 {len(failures)} 条"
            + ("，任务已停止。" if data.get("cancelled") else "。")
        )
        self.dir_label.setText(str(self.last_directory or self.directory or ""))
        self.dir_label.setToolTip(self.dir_label.text())
        self.open_button.setEnabled(True)
        if artifacts:
            self.history_changed.emit()
            self.player.load_artifact(artifacts[-1], autoplay=bool(self.service.settings.auto_play), title="批量结果 · 最后一条")

    def _show_error(self, message: str, hint: str = "") -> None:
        self.error_notice.set_message((message + " " + hint).strip(), "error")
        self.error_notice.show()

    def _cancel(self) -> None:
        if self.worker is not None:
            self.cancel_button.setEnabled(False)
            self.status_label.setText("正在停止批量任务，请稍候…")
            self.worker.cancel()

    def on_shown(self) -> None:
        if not self._busy:
            self._remember_selection()

    def shutdown(self) -> None:
        if self.worker is not None:
            self.worker.cancel()
            self.worker.wait(2500)
        self.player.shutdown()
