"""The focused, single-utterance synthesis desk."""

from __future__ import annotations

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QProgressBar,
    QVBoxLayout, QWidget,
)

from ...models import ProviderError, SynthesisRequest
from ...service import WorkbenchService
from ..controls import (
    TouchCheckBox as QCheckBox, TouchComboBox as QComboBox, TouchDoubleSpinBox as QDoubleSpinBox,
    TouchScrollArea as QScrollArea, TouchSpinBox as QSpinBox,
)
from ..widgets import (
    Card, Divider, Notice, PageHeader, PlayerBar, ResponsiveColumns, TOUCH_TARGET,
    button, enable_touch_scroll, fill_model_combo, fill_provider_combo,
    fill_voice_combo, label, show_error,
)
from ..workers import SynthesisWorker


SAMPLES: tuple[tuple[str, str], ...] = (
    ("课堂开场", "同学们好，欢迎来到今天的课堂。请准备好课本和笔记本，我们一起开始今天的学习。"),
    ("课文片段", "秋天的雨，是一把钥匙。它带着清凉和温柔，轻轻地，轻轻地，趁你没留意，把秋天的大门打开了。"),
    ("故事旁白", "很久很久以前，在一座安静的小山村里，住着一个爱提问的孩子。每当夜幕降临，他总会望着星空，想弄明白那些闪闪发光的秘密。"),
)


class StudioPage(QWidget):
    navigate_requested = pyqtSignal(str)
    history_changed = pyqtSignal()

    def __init__(self, service: WorkbenchService, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.service = service
        self.worker: SynthesisWorker | None = None
        self.current_provider_id = ""
        self.current_model_id = ""
        self._option_widgets: dict[str, tuple[object, QWidget]] = {}
        self._option_holders: dict[str, QWidget] = {}
        self._error_highlighted: list[QWidget] = []
        self._loading = True
        self._busy = False
        self.last_artifact = None
        self._build_ui()
        self._load_initial()

    def resizeEvent(self, event) -> None:  # noqa: N802 — Qt override name
        super().resizeEvent(event)
        # A laptop at 150% scaling has about 700 logical pixels of height.
        # Give the editor a smaller floor there so the whole script desk,
        # including its action buttons, fits without hiding behind the player.
        # Leave a little more room on 150%-scaled laptop screens (about
        # 650 logical pixels): with the navigation rail collapsed, the
        # entire home page should fit without a vertical scrollbar.
        self.editor.setMinimumHeight(140 if self.height() < 700 else 160 if self.height() < 760 else 220)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 20, 28, 14)
        root.setSpacing(12)
        root.addWidget(PageHeader("把文字，读成好声音", "输入课文、讲稿或故事，选择喜欢的音色，剩下的交给朗读仓。"))

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        enable_touch_scroll(scroll)
        self.scroll = scroll
        root.addWidget(scroll, 1)

        # ── Left: writing desk ─────────────────────────────────────────────
        editor_card = Card(margins=(24, 21, 24, 18), spacing=11)
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(label("朗读文本", "SectionTitle"))
        top.addStretch(1)
        self.char_label = label("0 字", "Tiny")
        top.addWidget(self.char_label)
        self.clear_button = button("清空", "GhostButton")
        self.clear_button.clicked.connect(self._clear_text)
        top.addWidget(self.clear_button)
        editor_card.layout_.addLayout(top)

        self.editor = QPlainTextEdit()
        self.editor.setObjectName("ScriptEditor")
        self.editor.setPlaceholderText("在这里写下想让学生听见的内容…\n\n可以直接粘贴课文、教案或演讲稿。")
        self.editor.setMinimumHeight(220)
        self.editor.setTabChangesFocus(True)
        self.editor.textChanged.connect(self._on_text_changed)
        editor_card.layout_.addWidget(self.editor, 1)

        self.model_hint = label("", "Tiny", wrap=True)
        editor_card.layout_.addWidget(self.model_hint)

        samples_row = QHBoxLayout()
        samples_row.setSpacing(7)
        samples_row.addWidget(label("试试示例", "Tiny"))
        for title, text in SAMPLES:
            chip = button(title, "ChipButton")
            chip.clicked.connect(lambda checked=False, t=text: self._set_text(t))
            samples_row.addWidget(chip)
        samples_row.addStretch(1)
        editor_card.layout_.addLayout(samples_row)

        self.progress_frame = QWidget()
        progress_layout = QVBoxLayout(self.progress_frame)
        progress_layout.setContentsMargins(0, 2, 0, 2)
        progress_layout.setSpacing(5)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(8)
        progress_layout.addWidget(self.progress_bar)
        status_row = QHBoxLayout()
        status_row.setSpacing(8)
        self.status_label = label("正在准备…", "Tiny", wrap=True)
        status_row.addWidget(self.status_label, 1)
        self.cancel_button = button("停止", "DangerButton")
        self.cancel_button.clicked.connect(self._cancel)
        status_row.addWidget(self.cancel_button)
        progress_layout.addLayout(status_row)
        self.progress_frame.hide()
        editor_card.layout_.addWidget(self.progress_frame)

        self.error_notice = Notice("", "error", "去设置")
        self.error_notice.action_clicked.connect(lambda: self.navigate_requested.emit("settings"))
        self.error_notice.hide()
        editor_card.layout_.addWidget(self.error_notice)

        action_row = QHBoxLayout()
        action_row.setSpacing(10)
        self.preview_button = button("试听当前音色", "SecondaryButton", tip="用一句示例台词试听音色，不会写入历史记录")
        self.preview_button.clicked.connect(lambda: self._start_synthesis(preview=True))
        action_row.addWidget(self.preview_button)
        action_row.addStretch(1)
        self.shortcut_hint = label("Ctrl + Enter", "Tiny")
        action_row.addWidget(self.shortcut_hint)
        self.generate_button = button("开始合成  →", "PrimaryButton")
        self.generate_button.setMinimumWidth(140)
        self.generate_button.clicked.connect(lambda: self._start_synthesis(preview=False))
        action_row.addWidget(self.generate_button)
        editor_card.layout_.addLayout(action_row)

        # ── Right: sound & model card ──────────────────────────────────────
        right_panel = QWidget()
        right = QVBoxLayout(right_panel)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(8)
        voice_card = Card(margins=(21, 16, 21, 15), spacing=10)
        right.addWidget(voice_card)
        header_row = QHBoxLayout()
        header_row.addWidget(label("声音与模型", "SectionTitle"))
        header_row.addStretch(1)
        self.provider_badge = label("引擎", "Badge")
        header_row.addWidget(self.provider_badge)
        voice_card.layout_.addLayout(header_row)
        voice_card.layout_.addWidget(label("官方支持的音色与模型，直接选择。", "SectionHint", wrap=True))

        field = QVBoxLayout()
        field.setSpacing(4)
        field.addWidget(label("语音引擎", "FieldLabel"))
        self.provider_combo = QComboBox()
        self.provider_combo.setMinimumHeight(TOUCH_TARGET)
        field.addWidget(self.provider_combo)
        voice_card.layout_.addLayout(field)

        two_cols = QHBoxLayout()
        two_cols.setSpacing(9)
        model_col = QVBoxLayout()
        model_col.setSpacing(4)
        model_col.addWidget(label("模型", "FieldLabel"))
        self.model_combo = QComboBox()
        self.model_combo.setMinimumHeight(TOUCH_TARGET)
        model_col.addWidget(self.model_combo)
        two_cols.addLayout(model_col, 3)
        voice_col = QVBoxLayout()
        voice_col.setSpacing(4)
        voice_col.addWidget(label("音色", "FieldLabel"))
        self.voice_combo = QComboBox()
        self.voice_combo.setMinimumHeight(TOUCH_TARGET)
        self.voice_combo.setMaxVisibleItems(18)
        voice_col.addWidget(self.voice_combo)
        two_cols.addLayout(voice_col, 4)
        voice_card.layout_.addLayout(two_cols)
        self.model_desc = label("", "Tiny", wrap=True)
        voice_card.layout_.addWidget(self.model_desc)
        self.voice_meta = label("", "Tiny", wrap=True)
        voice_card.layout_.addWidget(self.voice_meta)

        self.credential_notice = Notice("", "warn", "去设置")
        self.credential_notice.action_clicked.connect(lambda: self.navigate_requested.emit("settings"))
        self.credential_notice.hide()
        voice_card.layout_.addWidget(self.credential_notice)

        voice_card.layout_.addWidget(Divider())
        toggle_row = QHBoxLayout()
        self.details_toggle = button("更多合成细节  ＋", "GhostButton", tip="语速、音高、格式、风格指令等都在这里")
        self.details_toggle.setCheckable(True)
        self.details_toggle.toggled.connect(self._toggle_details)
        toggle_row.addWidget(self.details_toggle)
        toggle_row.addStretch(1)
        voice_card.layout_.addLayout(toggle_row)
        self.advanced_panel = QWidget()
        self.advanced_layout = QGridLayout(self.advanced_panel)
        self.advanced_layout.setContentsMargins(0, 4, 0, 0)
        self.advanced_layout.setHorizontalSpacing(12)
        self.advanced_layout.setVerticalSpacing(10)
        self.advanced_layout.setColumnStretch(0, 1)
        self.advanced_layout.setColumnStretch(1, 1)
        self.advanced_panel.hide()
        voice_card.layout_.addWidget(self.advanced_panel)

        tip_card = Card(margins=(18, 10, 18, 10), spacing=5)
        tip_card.layout_.addWidget(label("让朗读更自然", "Eyebrow"))
        self.tip_text = label("在句子之间留一点停顿，适当使用逗号和句号。需要更丰富的表现力时，可以到“更多合成细节”里描述语气与场景。", "SectionHint", wrap=True)
        tip_card.layout_.addWidget(self.tip_text)
        right.addWidget(tip_card)
        right.addStretch(1)

        self.columns = ResponsiveColumns(editor_card, right_panel, stretches=(5, 3),
                                         compact_below=880, spacing=18, compact_spacing=14)
        scroll.setWidget(self.columns)

        self.player = PlayerBar()
        root.addWidget(self.player)
        QShortcut(QKeySequence("Ctrl+Return"), self, activated=lambda: self._start_synthesis(preview=False))
        QShortcut(QKeySequence("Ctrl+Enter"), self, activated=lambda: self._start_synthesis(preview=False))

    def _load_initial(self) -> None:
        providers = self.service.registry.all()
        settings = self.service.settings
        fill_provider_combo(self.provider_combo, providers, settings.provider_id)
        self.editor.blockSignals(True)
        self.editor.setPlainText(settings.last_text or "")
        self.editor.blockSignals(False)
        self.provider_combo.currentIndexChanged.connect(self._on_provider_changed)
        self.model_combo.currentIndexChanged.connect(self._on_model_changed)
        self.voice_combo.currentIndexChanged.connect(self._on_voice_changed)
        self._loading = False
        self._load_provider_ui()
        self._on_text_changed()

    def _load_provider_ui(self) -> None:
        self._loading = True
        provider_id = self.provider_combo.currentData()
        if not provider_id:
            self._loading = False
            return
        provider = self.service.registry.get(provider_id)
        self.current_provider_id = provider_id
        self.model_combo.blockSignals(True)
        self.voice_combo.blockSignals(True)
        fill_model_combo(self.model_combo, provider, self.service.settings.models.get(provider_id, ""))
        fill_voice_combo(self.voice_combo, provider, self.service.settings.voices.get(provider_id, ""))
        self.model_combo.blockSignals(False)
        self.voice_combo.blockSignals(False)
        self.current_model_id = str(self.model_combo.currentData() or "")
        model = provider.get_model(self.current_model_id)
        self._build_options(provider, model)
        self._update_model_info()
        self._update_voice_meta()
        self._update_credential_notice()
        self._loading = False
        settings = self.service.settings
        settings.provider_id = provider_id
        if self.model_combo.currentData():
            settings.models[provider_id] = self.model_combo.currentData()
        if self.voice_combo.currentData():
            settings.voices[provider_id] = self.voice_combo.currentData()
        self._save_settings()
        self._refresh_generate_enabled()

    def _build_options(self, provider, model) -> None:
        while self.advanced_layout.count():
            item = self.advanced_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._option_widgets = {}
        self._option_holders = {}
        self.current_model_id = model.id
        defaults = provider._defaults(model)
        saved = self.service.settings.options_for(provider.id, model.id)
        row = col = 0
        for spec in provider._specs_for(model):
            value = saved.get(spec.key, defaults.get(spec.key, spec.default))
            spans_two = spec.key == "instructions" or "\n" in str(spec.default)
            holder = QWidget()
            holder_layout = QVBoxLayout(holder)
            holder_layout.setContentsMargins(0, 0, 0, 0)
            holder_layout.setSpacing(4)
            if spec.kind == "check":
                checkbox = QCheckBox(spec.label)
                checkbox.setChecked(bool(value))
                if spec.help:
                    checkbox.setToolTip(spec.help)
                holder_layout.addWidget(checkbox)
                widget: QWidget = checkbox
            else:
                field_label = label(spec.label, "FieldLabel")
                if spec.help:
                    field_label.setToolTip(spec.help)
                holder_layout.addWidget(field_label)
                if spec.kind == "select":
                    combo = QComboBox()
                    for choice_value, choice_label in spec.choices:
                        combo.addItem(choice_label, choice_value)
                    index = combo.findData(value)
                    if index < 0:
                        index = combo.findData(spec.default)
                    combo.setCurrentIndex(max(0, index))
                    if spec.help:
                        combo.setToolTip(spec.help)
                    holder_layout.addWidget(combo)
                    widget = combo
                    combo.currentIndexChanged.connect(lambda _i, key=spec.key: self._on_option_changed(key))
                elif spec.kind == "int":
                    spin = QSpinBox()
                    spin.setRange(int(spec.minimum if spec.minimum is not None else -999999),
                                  int(spec.maximum if spec.maximum is not None else 999999))
                    spin.setSingleStep(int(spec.step) or 1)
                    spin.setSuffix(spec.suffix)
                    spin.setValue(int(value))
                    if spec.help:
                        spin.setToolTip(spec.help)
                    holder_layout.addWidget(spin)
                    widget = spin
                    spin.valueChanged.connect(lambda _v, key=spec.key: self._on_option_changed(key))
                elif spec.kind == "float":
                    spin = QDoubleSpinBox()
                    spin.setDecimals(2)
                    spin.setRange(float(spec.minimum if spec.minimum is not None else -999999),
                                  float(spec.maximum if spec.maximum is not None else 999999))
                    spin.setSingleStep(float(spec.step) or 0.05)
                    spin.setSuffix(spec.suffix)
                    spin.setValue(float(value))
                    if spec.help:
                        spin.setToolTip(spec.help)
                    holder_layout.addWidget(spin)
                    widget = spin
                    spin.valueChanged.connect(lambda _v, key=spec.key: self._on_option_changed(key))
                elif spans_two:
                    text_edit = QPlainTextEdit()
                    text_edit.setObjectName("InstructionsEdit")
                    text_edit.setPlainText(str(value))
                    text_edit.setPlaceholderText(
                        "每行写一条朗读要求，也可以只写一句。\n"
                        "例如：用温和、耐心的课堂语气朗读\n"
                        "重点句放慢，在逗号处稍作停顿"
                    )
                    if spec.help:
                        text_edit.setToolTip(spec.help)
                    text_edit.setAccessibleName("风格指令（每行一条）")
                    text_edit.setMinimumHeight(132)
                    holder_layout.addWidget(text_edit)
                    holder_layout.addWidget(label(
                        "每行一条，不用写引号。可描述语气、情绪、语速、停顿和重音；"
                        "写得越具体，朗读越贴近你的课堂。",
                        "Tiny", wrap=True,
                    ))
                    widget = text_edit
                    text_edit.textChanged.connect(lambda key=spec.key: self._on_option_changed(key))
                else:
                    line_edit = QLineEdit(str(value))
                    line_edit.setPlaceholderText(spec.help or "")
                    holder_layout.addWidget(line_edit)
                    widget = line_edit
                    line_edit.textChanged.connect(lambda _text, key=spec.key: self._on_option_changed(key))
            self._option_widgets[spec.key] = (spec, widget)
            self._option_holders[spec.key] = holder
            if spans_two:
                self.advanced_layout.addWidget(holder, row, col, 1, 2)
                row += 1
                col = 0
                continue
            self.advanced_layout.addWidget(holder, row, col)
            col += 1
            if col >= 2:
                col = 0
                row += 1
        self._adjust_dependent_options()

    def _option_value(self, key: str):
        spec, widget = self._option_widgets[key]
        if isinstance(widget, QCheckBox):
            return widget.isChecked()
        if isinstance(widget, QComboBox):
            return widget.currentData()
        if isinstance(widget, (QSpinBox, QDoubleSpinBox)):
            return widget.value()
        if isinstance(widget, QPlainTextEdit):
            return widget.toPlainText()
        if isinstance(widget, QLineEdit):
            return widget.text()
        return spec.default

    def _set_option_silently(self, key: str, value) -> None:
        if key not in self._option_widgets:
            return
        spec, widget = self._option_widgets[key]
        widget.blockSignals(True)
        if isinstance(widget, QComboBox):
            index = widget.findData(value)
            if index >= 0:
                widget.setCurrentIndex(index)
        elif isinstance(widget, QCheckBox):
            widget.setChecked(bool(value))
        elif isinstance(widget, (QSpinBox, QDoubleSpinBox)):
            widget.setValue(value)
        elif isinstance(widget, QPlainTextEdit):
            widget.setPlainText(str(value))
        elif isinstance(widget, QLineEdit):
            widget.setText(str(value))
        widget.blockSignals(False)

    def _adjust_dependent_options(self) -> None:
        provider_id = self.current_provider_id
        if "format" not in self._option_widgets:
            return
        fmt = self._option_value("format")
        if provider_id == "volc":
            if fmt == "ogg_opus":
                self._set_option_silently("sample_rate", 48000)
                self._set_option_silently("bit_rate", 160000)
            elif fmt == "pcm":
                self._set_option_silently("bit_rate", "")
            else:
                # Keep “自动” visible in the form; it is resolved to a legal
                # concrete bitrate when the request is collected.  Only an
                # actually unsupported saved value is reset to 自动.
                if self._option_value("bit_rate") not in ("", 64000, 160000):
                    self._set_option_silently("bit_rate", "")
                allowed_rates = (8000, 16000, 22050, 24000, 32000, 44100, 48000)
                if self._option_value("sample_rate") not in allowed_rates:
                    self._set_option_silently("sample_rate", 24000)
            if "sample_rate" in self._option_widgets:
                self._option_widgets["sample_rate"][1].setEnabled(fmt != "ogg_opus")
            if "bit_rate" in self._option_widgets:
                self._option_widgets["bit_rate"][1].setEnabled(fmt == "mp3")
        elif provider_id == "baidu" and "sample_rate" in self._option_widgets:
            if self.current_model_id == "baidu-sync":
                allowed = (8000, 16000, 24000) if fmt == "pcm" else (16000, 24000)
            elif self.current_model_id == "baidu-long":
                allowed = (16000, 48000) if fmt in ("mp3", "wav") else (8000, 16000)
            else:
                allowed = (8000, 16000, 24000) if fmt == "pcm" else (16000, 24000)
            combo = self._option_widgets["sample_rate"][1]
            if isinstance(combo, QComboBox):
                for index in range(combo.count()):
                    combo.model().item(index).setEnabled(combo.itemData(index) in allowed)
                if combo.currentData() not in allowed:
                    self._set_option_silently("sample_rate", allowed[0])
            if fmt == "wav" and self.current_model_id == "baidu-long":
                self._set_option_silently("sample_rate", 16000)
        elif provider_id == "xfyun" and "sample_rate" in self._option_widgets:
            sample_widget = self._option_widgets["sample_rate"][1]
            if fmt == "mp3":
                self._set_option_silently("sample_rate", 16000)
                sample_widget.setEnabled(False)
            else:
                sample_widget.setEnabled(True)
                if self._option_value("sample_rate") not in (8000, 16000):
                    self._set_option_silently("sample_rate", 16000)

    def _raw_options(self) -> dict:
        return {key: self._option_value(key) for key in self._option_widgets}

    def _resolve_options(self, provider_id: str, options: dict) -> dict:
        """Resolve automatic/incompatible dependent choices before validation.

        The visible form keeps “自动” selected, while the request carries a
        concrete value that the provider will accept.  This avoids forcing a
        teacher to hunt for a legal bitrate or sampling-rate combination.
        """
        result = dict(options)
        fmt = str(result.get("format", "")).lower()
        if provider_id == "volc":
            if fmt == "ogg_opus":
                result.update(sample_rate=48000, bit_rate=160000)
            elif fmt == "pcm":
                result["bit_rate"] = ""
            elif fmt == "mp3":
                if result.get("bit_rate") not in (64000, 160000):
                    result["bit_rate"] = 64000
                if result.get("sample_rate") not in (8000, 16000, 22050, 24000, 32000, 44100, 48000):
                    result["sample_rate"] = 24000
        elif provider_id == "baidu":
            model_id = str(self.model_combo.currentData() or self.current_model_id)
            if model_id == "baidu-sync":
                allowed = (8000, 16000, 24000) if fmt == "pcm" else (16000, 24000)
            elif model_id == "baidu-long":
                if fmt == "wav":
                    allowed = (16000,)
                elif fmt == "pcm":
                    allowed = (8000, 16000)
                else:
                    allowed = (16000, 48000)
            else:
                allowed = (8000, 16000, 24000) if fmt == "pcm" else (16000, 24000)
            if result.get("sample_rate") not in allowed:
                result["sample_rate"] = allowed[0]
        elif provider_id == "xfyun" and fmt != "pcm":
            result["sample_rate"] = 16000 if fmt == "mp3" else result.get("sample_rate", 16000)
            if fmt == "wav" and result["sample_rate"] not in (8000, 16000):
                result["sample_rate"] = 16000
        return result

    def _collect_options(self, provider_id: str | None = None) -> dict:
        pid = provider_id or self.current_provider_id
        if pid != self.current_provider_id:
            return self.service.settings.options_for(pid, self.service.settings.models.get(pid, ""))
        return self._resolve_options(pid, self._raw_options())

    def _flush_options(self, provider_id: str) -> None:
        if provider_id and provider_id == self.current_provider_id and self._option_widgets:
            self.service.settings.remember_options(
                provider_id, self.current_model_id or str(self.model_combo.currentData() or ""),
                self._raw_options(),
            )

    def _on_option_changed(self, key: str) -> None:
        if self._loading:
            return
        self._loading = True
        self._adjust_dependent_options()
        self._loading = False
        self._clear_option_errors()
        self._flush_options(self.current_provider_id)
        self._save_settings()

    def _on_provider_changed(self, _index: int) -> None:
        if self._loading:
            return
        old = self.current_provider_id
        if old:
            self._flush_options(old)
        self._load_provider_ui()
        try:
            self.service.save_settings()
        except OSError:
            pass

    def _on_model_changed(self, _index: int) -> None:
        if self._loading or not self.current_provider_id:
            return
        model_id = self.model_combo.currentData()
        if model_id:
            old_model = self.current_model_id
            if old_model and old_model != model_id and self._option_widgets:
                self.service.settings.remember_options(
                    self.current_provider_id, old_model, self._raw_options(),
                )
            self.service.settings.models[self.current_provider_id] = model_id
            provider = self.service.registry.get(self.current_provider_id)
            model = provider.get_model(model_id)
            self._loading = True
            self._build_options(provider, model)
            self._loading = False
            self._update_credential_notice()
        self._update_model_info()
        self._update_counter()
        self._save_settings()

    def _on_voice_changed(self, _index: int) -> None:
        if self._loading or not self.current_provider_id:
            return
        voice_id = self.voice_combo.currentData()
        if voice_id:
            self.service.settings.voices[self.current_provider_id] = voice_id
        self._update_voice_meta()
        self._save_settings()
        self._refresh_generate_enabled()

    def _update_model_info(self) -> None:
        provider = self.service.registry.get(self.current_provider_id)
        model_id = self.model_combo.currentData()
        if not model_id:
            self.model_desc.setText("")
            self.model_hint.setText("")
            return
        model = provider.get_model(model_id)
        self.model_desc.setText(model.description)
        limit = f"单次上限 {model.max_chars:,} 字"
        if model.max_bytes:
            limit += f" · {model.max_bytes:,} 字节"
        self.model_hint.setText(f"{model.name}  ·  {limit} · 超出上限会自动分段合成")
        self._update_counter()

    def _update_voice_meta(self) -> None:
        if not self.current_provider_id:
            return
        provider = self.service.registry.get(self.current_provider_id)
        voice_id = self.voice_combo.currentData()
        if not voice_id:
            self.voice_meta.setText("没有检测到可用音色，请检查系统语音组件或刷新音色库。")
            return
        try:
            voice = provider.get_voice(voice_id)
        except ProviderError:
            self.voice_meta.setText("")
            return
        details = voice.description or "官方音色"
        if voice.needs_entitlement:
            details += " · 需在控制台开通"
        self.voice_meta.setText(f"{details}\n音色 ID：{voice.id}")

    def _update_credential_notice(self) -> None:
        provider = self.service.registry.get(self.current_provider_id)
        if not provider.needs_key or not provider.credential_fields:
            self.credential_notice.hide()
            return
        creds = self.service.credentials(provider.id)
        needs_long_secret = provider.id == "baidu" and self.current_model_id == "baidu-long"
        missing = [
            field.label for field in provider.credential_fields
            if not creds.get(field.key) and (not field.optional or needs_long_secret)
        ]
        if missing:
            self.credential_notice.set_message(f"使用{provider.name}前，请先在设置中配置 {'、'.join(missing)}。", "warn")
            self.credential_notice.show()
        else:
            self.credential_notice.hide()

    def refresh_credentials(self) -> None:
        if self.current_provider_id:
            self._update_credential_notice()
            self._refresh_generate_enabled()

    def refresh_voices(self) -> None:
        if not self.current_provider_id:
            return
        provider = self.service.registry.get(self.current_provider_id)
        selected = self.voice_combo.currentData() or self.service.settings.voices.get(provider.id, "")
        self.voice_combo.blockSignals(True)
        fill_voice_combo(self.voice_combo, provider, selected)
        self.voice_combo.blockSignals(False)
        self._update_voice_meta()
        self._refresh_generate_enabled()

    def _toggle_details(self, checked: bool) -> None:
        self.advanced_panel.setVisible(checked)
        self.details_toggle.setText("收起合成细节  －" if checked else "更多合成细节  ＋")

    def _on_text_changed(self) -> None:
        text = self.editor.toPlainText()
        self.char_label.setText(f"{len(text):,} 字")
        self._update_counter()
        self._refresh_generate_enabled()
        if self.error_notice.isVisible():
            self.error_notice.hide()

    def _update_counter(self) -> None:
        if not hasattr(self, "model_combo") or not self.current_provider_id:
            return
        provider = self.service.registry.get(self.current_provider_id)
        model_id = self.model_combo.currentData()
        if not model_id:
            self.char_label.setStyleSheet("")
            return
        model = provider.get_model(model_id)
        text = self.editor.toPlainText()
        over = len(text) > model.max_chars
        if model.max_bytes:
            try:
                over = over or len(text.encode(model.encoding)) > model.max_bytes
            except UnicodeEncodeError:
                over = True
        self.char_label.setStyleSheet("color: #A66A21; font-weight: 700;" if over and text else "")

    def _refresh_generate_enabled(self) -> None:
        has_voice = bool(self.voice_combo.currentData())
        has_text = bool(self.editor.toPlainText().strip())
        enabled = not self._busy and has_voice and has_text
        self.generate_button.setEnabled(enabled)
        self.preview_button.setEnabled(not self._busy and has_voice)
        self.clear_button.setEnabled(not self._busy and bool(self.editor.toPlainText()))
        for combo in (self.provider_combo, self.model_combo, self.voice_combo):
            combo.setEnabled(not self._busy)
        if self._busy:
            self.shortcut_hint.setText("正在生成")
        else:
            self.shortcut_hint.setText("Ctrl + Enter")

    def _save_settings(self) -> None:
        try:
            self.service.save_settings()
        except OSError:
            pass

    def _set_text(self, text: str) -> None:
        if self._busy:
            return
        self.editor.setPlainText(text)
        self.editor.setFocus()

    def _clear_text(self) -> None:
        if self._busy:
            return
        self.editor.clear()
        self.editor.setFocus()

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.progress_frame.setVisible(busy)
        self._refresh_generate_enabled()
        self.details_toggle.setEnabled(not busy)
        if busy:
            self.cancel_button.setEnabled(True)
            self.cancel_button.setText("停止")

    def _show_error(self, message: str, hint: str) -> None:
        self.error_notice.set_message(message + (f"\n{hint}" if hint else ""), "error")
        wants_settings = any(word in (message + hint) for word in ("设置", "凭据", "API Key", "环境变量", "App ID"))
        self.error_notice.action.setVisible(wants_settings)
        self.error_notice.show()

    def _clear_option_errors(self) -> None:
        for widget in self._error_highlighted:
            try:
                widget.setProperty("errorHighlight", False)
                widget.style().unpolish(widget)
                widget.style().polish(widget)
                widget.update()
            except RuntimeError:
                pass
        self._error_highlighted = []

    def _focus_error_option(self, message: str) -> None:
        """Open advanced details and make the rejected setting unmistakable."""
        lowered = message.lower()
        rules = (
            ("bit_rate", ("码率", "bit_rate", "bitrate", "bit rate")),
            ("sample_rate", ("采样率", "sample_rate", "sample rate", "samplerate")),
            ("format", ("音频格式", "输出格式", "format")),
            ("speed", ("语速", "speed")),
            ("pitch", ("音调", "pitch")),
            ("volume", ("音量", "volume")),
            ("instructions", ("风格指令", "instructions", "instruction")),
            ("rate", ("语速", "rate")),
        )
        keys = []
        for key, words in rules:
            if key in self._option_widgets and any(word in lowered for word in words):
                keys.append(key)
        # “rate” is the local SAPI speed key; do not confuse it with bit rate.
        if "bit_rate" in keys and "rate" in keys:
            keys.remove("rate")
        if not keys:
            return
        self._clear_option_errors()
        for key in keys:
            widget = self._option_widgets[key][1]
            widget.setProperty("errorHighlight", True)
            widget.style().unpolish(widget)
            widget.style().polish(widget)
            widget.update()
            self._error_highlighted.append(widget)
        target_key = keys[0]
        if not self.details_toggle.isChecked():
            self.details_toggle.setChecked(True)
        target = self._option_widgets[target_key][1]
        holder = self._option_holders.get(target_key)

        def reveal() -> None:
            if target is not None and target.isVisible():
                target.setFocus(Qt.FocusReason.OtherFocusReason)
                if holder is not None:
                    self.scroll.ensureWidgetVisible(holder, 30, 100)

        QTimer.singleShot(0, reveal)
        QTimer.singleShot(180, reveal)

    def _start_synthesis(self, preview: bool = False) -> None:
        if self._busy:
            return
        text = self.editor.toPlainText().strip()
        if not text:
            self._show_error("请先输入需要朗读的文本。", "")
            return
        provider_id = self.provider_combo.currentData()
        provider = self.service.registry.get(provider_id)
        voice_id = self.voice_combo.currentData()
        model_id = self.model_combo.currentData()
        if not voice_id:
            self._show_error("当前引擎没有可用音色。", "请到声音库刷新，或切换其他语音引擎。")
            return
        self._flush_options(provider_id)
        options = self._collect_options(provider_id)
        request = SynthesisRequest(provider_id, text, str(voice_id), str(model_id or ""), options)
        if not preview:
            self.service.settings.last_text = text
            self._save_settings()
        self.error_notice.hide()
        self._clear_option_errors()
        self.progress_bar.setValue(0)
        self.status_label.setText("正在准备请求…")
        self._set_busy(True)
        worker = SynthesisWorker(self.service, request, preview=preview, parent=self)
        worker.progress.connect(self._on_progress)
        worker.succeeded.connect(self._on_worker_success)
        worker.failed.connect(self._on_failed)
        worker.cancelled.connect(self._on_cancelled)
        worker.finished.connect(worker.deleteLater)
        self.worker = worker
        worker.start()

    def _on_progress(self, percent: int, message: str) -> None:
        self.progress_bar.setValue(max(0, min(100, int(percent))))
        self.status_label.setText(message)

    def _on_worker_success(self, artifact) -> None:
        """GUI-thread delivery for SynthesisWorker (never use a bare lambda)."""
        sender = self.sender()
        preview = bool(getattr(sender, "preview", False))
        self._on_success(artifact, preview)

    def _on_success(self, artifact, preview: bool) -> None:
        self.worker = None
        self._set_busy(False)
        self.progress_bar.setValue(100)
        self.progress_frame.hide()
        if not preview:
            self.last_artifact = artifact
            from ...audio import audio_duration
            # Refresh duration for formats where the vendor omitted timing.
            if artifact.duration_seconds <= 0:
                artifact.duration_seconds = audio_duration(artifact.path)
            self.player.load_artifact(artifact, autoplay=bool(self.service.settings.auto_play))
            self.history_changed.emit()
            if self.service.last_history_error:
                self.error_notice.set_message(
                    "音频已生成，但未能写入「我的音频」：" + self.service.last_history_error,
                    "warn",
                )
                self.error_notice.show()
        else:
            self.player.load_artifact(artifact, autoplay=True, title="试听 · " + artifact.text[:30])
            self.status_label.setText("试听已生成，播放器正在播放。")
        self.editor.setFocus()

    def _on_failed(self, message: str, hint: str) -> None:
        self.worker = None
        self._set_busy(False)
        self.progress_frame.hide()
        self._show_error(message, hint)
        self._focus_error_option(message + "\n" + hint)

    def _on_cancelled(self) -> None:
        self.worker = None
        self._set_busy(False)
        self.progress_frame.hide()
        self.status_label.setText("已停止本次合成。")

    def _cancel(self) -> None:
        if self.worker is not None:
            self.cancel_button.setEnabled(False)
            self.cancel_button.setText("正在停止…")
            self.status_label.setText("正在停止，请稍候…")
            self.worker.cancel()

    def on_shown(self) -> None:
        self.refresh_credentials()

    def save_draft(self) -> None:
        self.service.settings.last_text = self.editor.toPlainText()
        if self.current_provider_id:
            self._flush_options(self.current_provider_id)
        self._save_settings()

    def set_provider(self, provider_id: str, voice_id: str | None = None) -> None:
        index = self.provider_combo.findData(provider_id)
        if index < 0 or self._busy:
            return
        self.provider_combo.setCurrentIndex(index)
        if voice_id:
            voice_index = self.voice_combo.findData(voice_id)
            if voice_index >= 0:
                self.voice_combo.setCurrentIndex(voice_index)

    def shutdown(self) -> None:
        if self.worker is not None:
            self.worker.cancel()
            self.worker.wait(2500)
        self.player.shutdown()
