"""Browsable catalogue of every provider's selectable voices."""

from __future__ import annotations

from dataclasses import dataclass

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLineEdit, QSizePolicy, QVBoxLayout, QWidget,
)

from ...models import ProviderError
from ...service import WorkbenchService
from ..controls import TouchComboBox as QComboBox, TouchScrollArea as QScrollArea
from ..widgets import (
    Badge, Notice, PageHeader, button, enable_touch_scroll, format_bytes, label, show_error,
)
from ..workers import VoiceRefreshWorker


SHORT_NAMES = {
    "volc": "火山引擎", "deepseek": "DeepSeek", "baidu": "百度智能云",
    "xfyun": "讯飞开放平台", "edge": "EdgeTTS", "system": "系统 TTS",
}


@dataclass
class _Entry:
    provider: object
    voice: object


class VoiceCard(QFrame):
    def __init__(self, entry: _Entry, choose_callback, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("VoiceCard")
        self.setMinimumHeight(152)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 12)
        layout.setSpacing(5)
        top = QHBoxLayout()
        top.setSpacing(6)
        provider = entry.provider
        voice = entry.voice
        name = label(voice.name, "VoiceName")
        name.setToolTip(voice.name)
        name.setWordWrap(True)
        name.setMinimumWidth(0)
        name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        top.addWidget(name, 1)
        top.addWidget(Badge(SHORT_NAMES.get(provider.id, provider.name), "plain"))
        layout.addLayout(top)

        id_label = label(voice.id, "VoiceId")
        id_label.setToolTip(f"音色 ID：{voice.id}")
        id_label.setWordWrap(True)
        id_label.setMinimumWidth(0)
        id_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        id_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(id_label)

        meta_bits = [bit for bit in (voice.gender, voice.language) if bit]
        if voice.needs_entitlement:
            meta_bits.append("需控制台开通")
        meta = label(" · ".join(meta_bits), "VoiceDesc")
        meta.setWordWrap(True)
        layout.addWidget(meta)
        description = voice.description or "官方支持音色"
        if len(description) > 50:
            description = description[:50] + "…"
        desc = label(description, "VoiceDesc", wrap=True)
        desc.setToolTip(voice.description or description)
        desc.setMinimumWidth(0)
        desc.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(desc, 1)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        choose = button("用这个声音  →", "GhostButton")
        choose.clicked.connect(lambda checked=False: choose_callback(provider.id, voice.id))
        bottom.addWidget(choose)
        layout.addLayout(bottom)


class LibraryPage(QWidget):
    use_voice = pyqtSignal(str, str)
    voices_refreshed = pyqtSignal(str)

    def __init__(self, service: WorkbenchService, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.service = service
        self.refresh_worker: VoiceRefreshWorker | None = None
        self._limit = 36
        self._filtered: list[_Entry] = []
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(160)
        self._search_timer.timeout.connect(self._reset_and_rebuild)
        self._cards: list[VoiceCard] = []
        self._columns = 0
        self._build_ui()
        self.rebuild()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 20, 28, 14)
        root.setSpacing(12)
        root.addWidget(PageHeader("声音库", "从沉稳讲述到活泼童声，总有一种声音适合今天的课堂。"))

        toolbar = QHBoxLayout()
        toolbar.setSpacing(10)
        self.search = QLineEdit()
        self.search.setObjectName("SearchField")
        self.search.setPlaceholderText("搜索名称、风格、语言或音色 ID…")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(230)
        self.search.setMaximumWidth(380)
        self.search.textChanged.connect(self._on_search_changed)
        toolbar.addWidget(self.search)

        self.provider_filter = QComboBox()
        self.provider_filter.addItem("全部语音引擎", None)
        for provider in self.service.registry.all():
            self.provider_filter.addItem(provider.name, provider.id)
        self.provider_filter.setMinimumWidth(180)
        self.provider_filter.currentIndexChanged.connect(self._reset_and_rebuild)
        toolbar.addWidget(self.provider_filter)
        self.count_label = label("", "Tiny")
        toolbar.addWidget(self.count_label)
        toolbar.addStretch(1)
        self.refresh_button = button("刷新音色", "SecondaryButton")
        self.refresh_button.clicked.connect(self._refresh_voices)
        self.refresh_button.hide()
        toolbar.addWidget(self.refresh_button)
        root.addLayout(toolbar)

        self.notice = Notice("", "info")
        self.notice.action.hide()
        self.notice.hide()
        root.addWidget(self.notice)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setObjectName("LibraryScroll")
        enable_touch_scroll(self.scroll)
        self.container = QWidget()
        outer = QVBoxLayout(self.container)
        outer.setContentsMargins(0, 2, 4, 10)
        outer.setSpacing(10)
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(14)
        self.grid.setVerticalSpacing(14)
        self.grid.setColumnStretch(0, 1)
        self.grid.setColumnStretch(1, 1)
        self.grid.setColumnStretch(2, 1)
        outer.addLayout(self.grid)
        self.empty_label = label("没有找到匹配的音色。\n试试更短的关键词，或切换语音引擎。", "EmptyDesc")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setMinimumHeight(200)
        self.empty_label.hide()
        outer.addWidget(self.empty_label)
        self.more_button = button("加载更多音色", "SecondaryButton")
        self.more_button.clicked.connect(self._show_more)
        outer.addWidget(self.more_button, 0, Qt.AlignmentFlag.AlignHCenter)
        outer.addStretch(1)
        self.scroll.setWidget(self.container)
        root.addWidget(self.scroll, 1)

    def _on_search_changed(self, _text: str) -> None:
        self._search_timer.start()

    def _entries(self) -> list[_Entry]:
        return [_Entry(provider, voice) for provider in self.service.registry.all() for voice in provider.voices()]

    def rebuild(self) -> None:
        provider_id = self.provider_filter.currentData()
        query = self.search.text().strip().lower()
        matches: list[_Entry] = []
        for entry in self._entries():
            if provider_id and entry.provider.id != provider_id:
                continue
            voice = entry.voice
            if query:
                haystack = " ".join([
                    provider_name(entry.provider), voice.name, voice.id, voice.language,
                    voice.gender, voice.description, " ".join(voice.tags),
                ]).lower()
                if query not in haystack:
                    continue
            matches.append(entry)
        self._filtered = matches
        self.count_label.setText(f"共 {len(matches)} 个音色")
        # Edge and the cloud catalogues can be reloaded.  Windows SAPI is
        # enumerated once at startup and deliberately has no refresh button.
        self.refresh_button.setVisible(provider_id != "system")
        if provider_id is None:
            self.refresh_button.setText("刷新全部音色")
        elif provider_id == "edge":
            self.refresh_button.setText("刷新在线音色")
        else:
            self.refresh_button.setText("重新加载音色")
        self.refresh_button.setEnabled(self.refresh_worker is None or not self.refresh_worker.isRunning())
        while self.grid.count():
            item = self.grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._cards = []
        for index, entry in enumerate(matches[:self._limit]):
            card = VoiceCard(entry, self._choose_voice)
            self._cards.append(card)
        self._update_columns(force=True)
        # Replacing cards while a filter is being typed can leave the old
        # deleteLater()'d widgets painted over the first layout pass.  Run one
        # deferred placement after Qt has processed those deletions.
        QTimer.singleShot(0, self._settle_cards)
        self.empty_label.setVisible(not matches)
        remaining = max(0, len(matches) - self._limit)
        self.more_button.setVisible(remaining > 0)
        if remaining:
            self.more_button.setText(f"再看一些音色（还有 {remaining} 个）")

    def _update_columns(self, force: bool = False) -> None:
        width = self.width()
        columns = 3 if width >= 990 else (2 if width >= 730 else 1)
        if not force and columns == self._columns:
            return
        self._columns = columns
        self._place_cards()

    def _place_cards(self) -> None:
        while self.grid.count():
            self.grid.takeAt(0)
        columns = max(1, self._columns)
        for index, card in enumerate(self._cards):
            self.grid.addWidget(card, index // columns, index % columns)
        for column in range(3):
            self.grid.setColumnStretch(column, 1 if column < columns else 0)
        self.grid.invalidate()
        self.container.updateGeometry()

    def showEvent(self, event) -> None:  # noqa: N802 — Qt override name
        super().showEvent(event)
        # A page that was resized while hidden may still have its old grid
        # geometry until after the first show polish pass.
        QTimer.singleShot(0, self._reflow_if_visible)

    def _reflow_if_visible(self) -> None:
        if self.isVisible():
            self._update_columns(force=True)

    def _settle_cards(self) -> None:
        if self.isVisible() and self._cards:
            self._place_cards()
            self.grid.activate()

    def resizeEvent(self, event) -> None:  # noqa: N802 — Qt override name
        super().resizeEvent(event)
        if hasattr(self, "grid"):
            self._update_columns()

    def _reset_and_rebuild(self, *_args) -> None:
        self._limit = 36
        self.rebuild()
        self.scroll.verticalScrollBar().setValue(0)

    def _show_more(self) -> None:
        self._limit += 36
        self.rebuild()

    def _choose_voice(self, provider_id: str, voice_id: str) -> None:
        self.use_voice.emit(provider_id, voice_id)

    def _refresh_voices(self) -> None:
        provider_id = self.provider_filter.currentData()
        if provider_id == "system" or (self.refresh_worker is not None and self.refresh_worker.isRunning()):
            return
        if provider_id is None:
            # Bundled catalogues reload instantly.  Edge is the one live
            # online catalogue and is fetched on the worker thread below.
            for bundled in self.service.registry.all():
                if bundled.id not in ("system", "edge"):
                    try:
                        bundled.refresh_voices()
                    except ProviderError:
                        pass
            provider = self.service.registry.get("edge")
            target_id = "all"
        else:
            provider = self.service.registry.get(provider_id)
            target_id = provider_id
        self.refresh_button.setEnabled(False)
        self.refresh_button.setText("正在刷新…")
        self.notice.set_message("正在获取最新音色目录，请稍候…", "info")
        self.notice.show()
        worker = VoiceRefreshWorker(provider, parent=self)
        self._refreshing_provider_id = target_id
        # Bound QObject methods are delivered on the GUI thread.  A bare
        # lambda would run in the worker thread and could crash/Qt-drop UI work.
        worker.succeeded.connect(self._on_refresh_succeeded)
        worker.failed.connect(self._refresh_failed)
        worker.finished.connect(worker.deleteLater)
        self.refresh_worker = worker
        worker.start()

    def _on_refresh_succeeded(self, voices) -> None:
        self._refresh_done(str(self._refreshing_provider_id), len(voices))

    def _refresh_done(self, provider_id: str, count: int) -> None:
        self.refresh_worker = None
        labels = {"edge": "刷新在线音色", "all": "刷新全部音色"}
        self.refresh_button.setText(labels.get(provider_id, "重新加载音色"))
        if provider_id == "all":
            message = f"其他引擎已重新载入，Edge 在线音色已刷新（{count} 个）。"
        else:
            verb = "在线音色目录已刷新" if provider_id == "edge" else "已重新载入音色目录"
            message = f"{verb}，共 {count} 个可用音色。"
        self.notice.set_message(message, "info")
        self.voices_refreshed.emit(provider_id)
        self.rebuild()

    def _refresh_failed(self, message: str, hint: str) -> None:
        self.refresh_worker = None
        provider_id = str(getattr(self, "_refreshing_provider_id", "") or "")
        labels = {"edge": "刷新在线音色", "all": "刷新全部音色"}
        self.refresh_button.setText(labels.get(provider_id, "重新加载音色"))
        self.notice.set_message(message + (" " + hint if hint else ""), "warn")
        self.rebuild()

    def refresh_current_voices(self) -> None:
        """Called after another page updated the dynamic voice catalogue."""
        self._limit = 36
        self.rebuild()

    def shutdown(self) -> None:
        if self.refresh_worker is not None and self.refresh_worker.isRunning():
            self.refresh_worker.wait(2000)


def provider_name(provider) -> str:
    return provider.name
