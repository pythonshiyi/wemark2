"""界面主题与设计系统（亮色 / 暗色）。

所有界面样式集中在这里维护：配色 token、Qt 调色板与全局 QSS。
业务组件只设置 objectName / 动态属性 role，不再内联写死颜色，
从而保证切换主题后所有面板、对话框与编辑器同步换肤。
"""
from string import Template

LIGHT = {
    "bg": "#f4f6f8",
    "surface": "#ffffff",
    "surface_alt": "#f7f8fa",
    "surface_hover": "#eef1f4",
    "border": "#e3e7ec",
    "border_strong": "#cdd5df",
    "text": "#1f2937",
    "text_muted": "#64748b",
    "text_faint": "#94a3b8",
    "accent": "#2563eb",
    "accent_hover": "#1d4ed8",
    "accent_soft": "#e8f0fe",
    "accent_text": "#1d4ed8",
    "on_accent": "#ffffff",
    "success": "#07c160",
    "success_hover": "#06ad56",
    "success_soft": "#e7f8ef",
    "warning": "#d97706",
    "warning_soft": "#fff7ed",
    "danger": "#dc2626",
    "danger_soft": "#fef2f2",
    "purple": "#7c3aed",
    "purple_soft": "#f3e8ff",
    "selection": "#cfe0ff",
    "code_bg": "#f1f3f5",
    "editor_bg": "#ffffff",
    "bubble_user_bg": "#dbeafe",
    "bubble_user_fg": "#1e40af",
    "bubble_ai_bg": "#ffffff",
    "bubble_ai_fg": "#1f2937",
    "bubble_border": "#e3e7ec",
}

DARK = {
    "bg": "#181825",
    "surface": "#1e1e2e",
    "surface_alt": "#232333",
    "surface_hover": "#2b2b3d",
    "border": "#313244",
    "border_strong": "#45475a",
    "text": "#cdd6f4",
    "text_muted": "#a6adc8",
    "text_faint": "#7f849c",
    "accent": "#89b4fa",
    "accent_hover": "#b4befe",
    "accent_soft": "#2a3854",
    "accent_text": "#b4befe",
    "on_accent": "#11111b",
    "success": "#07c160",
    "success_hover": "#29d17b",
    "success_soft": "#123828",
    "warning": "#fab387",
    "warning_soft": "#3a2a1e",
    "danger": "#f38ba8",
    "danger_soft": "#3a1f2a",
    "purple": "#cba6f7",
    "purple_soft": "#2f2447",
    "selection": "#3b4a6b",
    "code_bg": "#2d333b",
    "editor_bg": "#1e1e2e",
    "bubble_user_bg": "#263b5e",
    "bubble_user_fg": "#dbeafe",
    "bubble_ai_bg": "#262637",
    "bubble_ai_fg": "#cdd6f4",
    "bubble_border": "#313244",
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


_QSS_TEMPLATE = Template("""
* { outline: none; }
QMainWindow, QDialog { background-color: $bg; }
QWidget { color: $text; }
QToolTip { background-color: $surface; color: $text; border: 1px solid $border_strong; padding: 4px 6px; }

/* ── 菜单栏 / 菜单 ── */
QMenuBar { background-color: $surface; color: $text; border-bottom: 1px solid $border; padding: 2px 6px; }
QMenuBar::item { background: transparent; padding: 5px 10px; border-radius: 5px; }
QMenuBar::item:selected { background-color: $accent_soft; color: $accent_text; }
QMenu { background-color: $surface; color: $text; border: 1px solid $border; padding: 6px; }
QMenu::item { padding: 6px 24px 6px 12px; border-radius: 5px; }
QMenu::item:selected { background-color: $accent_soft; color: $accent_text; }
QMenu::item:disabled { color: $text_faint; }
QMenu::separator { height: 1px; background: $border; margin: 5px 8px; }

/* ── 工具栏 / 状态栏 / 停靠面板 ── */
QToolBar#AppToolBar { background-color: $surface; border: none; border-bottom: 1px solid $border; padding: 5px 10px; spacing: 4px; }
QToolBar#AppToolBar::separator { width: 1px; background: $border; margin: 5px 8px; }
QStatusBar { background-color: $surface; color: $text_muted; border-top: 1px solid $border; min-height: 26px; }
QStatusBar::item { border: none; }
QDockWidget { color: $text_muted; font-size: 12px; }
QDockWidget::title { background-color: $surface; padding: 7px 10px; border-bottom: 1px solid $border; text-align: left; font-weight: 600; }

/* ── 标签页 ── */
QTabBar#DocTabBar { background-color: $surface_alt; }
QTabBar#DocTabBar::tab { background-color: $surface_alt; color: $text_muted; padding: 7px 16px; border: none; border-right: 1px solid $border; min-height: 22px; }
QTabBar#DocTabBar::tab:selected { background-color: $bg; color: $accent_text; border-bottom: 2px solid $accent; font-weight: 600; }
QTabBar#DocTabBar::tab:hover:!selected { background-color: $surface_hover; color: $text; }
QTabBar#DocTabBar::close-button { width: 14px; height: 14px; margin: 4px; }
QTabWidget::pane { border: 1px solid $border; border-radius: 8px; background-color: $surface; top: -1px; }
QTabWidget QTabBar::tab { background-color: transparent; color: $text_muted; padding: 8px 16px; border: none; border-bottom: 2px solid transparent; }
QTabWidget QTabBar::tab:selected { color: $accent_text; border-bottom: 2px solid $accent; font-weight: 600; }
QTabWidget QTabBar::tab:hover:!selected { color: $text; }

/* ── 文本与标签 ── */
QLabel { background: transparent; }
QLabel[role="muted"] { color: $text_muted; font-size: 12px; }
QLabel[role="hint"] { color: $text_faint; font-size: 11px; }
QLabel[role="warning"] { color: $warning; font-size: 11px; }
QLabel[role="dialogTitle"] { color: $text; font-size: 14px; font-weight: 600; }
QLabel[role="welcomeTitle"] { color: $text; font-size: 16px; font-weight: 600; }
QLabel[role="welcomeDesc"] { color: $text_muted; font-size: 12px; }
QLabel[role="timestamp"] { color: $text_faint; font-size: 10px; padding: 0 4px; }
QLabel[role="usage"] { color: $text_faint; font-size: 10px; padding: 2px 4px; }
QLabel#WordCountLabel { color: $text_muted; font-size: 11px; padding: 0 8px; }
QLabel#WordCountLabel[tone="warn"] { color: $warning; }
QLabel#WordCountLabel[tone="danger"] { color: $danger; }
QLabel#CursorLabel { color: $text_faint; font-size: 11px; padding: 0 8px; }
QLabel#StatusBadge { color: $purple; font-size: 10px; font-weight: 600; padding: 2px 8px; background-color: $purple_soft; border-radius: 8px; margin: 2px 4px; }
QLabel#AutoSaveLabel { color: $success; font-size: 10px; padding: 0 8px; }

/* ── 输入控件 ── */
QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background-color: $surface_alt; color: $text; border: 1px solid $border;
    border-radius: 6px; padding: 5px 8px;
    selection-background-color: $accent; selection-color: $on_accent;
}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {
    border: 1px solid $accent; background-color: $surface;
}
QLineEdit:disabled, QPlainTextEdit:disabled, QTextEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {
    color: $text_faint; background-color: $surface_alt;
}
QComboBox { padding-right: 24px; }
QComboBox::drop-down { border: none; width: 22px; }
QComboBox QAbstractItemView { background-color: $surface; color: $text; border: 1px solid $border; selection-background-color: $accent_soft; selection-color: $accent_text; outline: 0; }
QPlainTextEdit#CssEditor, QPlainTextEdit#PromptContent { background-color: $surface_alt; font-family: Consolas, "Cascadia Mono", monospace; }
QTextEdit#Editor { background-color: $editor_bg; color: $text; border: none; selection-background-color: $selection; selection-color: $text; }

/* ── 按钮 ── */
QPushButton { background-color: $surface; color: $text; border: 1px solid $border; border-radius: 6px; padding: 5px 12px; }
QPushButton:hover { background-color: $surface_hover; border-color: $border_strong; }
QPushButton:pressed { background-color: $accent_soft; }
QPushButton:disabled { color: $text_faint; }
QPushButton[role="primary"] { background-color: $success; color: #ffffff; border: 1px solid transparent; font-weight: 600; padding: 6px 14px; }
QPushButton[role="primary"]:hover { background-color: $success_hover; }
QPushButton[role="accent"] { background-color: $accent; color: $on_accent; border: 1px solid transparent; font-weight: 600; }
QPushButton[role="accent"]:hover { background-color: $accent_hover; }
QPushButton[role="outline"] { background-color: transparent; color: $text; border: 1px solid $border_strong; }
QPushButton[role="outline"]:hover { background-color: $surface_hover; border-color: $accent; color: $accent_text; }
QPushButton[role="outline"]:checked { background-color: $accent_soft; border-color: $accent; color: $accent_text; }
QPushButton[role="ghost"] { background-color: transparent; color: $text_muted; border: 1px solid transparent; padding: 4px 8px; }
QPushButton[role="ghost"]:hover { background-color: $surface_hover; color: $text; }
QPushButton[role="ghost"]:checked { background-color: $accent_soft; color: $accent_text; }
QPushButton[role="danger"] { background-color: transparent; color: $danger; border: 1px solid $danger; }
QPushButton[role="danger"]:hover { background-color: $danger_soft; }
QPushButton[role="tool"] { background-color: transparent; color: $text_muted; border: 1px solid $border; border-radius: 5px; padding: 3px 8px; font-size: 12px; min-width: 24px; }
QPushButton[role="tool"]:hover { background-color: $surface_hover; color: $text; border-color: $border_strong; }
QPushButton[role="tool"]:pressed { background-color: $accent_soft; color: $accent_text; border-color: $accent; }
QPushButton[role="ai"] { background-color: $purple_soft; color: $purple; border: 1px solid transparent; border-radius: 5px; padding: 3px 8px; font-size: 12px; min-width: 24px; }
QPushButton[role="ai"]:hover { border-color: $purple; }
QPushButton[role="chip"] { background-color: $surface; color: $text; border: 1px solid $border; border-radius: 14px; padding: 6px 14px; font-size: 12px; }
QPushButton[role="chip"]:hover { background-color: $accent_soft; border-color: $accent; color: $accent_text; }
QPushButton[role="option"] { background-color: $surface; color: $text; border: 1px solid $border; border-radius: 8px; padding: 11px 14px; font-size: 13px; text-align: left; }
QPushButton[role="option"]:hover { background-color: $accent_soft; border-color: $accent; color: $accent_text; }
QPushButton[role="action"] { background-color: transparent; color: $text_muted; border: 1px solid $border; border-radius: 5px; padding: 3px 10px; font-size: 11px; }
QPushButton[role="action"]:hover { background-color: $surface_hover; color: $text; border-color: $border_strong; }
QPushButton[role="link"] { background: transparent; border: none; color: $danger; padding: 4px 8px; font-size: 11px; }
QPushButton[role="link"]:hover { text-decoration: underline; }
QPushButton#BubbleDeleteBtn { background: transparent; border: none; color: $text_faint; font-size: 14px; font-weight: 600; padding: 0; }
QPushButton#BubbleDeleteBtn:hover { color: $danger; }
QPushButton[role="reasoningToggle"] { background: transparent; border: none; color: $purple; font-size: 11px; padding: 2px 8px; text-align: left; }
QPushButton[role="reasoningToggle"]:hover { text-decoration: underline; }

/* ── 复选框 / 分组框 / 进度条 ── */
QCheckBox { color: $text; spacing: 6px; }
QGroupBox { color: $text_muted; border: 1px solid $border; border-radius: 8px; margin-top: 10px; padding-top: 14px; font-weight: 600; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 6px; background: transparent; }
QProgressBar { background-color: $surface_hover; border: none; border-radius: 4px; text-align: center; font-size: 10px; color: $text_muted; min-height: 14px; max-height: 14px; }
QProgressBar::chunk { background-color: $accent; border-radius: 4px; }

/* ── 滚动条 / 分割条 ── */
QScrollArea { border: none; background: transparent; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: $border_strong; border-radius: 4px; min-height: 24px; }
QScrollBar::handle:vertical:hover { background: $text_faint; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: $border_strong; border-radius: 4px; min-width: 24px; }
QScrollBar::handle:horizontal:hover { background: $text_faint; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: transparent; }
QSplitter::handle { background: $border; }

/* ── AI 面板 ── */
QWidget#MessageContainer { background-color: $bg; }
QFrame#AiToolbar { background-color: $surface; border-bottom: 1px solid $border; }
QFrame#InputBar { background-color: $surface; border-top: 1px solid $border; }
QFrame#WelcomePanel { background-color: transparent; }
QLineEdit#HistorySearch { border: none; border-bottom: 1px solid $border; border-radius: 0; padding: 7px 10px; font-size: 12px; background-color: $surface_alt; }
QListWidget#HistoryList { border: none; background-color: $surface; color: $text; padding: 4px; }
QListWidget#HistoryList::item { padding: 9px 10px; border-bottom: 1px solid $border; border-radius: 6px; }
QListWidget#HistoryList::item:hover { background-color: $accent_soft; }
QListWidget#HistoryList::item:selected { background-color: $accent_soft; color: $accent_text; }
QListWidget#PromptList { border: 1px solid $border; border-radius: 8px; background-color: $surface_alt; color: $text; font-size: 12px; }
QListWidget#PromptList::item { padding: 7px 10px; border-bottom: 1px solid $border; }
QListWidget#PromptList::item:hover { background-color: $accent_soft; }
QListWidget#PromptList::item:selected { background-color: $accent_soft; color: $accent_text; }
QGroupBox#CharGroup { border: 1px dashed $border_strong; color: $purple; }
QLabel#ContextLabel { color: $purple; font-size: 10px; padding: 3px 12px; background-color: $purple_soft; border-bottom: 1px solid $border; }
QLabel#TokenSummaryLabel { color: $text_faint; font-size: 10px; padding: 2px 12px; background-color: $surface_alt; border-top: 1px solid $border; }
QLabel[role="bubbleUser"] { background-color: $bubble_user_bg; color: $bubble_user_fg; border: 1px solid $bubble_border; border-radius: 12px; border-bottom-right-radius: 3px; padding: 10px 14px; font-size: 13px; }
QLabel[role="bubbleAssistant"] { background-color: $bubble_ai_bg; color: $bubble_ai_fg; border: 1px solid $bubble_border; border-radius: 12px; border-bottom-left-radius: 3px; padding: 10px 14px; font-size: 13px; }
QLabel[role="reasoningText"] { background-color: $purple_soft; color: $purple; border-radius: 6px; padding: 8px 12px; border-left: 3px solid $purple; margin: 2px 0; }

/* ── 大纲 ── */
QTreeWidget#OutlineTree { border: none; background: transparent; font-size: 12px; color: $text; }
QTreeWidget#OutlineTree::item { padding: 4px 6px; border-radius: 4px; }
QTreeWidget#OutlineTree::item:hover { background: $accent_soft; color: $accent_text; }
QTreeWidget#OutlineTree::item:selected { background: $accent_soft; color: $accent_text; }
""")


def get_stylesheet(theme: str = "light") -> str:
    return _QSS_TEMPLATE.substitute(colors(theme))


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
