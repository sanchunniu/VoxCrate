"""Credentials, local preferences and a compact engine reference."""

from __future__ import annotations

import os
from pathlib import Path

from PyQt6.QtCore import Qt, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QFileDialog, QHBoxLayout, QLabel, QLineEdit, QSlider, QVBoxLayout, QWidget,
)

from ... import APP_AUTHOR, APP_NAME, APP_VERSION_DATE, BILIBILI_URL, PROJECT_URL, __version__
from ...service import WorkbenchService
from ...storage.secrets import SecretStoreError
from ..controls import TouchCheckBox as QCheckBox, TouchComboBox as QComboBox, TouchScrollArea as QScrollArea
from ..widgets import (
    Card, Divider, Notice, PageHeader, TOUCH_TARGET, button, enable_touch_scroll,
    fill_provider_combo, label,
)


class SettingsPage(QWidget):
    credentials_changed = pyqtSignal()
    preferences_changed = pyqtSignal()
    navigate_requested = pyqtSignal(str)

    def __init__(self, service: WorkbenchService, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.service = service
        self._fields: dict[str, QLineEdit] = {}
        self._build_ui()
        self._load_provider()
        self.load_preferences()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 20, 28, 14)
        root.setSpacing(12)
        root.addWidget(PageHeader("设置与帮助", "凭据只保存在系统凭据库或环境变量中，不写入项目文件、日志或音频。"))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        enable_touch_scroll(scroll)
        body = QWidget()
        col = QVBoxLayout(body)
        col.setContentsMargins(0, 2, 4, 8)
        col.setSpacing(14)
        scroll.setWidget(body)
        root.addWidget(scroll, 1)

        access = Card(margins=(24, 20, 24, 20), spacing=10)
        col.addWidget(access)
        access.layout_.addWidget(label("引擎凭据", "SectionTitle"))
        access.layout_.addWidget(label("先选择一种语音服务。火山引擎、DeepSeek、百度智能云与讯飞需要各自的凭据；系统 TTS 和 EdgeTTS 无需配置。", "SectionHint", wrap=True))
        self.provider_combo = QComboBox()
        self.provider_combo.setMinimumHeight(TOUCH_TARGET)
        self.provider_combo.setMaximumWidth(430)
        fill_provider_combo(self.provider_combo, self.service.registry.all())
        self.provider_combo.currentIndexChanged.connect(self._load_provider)
        access.layout_.addWidget(self.provider_combo)
        self.desc_label = label("", "SectionHint", wrap=True)
        access.layout_.addWidget(self.desc_label)
        self.status_notice = Notice("", "info")
        access.layout_.addWidget(self.status_notice)
        self.form_box = QVBoxLayout()
        self.form_box.setSpacing(9)
        access.layout_.addLayout(self.form_box)
        self.cred_hint = label("留空不会覆盖已保存的凭据。若使用环境变量，这里可以不填写；环境变量优先于凭据库。", "Tiny", wrap=True)
        self.cred_hint.setWordWrap(True)
        access.layout_.addWidget(self.cred_hint)
        actions = QHBoxLayout()
        actions.setSpacing(9)
        self.save_cred_button = button("保存凭据", "PrimaryButton")
        self.save_cred_button.clicked.connect(self._save_credentials)
        actions.addWidget(self.save_cred_button)
        self.clear_cred_button = button("清除此引擎的已存凭据", "DangerButton")
        self.clear_cred_button.clicked.connect(self._clear_credentials)
        actions.addWidget(self.clear_cred_button)
        actions.addStretch(1)
        self.docs_button = button("打开官方文档", "GhostButton")
        self.docs_button.clicked.connect(self._open_docs)
        actions.addWidget(self.docs_button)
        access.layout_.addLayout(actions)
        self.cred_notice = Notice("", "info")
        self.cred_notice.hide()
        access.layout_.addWidget(self.cred_notice)

        pref = Card(margins=(24, 20, 24, 20), spacing=10)
        col.addWidget(pref)
        pref.layout_.addWidget(label("合成与文件", "SectionTitle"))
        pref.layout_.addWidget(label("默认保存位置", "FieldLabel"))
        out_row = QHBoxLayout()
        out_row.setSpacing(8)
        self.output_edit = QLineEdit()
        self.output_edit.setPlaceholderText("例如 D:\\课堂音频")
        out_row.addWidget(self.output_edit, 1)
        choose = button("选择文件夹…", "SecondaryButton")
        choose.clicked.connect(self._choose_output)
        out_row.addWidget(choose)
        pref.layout_.addLayout(out_row)
        pref.layout_.addWidget(label("试听与缓存目录", "FieldLabel"))
        preview_row = QHBoxLayout()
        preview_row.setSpacing(8)
        self.preview_edit = QLineEdit()
        self.preview_edit.setPlaceholderText("用于保存试听音频与转码缓存")
        preview_row.addWidget(self.preview_edit, 1)
        choose_preview = button("选择文件夹…", "SecondaryButton")
        choose_preview.clicked.connect(self._choose_preview)
        preview_row.addWidget(choose_preview)
        pref.layout_.addLayout(preview_row)
        pref.layout_.addWidget(label("试听音频会写入这个目录，不会计入「我的音频」。默认放在软件目录下的 preview 文件夹。", "Tiny", wrap=True))
        self.auto_play = QCheckBox("合成完成后自动播放")
        self.save_history = QCheckBox("把成功合成的音频记入「我的音频」")
        pref.layout_.addWidget(self.auto_play)
        pref.layout_.addWidget(self.save_history)
        pref.layout_.addWidget(label("默认播放音量（各页播放器也可单独调节）", "FieldLabel"))
        volume_row = QHBoxLayout()
        self.volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setMinimumHeight(TOUCH_TARGET)
        self.volume_slider.valueChanged.connect(self._on_volume_changed)
        volume_row.addWidget(self.volume_slider, 1)
        self.volume_value = label("85%", "FieldLabel")
        self.volume_value.setFixedWidth(52)
        volume_row.addWidget(self.volume_value)
        pref.layout_.addLayout(volume_row)
        save_pref_row = QHBoxLayout()
        save_pref = button("保存偏好", "PrimaryButton")
        save_pref.clicked.connect(self._save_preferences)
        save_pref_row.addWidget(save_pref)
        self.pref_notice = Notice("", "info")
        save_pref_row.addWidget(self.pref_notice, 1)
        pref.layout_.addLayout(save_pref_row)
        self.pref_notice.hide()

        app_card = Card(margins=(24, 20, 24, 20), spacing=8)
        col.addWidget(app_card)
        app_card.layout_.addWidget(label("关于朗读仓 VoxCrate", "SectionTitle"))
        app_card.layout_.addWidget(label(f"{APP_NAME}  ·  版本 {__version__}  ·  {APP_VERSION_DATE}", "FieldLabel"))
        app_card.layout_.addWidget(label(
            "一款面向教师与学生的语音合成工作台：写课文、做听读材料、生成多角色对话，也可以批量制作课堂音频。",
            "SectionHint", wrap=True,
        ))
        app_card.layout_.addWidget(label(f"作者：{APP_AUTHOR}", "FieldLabel"))
        links = QHBoxLayout()
        links.setSpacing(8)
        bili = button("B站主页 ↗", "GhostButton")
        bili.clicked.connect(lambda _=False: QDesktopServices.openUrl(QUrl(BILIBILI_URL)))
        links.addWidget(bili)
        github = button("GitHub 仓库 ↗", "GhostButton")
        github.clicked.connect(lambda _=False: QDesktopServices.openUrl(QUrl(PROJECT_URL)))
        links.addWidget(github)
        links.addStretch(1)
        app_card.layout_.addLayout(links)
        app_card.layout_.addWidget(label("本地保存 · 凭据隔离 · 不会将你的课文上传到本软件以外的服务器", "Tiny", wrap=True))

        about = Card(margins=(24, 20, 24, 20), spacing=8)
        col.addWidget(about)
        about.layout_.addWidget(label("引擎速览", "SectionTitle"))
        self.engines_box = QVBoxLayout()
        self.engines_box.setSpacing(8)
        about.layout_.addLayout(self.engines_box)
        for provider in self.service.registry.all():
            about.layout_.addWidget(Divider())
            about.layout_.addWidget(label(provider.name, "FieldLabel"))
            models = " / ".join(m.name for m in provider.models())
            about.layout_.addWidget(label(f"{models} · 可选音色 {len(provider.voices())} 个", "SectionHint", wrap=True))
            if provider.docs_url:
                link = button("文档 ↗", "GhostButton")
                link.clicked.connect(lambda _=False, url=provider.docs_url: QDesktopServices.openUrl(QUrl(url)))
                about.layout_.addWidget(link)
        about.layout_.addWidget(Divider())
        about.layout_.addWidget(label(f"数据目录：{self.service.settings_store.path.parent}", "Tiny", wrap=True))
        about.layout_.addWidget(label("发布或分享软件时，不要附带包含真实 API Key 的环境文件。", "Tiny", wrap=True))
        col.addStretch(1)

    def _load_provider(self, *_args) -> None:
        provider = self.service.registry.get(str(self.provider_combo.currentData() or ""))
        self.desc_label.setText(provider.description)
        self._fields.clear()
        while self.form_box.count():
            item = self.form_box.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self.cred_notice.hide()
        if not provider.credential_fields:
            self.status_notice.set_message("此引擎无需 API 凭据，可以直接使用。", "info")
            self.form_box.addWidget(label("开箱即用 · 本地系统语音或在线免费神经语音", "FieldLabel"))
            self.save_cred_button.setEnabled(False)
            self.clear_cred_button.setEnabled(False)
        else:
            creds = self.service.credentials(provider.id)
            configured = [f.label for f in provider.credential_fields if creds.get(f.key)]
            missing = [f.label for f in provider.credential_fields if not creds.get(f.key) and not f.optional]
            if missing:
                self.status_notice.set_message("尚未配置：" + "、".join(missing) + "。填写后点击保存即可。", "warn")
            else:
                self.status_notice.set_message("已配置：" + "、".join(configured), "info")
            for field in provider.credential_fields:
                holder = QWidget()
                holder_col = QVBoxLayout(holder)
                holder_col.setContentsMargins(0, 0, 0, 0)
                holder_col.setSpacing(4)
                holder_col.addWidget(label(field.label + ("（可选）" if field.optional else ""), "FieldLabel"))
                edit = QLineEdit()
                edit.setEchoMode(QLineEdit.EchoMode.Password)
                state = "已配置，留空保持不变" if creds.get(field.key) else field.placeholder
                edit.setPlaceholderText(state)
                if field.help:
                    edit.setToolTip(field.help)
                holder_col.addWidget(edit)
                env_note = ""
                if field.env and os.environ.get(field.env):
                    env_note = f"当前来自环境变量 {field.env}。"
                detail = field.help + (" " if env_note and field.help else "") + env_note
                if detail:
                    holder_col.addWidget(label(detail, "Tiny", wrap=True))
                self._fields[field.key] = edit
                self.form_box.addWidget(holder)
            self.save_cred_button.setEnabled(True)
            self.clear_cred_button.setEnabled(True)
        self.docs_button.setVisible(bool(provider.docs_url))

    def _save_credentials(self) -> None:
        provider = self.service.registry.get(str(self.provider_combo.currentData() or ""))
        changed = False
        try:
            for field in provider.credential_fields:
                value = self._fields[field.key].text().strip()
                if value:
                    self.service.secrets.set(provider, field.key, value)
                    changed = True
        except SecretStoreError as exc:
            self._show_cred_notice(str(exc), "error")
            return
        except Exception as exc:
            self._show_cred_notice(f"保存凭据失败：{type(exc).__name__}", "error")
            return
        if changed:
            self._show_cred_notice("凭据已安全保存到系统凭据库。", "info")
            self.credentials_changed.emit()
            self._load_provider()
        else:
            self._show_cred_notice("没有输入新内容，现有凭据保持不变。", "info")

    def _clear_credentials(self) -> None:
        provider = self.service.registry.get(str(self.provider_combo.currentData() or ""))
        try:
            for field in provider.credential_fields:
                self.service.secrets.delete(provider, field.key)
        except SecretStoreError as exc:
            self._show_cred_notice(str(exc), "error")
            return
        except Exception as exc:
            self._show_cred_notice(f"清除凭据失败：{type(exc).__name__}", "error")
            return
        self._show_cred_notice("已清除此引擎在本机凭据库中的条目；环境变量中的值仍然保留。", "info")
        self.credentials_changed.emit()
        self._load_provider()

    def _show_cred_notice(self, text: str, tone: str) -> None:
        self.cred_notice.set_message(text, tone)
        self.cred_notice.show()

    def _open_docs(self) -> None:
        provider = self.service.registry.get(str(self.provider_combo.currentData() or ""))
        if provider.docs_url:
            QDesktopServices.openUrl(QUrl(provider.docs_url))

    def load_preferences(self) -> None:
        settings = self.service.settings
        self.output_edit.setText(settings.output_dir)
        self.preview_edit.setText(settings.preview_dir)
        self.auto_play.setChecked(settings.auto_play)
        self.save_history.setChecked(settings.save_history)
        self.volume_slider.blockSignals(True)
        self.volume_slider.setValue(round(settings.volume * 100))
        self.volume_slider.blockSignals(False)
        self.volume_value.setText(f"{round(settings.volume * 100)}%")

    def _on_volume_changed(self, value: int) -> None:
        self.volume_value.setText(f"{value}%")

    def _choose_output(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "选择默认保存文件夹", self.output_edit.text() or str(Path.home()))
        if chosen:
            self.output_edit.setText(chosen)

    def _choose_preview(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "选择试听与缓存文件夹", self.preview_edit.text() or str(Path.home()))
        if chosen:
            self.preview_edit.setText(chosen)

    def _save_preferences(self) -> None:
        output_text = self.output_edit.text().strip()
        preview_text = self.preview_edit.text().strip()
        if not output_text or not preview_text:
            self.pref_notice.set_message("请填写默认保存文件夹和试听缓存文件夹。", "warn")
            self.pref_notice.show()
            return
        directory = Path(output_text).expanduser()
        preview_directory = Path(preview_text).expanduser()
        try:
            directory.mkdir(parents=True, exist_ok=True)
            preview_directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.pref_notice.set_message(f"无法创建保存文件夹：{exc}", "error")
            self.pref_notice.show()
            return
        settings = self.service.settings
        settings.output_dir = str(directory)
        settings.preview_dir = str(preview_directory)
        settings.auto_play = self.auto_play.isChecked()
        settings.save_history = self.save_history.isChecked()
        settings.volume = self.volume_slider.value() / 100.0
        try:
            self.service.save_settings()
        except OSError as exc:
            self.pref_notice.set_message(f"保存失败：{exc}", "error")
            self.pref_notice.show()
            return
        self.output_edit.setText(str(directory))
        self.preview_edit.setText(str(preview_directory))
        self.preferences_changed.emit()
        self.pref_notice.set_message("偏好已保存，新的合成会使用这些设置。", "info")
        self.pref_notice.show()

    def on_shown(self) -> None:
        self.load_preferences()
        self._load_provider()
