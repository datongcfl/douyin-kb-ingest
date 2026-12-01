"""GitHub Primer 设计令牌与 Qt 样式表。

颜色取自 Primer Primitives（light / dark），只暴露语义令牌，
界面代码不直接写死色值。
"""

from __future__ import annotations

from pathlib import Path
from string import Template

ASSETS = Path(__file__).resolve().parent / "assets"

LIGHT = {
    "canvas": "#f6f8fa",
    "bg": "#ffffff",
    "muted": "#f6f8fa",
    "inset": "#f6f8fa",
    "neutral": "rgba(129, 139, 152, 0.12)",
    "fg": "#1f2328",
    "fg_muted": "#59636e",
    "accent": "#0969da",
    "accent_muted": "#ddf4ff",
    "accent_border": "rgba(84, 174, 255, 0.4)",
    "success": "#1a7f37",
    "success_muted": "#dafbe1",
    "danger": "#d1242f",
    "danger_muted": "#ffebe9",
    "border": "#d1d9e0",
    "radius": "6px",
    "border_control": "#7d8590",
    "border_muted": "rgba(209, 217, 224, 0.7)",
    "btn_bg": "#f6f8fa",
    "btn_hover": "#eff2f5",
    "btn_active": "#e6eaef",
    "btn_border": "#7d8590",
    "primary": "#1f883d",
    "primary_hover": "#1c8139",
    "primary_active": "#197935",
    "primary_border": "rgba(31, 35, 40, 0.15)",
    "primary_fg": "#ffffff",
    "nav_active": "#bc4c00",
    "focus": "#0969da",
    "shadow": "rgba(31, 35, 40, 0.08)",
}

DARK = {
    "canvas": "#010409",
    "bg": "#0d1117",
    "muted": "#161b22",
    "inset": "#010409",
    "neutral": "rgba(110, 118, 129, 0.2)",
    "fg": "#e6edf3",
    "fg_muted": "#9198a1",
    "accent": "#4493f8",
    "accent_muted": "rgba(56, 139, 253, 0.15)",
    "accent_border": "rgba(56, 139, 253, 0.4)",
    "success": "#3fb950",
    "success_muted": "rgba(46, 160, 67, 0.15)",
    "danger": "#f85149",
    "danger_muted": "rgba(248, 81, 73, 0.15)",
    "border": "#30363d",
    "radius": "6px",
    "border_control": "#6e7681",
    "border_muted": "rgba(48, 54, 61, 0.7)",
    "btn_bg": "#21262d",
    "btn_hover": "#30363d",
    "btn_active": "#282e33",
    "btn_border": "#6e7681",
    "primary": "#238636",
    "primary_hover": "#2ea043",
    "primary_active": "#238636",
    "primary_border": "rgba(240, 246, 252, 0.1)",
    "primary_fg": "#ffffff",
    "nav_active": "#f78166",
    "focus": "#1f6feb",
    "shadow": "rgba(1, 4, 9, 0.65)",
}


_QSS = Template(
    """
* {
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", "Noto Sans", sans-serif;
    font-size: 13px;
}
QMainWindow, QWidget#Root, QStackedWidget#Pages {
    background: $canvas;
    color: $fg;
}
QFrame#Header {
    background: $muted;
    border-bottom: 1px solid $border;
}
QLabel#AppIcon {
    color: $fg_muted;
    font-size: 18px;
}
QLabel#RepoTitle {
    color: $fg;
    font-size: 14px;
    font-weight: 600;
}
QLabel#RepoName {
    color: $accent;
    font-size: 14px;
    font-weight: 600;
}
QLabel#Chip {
    border: 1px solid $border;
    border-radius: $radius;
    padding: 1px 8px;
    color: $fg_muted;
    font-size: 11px;
    font-weight: 500;
}
QLabel#StatusChip {
    background: $bg;
    border: 1px solid $border;
    border-radius: $radius;
    padding: 3px 9px;
    color: $fg_muted;
    font-size: 11px;
}
QLabel#StatusChip:hover {
    background: $muted;
    border-color: $border_control;
    color: $fg;
}
QLabel#StatusChip:focus {
    border-color: $focus;
}
QPushButton#IconButton {
    background: $bg;
    border: 1px solid $border_control;
    border-radius: $radius;
    color: $fg_muted;
    font-size: 15px;
    padding: 0;
}
QPushButton#IconButton:hover {
    background: $btn_hover;
    border-color: $border_control;
    color: $fg;
}
QPushButton#Nav {
    background: transparent;
    border: none;
    border-bottom: 2px solid transparent;
    border-radius: 0;
    padding: 9px 12px;
    color: $fg_muted;
    font-size: 14px;
    font-weight: 500;
}
QPushButton#Nav:hover {
    color: $fg;
    background: $neutral;
}
QPushButton#Nav:checked {
    color: $fg;
    border-bottom: 2px solid $nav_active;
    font-weight: 600;
}
QFrame#Card {
    background: $bg;
    border: 1px solid $border;
    border-radius: $radius;
}
QFrame#CardHeader {
    background: $bg;
    border: none;
    border-bottom: 1px solid $border;
    border-top-left-radius: $radius;
    border-top-right-radius: $radius;
}
QFrame#CardFooter {
    background: $muted;
    border: none;
    border-top: 1px solid $border;
    border-bottom-left-radius: $radius;
    border-bottom-right-radius: $radius;
}
QFrame#Banner {
    background: $accent_muted;
    border: 1px solid $accent_border;
    border-radius: $radius;
}
QFrame#ToolbarDivider {
    background: $border;
    border: none;
    min-width: 1px;
    max-width: 1px;
    min-height: 20px;
    max-height: 20px;
}
QTextEdit#UrlInput {
    background: $bg;
    border: none;
    border-radius: $radius;
    padding: 12px;
    color: $fg;
    font-size: 14px;
    selection-background-color: $accent_muted;
    selection-color: $fg;
}
QTextEdit#UrlInput:focus {
    border: 1px solid $focus;
}
QPlainTextEdit {
    background: $bg;
    border: 1px solid $border_control;
    border-radius: $radius;
    color: $fg;
    selection-background-color: $accent_muted;
    selection-color: $fg;
}
QPlainTextEdit#NotePreview {
    border: none;
    background: transparent;
    color: $fg_muted;
    font-family: "Cascadia Mono", "Consolas", "Microsoft YaHei UI", monospace;
    font-size: 12px;
    padding: 0;
}
QPlainTextEdit#Log {
    border: none;
    background: $bg;
    color: $fg;
    font-family: "Cascadia Mono", "Consolas", "Microsoft YaHei UI", monospace;
    font-size: 12px;
    padding: 12px;
}
QLineEdit, QComboBox, QSpinBox {
    background: $bg;
    border: 1px solid $border_control;
    border-radius: $radius;
    padding: 4px 8px;
    color: $fg;
    min-height: 22px;
    selection-background-color: $accent_muted;
    selection-color: $fg;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {
    border: 1px solid $focus;
}
QComboBox::drop-down {
    border: none;
    width: 24px;
}
QComboBox::down-arrow {
    image: url("$chevron");
    width: 12px;
    height: 12px;
}
QComboBox QAbstractItemView {
    background: $bg;
    border: 1px solid $border;
    selection-background-color: $accent_muted;
    selection-color: $fg;
    outline: none;
}
QPushButton {
    background: $btn_bg;
    border: 1px solid $btn_border;
    border-radius: $radius;
    padding: 5px 12px;
    color: $fg;
    font-weight: 500;
}
QPushButton:hover { background: $btn_hover; }
QPushButton:pressed { background: $btn_active; }
QPushButton:focus { border-color: $focus; }
QPushButton#Chip:focus { border-color: $focus; }
QPushButton#EngineCard:focus { border-color: $focus; }
QPushButton:disabled {
    color: $fg_muted;
    background: $muted;
    border-color: $border_muted;
}
QPushButton#Primary {
    background: $primary;
    border: 1px solid $primary_border;
    color: $primary_fg;
    font-weight: 600;
    padding: 6px 16px;
}
QPushButton#Primary:hover { background: $primary_hover; }
QPushButton#Primary:pressed { background: $primary_active; }
QPushButton#Primary:disabled {
    background: $muted;
    color: $fg_muted;
    border-color: $border_muted;
}
QPushButton#Danger {
    color: $danger;
}
QPushButton#Danger:disabled {
    color: $fg_muted;
}
QPushButton#Chip {
    background: $btn_bg;
    border: 1px solid $btn_border;
    border-radius: $radius;
    padding: 4px 9px;
    color: $fg_muted;
    font-size: 12px;
    font-weight: 500;
}
QPushButton#Chip:hover { background: $btn_hover; }
QPushButton#Chip:checked {
    background: $accent_muted;
    border-color: $accent_border;
    color: $accent;
}
QPushButton#Chip:disabled {
    color: $fg_muted;
    background: $muted;
}
QPushButton#Link {
    background: transparent;
    border: none;
    color: $accent;
    padding: 2px 4px;
    min-height: 24px;
    text-align: left;
    font-weight: 500;
}
QPushButton#Link:hover { text-decoration: underline; }
QPushButton#BannerLink {
    background: transparent;
    border: none;
    color: $accent;
    padding: 0;
    text-align: left;
    font-weight: 500;
}
QPushButton#BannerLink:hover { text-decoration: underline; }
QPushButton#BannerClose {
    background: transparent;
    border: none;
    border-radius: $radius;
    color: $fg_muted;
    padding: 0;
}
QPushButton#BannerClose:hover {
    background: $neutral;
    color: $fg;
}
QPushButton#EngineCard {
    background: $bg;
    border: 1px solid $border_control;
    border-radius: $radius;
    padding: 0;
    text-align: left;
    color: $fg;
}
QPushButton#EngineCard:hover {
    background: $muted;
}
QPushButton#EngineCard:checked {
    border: 2px solid $accent;
    background: $accent_muted;
}
QLabel#EngineTitle {
    color: $fg;
    font-size: 14px;
    font-weight: 600;
}
QLabel#EngineDesc {
    color: $fg_muted;
    font-size: 12px;
}
QLabel#LiveDot {
    border-radius: 5px;
    min-width: 10px;
    max-width: 10px;
    min-height: 10px;
    max-height: 10px;
    background: $border;
}
QLabel#LiveDot[state="running"] { background: $accent; }
QLabel#LiveDot[state="done"] { background: $success; }
QLabel#LiveDot[state="error"] { background: $danger; }
QLabel#LiveMsg {
    font-size: 13px;
    font-weight: 600;
    color: $fg;
}
QLabel#Detail {
    color: $fg_muted;
    font-size: 12px;
}
QLabel#Detail[state="error"] { color: $danger; }
QLabel#Stage {
    color: $fg_muted;
    font-size: 12px;
    font-weight: 500;
}
QFrame#StageSep {
    background: $border_control;
    border: none;
    min-width: 1px;
    max-width: 1px;
    min-height: 12px;
    max-height: 12px;
}
QLabel#Stage[state="active"] {
    color: $accent;
    font-weight: 600;
}
QLabel#Stage[state="done"] {
    color: $success;
}
QLabel#Stage[state="error"] {
    color: $danger;
}
QProgressBar#ThinProgress {
    background: $neutral;
    border: none;
    border-radius: 2px;
    min-height: 4px;
    max-height: 4px;
}
QProgressBar#ThinProgress::chunk {
    background: $accent;
    border-radius: 2px;
}
QListWidget#HistoryList {
    background: transparent;
    border: none;
    outline: none;
}
QListWidget#HistoryList::item {
    padding: 0;
    border: none;
}
QListWidget#HistoryList::item:hover {
    background: transparent;
}
QListWidget#HistoryList::item:selected {
    background: transparent;
    color: $fg;
}
QTableView {
    background: $bg;
    border: none;
    gridline-color: $border_muted;
    alternate-background-color: $muted;
    selection-background-color: $accent_muted;
    selection-color: $fg;
    outline: none;
}
QHeaderView::section {
    background: $muted;
    border: none;
    border-bottom: 1px solid $border;
    padding: 6px 8px;
    color: $fg_muted;
    font-weight: 600;
}
QToolBar {
    background: transparent;
    border: none;
    spacing: 6px;
}
QStatusBar {
    background: $muted;
    border-top: 1px solid $border;
    color: $fg_muted;
}
QScrollBar:vertical {
    background: transparent;
    width: 8px;
    margin: 0;
}
QScrollBar::handle:vertical {
    background: $border;
    border-radius: 4px;
    min-height: 24px;
}
QScrollBar::handle:vertical:hover { background: $fg_muted; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar:horizontal {
    background: transparent;
    height: 8px;
}
QScrollBar::handle:horizontal {
    background: $border;
    border-radius: 4px;
    min-width: 24px;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QTabWidget::pane {
    border: 1px solid $border;
    border-radius: $radius;
    background: $bg;
}
QTabBar::tab {
    background: transparent;
    border: none;
    border-bottom: 2px solid transparent;
    padding: 7px 12px;
    color: $fg_muted;
}
QTabBar::tab:selected {
    color: $fg;
    border-bottom: 2px solid $nav_active;
    font-weight: 600;
}
QGroupBox {
    border: 1px solid $border;
    border-radius: $radius;
    margin-top: 10px;
    padding-top: 8px;
    font-weight: 600;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 4px;
    color: $fg_muted;
}
QMenu {
    background: $bg;
    border: 1px solid $border;
    border-radius: $radius;
    padding: 4px;
}
QMenu::item {
    padding: 5px 18px;
    border-radius: $radius;
}
QMenu::item:selected {
    background: $accent_muted;
    color: $fg;
}
QMessageBox, QDialog {
    background: $bg;
    color: $fg;
}
QCheckBox {
    spacing: 6px;
    min-height: 24px;
    color: $fg;
}
QLabel#CookieStatus {
    color: $fg_muted;
    font-size: 12px;
}
QLabel#CookieStatus[status="ok"] { color: $success; }
QLabel#CookieStatus[status="error"] { color: $danger; }
QLabel#Muted {
    color: $fg_muted;
    font-size: 12px;
}
QLabel#EmptyHint {
    color: $fg_muted;
    font-size: 12px;
    padding: 14px;
}
QSplitter::handle {
    background: transparent;
}
QSplitter::handle:horizontal {
    width: 10px;
}
QSplitter::handle:vertical {
    height: 10px;
}
QListWidget#SettingsNav {
    background: $bg;
    border: none;
    outline: none;
    padding: 6px;
}
QListWidget#SettingsNav::item {
    padding: 8px 10px;
    border-radius: $radius;
    color: $fg;
}
QListWidget#SettingsNav::item:hover {
    background: $neutral;
}
QListWidget#SettingsNav::item:selected {
    background: $accent_muted;
    color: $accent;
    font-weight: 600;
}
QLabel#GroupTitle {
    color: $fg;
    font-size: 18px;
    font-weight: 600;
}
QLabel#FieldLabel {
    color: $fg;
    font-size: 13px;
    font-weight: 600;
}
QLabel#FieldCaption {
    color: $fg_muted;
    font-size: 12px;
}
QScrollArea#SettingsScroll {
    background: $bg;
    border: none;
}
QScrollArea#SettingsScroll > QWidget > QWidget {
    background: $bg;
}
QStackedWidget#SettingsStack {
    background: $bg;
}
QLabel#PageTitle {
    color: $fg;
    font-size: 20px;
    font-weight: 600;
}
QLabel#Counter {
    background: $neutral;
    color: $fg;
    border-radius: 9px;
    padding: 1px 7px;
    font-size: 11px;
    font-weight: 600;
}
QLabel#SectionTitle {
    color: $fg;
    font-size: 13px;
    font-weight: 600;
}
"""
)


def build_qss(dark: bool = False) -> str:
    tokens = dict(DARK if dark else LIGHT)
    chevron = "chevron-down-dark.svg" if dark else "chevron-down-light.svg"
    tokens["chevron"] = (ASSETS / chevron).as_posix()
    return _QSS.substitute(tokens)


def apply_theme(app, dark: bool = False) -> None:
    app.setStyleSheet(build_qss(dark))
