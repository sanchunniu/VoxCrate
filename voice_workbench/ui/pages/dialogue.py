"""Multi-role reading: each speaker can use a different engine and voice."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame, QHBoxLayout, QLineEdit, QPlainTextEdit, QProgressBar, QVBoxLayout, QWidget,
)

from ...dialogue import DialogueRole
from ...models import ProviderError
from ...service import WorkbenchService
from ...textutil import parse_role_script
from ..controls import TouchComboBox as QComboBox, TouchScrollArea as QScrollArea
from ..widgets import (
    Card, Notice, PageHeader, PlayerBar, ResponsiveColumns, TOUCH_TARGET,
    button, enable_touch_scroll, fill_provider_combo, fill_voice_combo, label,
)
from ..workers import DialogueWorker


DIALOGUE_SAMPLE = (
    "老师：同学们好，今天我们要认识一位新朋友——时间。谁能说一说，一分钟可以做什么？\n"
    "学生：一分钟可以读完一首小诗，也可以把书包整理好。\n"
    "老师：说得真好。时间虽然看不见，却藏在我们的每一次认真里。"
)


class RoleRow(QFrame):
    removed = pyqtSignal(object)
    changed = pyqtSignal()

    def __init__(self, service: WorkbenchService, name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.service = service
        self.setObjectName("RoleRow")
        col = QVBoxLayout(self)
        col.setContentsMargins(11, 9, 11, 10)
        col.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(6)
        self.name_edit = QLineEdit(name)
        self.name_edit.setPlaceholderText("角色名，如：老师")
        self.name_edit.setMaximumWidth(180)
        self.name_edit.setToolTip("脚本里使用“角色名：台词”，例如：老师：同学们好。")
        self.name_edit.textChanged.connect(lambda _text: self.changed.emit())
        top.addWidget(self.name_edit)
        top.addStretch(1)
        self.remove_button = button("移除", "GhostButton")
        self.remove_button.clicked.connect(lambda: self.removed.emit(self))
        top.addWidget(self.remove_button)
        col.addLayout(top)
        choices = QVBoxLayout()
        choices.setSpacing(6)
        self.provider_combo = QComboBox()
        self.provider_combo.setMinimumHeight(TOUCH_TARGET)
        self.provider_combo.setToolTip("这个角色使用的语音引擎")
        fill_provider_combo(self.provider_combo, service.registry.all(), service.settings.provider_id)
        self.provider_combo.currentIndexChanged.connect(self._provider_changed)
        choices.addWidget(self.provider_combo)
        self.voice_combo = QComboBox()
        self.voice_combo.setMinimumHeight(TOUCH_TARGET)
        self.voice_combo.setToolTip("这个角色使用的音色")
        choices.addWidget(self.voice_combo)
        col.addLayout(choices)
        self._load_voices()
        self.voice_combo.currentIndexChanged.connect(lambda _i: self.changed.emit())

    def _provider_changed(self, _index: int) -> None:
        self._load_voices()
        self.changed.emit()

    def _load_voices(self) -> None:
        pid = str(self.provider_combo.currentData() or "")
        if not pid:
            return
        provider = self.service.registry.get(pid)
        fill_voice_combo(self.voice_combo, provider, self.service.settings.voices.get(pid, ""))

    def role(self) -> DialogueRole | None:
        name = self.name_edit.text().strip()
        pid = str(self.provider_combo.currentData() or "")
        voice_id = str(self.voice_combo.currentData() or "")
        if not name or not pid or not voice_id:
            return None
        provider = self.service.registry.get(pid)
        model_id = self.service.settings.models.get(pid, "") or provider.models()[0].id
        options = provider.options_for(model_id)
        options.update(self.service.settings.options_for(pid, model_id))
        return DialogueRole(name, pid, voice_id, model_id, options)


class DialoguePage(QWidget):
    history_changed = pyqtSignal()

    def __init__(self, service: WorkbenchService, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.service = service
        self.worker: DialogueWorker | None = None
        self.rows: list[RoleRow] = []
        self._busy = False
        self._build_ui()
        self._add_role("老师")
        self._add_role("学生")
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
        content_layout.addWidget(PageHeader("多角色对话", "为不同角色分配不同音色，把课文、短剧或课堂示范变成一段自然的对话朗读。"))

        script_card = Card(margins=(24, 20, 24, 18), spacing=9)
        top = QHBoxLayout()
        top.addWidget(label("对话脚本", "SectionTitle"))
        top.addStretch(1)
        self.char_label = label("0 字", "Tiny")
        top.addWidget(self.char_label)
        script_card.layout_.addLayout(top)
        script_card.layout_.addWidget(label("每句以“角色名：”开头。没有角色前缀的下一行，会接在上一句台词后面。", "Tiny", wrap=True))
        self.editor = QPlainTextEdit()
        self.editor.setObjectName("ScriptEditor")
        self.editor.setPlaceholderText("老师：同学们好，今天我们来学习……\n学生：老师好！\n老师：请翻开课本。")
        self.editor.setMinimumHeight(200)
        self.editor.textChanged.connect(self._on_text_changed)
        script_card.layout_.addWidget(self.editor, 1)
        tools = QHBoxLayout()
        tools.setSpacing(8)
        demo = button("填入课堂示例", "ChipButton")
        demo.clicked.connect(lambda: self.editor.setPlainText(DIALOGUE_SAMPLE))
        tools.addWidget(demo)
        clear = button("清空脚本", "ChipButton")
        clear.clicked.connect(self.editor.clear)
        tools.addWidget(clear)
        tools.addStretch(1)
        script_card.layout_.addLayout(tools)
        self.hint_label = label("多角色音频会统一为 24 kHz 单声道 WAV，并自动加入短停顿。合并需要系统已安装 FFmpeg。", "Tiny", wrap=True)
        script_card.layout_.addWidget(self.hint_label)

        cast_card = Card(margins=(20, 18, 20, 18), spacing=8)
        cast_top = QHBoxLayout()
        cast_top.addWidget(label("角色与声音", "SectionTitle"))
        cast_top.addStretch(1)
        self.add_button = button("＋ 添加角色", "GhostButton")
        self.add_button.clicked.connect(lambda: self._add_role(""))
        cast_top.addWidget(self.add_button)
        cast_card.layout_.addLayout(cast_top)
        self.role_scroll = QScrollArea()
        self.role_scroll.setWidgetResizable(True)
        self.role_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.role_scroll.setMinimumHeight(186)
        enable_touch_scroll(self.role_scroll)
        self.role_host = QWidget()
        self.role_layout = QVBoxLayout(self.role_host)
        self.role_layout.setContentsMargins(0, 0, 3, 0)
        self.role_layout.setSpacing(8)
        self.role_layout.addStretch(1)
        self.role_scroll.setWidget(self.role_host)
        cast_card.layout_.addWidget(self.role_scroll, 1)
        self.run_button = button("生成多角色音频", "PrimaryButton")
        self.run_button.clicked.connect(self._start)
        cast_card.layout_.addWidget(self.run_button)
        self.cancel_button = button("停止生成", "DangerButton")
        self.cancel_button.clicked.connect(self._cancel)
        self.cancel_button.setEnabled(False)
        cast_card.layout_.addWidget(self.cancel_button)
        self.error_notice = Notice("", "error")
        self.error_notice.hide()
        cast_card.layout_.addWidget(self.error_notice)

        status_card = Card(margins=(18, 12, 18, 12), spacing=5)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(8)
        status_card.layout_.addWidget(self.progress)
        self.status_label = label("先把右侧角色名写进脚本，再开始生成。", "Tiny", wrap=True)
        status_card.layout_.addWidget(self.status_label)
        self.columns = ResponsiveColumns(script_card, cast_card, stretches=(5, 3),
                                         compact_below=880, spacing=18, compact_spacing=14)
        content_layout.addWidget(self.columns, 1)
        content_layout.addWidget(status_card)
        scroll.setWidget(content)
        self.scroll = scroll
        self.player = PlayerBar()
        root.addWidget(self.player)

    def _add_role(self, name: str) -> None:
        if len(self.rows) >= 6:
            self._show_error("最多配置 6 个角色。", "需要更多角色时，可以分成两段对话分别生成。")
            return
        row = RoleRow(self.service, name, self.role_host)
        row.removed.connect(self._remove_role)
        row.changed.connect(self._on_role_changed)
        self.role_layout.insertWidget(self.role_layout.count() - 1, row)
        self.rows.append(row)
        self._update_actions()

    def _remove_role(self, row: RoleRow) -> None:
        if self._busy:
            return
        if row in self.rows:
            self.rows.remove(row)
        row.setParent(None)
        row.deleteLater()
        self._update_actions()

    def _on_role_changed(self) -> None:
        if not self._busy:
            self._save_roles_to_settings()

    def _save_roles_to_settings(self) -> None:
        settings = self.service.settings
        for row in self.rows:
            pid = str(row.provider_combo.currentData() or "")
            if pid and row.voice_combo.currentData():
                settings.voices[pid] = str(row.voice_combo.currentData())
        try:
            self.service.save_settings()
        except OSError:
            pass

    def _on_text_changed(self) -> None:
        text = self.editor.toPlainText()
        self.char_label.setText(f"{len(text):,} 字")
        if self.error_notice.isVisible():
            self.error_notice.hide()
        self._update_actions()

    def _update_actions(self) -> None:
        self.run_button.setEnabled(not self._busy and bool(self.editor.toPlainText().strip()) and bool(self.rows))
        self.cancel_button.setEnabled(self._busy)
        self.add_button.setEnabled(not self._busy and len(self.rows) < 6)
        self.editor.setEnabled(not self._busy)
        for row in self.rows:
            row.setEnabled(not self._busy)
            row.remove_button.setEnabled(not self._busy and len(self.rows) > 1)

    def _show_error(self, message: str, hint: str = "") -> None:
        self.error_notice.set_message((message + ("\n" if hint else "") + hint).strip(), "error")
        self.error_notice.show()

    def _start(self) -> None:
        if self._busy:
            return
        self.error_notice.hide()
        script = self.editor.toPlainText().strip()
        if not script:
            self._show_error("请先输入对话脚本。")
            return
        roles: list[DialogueRole] = []
        names: list[str] = []
        for row in self.rows:
            role = row.role()
            if role is None:
                self._show_error("有角色缺少名称、引擎或音色。", "请补全右侧角色设置，或移除暂时不用的角色。")
                return
            if role.name in names:
                self._show_error(f"角色名“{role.name}”重复了。", "每个角色需要一个不同的名字。")
                return
            names.append(role.name)
            roles.append(role)
        try:
            parse_role_script(script, tuple(names))
        except ProviderError as exc:
            self._show_error(exc.message, exc.hint)
            return
        output_dir = Path(self.service.settings.output_dir)
        try:
            output_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self._show_error("无法访问输出文件夹。", str(exc))
            return
        base = output_dir / ("多角色_" + datetime.now().strftime("%Y%m%d_%H%M%S") + ".wav")
        output, n = base, 2
        while output.exists():
            output = base.with_name(f"{base.stem}_{n}.wav")
            n += 1
        self._save_roles_to_settings()
        self._busy = True
        self.run_button.setEnabled(False)
        self.progress.setValue(0)
        self.status_label.setText("正在准备多角色合成…")
        self._update_actions()
        worker = DialogueWorker(self.service, roles, script, output, parent=self)
        worker.progress.connect(self._on_progress)
        worker.succeeded.connect(self._on_success)
        worker.failed.connect(self._on_failed)
        worker.cancelled.connect(self._on_cancelled)
        worker.finished.connect(worker.deleteLater)
        self.worker = worker
        worker.start()

    def _on_progress(self, percent: int, message: str) -> None:
        self.progress.setValue(max(0, min(100, int(percent))))
        self.status_label.setText(message)

    def _on_success(self, artifact: object) -> None:
        self.worker = None
        self._busy = False
        self._update_actions()
        self.progress.setValue(100)
        self.status_label.setText(f"多角色音频已生成：{artifact.path.name}")
        self.player.load_artifact(artifact, autoplay=bool(self.service.settings.auto_play), title="多角色对话")
        self.history_changed.emit()

    def _on_failed(self, message: str, hint: str) -> None:
        self.worker = None
        self._busy = False
        self._update_actions()
        self.status_label.setText("生成没有完成，请查看错误提示。")
        self._show_error(message, hint)

    def _on_cancelled(self) -> None:
        self.worker = None
        self._busy = False
        self._update_actions()
        self.status_label.setText("已停止多角色合成。")

    def _cancel(self) -> None:
        if self.worker is not None:
            self.cancel_button.setEnabled(False)
            self.status_label.setText("正在停止，请稍候…")
            self.worker.cancel()

    def on_shown(self) -> None:
        pass

    def shutdown(self) -> None:
        if self.worker is not None:
            self.worker.cancel()
            self.worker.wait(2500)
        self.player.shutdown()
