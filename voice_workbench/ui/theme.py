"""Visual language: warm paper, deep ink-green, a small amber accent."""

from __future__ import annotations

from PyQt6.QtGui import QColor, QFont, QPalette
from PyQt6.QtWidgets import QApplication, QGraphicsDropShadowEffect, QWidget

PALETTE = {
    "bg": "#F5F1E8",
    "surface": "#FFFCF6",
    "surface_alt": "#FBF7EF",
    "ink": "#1C2E2B",
    "muted": "#6F7E79",
    "line": "#E6DED0",
    "accent": "#17766C",
    "accent_hover": "#1F8B80",
    "accent_soft": "#E6F0EC",
    "sidebar": "#153E39",
    "sidebar_soft": "#234F49",
    "amber": "#D99542",
    "amber_soft": "#FAEDD9",
    "danger": "#B24B3F",
    "danger_soft": "#FAE9E5",
    "white": "#FFFFFF",
}

APP_QSS = """
* { outline: 0; }
QWidget { color: #1C2E2B; font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI"; font-size: 13px; }
QMainWindow, QWidget#Root { background: #F5F1E8; }

QFrame#Sidebar { background: #153E39; border: none; }
QLabel#BrandIcon { background: transparent; border: none; }
QLabel#BrandName { color: #FFFDF7; font-size: 26px; font-weight: 800; letter-spacing: 1px; }
QLabel#BrandTag { color: #B7CEC7; font-size: 8px; font-weight: 700; letter-spacing: 0.5px; }
QLabel#NavSection { color: #7FA29A; font-size: 10px; font-weight: 700; letter-spacing: 1.2px; padding-left: 12px; }
QPushButton#NavButton { background: transparent; border: none; padding: 0; font-size: 15px; font-weight: 500; }
QPushButton#NavButton:hover, QPushButton#NavButton:checked { background: transparent; }
QLabel#SidebarFoot { color: #84A69E; font-size: 11px; padding-left: 8px; }
QLabel#SidebarRule { color: #2F5A53; }

QScrollArea { background: transparent; border: none; }
QScrollArea > QWidget > QWidget { background: transparent; }
QScrollBar:vertical { background: transparent; width: 12px; margin: 3px 1px; }
QScrollBar::handle:vertical { background: #D7D0C2; border-radius: 5px; min-height: 48px; }
QScrollBar::handle:vertical:hover { background: #BEB6A6; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }

QLabel#PageTitle { font-size: 27px; font-weight: 800; color: #172D29; letter-spacing: 0.3px; }
QLabel#PageSubtitle { color: #74827D; font-size: 13px; }
QLabel#SectionTitle { font-size: 15px; font-weight: 700; color: #1C2E2B; }
QLabel#SectionHint { color: #7A8883; font-size: 12px; }
QLabel#Muted { color: #7A8883; }
QLabel#Tiny { color: #89948F; font-size: 11px; }
QLabel#Eyebrow { color: #17766C; font-size: 10px; font-weight: 800; letter-spacing: 1.3px; }
QLabel#FieldLabel { color: #53645F; font-size: 12px; font-weight: 600; }

QFrame#Card { background: #FFFCF6; border: 1px solid #E9E1D4; border-radius: 18px; }
QFrame#Inset { background: #F8F4EB; border: 1px solid #EDE5D8; border-radius: 12px; }
QFrame#Notice { background: #FBF1DF; border: 1px solid #F0DDBD; border-radius: 12px; }
QFrame#Notice[tone="info"] { background: #EAF3F0; border: 1px solid #D0E4DD; }
QFrame#Notice[tone="error"] { background: #FAE9E5; border: 1px solid #EFCAC3; }
QLabel#NoticeText { color: #765726; font-size: 12px; }
QFrame#Notice[tone="info"] QLabel#NoticeText { color: #245F57; }
QFrame#Notice[tone="error"] QLabel#NoticeText { color: #8E3A30; }

QPushButton#PrimaryButton {
    background: #17766C; color: #FFFFFF; border: none; border-radius: 10px;
    padding: 11px 20px; font-weight: 700; font-size: 13px;
}
QPushButton#PrimaryButton:hover { background: #1F8B80; }
QPushButton#PrimaryButton:pressed { background: #125F57; }
QPushButton#PrimaryButton:disabled { background: #C8D4CF; color: #F5F6F3; }
QPushButton#SecondaryButton {
    background: #FFFDF8; color: #29413C; border: 1px solid #DED6C8; border-radius: 10px;
    padding: 10px 16px; font-weight: 600;
}
QPushButton#SecondaryButton:hover { background: #F6F1E7; border-color: #CFC6B6; }
QPushButton#SecondaryButton:disabled { color: #A5AEA9; background: #F4F1E9; border-color: #E8E2D7; }
QPushButton#GhostButton {
    background: transparent; color: #17766C; border: none; border-radius: 8px;
    padding: 10px 12px; font-weight: 600;
}
QPushButton#GhostButton:hover { background: #E8F1ED; }
QPushButton#DangerButton {
    background: transparent; color: #B24B3F; border: 1px solid #E7C7C1; border-radius: 10px;
    padding: 10px 14px; font-weight: 600;
}
QPushButton#DangerButton:hover { background: #FAE9E5; }
QPushButton#DangerButton:disabled { color: #C6AFA9; border-color: #EADBD7; }
QPushButton#ChipButton {
    background: #F6F2E9; border: 1px solid #E6DED1; color: #5E6E69;
    border-radius: 18px; padding: 9px 14px; font-size: 12px;
}
QPushButton#ChipButton:hover, QPushButton#ChipButton:checked { background: #E3EFEA; border-color: #BBDAD0; color: #146A61; font-weight: 600; }
QPushButton#HistoryPlayButton {
    background: #F2EADC; color: #29443E; border: 2px solid #DDCEB8; border-radius: 25px;
    padding: 0px;
}
QPushButton#HistoryPlayButton:hover { background: #E3EFEA; border-color: #9CCBBE; color: #146A61; }
QLabel#Badge { background: #E5F0EB; color: #146A61; border-radius: 8px; padding: 3px 9px; font-size: 11px; font-weight: 600; }
QLabel#Badge[tone="amber"] { background: #FAEDD9; color: #8B5D1F; }
QLabel#Badge[tone="plain"] { background: #F2EDE3; color: #6D7975; }
QLabel#Badge[tone="danger"] { background: #FAE5E1; color: #9B3E33; }

QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background: #FFFDF9; border: 1px solid #DED6C8; border-radius: 9px;
    padding: 10px 12px; color: #21322E; selection-background-color: #B9DBD1; selection-color: #122B27;
}
QLineEdit:hover, QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover { border-color: #C8BFAF; }
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus { border: 1px solid #17766C; }
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled { background: #F3F0E8; color: #99A29E; }
QComboBox { padding-right: 44px; padding-left: 14px; min-height: 24px; border-radius: 11px; }
QComboBox::drop-down { border: none; width: 44px; }
QComboBox QAbstractItemView {
    background: #FFFDF8; color: #1C2E2B; border: 1px solid #DED6C8; border-radius: 8px;
    padding: 6px; selection-background-color: #E0EFE9; selection-color: #123C37; outline: 0;
}
QComboBox QAbstractItemView::item { min-height: 44px; padding: 8px 12px; }
QPlainTextEdit#ScriptEditor { font-size: 15px; line-height: 1.55; padding: 14px; }
QLineEdit#SearchField { padding-left: 14px; border-radius: 20px; }
QLabel#PathDisplay { background: #FFFDF8; border: 1px solid #E4D9C7; border-radius: 10px; padding: 8px 10px; color: #314B45; }
QSpinBox, QDoubleSpinBox { padding: 10px 46px; min-height: 24px; border-radius: 11px; }

QCheckBox { background: transparent; color: #40534E; min-height: 46px; spacing: 10px; }
QRadioButton { spacing: 10px; color: #40534E; min-height: 40px; }

QSlider::groove:horizontal { height: 6px; background: #DCE3DE; border-radius: 3px; }
QSlider::sub-page:horizontal { background: #17766C; border-radius: 3px; }
QSlider::handle:horizontal { background: #FFFFFF; border: 2px solid #17766C; width: 18px; height: 18px; margin: -7px 0; border-radius: 10px; }

QProgressBar { background: #EEE8DD; border: none; border-radius: 4px; height: 8px; text-align: center; color: transparent; }
QProgressBar::chunk { background: #17766C; border-radius: 4px; }

QListWidget { background: transparent; border: none; outline: 0; }
QListWidget::item { border: none; }
QTabWidget::pane { border: none; background: transparent; top: -1px; }
QTabBar::tab { background: transparent; color: #7A8883; padding: 10px 18px; border: none; font-weight: 600; }
QTabBar::tab:selected { color: #146A61; border-bottom: 2px solid #17766C; }
QTabBar::tab:hover { color: #1C2E2B; }

QToolTip { background: #1D3B36; color: #FFFDF7; border: 1px solid #2D504A; padding: 6px; }

QFrame#PlayerBar { background: #163F3A; border: 1px solid #214C46; border-radius: 18px; }
QLabel#PlayerTitle { color: #FFFDF7; font-size: 14px; font-weight: 700; }
QLabel#PlayerSub { color: #ADC7C0; font-size: 11px; }
QLabel#PlayerTime { color: #BBD0CA; font-size: 11px; }
QPushButton#PlayButton {
    background: #173F38; color: #F4D5A6; border: 3px solid #F2CF9C; border-radius: 29px;
    padding: 0px;
}
QPushButton#PlayButton:hover { background: #235048; border-color: #FFE1B5; }
QPushButton#PlayButton:pressed { background: #0F322E; border-color: #E5B978; }
QPushButton#PlayButton:disabled { background: #31534C; color: #6B8981; border-color: #56746C; }
QPushButton#PlayerAction {
    background: transparent; color: #F4EEE2; border: 1px solid #426C64; border-radius: 9px;
    padding: 10px 14px; font-size: 12px; font-weight: 600;
}
QPushButton#PlayerAction:hover { background: #235048; border-color: #5A877E; }
QPushButton#PlayerAction:disabled { color: #76928B; border-color: #34564F; }
QSlider#PlayerSlider::groove:horizontal { height: 6px; background: #3A625B; border-radius: 3px; }
QSlider#PlayerSlider::sub-page:horizontal { background: #DE9C4A; border-radius: 3px; }
QSlider#PlayerSlider::handle:horizontal { background: #F6C27A; border: 2px solid #F6C27A; width: 18px; height: 18px; margin: -7px 0; border-radius: 10px; }
QPushButton#PlayerIconButton { background: transparent; border: none; border-radius: 22px; padding: 0px; }
QPushButton#PlayerIconButton:hover { background: #234F48; }
QPushButton#PlayerIconButton:pressed { background: #0F322E; }
QFrame#VolumePopup { background: #173F38; border: 1px solid #426C64; border-radius: 14px; }
QLabel#VolumeLabel, QLabel#VolumeValue { color: #E7EFE9; font-size: 11px; font-weight: 600; }
QSlider#VolumeSlider::groove:horizontal { height: 6px; background: #3A625B; border-radius: 3px; }
QSlider#VolumeSlider::sub-page:horizontal { background: #DE9C4A; border-radius: 3px; }
QSlider#VolumeSlider::handle:horizontal { background: #F6C27A; border: 2px solid #F6C27A; width: 16px; height: 16px; margin: -6px 0; border-radius: 9px; }
QMenu#LoopMenu { background: #FFFDF8; color: #1C2E2B; border: 1px solid #D6CCB9; border-radius: 12px; padding: 6px; }
QMenu#LoopMenu::item { min-height: 40px; padding: 8px 22px 8px 10px; border-radius: 8px; }
QMenu#LoopMenu::item:selected { background: #DCEBE5; color: #123C37; }
QMenu#LoopMenu::indicator { width: 16px; height: 16px; }
QComboBox[errorHighlight="true"], QSpinBox[errorHighlight="true"], QDoubleSpinBox[errorHighlight="true"],
QLineEdit[errorHighlight="true"], QPlainTextEdit[errorHighlight="true"], QCheckBox[errorHighlight="true"] {
    border: 2px solid #C54F43; background: #FFF2EE; color: #6F1E17;
}
QPlainTextEdit#InstructionsEdit { border: 1px solid #D8CFBF; border-radius: 11px; padding: 12px; background: #FFFEFA; }
QPlainTextEdit#InstructionsEdit[errorHighlight="true"] { border: 2px solid #C54F43; background: #FFF2EE; color: #6F1E17; }
QLineEdit:read-only { background: #FBF8F1; color: #314B45; }

QFrame#VoiceCard { background: #FFFCF6; border: 1px solid #EAE2D5; border-radius: 15px; }
QFrame#VoiceCard:hover { border-color: #BFD9D1; background: #FFFEFA; }
QFrame#VoiceCard QLabel#VoiceName { font-size: 15px; font-weight: 700; color: #1C2E2B; }
QFrame#VoiceCard QLabel#VoiceDesc { color: #7B8883; font-size: 11px; }
QFrame#VoiceCard QLabel#VoiceId { color: #8A9791; font-size: 10px; }
QFrame#HistoryRow { background: #FFFCF6; border: 1px solid #EAE2D5; border-radius: 14px; }
QFrame#HistoryRow:hover { border-color: #C6DAD3; }
QFrame#HistoryRow[playing="true"] { background: #EEF7F2; border: 2px solid #247A6E; }
QLabel#HistoryText { font-size: 13px; font-weight: 600; color: #253934; }
QLabel#HistoryMeta { color: #81908A; font-size: 11px; }

QFrame#RoleRow { background: #F8F4EB; border: 1px solid #EBE3D6; border-radius: 12px; }
QLabel#EmptyTitle { font-size: 16px; font-weight: 700; color: #40534D; }
QLabel#EmptyDesc { font-size: 12px; color: #84928D; }
QFrame#Divider { background: #ECE5DA; max-height: 1px; min-height: 1px; border: none; }
QFrame#ComboPopup { background: #FFFDF8; border: 1px solid #D6CCB9; border-radius: 12px; }
"""


def apply_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(PALETTE["bg"]))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(PALETTE["ink"]))
    palette.setColor(QPalette.ColorRole.Base, QColor(PALETTE["surface"]))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(PALETTE["surface_alt"]))
    palette.setColor(QPalette.ColorRole.Text, QColor(PALETTE["ink"]))
    palette.setColor(QPalette.ColorRole.Button, QColor(PALETTE["surface"]))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(PALETTE["ink"]))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(PALETTE["accent"]))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#FFFFFF"))
    app.setPalette(palette)
    font = QFont("Microsoft YaHei UI", 10)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    app.setFont(font)
    app.setStyleSheet(APP_QSS)


def add_shadow(widget: QWidget, blur: int = 26, offset_y: int = 6, alpha: int = 20) -> None:
    effect = QGraphicsDropShadowEffect(widget)
    effect.setBlurRadius(blur)
    effect.setOffset(0, offset_y)
    effect.setColor(QColor(31, 48, 43, alpha))
    widget.setGraphicsEffect(effect)
