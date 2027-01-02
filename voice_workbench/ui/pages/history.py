"""Generated-audio history with one persistent player and quick actions."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import Qt, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtMultimedia import QMediaPlayer
from PyQt6.QtWidgets import (
    QFileDialog, QFrame, QHBoxLayout, QSizePolicy, QVBoxLayout,
    QWidget,
)

from ...models import AudioArtifact, HistoryEntry
from ...service import WorkbenchService
from ...audio import atomic_copy
from ..controls import TouchCheckBox as QCheckBox, TouchScrollArea as QScrollArea, TransportButton
from ..widgets import (
    Badge, PageHeader, PlayerBar, button, confirm, enable_touch_scroll, format_bytes,
    format_clock, label, show_error,
)


class HistoryRow(QFrame):
    def __init__(
        self, entry: HistoryEntry, parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.entry = entry
        self.setObjectName("HistoryRow")
        root = QHBoxLayout(self)
        root.setContentsMargins(16, 12, 14, 12)
        root.setSpacing(12)
        self.play_button = TransportButton()
        self.play_button.setObjectName("HistoryPlayButton")
        self.play_button.setFixedSize(52, 52)
        self.play_button.setToolTip("在下方播放器中播放")
        root.addWidget(self.play_button)

        text_box = QVBoxLayout()
        text_box.setSpacing(3)
        title = label(entry.text_preview or "（无文字预览）", "HistoryText")
        title.setToolTip(entry.text)
        title.setMinimumWidth(0)
        title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        text_box.addWidget(title)
        meta_row = QHBoxLayout()
        meta_row.setSpacing(6)
        provider = entry.provider_name or "未知引擎"
        meta_row.addWidget(Badge(provider, "plain"))
        voice_name = entry.voice_name or entry.voice_id or "默认音色"
        voice_badge = Badge(voice_name, "")
        voice_badge.setToolTip(f"音色 ID：{entry.voice_id or '—'}")
        meta_row.addWidget(voice_badge)
        details = [
            _friendly_time(entry.created_at),
            format_clock(entry.duration_seconds),
            entry.audio_format.upper(),
            format_bytes(entry.size_bytes),
        ]
        details_label = label("  ·  ".join(details), "HistoryMeta")
        details_label.setMinimumWidth(0)
        details_label.setToolTip("  ·  ".join(details))
        details_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        meta_row.addWidget(details_label, 1)
        text_box.addLayout(meta_row)
        root.addLayout(text_box, 1)

        row_actions = QHBoxLayout()
        row_actions.setSpacing(4)
        self.save_button = button("另存为", "GhostButton")
        self.save_button.setToolTip("把这一段音频保存到其他位置")
        row_actions.addWidget(self.save_button)
        self.favorite_button = button("已收藏" if entry.favorite else "收藏", "GhostButton")
        self.favorite_button.setToolTip("取消收藏" if entry.favorite else "收藏这段语音")
        row_actions.addWidget(self.favorite_button)
        self.delete_button = button("删除", "GhostButton")
        row_actions.addWidget(self.delete_button)
        root.addLayout(row_actions)

    def set_playing(self, playing: bool) -> None:
        self.play_button.setPlaying(playing)
        self.play_button.setToolTip("暂停播放" if playing else "在下方播放器中播放")
        if bool(self.property("playing")) != playing:
            self.setProperty("playing", playing)
            self.style().unpolish(self)
            self.style().polish(self)
            self.update()

    def artifact(self) -> AudioArtifact:
        entry = self.entry
        return AudioArtifact(
            path=Path(entry.path), provider_id=entry.provider_id, voice_id=entry.voice_id,
            model_id=entry.model_id, audio_format=entry.audio_format,
            sample_rate=entry.sample_rate, channels=entry.channels,
            duration_seconds=entry.duration_seconds, text=entry.text,
            source=entry.provider_name or "",
        )


def _friendly_time(value: str) -> str:
    try:
        return datetime.fromisoformat(value).strftime("%m-%d %H:%M")
    except (TypeError, ValueError):
        return str(value)[:16].replace("T", " ")


class HistoryPage(QWidget):
    navigate_requested = pyqtSignal(str)

    def __init__(self, service: WorkbenchService, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.service = service
        self._entries: list[HistoryEntry] = []
        self._all_entries: list[HistoryEntry] = []
        self._limit = 30
        self._rows: list[HistoryRow] = []
        self._active_entry_id: str | None = None
        self._build_ui()
        self.player.player.playbackStateChanged.connect(self._on_playback_state)
        self.player.artifact_changed.connect(self._on_artifact_changed)
        self.refresh()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 20, 28, 14)
        root.setSpacing(12)

        header_row = QHBoxLayout()
        header_row.addWidget(PageHeader("历史记录", "每一次生成都留在这里。收藏喜欢的，随时再听。"), 1)
        self.refresh_button = button("刷新", "GhostButton")
        self.refresh_button.clicked.connect(self.refresh)
        header_row.addWidget(self.refresh_button, 0, Qt.AlignmentFlag.AlignTop)
        self.clear_button = button("清空未收藏", "GhostButton")
        self.clear_button.clicked.connect(self._clear_history)
        header_row.addWidget(self.clear_button, 0, Qt.AlignmentFlag.AlignTop)
        root.addLayout(header_row)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(10)
        self.favorites_only = QCheckBox("只看收藏")
        self.favorites_only.toggled.connect(self._toggle_favorites_only)
        toolbar.addWidget(self.favorites_only)
        self.count_label = label("", "Tiny")
        toolbar.addWidget(self.count_label)
        toolbar.addStretch(1)
        root.addLayout(toolbar)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setObjectName("HistoryScroll")
        enable_touch_scroll(self.scroll)
        self.rows_widget = QWidget()
        self.rows_layout = QVBoxLayout(self.rows_widget)
        self.rows_layout.setContentsMargins(0, 0, 4, 0)
        self.rows_layout.setSpacing(8)
        self.rows_layout.addStretch(1)
        self.scroll.setWidget(self.rows_widget)
        root.addWidget(self.scroll, 1)

        self.empty_state = self._build_empty_state()
        self.empty_state.hide()
        root.addWidget(self.empty_state, 1)

        self.more_button = button("加载更多记录", "SecondaryButton")
        self.more_button.clicked.connect(self._show_more)
        self.more_button.hide()
        root.addWidget(self.more_button, 0, Qt.AlignmentFlag.AlignHCenter)

        self.player = PlayerBar()
        root.addWidget(self.player)

    def _build_empty_state(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.setSpacing(8)
        title = label("还没有历史记录", "EmptyTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(title)
        desc = label("在工作台生成第一段语音后，它会带着音色与文字出现在这里。", "EmptyDesc")
        desc.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(desc)
        action = button("去创作  →", "PrimaryButton")
        action.clicked.connect(lambda: self.navigate_requested.emit("studio"))
        layout.addWidget(action, 0, Qt.AlignmentFlag.AlignCenter)
        return container

    def refresh(self) -> None:
        self._all_entries = self.service.history.list(limit=500)
        self._entries = [entry for entry in self._all_entries if entry.favorite] if self.favorites_only.isChecked() else list(self._all_entries)
        self._limit = 30
        self._rebuild()

    def _rebuild(self) -> None:
        while self.rows_layout.count():
            item = self.rows_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        visible = self._entries[:self._limit]
        self._rows = []
        for entry in visible:
            row = HistoryRow(entry)
            row.play_button.clicked.connect(lambda checked=False, e=entry: self._play(e))
            row.save_button.clicked.connect(lambda checked=False, e=entry: self._save_entry(e))
            row.favorite_button.clicked.connect(lambda checked=False, e=entry: self._toggle_favorite(e))
            row.delete_button.clicked.connect(lambda checked=False, e=entry: self._delete_entry(e))
            self.rows_layout.addWidget(row)
            self._rows.append(row)
        self.rows_layout.addStretch(1)
        filtered = self.favorites_only.isChecked()
        self.empty_state.setVisible(not self._entries)
        self.scroll.setVisible(bool(self._entries))
        if not self._entries:
            empty_title = self.empty_state.findChild(type(label("x")), "EmptyTitle")
            empty_desc = self.empty_state.findChild(type(label("x")), "EmptyDesc")
            if filtered:
                if empty_title:
                    empty_title.setText("还没有收藏的声音")
                if empty_desc:
                    empty_desc.setText("在历史记录里点一下“收藏”，喜欢的片段就会留在这里。")
            else:
                if empty_title:
                    empty_title.setText("还没有历史记录")
                if empty_desc:
                    empty_desc.setText("在工作台生成第一段语音后，它会带着音色与文字出现在这里。")
        self.count_label.setText(f"共 {len(self._entries)} 条记录（最多显示最近 500 条）")
        remaining = max(0, len(self._entries) - self._limit)
        self.more_button.setVisible(remaining > 0)
        if remaining:
            self.more_button.setText(f"加载更多记录（还有 {remaining} 条）")
        self.clear_button.setEnabled(bool(self._all_entries))
        self.player.set_playlist([row.artifact() for row in self._rows])
        self._sync_rows()

    def _toggle_favorites_only(self, _checked: bool) -> None:
        self.refresh()

    def _show_more(self) -> None:
        self._limit += 30
        self._rebuild()

    def _play(self, entry: HistoryEntry) -> None:
        path = Path(entry.path)
        if not path.is_file():
            show_error(self, "找不到音频文件", "这条历史记录对应的音频可能已被移动或删除。", f"原路径：{path}")
            return
        if (
            self._active_entry_id == entry.id
            and self.player.artifact is not None
            and Path(self.player.artifact.path) == path
        ):
            if self.player.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
                if self.player.player.playbackState() == QMediaPlayer.PlaybackState.StoppedState:
                    self.player.player.setPosition(0)
                self.player.toggle()
            else:
                self.player.toggle()
            self._sync_rows()
            return
        self._active_entry_id = entry.id
        artifact = HistoryRow(entry).artifact()
        self.player.load_artifact(artifact, autoplay=True, title=entry.text.strip() or entry.text_preview)
        self._sync_rows()

    def _on_playback_state(self, _state) -> None:
        self._sync_rows()

    def _on_artifact_changed(self, artifact) -> None:
        if artifact is None:
            return
        target = Path(artifact.path)
        match = next((entry for entry in self._entries if Path(entry.path) == target), None)
        self._active_entry_id = match.id if match is not None else None
        self._sync_rows()

    def _sync_rows(self) -> None:
        state = self.player.player.playbackState()
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        for row in self._rows:
            is_active = row.entry.id == self._active_entry_id and playing
            row.set_playing(is_active)

    def _save_entry(self, entry: HistoryEntry) -> None:
        source = Path(entry.path)
        if not source.is_file():
            show_error(self, "找不到音频文件", "这条历史记录对应的音频可能已被移动或删除。", f"原路径：{source}")
            return
        suffix = entry.audio_format or source.suffix.lstrip(".")
        suggested_name = f"朗读仓_{_safe_stem(entry.text_preview or '朗读')}.{suffix}"
        destination, _ = QFileDialog.getSaveFileName(
            self, "另存为音频", str(source.parent / suggested_name), f"{suffix.upper()} 音频 (*.{suffix})",
        )
        if not destination:
            return
        target = Path(destination)
        if target.resolve() == source.resolve():
            return
        try:
            atomic_copy(source, target)
        except OSError as exc:
            show_error(self, "保存失败", "无法写入所选位置。", str(exc))
            return

    def _toggle_favorite(self, entry: HistoryEntry) -> None:
        new_value = not entry.favorite
        if self.service.history.set_favorite(entry.id, new_value):
            self.refresh()

    def _delete_entry(self, entry: HistoryEntry) -> None:
        if not confirm(self, "删除历史记录", "将移除这条记录，但磁盘上的音频文件会保留。", "删除"):
            return
        self.service.history.delete(entry.id)
        if entry.id == self._active_entry_id:
            self.player.stop()
            self.player.artifact = None
            self._active_entry_id = None
        self.refresh()

    def _clear_history(self) -> None:
        if not self._all_entries or not confirm(
            self, "清空未收藏的历史记录",
            "已收藏的语音会保留，已生成的音频文件也不会被删除。", "清空",
        ):
            return
        self.service.history.clear(keep_favorites=True)
        if self._active_entry_id and (self.player.artifact is None or not any(
            item.id == self._active_entry_id for item in self.service.history.list(limit=500)
        )):
            self.player.stop()
            self.player.artifact = None
            self._active_entry_id = None
        self.refresh()

    def on_shown(self) -> None:
        self.refresh()

    def shutdown(self) -> None:
        self.player.shutdown()


def _heading() -> QWidget:
    return QWidget()


def _safe_stem(text: str) -> str:
    cleaned = "".join(ch for ch in text if ch not in '\\/:*?"<>|\r\n\t').strip(" .")
    return cleaned[:22] or "朗读"
