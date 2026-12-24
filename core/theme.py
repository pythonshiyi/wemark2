"""界面主题与设计系统（亮色 / 暗色）。

所有界面样式集中在这里维护：配色 token、Qt 调色板与全局 QSS。
业务组件只设置 objectName / 动态属性 role，不再内联写死颜色，
从而保证切换主题后所有面板、对话框与编辑器同步换肤。
"""
from pathlib import Path
from string import Template

# 亮色：纸张感中性画布 + 墨色文字 + 微信绿主操作 + 靛蓝辅助色
LIGHT = {
    "bg": "#eef1f5",
    "surface": "#ffffff",
    "surface_alt": "#f6f8fb",
    "surface_hover": "#edf1f6",
    "surface_pressed": "#e4eaf2",
    "border": "#e2e7ee",
    "border_strong": "#c7d0dc",
    "text": "#182130",
    "text_muted": "#5f6b7c",
    "text_faint": "#919bab",
    "accent": "#2563eb",
    "accent_hover": "#1d4ed8",
    "accent_soft": "#eaf1ff",
    "accent_text": "#1d4ed8",
    "on_accent": "#ffffff",
    "success": "#07a85a",
    "success_hover": "#068f4c",
    "success_soft": "#e6f7ee",
    "warning": "#c77a12",
    "warning_soft": "#fff5e6",
    "danger": "#dc3d43",
    "danger_soft": "#fdeeee",
    "purple": "#6d5ce7",
    "purple_soft": "#f0edff",
    "selection": "#cfe0ff",
    "code_bg": "#f1f4f8",
    "editor_bg": "#ffffff",
    "bubble_user_bg": "#e8f0ff",
    "bubble_user_fg": "#1e3a8a",
    "bubble_ai_bg": "#ffffff",
    "bubble_ai_fg": "#182130",
    "bubble_border": "#e2e7ee",
    "brand_soft": "#e7f8ef",
}

# 暗色：深松石蓝黑，层次通过表面明度而非重边框区分
DARK = {
    "bg": "#11141b",
    "surface": "#181c25",
    "surface_alt": "#1e232e",
    "surface_hover": "#262d3b",
    "surface_pressed": "#2c3445",
    "border": "#293140",
    "border_strong": "#3e495c",
    "text": "#e5eaf3",
    "text_muted": "#9aa6b9",
    "text_faint": "#6b778b",
    "accent": "#7aa2ff",
    "accent_hover": "#9bb8ff",
    "accent_soft": "#1d2b4a",
    "accent_text": "#9bb8ff",
    "on_accent": "#0b1020",
    "success": "#2dd47f",
    "success_hover": "#48e08f",
    "success_soft": "#143326",
    "warning": "#f0b05a",
    "warning_soft": "#3a2b18",
    "danger": "#ff7d8a",
    "danger_soft": "#3a2028",
    "purple": "#b49bff",
    "purple_soft": "#292147",
    "selection": "#2f4266",
    "code_bg": "#202634",
    "editor_bg": "#151922",
    "bubble_user_bg": "#22365d",
    "bubble_user_fg": "#e3ecff",
    "bubble_ai_bg": "#1f2532",
    "bubble_ai_fg": "#e5eaf3",
    "bubble_border": "#2e3749",
    "brand_soft": "#133326",
}

PALETTES = {"light": LIGHT, "dark": DARK}


def colors(theme: str = "light") -> dict:
    """返回指定主题的配色 token 字典。"""
    return PALETTES.get(theme, LIGHT)


def is_dark(theme: str = None) -> bool:
    if theme is None:
        try:
            from core.config import config_manager
            theme = config_manager.get("theme", "light")
        except Exception:
            theme = "light"
    return theme == "dark"


def _icon(name: str) -> str:
    return (Path(__file__).resolve().parent.parent / "assets" / "icons" / name).as_posix()


_QSS_TEMPLATE = Template("""
* { outline: none; }
QMainWindow, QDialog { background-color: $bg; }
QWidget { color: $text; }
QMenuBar, QToolBar, QStatusBar, QDockWidget, QLabel, QPushButton, QLineEdit,
QComboBox, QSpinBox, QDoubleSpinBox, QCheckBox, QTabBar, QTreeWidget,
QListWidget, QGroupBox, QToolTip {
    font-family: "Segoe UI", "Microsoft YaHei UI", "PingFang SC", "Noto Sans CJK SC", sans-serif;
}
QToolTip { background-color: $surface; color: $text; border: 1px solid $border_strong; border-radius: 6px; padding: 5px 8px; font-size: 12px; }

/* ══════════ 菜单栏 / 菜单 ══════════ */
QMenuBar { background-color: $surface; color: $text_muted; border-bottom: 1px solid $border; padding: 2px 8px; font-size: 12px; }
QMenuBar::item { background: transparent; padding: 5px 10px; border-radius: 6px; }
QMenuBar::item:selected { background-color: $accent_soft; color: $accent_text; }
QMenu { background-color: $surface; color: $text; border: 1px solid $border_strong; border-radius: 8px; padding: 6px; }
QMenu::item { padding: 7px 26px 7px 12px; border-radius: 6px; font-size: 12px; }
QMenu::item:selected { background-color: $accent_soft; color: $accent_text; }
QMenu::item:disabled { color: $text_faint; }
QMenu::separator { height: 1px; background: $border; margin: 5px 8px; }

/* ══════════ 顶部工具栏 ══════════ */
QToolBar#AppToolBar { background-color: $surface; border: none; border-bottom: 1px solid $border; padding: 0; spacing: 0; }
QWidget#TopBar { background-color: $surface; }
QToolBar#AppToolBar::separator { width: 1px; background: $border; margin: 6px 8px; }
QLabel[role="brandBadge"] {
    background-color: $success; color: #ffffff; border-radius: 8px;
    font-size: 14px; font-weight: 800; padding: 0;
}
QLabel[role="brandTitle"] { color: $text; font-size: 14px; font-weight: 700; }
QLabel[role="brandSub"] { color: $text_faint; font-size: 10px; }
QLabel[role="sectionLabel"] { color: $text_faint; font-size: 10px; font-weight: 700; padding: 0 4px 0 2px; }
QFrame[role="toolbarDivider"] { background-color: $border; max-width: 1px; min-width: 1px; margin: 4px 6px; }
QLabel#ShortcutHint { color: $text_faint; font-size: 10px; padding: 3px 8px; background-color: $surface_alt; border: 1px solid $border; border-radius: 8px; }

/* ══════════ 状态栏 / 停靠面板 ══════════ */
QStatusBar { background-color: $surface; color: $text_muted; border-top: 1px solid $border; min-height: 28px; font-size: 11px; }
QStatusBar::item { border: none; }
QDockWidget { color: $text; font-size: 12px; }
QDockWidget::title {
    background-color: $surface; color: $text_muted; padding: 8px 12px;
    border-bottom: 1px solid $border; text-align: left; font-weight: 600; font-size: 11px;
}
QDockWidget::close-button, QDockWidget::float-button {
    background: transparent; border: none; border-radius: 5px; padding: 2px;
}
QDockWidget::close-button:hover, QDockWidget::float-button:hover { background-color: $surface_hover; }

/* ══════════ 文档标签页 ══════════ */
QTabBar#DocTabBar { background-color: $surface_alt; border-bottom: 1px solid $border; }
QTabBar#DocTabBar::tab {
    background-color: transparent; color: $text_muted; padding: 9px 18px 8px 18px;
    border: none; border-right: 1px solid $border; border-bottom: 2px solid transparent;
    min-height: 20px; font-size: 12px;
}
QTabBar#DocTabBar::tab:selected { background-color: $editor_bg; color: $text; border-bottom: 2px solid $accent; font-weight: 600; }
QTabBar#DocTabBar::tab:hover:!selected { background-color: $surface_hover; color: $text; }
QTabBar#DocTabBar::close-button { image: url("$icon_close"); width: 14px; height: 14px; margin: 4px 2px 4px 6px; border-radius: 4px; }
QTabBar#DocTabBar::close-button:hover { background-color: $surface_hover; }

/* ══════════ 通用标签页 / 表单 ══════════ */
QTabWidget::pane { border: none; background-color: transparent; top: 0; }
QTabWidget QTabBar { background: transparent; }
QTabWidget QTabBar::tab {
    background-color: transparent; color: $text_muted; padding: 8px 16px;
    border: none; border-bottom: 2px solid transparent; font-size: 12px; font-weight: 500;
}
QTabWidget QTabBar::tab:selected { color: $accent_text; border-bottom: 2px solid $accent; font-weight: 600; }
QTabWidget QTabBar::tab:hover:!selected { color: $text; background-color: $surface_hover; border-top-left-radius: 6px; border-top-right-radius: 6px; }
QDialog QTabWidget QTabBar::tab { padding: 9px 18px; }

/* ══════════ 文本与标签 ══════════ */
QLabel { background: transparent; }
QLabel[role="muted"] { color: $text_muted; font-size: 12px; }
QLabel[role="hint"] { color: $text_faint; font-size: 11px; }
QLabel[role="warning"] { color: $warning; font-size: 11px; }
QLabel[role="dialogTitle"] { color: $text; font-size: 17px; font-weight: 700; }
QLabel[role="dialogDesc"] { color: $text_muted; font-size: 12px; }
QLabel[role="welcomeTitle"] { color: $text; font-size: 18px; font-weight: 700; }
QLabel[role="welcomeDesc"] { color: $text_muted; font-size: 12px; }
QLabel[role="welcomeIcon"] {
    background-color: $brand_soft; color: $success; border-radius: 22px;
    font-size: 22px; font-weight: 700; padding: 0;
}
QLabel[role="timestamp"] { color: $text_faint; font-size: 10px; padding: 0 4px; }
QLabel[role="usage"] { color: $text_faint; font-size: 10px; padding: 2px 4px; }
QLabel#WordCountLabel { color: $text_muted; font-size: 11px; padding: 0 10px; }
QLabel#WordCountLabel[tone="warn"] { color: $warning; }
QLabel#WordCountLabel[tone="danger"] { color: $danger; }
QLabel#CursorLabel { color: $text_faint; font-size: 11px; padding: 0 10px; border-left: 1px solid $border; }
QLabel#StatusBadge {
    color: $purple; font-size: 10px; font-weight: 600; padding: 2px 9px;
    background-color: $purple_soft; border-radius: 9px; margin: 2px 4px;
}
QLabel#AutoSaveLabel { color: $success; font-size: 11px; padding: 0 10px; }
QLabel#DocModeLabel {
    color: $text_muted; font-size: 10px; font-weight: 600; padding: 2px 8px;
    background-color: $surface_alt; border: 1px solid $border; border-radius: 6px; margin-left: 8px;
}

/* ══════════ 输入控件 ══════════ */
QLineEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTextEdit#AiInput, QTextEdit#PromptGreeting {
    background-color: $surface; color: $text; border: 1px solid $border_strong;
    border-radius: 7px; padding: 6px 10px; min-height: 20px; font-size: 12px;
    selection-background-color: $accent; selection-color: $on_accent;
}
QLineEdit:hover, QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover { border-color: $text_faint; }
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus,
QTextEdit#AiInput:focus, QTextEdit#PromptGreeting:focus {
    border: 1px solid $accent; background-color: $surface;
}
QLineEdit:disabled, QPlainTextEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {
    color: $text_faint; background-color: $surface_alt; border-color: $border;
}
QLineEdit:read-only { background-color: $surface_alt; color: $text_muted; }
QComboBox { padding-right: 28px; combobox-popup: 0; }
QComboBox::drop-down { border: none; width: 26px; subcontrol-origin: padding; subcontrol-position: center right; }
QComboBox::down-arrow { image: url("$icon_chevron_down"); width: 12px; height: 12px; }
QComboBox QAbstractItemView {
    background-color: $surface; color: $text; border: 1px solid $border_strong;
    border-radius: 6px; padding: 4px; outline: 0;
    selection-background-color: $accent_soft; selection-color: $accent_text;
}
QSpinBox::up-button, QDoubleSpinBox::up-button {
    subcontrol-origin: border; subcontrol-position: top right; width: 20px;
    border: none; border-left: 1px solid $border; border-top-right-radius: 6px; background: $surface_alt;
}
QSpinBox::down-button, QDoubleSpinBox::down-button {
    subcontrol-origin: border; subcontrol-position: bottom right; width: 20px;
    border: none; border-left: 1px solid $border; border-bottom-right-radius: 6px; background: $surface_alt;
}
QSpinBox::up-button:hover, QSpinBox::down-button:hover,
QDoubleSpinBox::up-button:hover, QDoubleSpinBox::down-button:hover { background: $surface_hover; }
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow { image: url("$icon_chevron_up"); width: 9px; height: 9px; }
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow { image: url("$icon_chevron_down"); width: 9px; height: 9px; }
QPlainTextEdit#CssEditor, QPlainTextEdit#PromptContent {
    background-color: $surface_alt; font-family: Consolas, "Cascadia Mono", "JetBrains Mono", monospace;
    font-size: 12px; border-radius: 8px; padding: 8px;
}
QTextEdit#Editor {
    background-color: $editor_bg; color: $text; border: none;
    selection-background-color: $selection; selection-color: $text;
    padding: 6px 0;
}

/* ══════════ 按钮 ══════════ */
QPushButton {
    background-color: $surface; color: $text; border: 1px solid $border_strong;
    border-radius: 7px; padding: 6px 14px; min-height: 18px; font-size: 12px;
}
QPushButton:hover { background-color: $surface_hover; border-color: $text_faint; }
QPushButton:pressed { background-color: $surface_pressed; }
QPushButton:disabled { color: $text_faint; background-color: $surface_alt; border-color: $border; }
QPushButton[role="primary"] {
    background-color: $success; color: #ffffff; border: 1px solid transparent;
    font-weight: 700; padding: 7px 18px;
}
QPushButton[role="primary"]:hover { background-color: $success_hover; }
QPushButton[role="primary"]:pressed { background-color: $success_hover; }
QPushButton[role="accent"] { background-color: $accent; color: $on_accent; border: 1px solid transparent; font-weight: 600; }
QPushButton[role="accent"]:hover { background-color: $accent_hover; }
QPushButton[role="outline"] { background-color: $surface; color: $text; border: 1px solid $border_strong; }
QPushButton[role="outline"]:hover { background-color: $surface_hover; border-color: $accent; color: $accent_text; }
QPushButton[role="outline"]:checked { background-color: $accent_soft; border-color: $accent; color: $accent_text; }
QPushButton[role="ghost"] { background-color: transparent; color: $text_muted; border: 1px solid transparent; padding: 5px 9px; }
QPushButton[role="ghost"]:hover { background-color: $surface_hover; color: $text; }
QPushButton[role="ghost"]:checked { background-color: $accent_soft; color: $accent_text; }
QPushButton[role="danger"] { background-color: transparent; color: $danger; border: 1px solid $danger; }
QPushButton[role="danger"]:hover { background-color: $danger_soft; }
QPushButton[role="tool"] {
    background-color: transparent; color: $text_muted; border: 1px solid transparent;
    border-radius: 6px; padding: 0 8px; font-size: 12px; min-width: 22px; min-height: 26px;
}
QPushButton[role="tool"]:hover { background-color: $surface_hover; color: $text; border-color: $border; }
QPushButton[role="tool"]:pressed { background-color: $accent_soft; color: $accent_text; border-color: $accent; }
QPushButton[role="ai"] {
    background-color: $purple_soft; color: $purple; border: 1px solid transparent;
    border-radius: 6px; padding: 0 8px; font-size: 12px; min-width: 24px; min-height: 26px;
}
QPushButton[role="ai"]:hover { border-color: $purple; }
QPushButton[role="chip"] {
    background-color: $surface; color: $text; border: 1px solid $border;
    border-radius: 15px; padding: 7px 15px; font-size: 12px;
}
QPushButton[role="chip"]:hover { background-color: $accent_soft; border-color: $accent; color: $accent_text; }
QPushButton[role="option"] {
    background-color: $surface; color: $text; border: 1px solid $border;
    border-radius: 10px; padding: 13px 16px; font-size: 13px; text-align: left;
}
QPushButton[role="option"]:hover { background-color: $accent_soft; border-color: $accent; color: $accent_text; }
QPushButton[role="action"] {
    background-color: transparent; color: $text_muted; border: 1px solid $border;
    border-radius: 6px; padding: 3px 10px; font-size: 11px;
}
QPushButton[role="action"]:hover { background-color: $surface_hover; color: $text; border-color: $border_strong; }
QPushButton[role="link"] { background: transparent; border: none; color: $danger; padding: 4px 8px; font-size: 11px; }
QPushButton[role="link"]:hover { text-decoration: underline; }
QPushButton#BubbleDeleteBtn {
    background: transparent; border: none; color: $text_faint; font-size: 14px; font-weight: 600; padding: 0;
    border-radius: 9px;
}
QPushButton#BubbleDeleteBtn:hover { color: $danger; background-color: $danger_soft; }
QPushButton[role="reasoningToggle"] {
    background: transparent; border: none; color: $purple; font-size: 11px;
    padding: 2px 8px; text-align: left;
}
QPushButton[role="reasoningToggle"]:hover { text-decoration: underline; }

/* ══════════ 复选框 / 分组框 / 进度条 ══════════ */
QCheckBox { color: $text; spacing: 8px; font-size: 12px; }
QCheckBox::indicator {
    width: 16px; height: 16px; border: 1px solid $border_strong;
    border-radius: 4px; background-color: $surface;
}
QCheckBox::indicator:hover { border-color: $accent; }
QCheckBox::indicator:checked { background-color: $accent; border-color: $accent; image: url("$icon_check"); }
QCheckBox::indicator:disabled { background-color: $surface_alt; border-color: $border; }
QGroupBox {
    color: $text; background-color: $surface; border: 1px solid $border;
    border-radius: 10px; margin-top: 12px; padding: 14px 14px 10px 14px; font-weight: 600;
}
QGroupBox::title {
    subcontrol-origin: margin; subcontrol-position: top left; left: 12px;
    padding: 0 6px; background-color: $surface; color: $text_muted; font-size: 11px;
}
QGroupBox QLabel { font-weight: 400; color: $text_muted; }
QGroupBox QLabel[role="warning"] { color: $warning; }
QGroupBox QLabel[role="hint"] { color: $text_faint; }
QGroupBox QCheckBox { color: $text; }
QScrollArea#SettingsScroll, QScrollArea#SettingsScroll > QWidget > QWidget { background: transparent; border: none; }
QProgressBar {
    background-color: $surface_hover; border: none; border-radius: 4px;
    text-align: center; font-size: 10px; color: $text_muted; min-height: 8px; max-height: 8px;
}
QProgressBar::chunk { background-color: $success; border-radius: 4px; }

/* ══════════ 滚动条 / 分割条 ══════════ */
QScrollArea { border: none; background: transparent; }
QScrollBar:vertical { background: transparent; width: 11px; margin: 2px; }
QScrollBar::handle:vertical { background: $border_strong; border-radius: 4px; min-height: 28px; margin: 0 2px; }
QScrollBar::handle:vertical:hover { background: $text_faint; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QScrollBar:horizontal { background: transparent; height: 11px; margin: 2px; }
QScrollBar::handle:horizontal { background: $border_strong; border-radius: 4px; min-width: 28px; margin: 2px 0; }
QScrollBar::handle:horizontal:hover { background: $text_faint; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: transparent; }
QSplitter::handle { background: $border; }
QSplitter::handle:horizontal { width: 1px; }

/* ══════════ 预览面板 ══════════ */
QWidget#PreviewContainer { background-color: $bg; }
QWebEngineView { background-color: $surface; border: 1px solid $border; border-radius: 8px; }

/* ══════════ AI 面板 ══════════ */
QWidget#MessageContainer { background-color: $surface; }
QFrame#AiToolbar { background-color: $surface; border-bottom: 1px solid $border; }
QFrame#InputBar { background-color: $surface; border-top: 1px solid $border; }
QFrame#WelcomePanel { background-color: transparent; }
QLineEdit#HistorySearch {
    border: 1px solid $border; border-radius: 7px; padding: 7px 10px;
    font-size: 12px; background-color: $surface_alt; margin: 6px 8px 2px 8px;
}
QListWidget#HistoryList { border: none; background-color: $surface; color: $text; padding: 6px; }
QListWidget#HistoryList::item { padding: 10px 11px; border-bottom: 1px solid $border; border-radius: 7px; }
QListWidget#HistoryList::item:hover { background-color: $surface_hover; }
QListWidget#HistoryList::item:selected { background-color: $accent_soft; color: $accent_text; }
QListWidget#PromptList { border: 1px solid $border; border-radius: 9px; background-color: $surface_alt; color: $text; font-size: 12px; padding: 4px; }
QListWidget#VersionList { border: 1px solid $border; border-radius: 9px; background-color: $surface_alt; color: $text; font-size: 12px; padding: 4px; }
QListWidget#VersionList::item { padding: 8px 10px; border-radius: 6px; margin: 1px 0; }
QListWidget#VersionList::item:hover { background-color: $surface_hover; }
QListWidget#VersionList::item:selected { background-color: $accent_soft; color: $accent_text; }
QListWidget#PromptList::item { padding: 8px 10px; border-radius: 6px; margin: 1px 0; }
QListWidget#PromptList::item:hover { background-color: $surface_hover; }
QListWidget#PromptList::item:selected { background-color: $accent_soft; color: $accent_text; }
QGroupBox#CharGroup { border: 1px dashed $purple; background-color: transparent; }
QGroupBox#CharGroup::title { color: $purple; background-color: $bg; }
QFrame#AttachBar, QWidget#AttachBar { background-color: transparent; }
QFrame#AttachmentChip {
    background-color: $surface_alt; border: 1px solid $border; border-radius: 8px;
}
QFrame#AttachmentChip QLabel { color: $text_muted; font-size: 10px; background: transparent; padding: 0; }
QFrame#ContextBar { background-color: $surface_alt; border-top: 1px solid $border; }
QFrame#ContextBar QLabel[role="hint"] { font-size: 10px; }
QComboBox#ContextScopeCombo {
    min-height: 16px; padding: 2px 22px 2px 7px; font-size: 11px; border-radius: 6px;
}
QComboBox#ContextScopeCombo::drop-down { width: 20px; }
QLabel#ContextLabel { color: $text_muted; font-size: 10px; padding: 0 2px; background: transparent; border: none; }
QLabel#AiStateLabel { color: $accent_text; font-size: 10px; padding: 0 4px; }
QLabel#AiStateLabel[state="error"] { color: $danger; }
QLabel#AiStateLabel[state="stopped"] { color: $text_faint; }
QLabel#TokenSummaryLabel {
    color: $text_faint; font-size: 10px; padding: 3px 12px;
    background-color: $surface_alt; border-top: 1px solid $border;
}
QLabel[role="bubbleUser"] {
    background-color: $bubble_user_bg; color: $bubble_user_fg; border: 1px solid transparent;
    border-radius: 14px; border-bottom-right-radius: 4px; padding: 10px 14px; font-size: 13px;
}
QLabel[role="bubbleAssistant"] {
    background-color: $bubble_ai_bg; color: $bubble_ai_fg; border: 1px solid $bubble_border;
    border-radius: 14px; border-bottom-left-radius: 4px; padding: 10px 14px; font-size: 13px;
}
QLabel[role="reasoningText"] {
    background-color: $purple_soft; color: $purple; border-radius: 7px;
    padding: 8px 12px; border-left: 3px solid $purple; margin: 2px 0; font-size: 12px;
}

/* ══════════ 大纲 ══════════ */
QTreeWidget#OutlineTree { border: none; background: transparent; font-size: 12px; color: $text; padding: 4px 2px; }
QTreeWidget#OutlineTree::item { padding: 6px 7px; border-radius: 6px; }
QTreeWidget#OutlineTree::item:hover { background-color: $surface_hover; color: $text; }
QTreeWidget#OutlineTree::item:selected { background-color: $accent_soft; color: $accent_text; }

/* ══════════ 查找 / 其他对话框 ══════════ */
QDialog#FindDialog, QDialog#ExportDialog { background-color: $bg; }
""")

_ICON_TOKENS = {
    "icon_close": "close.svg",
    "icon_check": "check.svg",
    "icon_chevron_down": "chevron-down.svg",
    "icon_chevron_up": "chevron-up.svg",
}


def get_stylesheet(theme: str = "light") -> str:
    values = dict(colors(theme))
    for key, filename in _ICON_TOKENS.items():
        values[key] = _icon(filename)
    return _QSS_TEMPLATE.substitute(values)


def build_palette(theme: str = "light"):
    """构建与主题匹配的 QPalette，保证未显式设样式的原生控件也协调。"""
    from PySide6.QtGui import QColor, QPalette
    c = colors(theme)
    p = QPalette()
    p.setColor(QPalette.Window, QColor(c["bg"]))
    p.setColor(QPalette.WindowText, QColor(c["text"]))
    p.setColor(QPalette.Base, QColor(c["surface"]))
    p.setColor(QPalette.AlternateBase, QColor(c["surface_alt"]))
    p.setColor(QPalette.Text, QColor(c["text"]))
    p.setColor(QPalette.Button, QColor(c["surface"]))
    p.setColor(QPalette.ButtonText, QColor(c["text"]))
    p.setColor(QPalette.Highlight, QColor(c["accent"]))
    p.setColor(QPalette.HighlightedText, QColor(c["on_accent"]))
    p.setColor(QPalette.ToolTipBase, QColor(c["surface"]))
    p.setColor(QPalette.ToolTipText, QColor(c["text"]))
    p.setColor(QPalette.PlaceholderText, QColor(c["text_faint"]))
    p.setColor(QPalette.Disabled, QPalette.Text, QColor(c["text_faint"]))
    p.setColor(QPalette.Disabled, QPalette.ButtonText, QColor(c["text_faint"]))
    p.setColor(QPalette.Disabled, QPalette.WindowText, QColor(c["text_faint"]))
    return p


# 向后兼容：外部模块可继续直接使用 DARK_STYLE / LIGHT_STYLE
DARK_STYLE = get_stylesheet("dark")
LIGHT_STYLE = get_stylesheet("light")
