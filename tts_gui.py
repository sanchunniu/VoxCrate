#!/usr/bin/env python3
"""豆包语音合成测试台：Seed-TTS 3.0 HTTP 流式接口的 Tkinter 图形界面。"""

from __future__ import annotations

import os
import queue
import re
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from volc_tts import (
    APP_VERSION,
    DEFAULT_VOICE,
    ENV_API_KEY,
    EXTENSIONS,
    MAX_TEXT_LENGTH,
    MODEL_ID,
    TTSClient,
    TTSConfig,
    TTSError,
    SynthesisResult,
    format_tts_error,
    make_output_path,
    play_audio,
    write_subtitles,
)
from voices import LANGUAGE_CHOICES, VOICES, Voice, language_for_voice


APP_DIR = Path(__file__).resolve().parent
BG = "#F2F5FA"
CARD = "#FFFFFF"
BORDER = "#DDE4EF"
INK = "#172033"
MUTED = "#667085"
ACCENT = "#2563EB"
ACCENT_HOVER = "#1D4ED8"
NAVY = "#0F172A"
SUCCESS = "#15803D"
WARNING = "#B45309"
DANGER = "#B42318"
FONT_UI = "Microsoft YaHei UI"
FONT_MONO = "Consolas"

ALL_LANGUAGES = "全部语种"
PLACEHOLDER_SAMPLE_RATE = "48000"
NO_BITRATE = "—"


def _voice_label(voice: Voice) -> str:
    return f"{voice.name} · {voice.language}"


class TTSApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("豆包语音合成测试台 · Seed-TTS 3.0")
        self.root.configure(bg=BG)
        self.root.minsize(980, 680)

        self._running = False
        self._client: TTSClient | None = None
        self._worker: threading.Thread | None = None
        self._queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._result: SynthesisResult | None = None
        self._subtitle_files: list[Path] = []
        self._filtered_voices: list[Voice] = list(VOICES)
        self._audio_events_seen = 0
        self._started_at = 0.0

        self._create_variables()
        self._configure_style()
        self._center_window()
        self._build_layout()
        self._populate_voices(preselect=DEFAULT_VOICE)
        self._on_format_changed()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(60, self._poll_queue)
        self._append_log(
            "[就绪] 尚未发送请求。填写 API Key 和文本后点击「开始合成」。\n"
            "[提示] 音频流会边接收边写入临时文件，收到 final 事件后才保存到输出目录。"
        )

    # ------------------------------------------------------------------
    # 变量与外观
    # ------------------------------------------------------------------

    def _create_variables(self) -> None:
        self.api_key_var = tk.StringVar(value=os.environ.get(ENV_API_KEY, ""))
        self.show_key_var = tk.BooleanVar(value=False)
        self.voice_filter_var = tk.StringVar(value=ALL_LANGUAGES)
        self.voice_var = tk.StringVar()
        self.voice_detail_var = tk.StringVar()
        self.language_var = tk.StringVar(value="zh")
        self.format_var = tk.StringVar(value="mp3")
        self.sample_rate_var = tk.StringVar(value="24000")
        self.bitrate_var = tk.StringVar(value="64000")
        self.speed_var = tk.DoubleVar(value=1.0)
        self.volume_var = tk.DoubleVar(value=1.0)
        self.pitch_var = tk.DoubleVar(value=0.0)
        self.speed_label_var = tk.StringVar(value="1.00×")
        self.volume_label_var = tk.StringVar(value="1.00×")
        self.pitch_label_var = tk.StringVar(value="0")
        self.instructions_var = tk.StringVar()
        self.subtitle_var = tk.BooleanVar(value=False)
        self.normalize_var = tk.BooleanVar(value=True)
        self.markdown_var = tk.BooleanVar(value=False)
        self.inline_tag_var = tk.BooleanVar(value=True)
        self.similarity_var = tk.BooleanVar(value=False)
        self.fidelity_var = tk.BooleanVar(value=True)
        self.dialect_var = tk.BooleanVar(value=False)
        self.silence_var = tk.StringVar(value="0")
        self.session_var = tk.StringVar()
        self.parenthesis_var = tk.StringVar(value="0")
        self.timeout_var = tk.StringVar(value="90")
        self.output_dir_var = tk.StringVar(
            value=os.environ.get("VOLC_TTS_OUTPUT_DIR", str(APP_DIR / "output"))
        )
        self.status_var = tk.StringVar(value="就绪 · 等待输入")
        self.count_var = tk.StringVar(value=f"0 / {MAX_TEXT_LENGTH}")

    def _configure_style(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        self.root.option_add("*Font", (FONT_UI, 9))
        self.root.option_add("*TCombobox*Listbox.font", (FONT_UI, 10))

        style.configure("TFrame", background=CARD)
        style.configure("Card.TFrame", background=CARD)
        style.configure("TLabel", background=CARD, foreground=INK, font=(FONT_UI, 9))
        style.configure(
            "Field.TLabel", background=CARD, foreground=MUTED, font=(FONT_UI, 9)
        )
        style.configure(
            "CardTitle.TLabel",
            background=CARD,
            foreground=INK,
            font=(FONT_UI, 11, "bold"),
        )
        style.configure(
            "Hint.TLabel", background=CARD, foreground=MUTED, font=(FONT_UI, 8)
        )
        style.configure(
            "Link.TButton",
            background=CARD,
            foreground=ACCENT,
            borderwidth=0,
            relief="flat",
            padding=(6, 3),
            font=(FONT_UI, 9),
        )
        style.map(
            "Link.TButton",
            background=[("active", "#EFF6FF"), ("pressed", "#DBEAFE")],
            foreground=[("disabled", "#A0AEC0")],
        )
        style.configure(
            "TEntry",
            fieldbackground="#F8FAFC",
            foreground=INK,
            bordercolor=BORDER,
            lightcolor=BORDER,
            darkcolor=BORDER,
            insertcolor=INK,
            padding=(7, 6),
            font=(FONT_UI, 9),
        )
        style.map(
            "TEntry",
            bordercolor=[("focus", ACCENT)],
            lightcolor=[("focus", ACCENT)],
            darkcolor=[("focus", ACCENT)],
            fieldbackground=[("disabled", "#EFF2F7")],
        )
        style.configure(
            "TCombobox",
            fieldbackground="#F8FAFC",
            background="#F8FAFC",
            foreground=INK,
            arrowcolor=MUTED,
            bordercolor=BORDER,
            lightcolor=BORDER,
            darkcolor=BORDER,
            padding=(6, 5),
            font=(FONT_UI, 9),
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", "#F8FAFC"), ("disabled", "#EFF2F7")],
            foreground=[("readonly", INK), ("disabled", "#98A2B3")],
            selectbackground=[("readonly", "#F8FAFC")],
            selectforeground=[("readonly", INK)],
            bordercolor=[("focus", ACCENT)],
            arrowcolor=[("disabled", "#AAB4C3")],
        )
        style.configure(
            "TSpinbox",
            fieldbackground="#F8FAFC",
            background="#F8FAFC",
            foreground=INK,
            arrowcolor=MUTED,
            bordercolor=BORDER,
            lightcolor=BORDER,
            darkcolor=BORDER,
            padding=(6, 5),
            font=(FONT_UI, 9),
        )
        style.configure(
            "Card.TCheckbutton",
            background=CARD,
            foreground=INK,
            font=(FONT_UI, 9),
            padding=(0, 3),
        )
        style.map(
            "Card.TCheckbutton",
            background=[("active", CARD)],
            foreground=[("disabled", "#98A2B3")],
            indicatorcolor=[
                ("selected", ACCENT),
                ("disabled", "#D4DAE4"),
                ("!selected", "#FFFFFF"),
            ],
        )
        style.configure(
            "Card.Horizontal.TScale",
            background=CARD,
            troughcolor="#E3E9F3",
            bordercolor=CARD,
            lightcolor=ACCENT,
            darkcolor=ACCENT,
            sliderrelief="flat",
        )
        style.map("Card.Horizontal.TScale", background=[("active", CARD)])
        style.configure(
            "Card.TNotebook", background=CARD, borderwidth=0, tabmargins=(0, 0, 0, 8)
        )
        style.configure(
            "Card.TNotebook.Tab",
            background="#EEF2F8",
            foreground=MUTED,
            padding=(22, 7),
            borderwidth=0,
            font=(FONT_UI, 9),
        )
        style.map(
            "Card.TNotebook.Tab",
            background=[("selected", "#E8F0FF"), ("active", "#F1F5FC")],
            foreground=[("selected", ACCENT), ("active", INK)],
        )
        style.configure(
            "Accent.TButton",
            background=ACCENT,
            foreground="#FFFFFF",
            borderwidth=0,
            relief="flat",
            padding=(18, 9),
            font=(FONT_UI, 10, "bold"),
        )
        style.map(
            "Accent.TButton",
            background=[
                ("disabled", "#AFC4F3"),
                ("pressed", ACCENT_HOVER),
                ("active", ACCENT_HOVER),
            ],
            foreground=[("disabled", "#F4F7FF")],
        )
        style.configure(
            "Secondary.TButton",
            background="#EDF2FA",
            foreground=INK,
            borderwidth=0,
            relief="flat",
            padding=(12, 9),
            font=(FONT_UI, 9),
        )
        style.map(
            "Secondary.TButton",
            background=[("disabled", "#F3F5F8"), ("active", "#E2EAF7"), ("pressed", "#D6E1F3")],
            foreground=[("disabled", "#A3ACBA")],
        )
        style.configure(
            "Danger.TButton",
            background="#FFF0EE",
            foreground=DANGER,
            borderwidth=0,
            relief="flat",
            padding=(12, 9),
            font=(FONT_UI, 9),
        )
        style.map(
            "Danger.TButton",
            background=[("disabled", "#F5F3F2"), ("active", "#FFE2DD"), ("pressed", "#FFD3CC")],
            foreground=[("disabled", "#B6A8A5")],
        )
        style.configure(
            "Blue.Horizontal.TProgressbar",
            troughcolor="#E4EAF4",
            background=ACCENT,
            bordercolor="#E4EAF4",
            lightcolor=ACCENT,
            darkcolor=ACCENT,
            thickness=6,
        )

    def _center_window(self) -> None:
        self.root.update_idletasks()
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        width = min(1180, max(980, screen_w - 100))
        height = min(820, max(680, screen_h - 110))
        x = max(0, (screen_w - width) // 2)
        y = max(0, (screen_h - height) // 2 - 12)
        self.root.geometry(f"{width}x{height}+{x}+{y}")

    # ------------------------------------------------------------------
    # 布局
    # ------------------------------------------------------------------

    def _new_card(self, parent: tk.Misc) -> tuple[tk.Frame, ttk.Frame]:
        outer = tk.Frame(
            parent,
            bg=CARD,
            highlightbackground=BORDER,
            highlightcolor=BORDER,
            highlightthickness=1,
            bd=0,
        )
        inner = ttk.Frame(outer, style="Card.TFrame", padding=(16, 13))
        inner.pack(fill="both", expand=True)
        return outer, inner

    def _build_layout(self) -> None:
        self._build_header()
        content = tk.Frame(self.root, bg=BG)
        content.pack(fill="both", expand=True, padx=20, pady=14)
        content.grid_columnconfigure(0, weight=0, minsize=342)
        content.grid_columnconfigure(1, weight=1, minsize=420)
        content.grid_rowconfigure(0, weight=1)
        self._build_settings(content)
        self._build_right(content)

    def _build_header(self) -> None:
        header = tk.Frame(self.root, bg=NAVY)
        header.pack(fill="x")
        inner = tk.Frame(header, bg=NAVY)
        inner.pack(fill="x", padx=24, pady=15)
        titles = tk.Frame(inner, bg=NAVY)
        titles.pack(side="left")
        tk.Label(
            titles,
            text="豆包语音合成测试台",
            bg=NAVY,
            fg="#FFFFFF",
            font=(FONT_UI, 21, "bold"),
        ).pack(anchor="w")
        tk.Label(
            titles,
            text="Seed-TTS 3.0 · HTTP 单向流式接口 · 交互式调试",
            bg=NAVY,
            fg="#AEBBD1",
            font=(FONT_UI, 9),
        ).pack(anchor="w", pady=(3, 0))
        badge = tk.Label(
            inner,
            text=f"  {MODEL_ID}  ·  v{APP_VERSION}  ",
            bg="#1B2A45",
            fg="#93C5FD",
            font=(FONT_MONO, 9),
            padx=6,
            pady=6,
        )
        badge.pack(side="right", anchor="center")

    def _build_settings(self, parent: tk.Misc) -> None:
        card, body = self._new_card(parent)
        card.grid(row=0, column=0, sticky="nsew", padx=(0, 14))

        heading = ttk.Frame(body, style="Card.TFrame")
        heading.pack(fill="x", pady=(0, 8))
        ttk.Label(heading, text="合成设置", style="CardTitle.TLabel").pack(side="left")
        ttk.Label(heading, text="Seed-TTS 3.0", style="Hint.TLabel").pack(side="right")

        notebook = ttk.Notebook(body, style="Card.TNotebook")
        notebook.pack(fill="both", expand=True)
        basic = ttk.Frame(notebook, style="Card.TFrame", padding=(2, 10, 2, 2))
        advanced = ttk.Frame(notebook, style="Card.TFrame", padding=(2, 10, 2, 2))
        notebook.add(basic, text="基础设置")
        notebook.add(advanced, text="进阶参数")
        self._build_basic_tab(basic)
        self._build_advanced_tab(advanced)

    @staticmethod
    def _section(parent: tk.Misc, title: str, hint: str = "") -> tk.Frame:
        block = ttk.Frame(parent, style="Card.TFrame")
        block.pack(fill="x", pady=(0, 8))
        ttk.Label(block, text=title, style="Field.TLabel").pack(anchor="w")
        return block

    def _build_basic_tab(self, tab: ttk.Frame) -> None:
        # ---- API Key ----
        block = self._section(tab, "API Key")
        key_row = ttk.Frame(block, style="Card.TFrame")
        key_row.pack(fill="x", pady=(3, 0))
        key_entry = ttk.Entry(
            key_row, textvariable=self.api_key_var, show="●", font=(FONT_MONO, 9)
        )
        key_entry.pack(side="left", fill="x", expand=True)
        self._key_entry = key_entry
        ttk.Checkbutton(
            key_row,
            text="显示",
            variable=self.show_key_var,
            command=self._toggle_key,
            style="Card.TCheckbutton",
        ).pack(side="left", padx=(7, 0))
        env_hint = (
            f"已读取环境变量 {ENV_API_KEY}，也可直接替换。"
            if self.api_key_var.get().strip()
            else f"也可通过环境变量 {ENV_API_KEY} 提供；密钥只保存在本次运行内存中。"
        )
        ttk.Label(block, text=env_hint, style="Hint.TLabel", wraplength=286).pack(
            anchor="w", pady=(3, 0)
        )

        # ---- 音色 ----
        block = self._section(tab, "音色")
        filter_row = ttk.Frame(block, style="Card.TFrame")
        filter_row.pack(fill="x", pady=(3, 5))
        self.voice_filter_combo = ttk.Combobox(
            filter_row,
            textvariable=self.voice_filter_var,
            values=[ALL_LANGUAGES],
            state="readonly",
            width=13,
            font=(FONT_UI, 9),
        )
        self.voice_filter_combo.pack(side="left")
        self.voice_filter_combo.bind("<<ComboboxSelected>>", self._on_filter_changed)
        ttk.Label(filter_row, text="按标注语种筛选", style="Hint.TLabel").pack(
            side="left", padx=(8, 0)
        )
        self.voice_combo = ttk.Combobox(
            block,
            textvariable=self.voice_var,
            values=[],
            state="readonly",
            font=(FONT_UI, 9),
        )
        self.voice_combo.pack(fill="x")
        self.voice_combo.bind("<<ComboboxSelected>>", self._on_voice_selected)
        ttk.Label(
            block,
            textvariable=self.voice_detail_var,
            style="Hint.TLabel",
            wraplength=286,
            justify="left",
        ).pack(anchor="w", pady=(4, 0))

        # ---- 语种 ----
        block = ttk.Frame(tab, style="Card.TFrame")
        block.pack(fill="x", pady=(0, 8))
        lang_row = ttk.Frame(block, style="Card.TFrame")
        lang_row.pack(fill="x")
        ttk.Label(lang_row, text="目标语种代码", style="Field.TLabel").pack(
            side="left", pady=(0, 3)
        )
        self.language_combo = ttk.Combobox(
            lang_row,
            textvariable=self.language_var,
            values=list(LANGUAGE_CHOICES),
            state="normal",
            width=18,
            font=(FONT_MONO, 9),
        )
        self.language_combo.pack(side="right")
        ttk.Label(
            block,
            text="zh 普通话 · en 英语 · yue 粤语 · auto 自动识别；可手动输入其他代码。",
            style="Hint.TLabel",
            wraplength=286,
        ).pack(anchor="w")

        # ---- 输出格式 ----
        block = self._section(tab, "输出格式")
        format_row = ttk.Frame(block, style="Card.TFrame")
        format_row.pack(fill="x", pady=(3, 0))
        for col in range(3):
            format_row.grid_columnconfigure(col, weight=1, uniform="format")
        self.format_combo = self._labeled_combo(
            format_row,
            0,
            "容器",
            self.format_var,
            ("mp3", "pcm", "ogg_opus"),
            width=8,
        )
        self.sr_combo = self._labeled_combo(
            format_row,
            1,
            "采样率 Hz",
            self.sample_rate_var,
            ("8000", "16000", "22050", "24000", "32000", "44100", "48000"),
            width=8,
        )
        self.br_combo = self._labeled_combo(
            format_row,
            2,
            "码率 bps",
            self.bitrate_var,
            ("64000", "160000"),
            width=8,
        )
        self.format_combo.bind("<<ComboboxSelected>>", lambda _event: self._on_format_changed())
        self.sr_combo.bind("<<ComboboxSelected>>", lambda _event: self._on_format_changed())

        # ---- 声音参数 ----
        block = ttk.Frame(tab, style="Card.TFrame")
        block.pack(fill="x", pady=(0, 6))
        self._build_slider(
            block, "语速", "speed", 0.5, 2.0, 0.05, self.speed_var, self.speed_label_var,
            lambda value: f"{value:.2f}×",
        )
        self._build_slider(
            block, "音量", "volume", 0.5, 2.0, 0.05, self.volume_var, self.volume_label_var,
            lambda value: f"{value:.2f}×",
        )
        self._build_slider(
            block, "音高", "pitch", -12, 12, 1, self.pitch_var, self.pitch_label_var,
            lambda value: f"{int(round(value)):+d}" if round(value) else "0",
        )

        # ---- 表达指令 ----
        block = self._section(tab, "表达指令（可选）")
        ttk.Entry(block, textvariable=self.instructions_var).pack(fill="x", pady=(3, 0))
        ttk.Label(
            block,
            text="用自然语言描述语气、风格或角色，例如：用温柔的语气，像在讲睡前故事。",
            style="Hint.TLabel",
            wraplength=286,
            justify="left",
        ).pack(anchor="w", pady=(3, 0))

        # ---- 内容解析选项 ----
        options = ttk.Frame(tab, style="Card.TFrame")
        options.pack(fill="x", pady=(2, 0))
        options.grid_columnconfigure(0, weight=1)
        options.grid_columnconfigure(1, weight=1)
        ttk.Checkbutton(
            options,
            text="返回字幕时间戳",
            variable=self.subtitle_var,
            style="Card.TCheckbutton",
        ).grid(row=0, column=0, sticky="w")
        ttk.Checkbutton(
            options,
            text="文本归一化",
            variable=self.normalize_var,
            style="Card.TCheckbutton",
        ).grid(row=0, column=1, sticky="w")
        ttk.Checkbutton(
            options,
            text="解析 Markdown / LaTeX",
            variable=self.markdown_var,
            style="Card.TCheckbutton",
        ).grid(row=1, column=0, sticky="w")
        ttk.Checkbutton(
            options,
            text="解析 [laughs] 等标签",
            variable=self.inline_tag_var,
            style="Card.TCheckbutton",
        ).grid(row=1, column=1, sticky="w")

    def _labeled_combo(
        self,
        parent: tk.Misc,
        column: int,
        title: str,
        variable: tk.StringVar,
        values: tuple[str, ...],
        *,
        width: int,
    ) -> ttk.Combobox:
        holder = ttk.Frame(parent, style="Card.TFrame")
        holder.grid(
            row=0,
            column=column,
            sticky="ew",
            padx=(0 if column == 0 else 4, 0 if column == 2 else 4),
        )
        ttk.Label(holder, text=title, style="Hint.TLabel").pack(anchor="w")
        combo = ttk.Combobox(
            holder,
            textvariable=variable,
            values=values,
            state="readonly",
            width=width,
            font=(FONT_MONO, 9),
        )
        combo.pack(fill="x", pady=(2, 0))
        return combo

    def _build_slider(
        self,
        parent: tk.Misc,
        title: str,
        _name: str,
        from_: float,
        to: float,
        increment: float,
        variable: tk.DoubleVar,
        label_var: tk.StringVar,
        formatter: Any,
    ) -> None:
        row = ttk.Frame(parent, style="Card.TFrame")
        row.pack(fill="x", pady=(0, 2))
        row.grid_columnconfigure(1, weight=1)
        ttk.Label(row, text=title, style="Field.TLabel").grid(row=0, column=0, sticky="w")

        def on_change(raw: str) -> None:
            if increment >= 1:
                variable.set(round(float(raw)))
            label_var.set(formatter(float(raw)))

        scale = ttk.Scale(
            row,
            from_=from_,
            to=to,
            variable=variable,
            command=on_change,
            style="Card.Horizontal.TScale",
        )
        scale.grid(row=0, column=1, sticky="ew", padx=(8, 6))
        ttk.Label(
            row,
            textvariable=label_var,
            style="Field.TLabel",
            width=6,
            anchor="e",
            font=(FONT_MONO, 9),
        ).grid(row=0, column=2, sticky="e")

    def _build_advanced_tab(self, tab: ttk.Frame) -> None:
        ttk.Label(
            tab,
            text="以下参数通常保持默认即可。",
            style="Hint.TLabel",
        ).pack(anchor="w", pady=(0, 8))

        row = ttk.Frame(tab, style="Card.TFrame")
        row.pack(fill="x", pady=(0, 9))
        row.grid_columnconfigure(1, weight=1)
        ttk.Label(row, text="读取超时（秒）", style="Field.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        ttk.Spinbox(
            row,
            from_=5,
            to=600,
            increment=5,
            textvariable=self.timeout_var,
            width=8,
            font=(FONT_MONO, 9),
        ).grid(row=0, column=1, sticky="e")
        ttk.Label(
            tab,
            text="等待首个响应或相邻音频片段的网络超时；长文本可适当调大。",
            style="Hint.TLabel",
            wraplength=286,
            justify="left",
        ).pack(anchor="w", pady=(0, 10))

        block = self._section(tab, "会话标识 session_id（可选）")
        ttk.Entry(block, textvariable=self.session_var).pack(fill="x", pady=(3, 0))
        ttk.Label(
            block,
            text="用于多轮合成的上下文承接，请传唯一值；不需要上下文时留空。",
            style="Hint.TLabel",
            wraplength=286,
            justify="left",
        ).pack(anchor="w", pady=(3, 0))

        nums = ttk.Frame(tab, style="Card.TFrame")
        nums.pack(fill="x", pady=(0, 8))
        nums.grid_columnconfigure(0, weight=1)
        nums.grid_columnconfigure(1, weight=1)
        silence = ttk.Frame(nums, style="Card.TFrame")
        silence.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        ttk.Label(silence, text="末尾静音（毫秒）", style="Field.TLabel").pack(anchor="w")
        ttk.Spinbox(
            silence,
            from_=0,
            to=30000,
            increment=100,
            textvariable=self.silence_var,
            width=10,
            font=(FONT_MONO, 9),
        ).pack(anchor="w", fill="x", pady=(3, 0))
        parent = ttk.Frame(nums, style="Card.TFrame")
        parent.grid(row=0, column=1, sticky="ew", padx=(4, 0))
        ttk.Label(parent, text="过滤括号文字上限", style="Field.TLabel").pack(anchor="w")
        ttk.Spinbox(
            parent,
            from_=0,
            to=100,
            increment=1,
            textvariable=self.parenthesis_var,
            width=10,
            font=(FONT_MONO, 9),
        ).pack(anchor="w", fill="x", pady=(3, 0))
        ttk.Label(
            nums,
            text="静音范围 0–30000；括号上限 0–100，0 表示不过滤。",
            style="Hint.TLabel",
            wraplength=286,
            justify="left",
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 0))

        block = ttk.Frame(tab, style="Card.TFrame")
        block.pack(fill="x", pady=(0, 4))
        ttk.Label(block, text="音色增强", style="Field.TLabel").pack(anchor="w", pady=(0, 2))
        ttk.Checkbutton(
            block,
            text="相似度增强 similarity_boost（仅复刻音色）",
            variable=self.similarity_var,
            style="Card.TCheckbutton",
        ).pack(anchor="w")
        ttk.Checkbutton(
            block,
            text="高保真 fidelity_boost（关闭则首包优先）",
            variable=self.fidelity_var,
            style="Card.TCheckbutton",
        ).pack(anchor="w")
        ttk.Checkbutton(
            block,
            text="方言增强 dialect_boost（依据第一条表达指令）",
            variable=self.dialect_var,
            style="Card.TCheckbutton",
        ).pack(anchor="w")
        ttk.Label(
            block,
            text="第三方复刻音色才需要相似度增强；不支持字幕的语种不会返回 alignment。",
            style="Hint.TLabel",
            wraplength=286,
            justify="left",
        ).pack(anchor="w", pady=(6, 0))

    def _build_right(self, parent: tk.Misc) -> None:
        right = tk.Frame(parent, bg=BG)
        right.grid(row=0, column=1, sticky="nsew")
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(0, weight=3, minsize=200)
        right.grid_rowconfigure(1, weight=0)
        right.grid_rowconfigure(2, weight=4, minsize=190)

        # ---- 文本 ----
        text_card, text_body = self._new_card(right)
        text_card.grid(row=0, column=0, sticky="nsew", pady=(0, 10))
        text_header = ttk.Frame(text_body, style="Card.TFrame")
        text_header.pack(fill="x", pady=(0, 8))
        ttk.Label(text_header, text="合成文本", style="CardTitle.TLabel").pack(side="left")
        ttk.Button(
            text_header, text="清空", style="Link.TButton", command=self._clear_text
        ).pack(side="right")
        ttk.Button(
            text_header, text="载入 TXT…", style="Link.TButton", command=self._load_text_file
        ).pack(side="right", padx=(0, 4))

        editor = ttk.Frame(text_body, style="Card.TFrame")
        editor.pack(fill="both", expand=True)
        editor.grid_columnconfigure(0, weight=1)
        editor.grid_rowconfigure(0, weight=1)
        self.text_widget = tk.Text(
            editor,
            height=7,
            wrap="word",
            undo=True,
            bg="#F8FAFC",
            fg=INK,
            insertbackground=ACCENT,
            selectbackground="#BFDBFE",
            selectforeground=INK,
            relief="flat",
            bd=0,
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT,
            padx=12,
            pady=10,
            spacing1=2,
            spacing3=3,
            font=(FONT_UI, 11),
        )
        self.text_widget.grid(row=0, column=0, sticky="nsew")
        text_scroll = ttk.Scrollbar(editor, orient="vertical", command=self.text_widget.yview)
        text_scroll.grid(row=0, column=1, sticky="ns")
        self.text_widget.configure(yscrollcommand=text_scroll.set)
        self.text_widget.insert(
            "1.0",
            "你好，欢迎使用豆包语音合成。今天天气不错，我们用轻松自然的语气来测试这段文字吧。",
        )
        self.text_widget.edit_modified(False)
        self._update_char_count()
        self.text_widget.bind("<<Modified>>", self._on_text_modified)
        ttk.Label(text_body, textvariable=self.count_var, style="Hint.TLabel").pack(
            anchor="e", pady=(5, 0)
        )

        # ---- 输出与操作 ----
        action_card, action_body = self._new_card(right)
        action_card.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        output_row = ttk.Frame(action_body, style="Card.TFrame")
        output_row.pack(fill="x")
        ttk.Label(output_row, text="输出目录", style="Field.TLabel").pack(side="left")
        ttk.Button(
            output_row, text="浏览…", style="Link.TButton", command=self._browse_output
        ).pack(side="right")
        ttk.Entry(output_row, textvariable=self.output_dir_var).pack(
            side="left", fill="x", expand=True, padx=(8, 4)
        )

        actions = ttk.Frame(action_body, style="Card.TFrame")
        actions.pack(fill="x", pady=(10, 8))
        self.start_button = ttk.Button(
            actions, text="开始合成", style="Accent.TButton", command=self._start
        )
        self.start_button.pack(side="left")
        self.cancel_button = ttk.Button(
            actions, text="取消", style="Danger.TButton", command=self._cancel, state="disabled"
        )
        self.cancel_button.pack(side="left", padx=(7, 0))
        self.play_button = ttk.Button(
            actions, text="播放", style="Secondary.TButton", command=self._play, state="disabled"
        )
        self.play_button.pack(side="left", padx=(7, 0))
        ttk.Button(
            actions,
            text="打开输出目录",
            style="Secondary.TButton",
            command=self._open_output,
        ).pack(side="right")

        status_row = ttk.Frame(action_body, style="Card.TFrame")
        status_row.pack(fill="x")
        self.status_label = tk.Label(
            status_row,
            textvariable=self.status_var,
            bg=CARD,
            fg=MUTED,
            anchor="w",
            font=(FONT_UI, 9),
        )
        self.status_label.pack(side="left", fill="x", expand=True)
        self.progress = ttk.Progressbar(
            status_row,
            mode="indeterminate",
            style="Blue.Horizontal.TProgressbar",
            length=130,
        )
        self.progress.pack(side="right", padx=(8, 0))

        # ---- 日志 ----
        log_card, log_body = self._new_card(right)
        log_card.grid(row=2, column=0, sticky="nsew")
        log_header = ttk.Frame(log_body, style="Card.TFrame")
        log_header.pack(fill="x", pady=(0, 8))
        ttk.Label(log_header, text="流式响应", style="CardTitle.TLabel").pack(side="left")
        ttk.Button(
            log_header, text="清空日志", style="Link.TButton", command=self._clear_log
        ).pack(side="right")
        log_box = ttk.Frame(log_body, style="Card.TFrame")
        log_box.pack(fill="both", expand=True)
        log_box.grid_columnconfigure(0, weight=1)
        log_box.grid_rowconfigure(0, weight=1)
        self.log_widget = tk.Text(
            log_box,
            height=6,
            wrap="word",
            state="disabled",
            bg="#0C1424",
            fg="#D6DFEE",
            selectbackground="#334155",
            selectforeground="#FFFFFF",
            relief="flat",
            bd=0,
            highlightthickness=0,
            padx=12,
            pady=9,
            spacing1=2,
            spacing3=2,
            font=(FONT_MONO, 9),
        )
        self.log_widget.grid(row=0, column=0, sticky="nsew")
        log_scroll = ttk.Scrollbar(log_box, orient="vertical", command=self.log_widget.yview)
        log_scroll.grid(row=0, column=1, sticky="ns")
        self.log_widget.configure(yscrollcommand=log_scroll.set)
        self.log_widget.tag_configure("info", foreground="#9FB0C8")
        self.log_widget.tag_configure("audio", foreground="#6EE7B7")
        self.log_widget.tag_configure("error", foreground="#FCA5A5")
        self.log_widget.tag_configure("warn", foreground="#FCD34D")
        self.log_widget.tag_configure("success", foreground="#86EFAC", font=(FONT_MONO, 9, "bold"))

    # ------------------------------------------------------------------
    # 表单交互
    # ------------------------------------------------------------------

    def _toggle_key(self) -> None:
        self._key_entry.configure(show="" if self.show_key_var.get() else "●")

    def _on_text_modified(self, _event: tk.Event[Any] | None = None) -> None:
        if not self.text_widget.edit_modified():
            return
        self._update_char_count()
        self.text_widget.edit_modified(False)

    def _update_char_count(self) -> None:
        count = len(self.text_widget.get("1.0", "end-1c"))
        self.count_var.set(f"{count} / {MAX_TEXT_LENGTH}")
        if count > MAX_TEXT_LENGTH:
            self.count_var.set(f"{count} / {MAX_TEXT_LENGTH} · 已超限")

    def _clear_text(self) -> None:
        self.text_widget.delete("1.0", "end")
        self.text_widget.edit_modified(False)
        self.count_var.set(f"0 / {MAX_TEXT_LENGTH}")
        self.text_widget.focus_set()

    def _load_text_file(self) -> None:
        path = filedialog.askopenfilename(
            parent=self.root,
            title="选择 UTF-8 文本文件",
            filetypes=[("文本文件", "*.txt *.md"), ("所有文件", "*.*")],
        )
        if not path:
            return
        try:
            content = Path(path).read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            messagebox.showerror(
                "无法读取", "这个文件不是 UTF-8 编码，请用记事本另存为 UTF-8 后重试。", parent=self.root
            )
            return
        except OSError as exc:
            messagebox.showerror("无法读取", f"读取文件失败：\n{exc}", parent=self.root)
            return
        self.text_widget.delete("1.0", "end")
        self.text_widget.insert("1.0", content)
        self.text_widget.edit_modified(False)
        self._update_char_count()

    def _on_filter_changed(self, _event: Any = None) -> None:
        selected = self._selected_voice()
        self._populate_voices(preselect=selected.voice_id if selected else DEFAULT_VOICE)

    def _populate_voices(self, preselect: str | None = None) -> None:
        selected_filter = self.voice_filter_var.get()
        if not self.voice_filter_combo.cget("values"):
            languages = [ALL_LANGUAGES]
            for voice in VOICES:
                if voice.language not in languages:
                    languages.append(voice.language)
            self.voice_filter_combo.configure(values=languages)
        if selected_filter == ALL_LANGUAGES:
            self._filtered_voices = list(VOICES)
        else:
            self._filtered_voices = [v for v in VOICES if v.language == selected_filter]
        labels = [_voice_label(v) for v in self._filtered_voices]
        self.voice_combo.configure(values=labels)
        chosen_index = 0
        if preselect:
            for index, voice in enumerate(self._filtered_voices):
                if voice.voice_id == preselect:
                    chosen_index = index
                    break
        self.voice_combo.current(chosen_index)
        voice = self._filtered_voices[chosen_index]
        if preselect:
            self.language_var.set(language_for_voice(voice))
        self._update_voice_detail()

    def _selected_voice(self) -> Voice | None:
        index = self.voice_combo.current()
        if 0 <= index < len(self._filtered_voices):
            return self._filtered_voices[index]
        return None

    def _on_voice_selected(self, _event: Any = None) -> None:
        voice = self._selected_voice()
        if voice is not None:
            self.language_var.set(language_for_voice(voice))
        self._update_voice_detail()

    def _update_voice_detail(self) -> None:
        voice = self._selected_voice()
        if voice is None:
            self.voice_detail_var.set("")
            return
        self.voice_detail_var.set(f"voice_id：{voice.voice_id}\n标注语种：{voice.language}")

    def _on_format_changed(self) -> None:
        audio_format = self.format_var.get()
        all_rates = ("8000", "16000", "22050", "24000", "32000", "44100", "48000")
        if audio_format == "ogg_opus":
            self.sr_combo.configure(values=(PLACEHOLDER_SAMPLE_RATE,), state="disabled")
            self.sample_rate_var.set(PLACEHOLDER_SAMPLE_RATE)
        else:
            self.sr_combo.configure(values=all_rates, state="readonly")
            if self.sample_rate_var.get() not in all_rates:
                self.sample_rate_var.set("24000")
        if audio_format == "pcm":
            self.br_combo.configure(values=(NO_BITRATE,), state="disabled")
            self.bitrate_var.set(NO_BITRATE)
        else:
            values = ("64000", "160000")
            if audio_format == "mp3" and self.sample_rate_var.get() == "8000":
                values = ("64000",)
            self.br_combo.configure(values=values, state="readonly")
            if self.bitrate_var.get() not in values:
                self.bitrate_var.set("64000")
        if audio_format == "mp3" and self.sample_rate_var.get() == "8000":
            self.br_combo.configure(values=("64000",))
            self.bitrate_var.set("64000")

    def _parse_int(self, name: str, raw: str, minimum: int, maximum: int) -> int:
        try:
            value = int(raw.strip())
        except (ValueError, AttributeError):
            raise ValueError(f"{name} 必须是整数。") from None
        if not minimum <= value <= maximum:
            raise ValueError(f"{name} 必须在 {minimum}–{maximum} 之间。")
        return value

    def _config_from_form(self) -> TTSConfig:
        voice = self._selected_voice()
        if voice is None:
            raise ValueError("请先选择音色。")
        audio_format = self.format_var.get()
        if audio_format not in EXTENSIONS:
            raise ValueError("请选择正确的输出格式。")
        try:
            sample_rate = int(self.sample_rate_var.get())
            bit_rate: int | None = None if audio_format == "pcm" else int(self.bitrate_var.get())
        except ValueError:
            raise ValueError("采样率与码率必须是整数。") from None
        try:
            speed = round(float(self.speed_var.get()), 2)
            volume = round(float(self.volume_var.get()), 2)
            pitch = int(round(float(self.pitch_var.get())))
        except (ValueError, tk.TclError):
            raise ValueError("语速、音量或音高不是有效数字。") from None
        silence = self._parse_int("末尾静音时长", self.silence_var.get(), 0, 30000)
        parenthesis = self._parse_int("括号过滤上限", self.parenthesis_var.get(), 0, 100)
        instruction = self.instructions_var.get().strip()
        session_id = self.session_var.get().strip() or None
        text = self.text_widget.get("1.0", "end-1c")
        return TTSConfig(
            text=text,
            voice_id=voice.voice_id,
            model_id=MODEL_ID,
            language_code=self.language_var.get().strip(),
            output_format=audio_format,
            sample_rate=sample_rate,
            bit_rate=bit_rate,
            speed=speed,
            volume=volume,
            pitch=pitch,
            instructions=(instruction,) if instruction else (),
            similarity_boost=bool(self.similarity_var.get()),
            fidelity_boost=bool(self.fidelity_var.get()),
            dialect_boost=bool(self.dialect_var.get()),
            enable_subtitle=bool(self.subtitle_var.get()),
            text_normalization=bool(self.normalize_var.get()),
            enable_markdown_filter=bool(self.markdown_var.get()),
            enable_inline_tag=bool(self.inline_tag_var.get()),
            max_length_to_filter_parenthesis=parenthesis,
            silence_duration=silence,
            session_id=session_id,
        )

    # ------------------------------------------------------------------
    # 合成流程
    # ------------------------------------------------------------------

    def _set_running(self, running: bool) -> None:
        self._running = running
        self.start_button.configure(state="disabled" if running else "normal")
        self.cancel_button.configure(state="normal" if running else "disabled")
        self.play_button.configure(
            state="normal" if (not running and self._result is not None) else "disabled"
        )
        if running:
            self.progress.start(12)
        else:
            self.progress.stop()

    def _start(self) -> None:
        if self._running:
            return
        api_key = self.api_key_var.get().strip()
        if not api_key:
            messagebox.showwarning(
                "缺少 API Key",
                f"请填写豆包语音 API Key，或先设置环境变量 {ENV_API_KEY} 再启动。\n\n"
                "API Key 在豆包语音控制台「API Key 管理」中获取，不是方舟的模型 API Key。",
                parent=self.root,
            )
            self._key_entry.focus_set()
            return
        try:
            config = self._config_from_form()
            config.validate()
            timeout_text = self.timeout_var.get().strip()
            timeout = float(timeout_text)
            if not 5 <= timeout <= 600:
                raise ValueError("读取超时应在 5–600 秒之间。")
            output_dir = Path(self.output_dir_var.get().strip() or (APP_DIR / "output")).expanduser()
            output_path = make_output_path(output_dir, config.voice_id, config.output_format)
        except (TTSError, ValueError) as exc:
            messagebox.showwarning("参数需要调整", str(exc), parent=self.root)
            return
        except OSError as exc:
            messagebox.showerror("输出目录不可用", f"无法检查输出目录：\n{exc}", parent=self.root)
            return

        try:
            client = TTSClient(api_key, read_timeout=timeout)
        except TTSError as exc:
            messagebox.showerror("无法创建客户端", str(exc), parent=self.root)
            return

        self._client = client
        self._result = None
        self._subtitle_files = []
        self._audio_events_seen = 0
        self._started_at = time.perf_counter()
        self._set_running(True)
        self._set_status("正在连接并等待首个事件…", MUTED)
        self._clear_log()

        params = config
        subtitle = "返回字幕" if params.enable_subtitle else "不返回字幕"
        format_text = f"{params.output_format} / {params.sample_rate} Hz"
        if params.bit_rate is not None:
            format_text += f" / {params.bit_rate} bps"
        self._append_log(
            f"[请求] {MODEL_ID} · 语种 {params.language_code} · {subtitle}\n"
            f"[音色] {params.voice_id}\n"
            f"[格式] {format_text}\n"
            f"[输出] {output_path}\n"
            "────────────────────────────────────────",
            "info",
        )
        self._worker = threading.Thread(
            target=self._worker_main,
            args=(client, config, output_path),
            name="volc-tts-worker",
            daemon=True,
        )
        self._worker.start()

    def _worker_main(self, client: TTSClient, config: TTSConfig, output_path: Path) -> None:
        try:
            result = client.synthesize(
                config,
                output_path,
                on_event=lambda event: self._queue.put(("event", event)),
            )
            self._queue.put(("done", result))
        except TTSError as exc:
            self._queue.put(("tts_error", exc))
        except Exception as exc:  # GUI 线程边界：保证任何异常都能恢复按钮状态。
            self._queue.put(("unexpected_error", exc))

    def _cancel(self) -> None:
        client = self._client
        if not self._running or client is None:
            return
        self.cancel_button.configure(state="disabled")
        self._set_status("正在取消…", WARNING)
        threading.Thread(target=client.cancel, name="volc-tts-cancel", daemon=True).start()

    def _poll_queue(self) -> None:
        try:
            while True:
                kind, payload = self._queue.get_nowait()
                if kind == "event":
                    self._handle_event(payload)
                elif kind == "done":
                    self._handle_success(payload)
                elif kind == "tts_error":
                    self._handle_error(payload)
                elif kind == "unexpected_error":
                    self._handle_unexpected_error(payload)
        except queue.Empty:
            pass
        try:
            self.root.after(60, self._poll_queue)
        except tk.TclError:
            pass  # 窗口已关闭

    @staticmethod
    def _timestamp() -> str:
        return datetime.now().strftime("%H:%M:%S.%f")[:-3]

    def _handle_event(self, event: dict[str, Any]) -> None:
        kind = event.get("event")
        stamp = self._timestamp()
        if kind == "audio":
            self._audio_events_seen += 1
            encoded = event.get("audio")
            approx = len(encoded) * 3 // 4 if isinstance(encoded, str) else 0
            self._append_log(
                f"{stamp}  audio     + 片段 {self._audio_events_seen:03d} · 约 {approx:,} 字节",
                "audio",
            )
            if self._audio_events_seen == 1:
                self._set_status("已收到首包音频，正在流式接收…", ACCENT)
        elif kind == "ready":
            session_id = str(event.get("session_id", ""))
            self._append_log(f"{stamp}  ready     会话就绪 · session_id={session_id}", "info")
            self._set_status("会话就绪，等待音频…", ACCENT)
        elif kind == "alignment":
            words = event.get("words")
            count = len(words) if isinstance(words, list) else 0
            preview = str(event.get("text", "")).replace("\n", " ")[:42]
            self._append_log(f"{stamp}  alignment {count} 个字词 · {preview}", "info")
        elif kind == "final":
            self._append_log(
                f"{stamp}  final     is_final={event.get('is_final')} · reason={event.get('reason', '')}",
                "info",
            )
            self._set_status("合成流结束，正在校验并保存…", ACCENT)
        elif kind == "error":
            error = event.get("error") if isinstance(event.get("error"), dict) else {}
            self._append_log(
                f"{stamp}  error     {error.get('type', '')} / {error.get('code', '')}："
                f"{error.get('message', '')}",
                "error",
            )
        else:
            self._append_log(f"{stamp}  {kind}  收到未识别事件，已忽略", "warn")

    def _handle_success(self, result: SynthesisResult) -> None:
        self._finish_running()
        self._result = result
        self._subtitle_files = []
        warnings: list[str] = []
        if result.alignments:
            try:
                self._subtitle_files = write_subtitles(result)
            except OSError as exc:
                warnings.append(f"字幕文件写入失败：{exc}")
        self._append_log(
            f"────────────────────────────────────────\n"
            f"合成成功 · {result.audio_bytes:,} 字节 · {result.audio_events} 个音频片段\n"
            f"总耗时 {result.elapsed_seconds:.2f} s"
            + (
                f" · 首包 {result.first_audio_seconds:.2f} s"
                if result.first_audio_seconds is not None
                else ""
            )
            + f"\n音频已保存：{result.output_path}"
            + (
                "\n字幕已保存：" + "、".join(str(p) for p in self._subtitle_files)
                if self._subtitle_files
                else ""
            )
            + (f"\n字幕未返回：当前语种或设置可能不支持时间戳。" if not result.alignments else ""),
            "success",
        )
        for warning in warnings:
            self._append_log(f"[警告] {warning}", "warn")
        self._set_status(
            f"合成成功 · {result.audio_bytes / 1024:.1f} KB · {result.elapsed_seconds:.2f} s",
            SUCCESS,
        )
        self.play_button.configure(state="normal")
        try:
            self.root.bell()
        except tk.TclError:
            pass

    def _handle_error(self, exc: TTSError) -> None:
        self._finish_running()
        text = format_tts_error(exc)
        self._append_log("────────────────────────────────────────\n" + text, "error")
        self._set_status("合成失败 · 请查看提示", DANGER)
        messagebox.showerror("合成失败", text, parent=self.root)

    def _handle_unexpected_error(self, exc: Exception) -> None:
        self._finish_running()
        text = f"发生未预期的错误：{type(exc).__name__}: {exc}"
        self._append_log("────────────────────────────────────────\n" + text, "error")
        self._set_status("发生未预期的错误", DANGER)
        messagebox.showerror("发生错误", text, parent=self.root)

    def _finish_running(self) -> None:
        self._client = None
        self._set_running(False)

    def _play(self) -> None:
        result = self._result
        if result is None:
            return
        try:
            play_audio(result.output_path, result.audio_format, result.sample_rate)
        except (TTSError, OSError) as exc:
            messagebox.showerror("无法播放", f"系统无法播放该音频：\n{exc}", parent=self.root)
            return
        self._append_log(f"[播放] {result.output_path}（若未安装 ffplay 则交给系统默认播放器）", "info")
        self._set_status("已交给播放器 · 若没有声音请检查系统音频输出", SUCCESS)

    def _browse_output(self) -> None:
        current = Path(self.output_dir_var.get().strip() or (APP_DIR / "output"))
        try:
            current.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        initial = current if current.is_dir() else APP_DIR
        chosen = filedialog.askdirectory(
            parent=self.root, title="选择音频输出目录", initialdir=str(initial)
        )
        if chosen:
            self.output_dir_var.set(chosen)

    def _open_output(self) -> None:
        folder = Path(self.output_dir_var.get().strip() or (APP_DIR / "output")).expanduser()
        try:
            folder.mkdir(parents=True, exist_ok=True)
            if os.name == "nt":
                os.startfile(str(folder))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(folder)])
            else:
                subprocess.Popen(["xdg-open", str(folder)])
        except OSError as exc:
            messagebox.showerror("无法打开目录", f"{folder}\n{exc}", parent=self.root)

    # ------------------------------------------------------------------
    # 日志与状态
    # ------------------------------------------------------------------

    def _set_status(self, text: str, color: str) -> None:
        self.status_var.set(text)
        self.status_label.configure(fg=color)

    def _clear_log(self) -> None:
        self.log_widget.configure(state="normal")
        self.log_widget.delete("1.0", "end")
        self.log_widget.configure(state="disabled")

    def _append_log(self, text: str, tag: str = "info") -> None:
        self.log_widget.configure(state="normal")
        self.log_widget.insert("end", text + "\n", (tag,))
        try:
            line_count = int(self.log_widget.index("end-1c").split(".")[0])
            if line_count > 900:
                self.log_widget.delete("1.0", "251.0")
        except (tk.TclError, ValueError):
            pass
        self.log_widget.see("end")
        self.log_widget.configure(state="disabled")

    def _on_close(self) -> None:
        if self._running:
            if not messagebox.askyesno(
                "正在合成",
                "当前还有合成任务尚未结束。确定取消并退出吗？\n已接收但未完成的音频不会保存。",
                parent=self.root,
            ):
                return
            client = self._client
            self._running = False
            if client is not None:
                try:
                    client.cancel()
                except Exception:
                    pass
        self.root.destroy()


def _enable_windows_dpi_awareness() -> None:
    if os.name != "nt":
        return
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass


def launch() -> int:
    _enable_windows_dpi_awareness()
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        print(
            "无法创建图形界面，请确认当前环境可以访问桌面显示。"
            f"\n错误：{exc}\n也可以直接使用命令行：python volc_tts.py \"测试文本\"",
            file=sys.stderr,
        )
        return 1
    TTSApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(launch())
