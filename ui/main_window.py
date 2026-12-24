import os
import re
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QToolBar, QFrame,
    QStatusBar, QPushButton, QLabel, QDialog,
    QFileDialog, QMessageBox, QApplication, QProgressBar,
    QDockWidget, QSizePolicy,
)
from PySide6.QtGui import QAction, QIcon, QShortcut, QKeySequence, QTextCursor

from core.i18n import tr
from core.pipeline import RenderPipeline
from core import recovery, versions
from core.clipboard import copy_rich_text
from core.config import config_manager
from core.logger import get_logger
from core.theme import build_palette, get_stylesheet
from core.ai_client import ai_client

from ui.editor import Editor
from ui.preview import Preview, PreviewRenderWorker
from ui.upload_worker import ImageUploadWorker
from ui.tab_manager import TabManager
from ui.ai_panel import AIPanel
from ui.outline_panel import OutlinePanel
from ui.template_selector import TemplateSelector
from ui.settings_dialog import SettingsDialog
from ui.export_dialog import ExportDialog
from ui.version_dialog import VersionHistoryDialog


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.logger = get_logger("main_window")
        self._base_title = tr("app_title")

        self._auto_save_timer = QTimer(self)
        self._auto_save_timer.timeout.connect(self._auto_save)
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(200)
        self._preview_timer.timeout.connect(self._render_preview)
        self._recovery_timer = QTimer(self)
        self._recovery_timer.setSingleShot(True)
        self._recovery_timer.setInterval(1500)
        self._recovery_timer.timeout.connect(self._save_recovery_snapshot)
        self._preview_worker = None
        self._preview_pending = False
        self._preview_gen = 0
        self._preview_base_path = None
        self._upload_workers = []
        self._find_dialog = None
        self._syncing_scroll = False

        self._init_ui()
        self._init_menu()
        self._init_bindings()
        self._restore_geometry()
        self._apply_theme()

        interval = config_manager.get("editor.auto_save_interval", 60) * 1000
        self._auto_save_timer.start(interval)

        template = config_manager.get("template.last_used", "default")
        self._template_selector.set_current_template(template)

        if self._editor:
            self._apply_editor_settings(self._editor)
        self._apply_editor_state()
        self._sync_menu_toggles()
        self._update_counts()
        self.setWindowTitle(self._base_title)
        self._maybe_restore_recovery()

    def _init_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # 应用图标：与品牌徽标一致的绿色 W
        try:
            icon_file = Path(__file__).resolve().parent.parent / "assets" / "icons" / "app.svg"
            if icon_file.exists():
                self.setWindowIcon(QIcon(str(icon_file)))
        except Exception:
            pass

        toolbar = QToolBar()
        toolbar.setObjectName("AppToolBar")
        toolbar.setMovable(False)
        toolbar.setFloatable(False)
        self.addToolBar(toolbar)

        # 顶部命令栏拆为两行：第一行文档/模板/主操作，第二行格式与 AI 工具
        top_bar = QWidget()
        top_bar.setObjectName("TopBar")
        top_bar.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        top_layout = QVBoxLayout(top_bar)
        top_layout.setContentsMargins(14, 8, 14, 8)
        top_layout.setSpacing(6)

        # ── 第一行：品牌 + 模板 + 发布操作 ──
        primary_row = QHBoxLayout()
        primary_row.setContentsMargins(0, 0, 0, 0)
        primary_row.setSpacing(10)

        brand_badge = QLabel("微")
        brand_badge.setProperty("role", "brandBadge")
        brand_badge.setFixedSize(28, 28)
        brand_badge.setAlignment(Qt.AlignCenter)
        primary_row.addWidget(brand_badge)

        brand_box = QVBoxLayout()
        brand_box.setContentsMargins(0, 0, 0, 0)
        brand_box.setSpacing(0)
        self._brand_title = QLabel("微墨 WeMark")
        self._brand_title.setProperty("role", "brandTitle")
        self._brand_sub = QLabel("公众号 Markdown 排版工作台")
        self._brand_sub.setProperty("role", "brandSub")
        brand_box.addWidget(self._brand_title)
        brand_box.addWidget(self._brand_sub)
        primary_row.addLayout(brand_box)
        primary_row.addSpacing(4)

        divider1 = QFrame()
        divider1.setProperty("role", "toolbarDivider")
        divider1.setFixedHeight(24)
        primary_row.addWidget(divider1)

        self._template_label = QLabel(tr("template_label"))
        self._template_label.setProperty("role", "sectionLabel")
        primary_row.addWidget(self._template_label)
        self._template_selector = TemplateSelector()
        self._template_selector.setMinimumWidth(190)
        self._template_selector.setMaximumWidth(230)
        primary_row.addWidget(self._template_selector)

        primary_row.addStretch(1)

        self._shortcut_hint = QLabel("Ctrl + Shift + C")
        self._shortcut_hint.setObjectName("ShortcutHint")
        primary_row.addWidget(self._shortcut_hint)

        # ── 右侧主操作：复制公众号、导出中心 ──
        self._copy_wx_btn = QPushButton(tr("btn_copy_wechat"))
        self._copy_wx_btn.setProperty("role", "primary")
        self._copy_wx_btn.setToolTip(tr("tip_copy_wechat"))
        self._copy_wx_btn.setCursor(Qt.PointingHandCursor)
        primary_row.addWidget(self._copy_wx_btn)

        self._export_btn = QPushButton(tr("btn_export"))
        self._export_btn.setProperty("role", "outline")
        self._export_btn.setToolTip(tr("tip_export"))
        self._export_btn.setCursor(Qt.PointingHandCursor)
        primary_row.addWidget(self._export_btn)
        top_layout.addLayout(primary_row)

        # ── 第二行：格式工具栏 + AI 快捷动作 ──
        format_row = QHBoxLayout()
        format_row.setContentsMargins(0, 0, 0, 0)
        format_row.setSpacing(3)

        fmt_label = QLabel(tr("menu_format"))
        fmt_label.setProperty("role", "sectionLabel")
        format_row.addWidget(fmt_label)
        format_row.addSpacing(4)

        md_actions = [
            ("B", tr("toolbar_bold"), lambda: self._editor_act("apply_bold"), "bold"),
            ("I", tr("toolbar_italic"), lambda: self._editor_act("apply_italic"), "italic"),
            ("S", tr("toolbar_strikethrough"), lambda: self._editor_act("apply_strikethrough"), "strike"),
            ("`", tr("toolbar_code"), lambda: self._editor_act("apply_code"), "mono"),
            ("H1", tr("toolbar_heading1"), lambda: self._editor_act("apply_heading", 1), ""),
            ("H2", tr("toolbar_heading2"), lambda: self._editor_act("apply_heading", 2), ""),
            ("H3", tr("toolbar_heading3"), lambda: self._editor_act("apply_heading", 3), ""),
            ("「」", tr("toolbar_quote"), lambda: self._editor_act("apply_quote"), ""),
            ("•", tr("toolbar_ulist"), lambda: self._editor_act("apply_list", False), ""),
            ("1.", tr("toolbar_olist"), lambda: self._editor_act("apply_list", True), ""),
            ("🔗", tr("toolbar_link"), lambda: self._editor_act("apply_link"), ""),
            ("◇", tr("toolbar_code_block"), lambda: self._editor_act("apply_code_block"), ""),
            ("🖼", tr("toolbar_image"), lambda: self._editor_act("apply_image"), ""),
            ("⊞", tr("toolbar_table"), lambda: self._editor_act("apply_table"), ""),
            ("—", tr("toolbar_hr"), lambda: self._editor_act("apply_hr"), ""),
            ("≡", tr("toolbar_format"), lambda: self._editor_act("format_markdown"), "bold"),
        ]
        for idx, (label, tip, slot, font_kind) in enumerate(md_actions):
            btn = QPushButton(label)
            btn.setToolTip(tip)
            btn.setProperty("role", "tool")
            btn.setCursor(Qt.PointingHandCursor)
            btn.setMinimumWidth(28)
            btn.setFixedHeight(28)
            font = btn.font()
            if font_kind == "bold":
                font.setBold(True)
            elif font_kind == "italic":
                font.setItalic(True)
            elif font_kind == "strike":
                font.setStrikeOut(True)
            elif font_kind == "mono":
                font.setFamily("Consolas")
            btn.setFont(font)
            btn.clicked.connect(slot)
            format_row.addWidget(btn)
            # 按「行内格式 / 标题 / 列表与引用 / 插入」分组
            if idx in (3, 6, 10):
                div = QFrame()
                div.setProperty("role", "toolbarDivider")
                div.setFixedHeight(20)
                format_row.addWidget(div)

        divider2 = QFrame()
        divider2.setProperty("role", "toolbarDivider")
        divider2.setFixedHeight(20)
        format_row.addWidget(divider2)

        ai_label = QLabel("AI")
        ai_label.setProperty("role", "sectionLabel")
        format_row.addWidget(ai_label)
        format_row.addSpacing(4)
        ai_actions = [
            ("✍", tr("toolbar_ai_continue"), "continue_writing"),
            ("✨", tr("toolbar_ai_polish"), "polish"),
            ("🌐", tr("toolbar_ai_translate"), "translate"),
            ("📋", tr("toolbar_ai_summarize"), "summarize"),
        ]
        for label, tip, action in ai_actions:
            btn = QPushButton(label)
            btn.setToolTip(tip)
            btn.setProperty("role", "ai")
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFixedHeight(28)
            btn.setMinimumWidth(34)
            btn.clicked.connect(lambda checked=False, a=action: self._trigger_ai_action(a))
            format_row.addWidget(btn)

        self._skill_btn = QPushButton(f"✦ {tr('ai_skills')}")
        self._skill_btn.setToolTip(tr("ai_skills_tip"))
        self._skill_btn.setProperty("role", "ai")
        self._skill_btn.setCursor(Qt.PointingHandCursor)
        self._skill_btn.setFixedHeight(28)
        self._skill_btn.clicked.connect(
            lambda checked=False: self._show_ai_skills(self._skill_btn))
        format_row.addWidget(self._skill_btn)

        format_row.addStretch(1)
        self._mode_hint = QLabel("Markdown · UTF-8")
        self._mode_hint.setObjectName("ShortcutHint")
        format_row.addWidget(self._mode_hint)
        top_layout.addLayout(format_row)

        toolbar.addWidget(top_bar)

        self._shortcuts = [
            QShortcut(QKeySequence("Ctrl+Shift+E"), self, self._show_export),
            QShortcut(QKeySequence("Ctrl+Shift+C"), self, self._copy_to_wechat),
            QShortcut(QKeySequence("Ctrl+Shift+I"), self, self._copy_preview_image),
            QShortcut(QKeySequence("Ctrl+W"), self, self._close_current_tab),
            QShortcut(QKeySequence("Ctrl+G"), self, self._go_to_line),
            QShortcut(QKeySequence("F3"), self, self._find_next),
            QShortcut(QKeySequence("Shift+F3"), self, self._find_previous),
        ]

        self._tab_manager = TabManager()
        self._tab_manager.add_tab(tr("untitled"))

        self._preview = Preview()
        self._preview.scroll_percent_changed.connect(self._on_preview_scroll)
        self._preview_dock = QDockWidget(tr("preview_tab"), self)
        self._preview_dock.setObjectName("preview_dock")
        self._preview_dock.setWidget(self._preview)
        self._preview_dock.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.addDockWidget(Qt.RightDockWidgetArea, self._preview_dock)

        self._ai_panel = AIPanel()
        self._ai_panel.set_context_getter(self._get_ai_context)
        self._ai_panel.set_document_getter(self._get_ai_document)
        self._ai_panel.insert_requested.connect(self._ai_insert)
        self._ai_panel.new_tab_requested.connect(self._ai_open_tab)
        self._ai_panel.quick_action_requested.connect(self._trigger_ai_action)
        self._ai_panel.action_started.connect(
            lambda label: self._status_bar.showMessage(
                tr("status_ai_processing", action=label), 5000))
        self._ai_dock = QDockWidget(tr("ai_tab"), self)
        self._ai_dock.setObjectName("ai_dock")
        self._ai_dock.setWidget(self._ai_panel)
        self._ai_dock.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.addDockWidget(Qt.LeftDockWidgetArea, self._ai_dock)

        self._outline = OutlinePanel()
        self._outline.heading_clicked.connect(self._goto_line)
        self._outline_dock = QDockWidget(tr("outline_title"), self)
        self._outline_dock.setObjectName("outline_dock")
        self._outline_dock.setWidget(self._outline)
        self._outline_dock.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.addDockWidget(Qt.LeftDockWidgetArea, self._outline_dock)
        # 大纲与 AI 面板共用左侧停靠区并以标签页切换，避免同时显示时互相挤压高度
        self.tabifyDockWidget(self._ai_dock, self._outline_dock)
        self._ai_dock.raise_()
        if not config_manager.get("outline_visible", False):
            self._outline_dock.hide()

        main_layout.addWidget(self._tab_manager)

        self._status_bar = QStatusBar()
        self.setStatusBar(self._status_bar)

        self._doc_mode_label = QLabel("Markdown")
        self._doc_mode_label.setObjectName("DocModeLabel")
        self._status_bar.addWidget(self._doc_mode_label)

        self._word_label = QLabel("")
        self._word_label.setObjectName("WordCountLabel")
        self._status_bar.addPermanentWidget(self._word_label)

        self._cursor_label = QLabel("")
        self._cursor_label.setObjectName("CursorLabel")
        self._status_bar.addPermanentWidget(self._cursor_label)

        self._focus_label = QLabel("")
        self._focus_label.setObjectName("StatusBadge")
        self._focus_label.setVisible(False)
        self._status_bar.addPermanentWidget(self._focus_label)

        self._typewriter_label = QLabel("")
        self._typewriter_label.setObjectName("StatusBadge")
        self._typewriter_label.setVisible(False)
        self._status_bar.addPermanentWidget(self._typewriter_label)

        self._auto_save_label = QLabel("")
        self._auto_save_label.setObjectName("AutoSaveLabel")
        self._status_bar.addPermanentWidget(self._auto_save_label)

        self._progress_bar = QProgressBar()
        self._progress_bar.setVisible(False)
        self._progress_bar.setFixedWidth(150)
        self._progress_bar.setRange(0, 0)
        self._status_bar.addPermanentWidget(self._progress_bar)

    def _init_menu(self):
        mb = self.menuBar()

        # ── 文件 ──
        file_menu = mb.addMenu(tr("file_menu"))
        for name, shortcut, slot in [
            ("new_file", "Ctrl+N", self._new_file),
            ("open_file", "Ctrl+O", self._open_file),
            ("save_file", "Ctrl+S", self._save),
            ("save_as", "Ctrl+Shift+S", self._save_as),
        ]:
            a = QAction(tr(name), self, shortcut=shortcut, triggered=slot)
            file_menu.addAction(a)
        file_menu.addSeparator()
        file_menu.addAction(QAction(tr("version_history"), self, triggered=self._show_version_history))
        file_menu.addSeparator()
        file_menu.addAction(QAction(tr("exit_app"), self, shortcut="Ctrl+Q", triggered=self.close))
        self._recent_menu = file_menu.addMenu(tr("recent_files"))
        self._update_recent_menu()

        # ── 编辑 ──
        edit_menu = mb.addMenu(tr("edit_menu"))
        for name, shortcut, slot in [
            ("undo", "Ctrl+Z", lambda: self._editor.undo() if self._editor else None),
            ("redo", "Ctrl+Shift+Z", lambda: self._editor.redo() if self._editor else None),
        ]:
            edit_menu.addAction(QAction(tr(name), self, shortcut=shortcut, triggered=slot))
        edit_menu.addSeparator()
        for name, shortcut, slot in [
            ("cut", "Ctrl+X", lambda: self._editor.cut() if self._editor else None),
            ("copy", "Ctrl+C", lambda: self._editor.copy() if self._editor else None),
            ("paste", "Ctrl+V", lambda: self._editor.paste() if self._editor else None),
            ("select_all", "Ctrl+A", lambda: self._editor.selectAll() if self._editor else None),
        ]:
            edit_menu.addAction(QAction(tr(name), self, shortcut=shortcut, triggered=slot))
        edit_menu.addSeparator()
        edit_menu.addAction(QAction(tr("find_replace"), self, shortcut="Ctrl+F", triggered=self._show_find))

        # ── 格式 ──
        fmt_menu = mb.addMenu(tr("menu_format"))
        fmt_actions = [
            (f"{tr('menu_bold')}\tCtrl+B", lambda: self._editor_act("apply_bold")),
            (f"{tr('menu_italic')}\tCtrl+I", lambda: self._editor_act("apply_italic")),
            (tr('menu_strikethrough'), lambda: self._editor_act("apply_strikethrough")),
            (tr('menu_inline_code'), lambda: self._editor_act("apply_code")),
        ]
        for label, slot in fmt_actions:
            fmt_menu.addAction(label, slot)
        fmt_menu.addSeparator()
        for label, slot in [
            (tr("menu_heading1"), lambda: self._editor_act("apply_heading", 1)),
            (tr("menu_heading2"), lambda: self._editor_act("apply_heading", 2)),
            (tr("menu_heading3"), lambda: self._editor_act("apply_heading", 3)),
            (tr("menu_quote"), lambda: self._editor_act("apply_quote")),
            (tr("menu_ulist"), lambda: self._editor_act("apply_list")),
            (tr("menu_olist"), lambda: self._editor_act("apply_list", True)),
            (tr("menu_code_block"), lambda: self._editor_act("apply_code_block")),
            (tr("menu_table"), lambda: self._editor_act("apply_table")),
            (tr("menu_hr"), lambda: self._editor_act("apply_hr")),
            (tr("menu_link"), lambda: self._editor_act("apply_link")),
            (tr("menu_image"), lambda: self._editor_act("apply_image")),
        ]:
            fmt_menu.addAction(label, slot)
        fmt_menu.addSeparator()
        fmt_menu.addAction(tr("menu_format_doc"), lambda: self._editor_act("format_markdown"))

        # ── AI (新增) ──
        ai_menu = mb.addMenu(tr("menu_ai"))
        for label, shortcut, action in [
            (f"✍ {tr('menu_ai_continue')}", "Ctrl+Shift+W", "continue_writing"),
            (f"✨ {tr('menu_ai_polish')}", "Ctrl+Shift+P", "polish"),
            (f"🌐 {tr('menu_ai_translate')}", "Ctrl+Shift+T", "translate"),
            (f"📋 {tr('menu_ai_summarize')}", "Ctrl+Shift+M", "summarize"),
        ]:
            a = QAction(label, self, shortcut=shortcut,
                        triggered=lambda checked=False, a=action: self._trigger_ai_action(a))
            ai_menu.addAction(a)
        ai_menu.addSeparator()
        a = QAction(tr("menu_ai_chat"), self, shortcut="Ctrl+Shift+A")
        a.triggered.connect(lambda: self._ai_dock.setVisible(not self._ai_dock.isVisible()))
        ai_menu.addAction(a)
        a = QAction(f"✦ {tr('ai_skills')}", self)
        a.triggered.connect(lambda: self._show_ai_skills(self._skill_btn))
        ai_menu.addAction(a)

        # ── 视图 ──
        view_menu = mb.addMenu(tr("view_menu"))

        def _add_action(menu, label, shortcut, slot):
            a = QAction(label, self, shortcut=shortcut)
            a.triggered.connect(slot)
            menu.addAction(a)

        _add_action(view_menu, tr("menu_preview"), "Ctrl+P",
                    lambda: self._preview_dock.setVisible(not self._preview_dock.isVisible()))
        _add_action(view_menu, tr("menu_outline"), "Ctrl+Shift+O", self._toggle_outline)
        view_menu.addSeparator()

        _add_action(view_menu, tr("menu_focus_mode"), "Ctrl+J",
                    lambda: self._editor_act("_toggle_focus_mode") if self._editor else None)
        _add_action(view_menu, tr("menu_typewriter"), "Ctrl+L",
                    lambda: self._editor_act("_toggle_typewriter_scroll") if self._editor else None)
        view_menu.addSeparator()

        self._menu_show_line_nums = QAction(tr("menu_show_line_numbers"), self, checkable=True,
                                            triggered=lambda: self._toggle_line_numbers())
        view_menu.addAction(self._menu_show_line_nums)
        self._menu_auto_pair = QAction(tr("menu_auto_pair"), self, checkable=True,
                                       triggered=lambda: self._toggle_auto_pair())
        view_menu.addAction(self._menu_auto_pair)
        self._menu_snippet = QAction(tr("menu_snippet"), self, checkable=True,
                                     triggered=lambda: self._toggle_snippet())
        view_menu.addAction(self._menu_snippet)
        view_menu.addSeparator()

        for name, shortcut, slot in [
            (tr("menu_zoom_in"), "Ctrl+=", self._zoom_in),
            (tr("menu_zoom_out"), "Ctrl+-", self._zoom_out),
            (tr("menu_zoom_reset"), "Ctrl+0", self._zoom_reset),
        ]:
            a = QAction(name, self, shortcut=shortcut)
            a.triggered.connect(slot)
            view_menu.addAction(a)
        view_menu.addSeparator()

        a = QAction(tr("menu_swap_layout"), self, shortcut="Ctrl+Shift+L")
        a.triggered.connect(self._swap_layout)
        view_menu.addAction(a)
        a = QAction(tr("menu_reset_layout"), self)
        a.triggered.connect(self._reset_layout)
        view_menu.addAction(a)
        view_menu.addSeparator()

        zen = QAction(tr("menu_fullscreen"), self, shortcut="F11", checkable=True)
        zen.triggered.connect(lambda: self.showFullScreen() if not self.isFullScreen() else self.showNormal())
        view_menu.addAction(zen)
        a = QAction(tr("toggle_dark_mode"), self, shortcut="F10")
        a.triggered.connect(self._toggle_theme)
        view_menu.addAction(a)

        # ── 设置 ──
        settings_menu = mb.addMenu(tr("settings_menu"))
        settings_menu.addAction(QAction(tr("settings"), self, shortcut="Ctrl,", triggered=self._show_settings))

        # ── 帮助 ──
        help_menu = mb.addMenu(tr("help_menu"))
        help_menu.addAction(QAction(tr("about"), self, triggered=self._show_about))

    def _init_bindings(self):
        self._tab_manager.editor_changed.connect(self._on_editor_changed)
        self._tab_manager.file_changed.connect(self._on_file_changed)
        self._template_selector.template_changed.connect(self._on_template_changed)
        self._copy_wx_btn.clicked.connect(self._copy_to_wechat)
        self._export_btn.clicked.connect(self._show_export)

        editor = self._editor
        if editor:
            self._connect_editor(editor)

    def _on_editor_changed(self, editor: Editor):
        self._connect_editor(editor)
        self._recovery_timer.start()
        if editor:
            self._apply_editor_settings(editor)
            self._apply_editor_state()
            self._update_counts()
            self._update_window_title()
            self._outline.update_outline(editor.get_markdown())
            self._preview_timer.start()

    def _on_file_changed(self, path: str):
        if path:
            self.setWindowTitle(f"{os.path.basename(path)} — {self._base_title}")
        else:
            self.setWindowTitle(self._base_title)

    def _update_window_title(self):
        tab = self._tab_manager.get_current_tab()
        if tab and tab.file_path:
            self.setWindowTitle(f"{os.path.basename(tab.file_path)} — {self._base_title}")
        else:
            self.setWindowTitle(self._base_title)

    def _current_base_path(self):
        tab = self._tab_manager.get_current_tab()
        if tab and tab.file_path:
            return os.path.dirname(os.path.abspath(tab.file_path))
        return None

    def _connect_editor(self, editor: Editor):
        if not editor:
            return
        try:
            if hasattr(self, '_current_editor') and self._current_editor:
                try:
                    self._current_editor.textChanged.disconnect(self._update_counts)
                    self._current_editor.cursor_line_changed.disconnect(self._update_cursor_pos)
                    self._current_editor.scroll_changed.disconnect(self._on_editor_scroll)
                    self._current_editor.selectionChanged.disconnect(
                        self._ai_panel.refresh_context_preview)
                except (TypeError, RuntimeError):
                    pass
            self._current_editor = editor
            editor.set_on_change_callback(self._on_content_changed)
            editor.textChanged.connect(self._update_counts)
            editor.cursor_line_changed.connect(self._update_cursor_pos)
            editor.scroll_changed.connect(self._on_editor_scroll)
            editor.selectionChanged.connect(self._ai_panel.refresh_context_preview)
            editor.mode_changed.connect(lambda: self._update_mode_indicators(editor))
            editor.ai_action_requested.connect(self._on_ai_action)
            self._update_mode_indicators(editor)
        except Exception as e:
            self.logger.error(f"Failed to connect editor signals: {e}", exc_info=True)

    def _toggle_line_numbers(self):
        checked = self._menu_show_line_nums.isChecked()
        config_manager.set("editor.show_line_numbers", checked)
        if self._editor:
            self._editor._update_line_number_area()
            self._editor.viewport().update()

    def _toggle_auto_pair(self):
        checked = self._menu_auto_pair.isChecked()
        config_manager.set("editor.auto_pair", checked)

    def _toggle_snippet(self):
        checked = self._menu_snippet.isChecked()
        config_manager.set("editor.snippet_expand", checked)

    def _apply_editor_state(self):
        editor = self._editor
        if not editor:
            return
        editor._update_line_number_area()
        focus = bool(config_manager.get("typewriter.focus_mode", False))
        editor._focus_mode = focus
        tscroll = bool(config_manager.get("typewriter.typewriter_scroll", False))
        editor._typewriter_scroll = tscroll
        if tscroll:
            editor._center_cursor()
        editor.viewport().update()
        self._update_mode_indicators(editor)

    def _sync_menu_toggles(self):
        self._menu_show_line_nums.setChecked(config_manager.get("editor.show_line_numbers", True))
        self._menu_auto_pair.setChecked(config_manager.get("editor.auto_pair", True))
        self._menu_snippet.setChecked(config_manager.get("editor.snippet_expand", True))

    def _update_mode_indicators(self, editor: Editor = None):
        e = editor or self._editor
        if not e:
            self._focus_label.setVisible(False)
            self._typewriter_label.setVisible(False)
            return
        self._focus_label.setText(tr("status_focus_mode") if getattr(e, '_focus_mode', False) else "")
        self._focus_label.setVisible(getattr(e, '_focus_mode', False))
        self._typewriter_label.setText(tr("status_typewriter") if getattr(e, '_typewriter_scroll', False) else "")
        self._typewriter_label.setVisible(getattr(e, '_typewriter_scroll', False))

    def _on_content_changed(self):
        self._preview_timer.start()
        self._recovery_timer.start()
        self._update_counts()
        self._tab_manager._update_tab_display(self._tab_manager.current_index())
        # 更新大纲
        editor = self._editor
        if editor:
            self._outline.update_outline(editor.get_markdown())
        if hasattr(self, "_ai_panel") and self._ai_dock.isVisible():
            self._ai_panel.refresh_context_preview()
        # 预览滚动同步（编辑器→预览）
        if editor and self._preview_dock.isVisible():
            sb = editor.verticalScrollBar()
            self._on_editor_scroll(sb.value() / max(1, sb.maximum()))

    def _on_preview_scroll(self, pct: float):
        """预览滚动同步回编辑器。"""
        editor = self._editor
        if editor and not self._syncing_scroll:
            self._syncing_scroll = True
            try:
                editor.scroll_to_percent(pct)
            finally:
                self._syncing_scroll = False

    def _on_editor_scroll(self, pct: float):
        """编辑器滚动同步到预览。"""
        if self._syncing_scroll:
            return
        if not self._preview_dock.isVisible():
            return
        self._syncing_scroll = True
        try:
            self._preview.set_scroll_percent(pct)
        finally:
            self._syncing_scroll = False

    def _on_template_changed(self, name: str):
        config_manager.set("template.last_used", name)
        self._preview_timer.start()

    def _render_preview(self):
        editor = self._editor
        if not editor or not self._preview_dock.isVisible():
            return
        if self._preview_worker and self._preview_worker.isRunning():
            self._preview_pending = True
            return
        self._preview_pending = False
        self._preview_gen += 1
        self._preview_base_path = self._current_base_path()
        worker = PreviewRenderWorker(
            editor.get_markdown(),
            self._template_selector.current_template(),
            self._preview_gen,
            base_path=self._preview_base_path,
        )
        worker.rendered.connect(self._on_preview_rendered)
        self._preview_worker = worker
        worker.start()

    def _on_preview_rendered(self, gen: int, html: str):
        if gen != self._preview_gen:
            return
        self._preview.display_html(html, self._preview_base_path)
        if self._preview_pending:
            self._preview_timer.start()

    def _update_counts(self):
        editor = self._editor
        if not editor:
            self._word_label.setText("")
            return
        text = editor.get_markdown()

        chinese_chars = sum(1 for c in text if '\u4e00' <= c <= '\u9fff')
        english_words = len(re.findall(r"[A-Za-z]+(?:'[A-Za-z]+)?", text))
        total_chars = len(re.sub(r"\s+", "", text))
        paragraphs = max(1, len([p for p in text.split("\n") if p.strip()]))
        lines = text.count("\n") + 1

        read_time = max(1, round(total_chars / 400)) if total_chars > 0 else 1
        label_text = tr("status_word_count",
               chinese=chinese_chars, english=english_words,
               para=paragraphs, lines=lines,
               read_time=read_time)
        if total_chars >= 15000:
            label_text += tr("status_word_count_warn")
        tone = "danger" if total_chars >= 19000 else ("warn" if total_chars >= 15000 else "normal")
        if self._word_label.property("tone") != tone:
            self._word_label.setProperty("tone", tone)
            self._repolish(self._word_label)
        self._word_label.setText(label_text)

    @staticmethod
    def _repolish(widget):
        st = widget.style()
        if st is not None:
            st.unpolish(widget)
            st.polish(widget)

    def _update_cursor_pos(self, line: int, total: int):
        self._cursor_label.setText(tr("status_cursor_pos", line=line, total=total))

    def _get_ai_context(self) -> str:
        editor = self._editor
        if not editor:
            return ""
        cursor = editor.textCursor()
        return cursor.selectedText().replace("\u2029", "\n") if cursor.hasSelection() else ""

    def _get_ai_document(self) -> str:
        editor = self._editor
        return editor.get_markdown() if editor else ""

    def _show_ai_skills(self, anchor=None):
        if not ai_client.available:
            QMessageBox.warning(self, tr("ai_not_configured_title"),
                                tr("ai_not_configured_msg"))
            return
        if not self._ai_dock.isVisible():
            self._ai_dock.show()
            self._ai_dock.raise_()
        self._ai_panel.show_skills_menu(anchor or self._skill_btn)
        self._status_bar.clearMessage()

    def _trigger_ai_action(self, action: str):
        editor = self._editor
        if not editor:
            return
        cursor = editor.textCursor()
        selection = cursor.selectedText().replace("\u2029", "\n") if cursor.hasSelection() else ""
        self._on_ai_action(action, selection)

    def _on_ai_action(self, action: str, selection: str):
        editor = self._editor
        if not editor:
            return
        context = selection or editor.get_markdown()
        if not context.strip():
            self._status_bar.showMessage(tr("status_no_content"), 2000)
            return
        if not ai_client.available:
            QMessageBox.warning(self, tr("ai_not_configured_title"), tr("ai_not_configured_msg"))
            return
        if not self._ai_dock.isVisible():
            self._ai_dock.show()
        self._ai_panel._ensure_visible()
        self._ai_panel.execute_action(action, context, editor.get_markdown())
        _ai_tr_keys = {
            "continue_writing": "menu_ai_continue",
            "polish": "menu_ai_polish",
            "translate": "menu_ai_translate",
            "summarize": "menu_ai_summarize",
        }
        label = tr(_ai_tr_keys.get(action, action))
        self._status_bar.showMessage(tr("status_ai_processing", action=label), 5000)

    def _ai_insert(self, text: str):
        editor = self._editor
        if editor:
            cursor = editor.textCursor()
            cursor.insertText(text)
            editor.setTextCursor(cursor)
            editor.setFocus()

    def _ai_open_tab(self, text: str):
        self._tab_manager.add_tab(text.split("\n")[0][:30], text)

    def _apply_editor_settings(self, editor: Editor):
        editor.update_settings(config_manager.get("editor") or {})

    def _new_file(self):
        editor = self._tab_manager.add_tab(tr("untitled"))
        if editor:
            editor.setFocus()

    @staticmethod
    def _read_text_file(path: str) -> str:
        """读取文本文件，兼容 UTF-8(带/不带 BOM) 与中文 Windows 常见的 GBK/GB18030。"""
        raw = Path(path).read_bytes()
        for enc in ("utf-8-sig", "utf-8", "gb18030"):
            try:
                return raw.decode(enc)
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", errors="replace")

    @staticmethod
    def _write_text_file(path: str, text: str) -> None:
        p = Path(path)
        tmp = p.with_name(p.name + ".tmp")
        with open(tmp, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        os.replace(tmp, p)

    def _open_path(self, path: str):
        try:
            content = self._read_text_file(path)
        except Exception as e:
            QMessageBox.warning(self, tr("error_title"), tr("error_open_file", error=str(e)))
            return
        editor = self._editor
        tab = self._tab_manager.get_current_tab()
        if editor and tab and not editor.get_markdown() and not tab.file_path:
            editor.setPlainText(content)
            self._apply_editor_settings(editor)
            editor.document().setModified(False)
            editor.document().clearUndoRedoStacks()
            self._tab_manager.set_tab_file_path(path)
            self._update_window_title()
        else:
            self._tab_manager.add_tab(os.path.basename(path), content)
            self._tab_manager.set_tab_file_path(path)
        self._add_recent_file(path)

    def _open_file(self):
        start_dir = self._current_base_path() or ""
        path, _ = QFileDialog.getOpenFileName(
            self, tr("open_file_title"), start_dir,
            "Markdown (*.md *.markdown *.txt);;All Files (*)")
        if not path:
            return
        self._open_path(path)

    def _save(self):
        tab = self._tab_manager.get_current_tab()
        if not tab:
            return
        if tab.file_path:
            self._save_to_path(tab.file_path)
        else:
            self._save_as()

    def _save_as(self):
        tab = self._tab_manager.get_current_tab()
        default_path = tab.file_path if tab and tab.file_path else ""
        path, _ = QFileDialog.getSaveFileName(
            self, tr("save_file_title"), default_path, "Markdown (*.md);;All Files (*)")
        if path and self._save_to_path(path):
            self._tab_manager.set_tab_file_path(path)

    def _save_to_path(self, path: str) -> bool:
        editor = self._editor
        if not editor:
            return False
        content = editor.get_markdown()
        try:
            self._write_text_file(path, content)
        except Exception as e:
            QMessageBox.warning(self, tr("error_title"), tr("error_save_file", error=str(e)))
            return False
        versions.save_version(path, content, "manual")
        editor.document().setModified(False)
        self._tab_manager._update_tab_display(self._tab_manager.current_index())
        self._show_autosave_indicator(tr("status_saved"))
        self._add_recent_file(path)
        self._save_recovery_snapshot()
        return True

    def _save_recovery_snapshot(self):
        """把所有标签页内容写入恢复快照，用于异常退出后的恢复。"""
        try:
            tabs = []
            active = self._tab_manager.current_index()
            for i in range(self._tab_manager.count()):
                tab = self._tab_manager.widget(i)
                if not tab or not getattr(tab, "editor", None):
                    continue
                content = tab.editor.get_markdown()
                tabs.append({
                    "file_path": tab.file_path or "",
                    "title": tab.title,
                    "content": content,
                    "modified": bool(tab.is_modified()),
                })
            if not any(t.get("content") for t in tabs):
                return
            recovery.save_session(tabs, active_index=active)
        except Exception as e:
            self.logger.warning(f"Failed to save recovery snapshot: {e}")

    def _maybe_restore_recovery(self):
        data = recovery.load_session()
        if not data:
            return
        restored = [t for t in data.get("tabs", [])
                    if isinstance(t, dict) and (t.get("content") or t.get("file_path"))]
        if not restored:
            recovery.clear_session()
            return
        reply = QMessageBox.question(
            self, tr("recovery_title"),
            tr("recovery_msg").format(count=len(restored)),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
        if reply != QMessageBox.Yes:
            recovery.clear_session()
            return
        try:
            current_tab = self._tab_manager.get_current_tab()
            for i, item in enumerate(restored):
                title = item.get("title") or tr("untitled")
                path = item.get("file_path") or None
                content = item.get("content") or ""
                modified = bool(item.get("modified", True))
                if (i == 0 and current_tab is not None
                        and not current_tab.editor.get_markdown()
                        and not current_tab.file_path):
                    tab = current_tab
                    tab.editor.setPlainText(content)
                    tab.file_path = path
                    tab._title = os.path.basename(path) if path else title
                    self._apply_editor_settings(tab.editor)
                    tab.editor.document().setModified(modified)
                    self._tab_manager._update_tab_display(0)
                else:
                    editor = self._tab_manager.add_tab(title, content)
                    tab = self._tab_manager.get_current_tab()
                    if tab:
                        tab.file_path = path
                        tab._title = os.path.basename(path) if path else title
                        self._apply_editor_settings(editor)
                        editor.document().setModified(modified)
                        self._tab_manager._update_tab_display(
                            self._tab_manager.current_index())
            active = int(data.get("active_index", 0) or 0)
            if 0 <= active < self._tab_manager.count():
                self._tab_manager._tab_bar.setCurrentIndex(active)
            self._update_counts()
            self._update_window_title()
            if self._editor:
                self._outline.update_outline(self._editor.get_markdown())
            self._preview_timer.start()
            self._status_bar.showMessage(
                tr("recovery_restored").format(count=len(restored)), 4000)
        finally:
            self._recovery_timer.stop()
            recovery.clear_session()

    def _show_version_history(self):
        tab = self._tab_manager.get_current_tab()
        if not tab or not tab.file_path:
            QMessageBox.information(self, tr("version_history_title"),
                                    tr("version_history_need_file"))
            return
        dlg = VersionHistoryDialog(tab.file_path, self)
        if dlg.exec() != QDialog.Accepted:
            return
        content = dlg.selected_content()
        editor = self._editor
        if content is None or not editor:
            return
        versions.save_version(tab.file_path, editor.get_markdown(), "before-restore")
        cursor = editor.textCursor()
        cursor.beginEditBlock()
        cursor.select(QTextCursor.Document)
        cursor.insertText(content)
        cursor.endEditBlock()
        editor.document().setModified(True)
        self._tab_manager._update_tab_display(self._tab_manager.current_index())
        self._update_counts()
        self._outline.update_outline(content)
        self._preview_timer.start()
        self._status_bar.showMessage(tr("version_restored"), 3000)

    def _auto_save(self):
        if not config_manager.get("editor.auto_save", True):
            return
        editor = self._editor
        tab = self._tab_manager.get_current_tab()
        if editor and tab and tab.file_path and editor.document().isModified():
            try:
                content = editor.get_markdown()
                self._write_text_file(tab.file_path, content)
                versions.save_version(tab.file_path, content, "auto")
                editor.document().setModified(False)
                self._tab_manager._update_tab_display(self._tab_manager.current_index())
                self._show_autosave_indicator(tr("status_autosaved"))
            except Exception as e:
                self.logger.error(f"Auto-save failed for {tab.file_path}: {e}")
                self._status_bar.showMessage(
                    f"{tr('error_title')}: {tr('status_autosave_failed')}",
                    5000,
                )

    def _show_autosave_indicator(self, msg: str):
        self._auto_save_label.setText(msg)
        QTimer.singleShot(3000, self._clear_autosave)

    def show_progress(self, visible: bool = True):
        self._progress_bar.setVisible(visible)

    def set_progress_text(self, text: str):
        self._progress_bar.setFormat(text if text else "")

    def _clear_autosave(self):
        if self._auto_save_label:
            self._auto_save_label.setText("")

    def _editor_act(self, method_name: str, *args):
        """调用当前编辑器的格式化方法。"""
        editor = self._editor
        if editor:
            method = getattr(editor, method_name, None)
            if method:
                method(*args)
                editor.setFocus()

    @property
    def _editor(self) -> Editor:
        return self._tab_manager.get_current_editor()

    def _goto_line(self, line: int):
        editor = self._editor
        if editor:
            editor.scroll_to_line(line)
            editor.setFocus()

    def _show_find(self):
        editor = self._editor
        if not editor:
            return
        if hasattr(self, '_find_dialog') and self._find_dialog and self._find_dialog.isVisible():
            self._find_dialog.raise_()
            self._find_dialog.activateWindow()
            return

        from PySide6.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QLineEdit, QPushButton, QCheckBox

        dialog = QDialog(self)
        dialog.setObjectName("FindDialog")
        dialog.setModal(False)
        dialog.setWindowTitle(tr("find_title"))
        dialog.setMinimumWidth(460)
        dialog.setAttribute(Qt.WA_DeleteOnClose, False)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)

        self._find_input = QLineEdit()
        self._find_input.setPlaceholderText(tr("find_placeholder"))
        layout.addWidget(self._find_input)

        opt_row = QHBoxLayout()
        opt_row.setSpacing(14)
        self._find_case = QCheckBox(tr("find_case_sensitive"))
        self._find_whole = QCheckBox(tr("find_whole_word"))
        self._find_regex = QCheckBox(tr("find_regex"))
        opt_row.addWidget(self._find_case)
        opt_row.addWidget(self._find_whole)
        opt_row.addWidget(self._find_regex)
        opt_row.addStretch(1)
        layout.addLayout(opt_row)

        self._replace_input = QLineEdit()
        self._replace_input.setPlaceholderText(tr("replace_placeholder"))
        layout.addWidget(self._replace_input)

        btn_layout = QHBoxLayout()
        btn_layout.setSpacing(8)
        find_btn = QPushButton(tr("find_next"))
        find_btn.setProperty("role", "accent")
        find_btn.clicked.connect(lambda: self._do_find())
        btn_layout.addWidget(find_btn)
        replace_btn = QPushButton(tr("find_replace"))
        replace_btn.setProperty("role", "outline")
        replace_btn.clicked.connect(lambda: self._do_replace())
        btn_layout.addWidget(replace_btn)
        replace_all_btn = QPushButton(tr("find_replace_all"))
        replace_all_btn.setProperty("role", "outline")
        replace_all_btn.clicked.connect(lambda: self._do_replace_all())
        btn_layout.addWidget(replace_all_btn)
        btn_layout.addStretch(1)
        layout.addLayout(btn_layout)

        self._find_dialog = dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        self._find_input.setFocus()
        self._find_input.selectAll()

    def _do_find(self):
        editor = self._editor
        if not editor or not self._find_input.text():
            return
        case = self._find_case.isChecked()
        whole = self._find_whole.isChecked()
        regex = self._find_regex.isChecked()
        editor.find_text_ext(self._find_input.text(), case_sensitive=case, whole_word=whole, regex=regex)

    def _do_replace(self):
        editor = self._editor
        if not editor or not self._find_input.text():
            return
        case = self._find_case.isChecked()
        whole = self._find_whole.isChecked()
        regex = self._find_regex.isChecked()
        editor.find_replace_one(self._find_input.text(), self._replace_input.text(), case_sensitive=case, whole_word=whole, regex=regex)

    def _do_replace_all(self):
        editor = self._editor
        if not editor or not self._find_input.text():
            return
        case = self._find_case.isChecked()
        whole = self._find_whole.isChecked()
        regex = self._find_regex.isChecked()
        count = editor.find_replace_all(self._find_input.text(), self._replace_input.text(), case_sensitive=case, whole_word=whole, regex=regex)
        msg = tr("status_replaced").format(count=count) if count > 0 else ""
        if msg:
            self._status_bar.showMessage(msg, 3000)

    def _copy_to_wechat(self):
        editor = self._editor
        if not editor:
            return
        md = editor.get_markdown()
        if not md.strip():
            self._status_bar.showMessage(tr("status_no_content_copy"), 2000)
            return
        tmpl = self._template_selector.current_template()
        base = self._current_base_path()
        html = RenderPipeline(md, tmpl, base).wechat()

        from core import image_hosting
        if image_hosting.is_enabled() and config_manager.get("image_host.auto_upload_on_export", True):
            self._upload_and_copy_wechat(html, base)
            return

        copy_rich_text(html, base)
        self._status_bar.showMessage(tr("status_copied_wechat"), 3000)

    def _upload_and_copy_wechat(self, html: str, base: str):
        self._status_bar.showMessage(tr("status_image_uploading"), 5000)
        self.show_progress(True)
        self.set_progress_text(tr("status_image_uploading"))
        worker = ImageUploadWorker(html, base)
        worker.done.connect(lambda new_html, count: self._on_upload_done(new_html, count))
        worker.error.connect(lambda err: self._on_upload_error(err))
        worker.finished.connect(lambda w=worker: self._release_upload_worker(w))
        self._upload_workers.append(worker)
        worker.start()

    def _release_upload_worker(self, worker):
        if worker in self._upload_workers:
            self._upload_workers.remove(worker)
        worker.deleteLater()

    def _on_upload_done(self, html: str, count: int):
        self.show_progress(False)
        copy_rich_text(html, None)
        if count > 0:
            self._status_bar.showMessage(tr("status_images_uploaded", count=count), 5000)
        else:
            self._status_bar.showMessage(tr("status_copied_wechat"), 3000)

    def _on_upload_error(self, err: str):
        self.show_progress(False)
        self._status_bar.showMessage(tr("image_host_upload_failed", error=err), 5000)

    def _copy_preview_image(self):
        """复制预览内容为高清长图（QTextDocument 原生渲染）。"""
        editor = self._editor
        if not editor:
            return
        md = editor.get_markdown()
        if not md.strip():
            self._status_bar.showMessage(tr("status_no_content_copy"), 2000)
            return
        self._preview.capture_to_clipboard(
            md, self._template_selector.current_template(), self._current_base_path())
        self._status_bar.showMessage(tr("status_copied_image"), 3000)

    def _show_export(self):
        editor = self._editor
        if not editor:
            return
        md = editor.get_markdown()
        tmpl = self._template_selector.current_template()
        tab = self._tab_manager.get_current_tab()
        base = os.path.dirname(tab.file_path) if tab and tab.file_path else None
        ExportDialog(self, md, tmpl, base).exec()

    def _show_settings(self):
        prev_default_tmpl = config_manager.get("template.default", "default")
        dlg = SettingsDialog(self)
        dlg.setWindowModality(Qt.ApplicationModal)
        accepted = dlg.exec()
        dlg.deleteLater()
        if accepted:
            changed = config_manager.get("template.default", "default") != prev_default_tmpl
            self._apply_settings_changes(switch_template=changed)

    def _apply_settings_changes(self, switch_template: bool = False):
        """设置保存后，把新配置完整应用到界面与各编辑器。"""
        self._base_title = tr("app_title")
        self._apply_theme()
        editor_cfg = config_manager.get("editor", {}) or {}
        self._tab_manager.apply_editor_settings(editor_cfg)
        self._apply_editor_state()

        # 自动保存定时器：更新周期并按开关启停
        try:
            interval = max(10, int(config_manager.get("editor.auto_save_interval", 60) or 60))
        except (TypeError, ValueError):
            interval = 60
        self._auto_save_timer.setInterval(interval * 1000)
        if config_manager.get("editor.auto_save", True):
            if not self._auto_save_timer.isActive():
                self._auto_save_timer.start()
        else:
            self._auto_save_timer.stop()

        # 仅当用户在设置里显式更改了默认模板时才切换当前模板
        default_tmpl = config_manager.get("template.default", "default")
        if switch_template and default_tmpl and self._template_selector.current_template() != default_tmpl:
            self._template_selector.set_current_template(default_tmpl)

        # 大纲面板显隐
        if hasattr(self, "_outline_dock"):
            show_outline = bool(config_manager.get("outline_visible", False))
            self._outline_dock.setVisible(show_outline)
            if show_outline:
                if self._editor:
                    self._outline.update_outline(self._editor.get_markdown())
                self._outline_dock.raise_()

        self._rebuild_menu()
        self._sync_menu_toggles()
        self._refresh_ui_text()
        self._update_window_title()
        self._update_counts()
        self._preview_timer.start()

    def _rebuild_menu(self):
        mb = self.menuBar()
        for act in list(mb.actions()):
            menu = act.menu()
            mb.removeAction(act)
            if menu is not None:
                menu.deleteLater()
            act.deleteLater()
        self._init_menu()

    def _refresh_ui_text(self):
        self._template_label.setText(tr("template_label"))
        self._copy_wx_btn.setText(tr("btn_copy_wechat"))
        self._copy_wx_btn.setToolTip(tr("tip_copy_wechat"))
        self._export_btn.setText(tr("btn_export"))
        self._export_btn.setToolTip(tr("tip_export"))
        self._skill_btn.setText(f"✦ {tr('ai_skills')}")
        self._skill_btn.setToolTip(tr("ai_skills_tip"))
        self._preview_dock.setWindowTitle(tr("preview_tab"))
        self._ai_dock.setWindowTitle(tr("ai_tab"))
        self._outline_dock.setWindowTitle(tr("outline_title"))

    def _show_about(self):
        QMessageBox.about(self, tr("about_title"), tr("about_text"))

    def _zoom_in(self):
        if self._editor: self._editor.zoom_in()

    def _zoom_out(self):
        if self._editor: self._editor.zoom_out()

    def _zoom_reset(self):
        if self._editor: self._editor.reset_zoom()

    def _toggle_outline(self):
        v = not self._outline_dock.isVisible()
        self._outline_dock.setVisible(v)
        if v:
            self._outline.update_outline(self._editor.get_markdown() if self._editor else "")
            self._outline_dock.raise_()

    def _area_to_str(self, area) -> str:
        if area == Qt.LeftDockWidgetArea:
            return "left"
        elif area == Qt.RightDockWidgetArea:
            return "right"
        return "left"

    def _str_to_area(self, s: str):
        return Qt.RightDockWidgetArea if s == "right" else Qt.LeftDockWidgetArea

    def _apply_theme(self):
        theme = config_manager.get("theme", "light")
        app = QApplication.instance()
        if app is not None:
            app.setPalette(build_palette(theme))
            app.setStyleSheet(get_stylesheet(theme))
        for i in range(self._tab_manager.count()):
            tab = self._tab_manager.widget(i)
            if tab:
                tab.editor.apply_theme()
        if hasattr(self, "_preview") and self._preview is not None:
            try:
                self._preview.apply_theme()
            except Exception:
                pass

    def _toggle_theme(self):
        current = config_manager.get("theme", "light")
        new_theme = "dark" if current == "light" else "light"
        config_manager.set("theme", new_theme)
        self._apply_theme()
        self._preview_timer.start()

    def _add_recent_file(self, path: str):
        files = config_manager.get("recent_files", [])
        if path in files:
            files.remove(path)
        files.insert(0, path)
        config_manager.set("recent_files", files[:10])
        self._update_recent_menu()

    def _update_recent_menu(self):
        self._recent_menu.clear()
        files = config_manager.get("recent_files", [])
        for f in files[:10]:
            if os.path.exists(f):
                self._recent_menu.addAction(
                    os.path.basename(f),
                    lambda p=f: self._open_recent(p)
                )

    def _open_recent(self, path: str):
        if os.path.exists(path):
            self._open_path(path)
        else:
            self._update_recent_menu()

    def _restore_dock_areas(self):
        ai_area = self._str_to_area(config_manager.get("window.ai_dock_area", "left"))
        self.addDockWidget(ai_area, self._ai_dock)
        pv_area = Qt.RightDockWidgetArea if ai_area == Qt.LeftDockWidgetArea else Qt.LeftDockWidgetArea
        self.addDockWidget(pv_area, self._preview_dock)
        if ai_area == self.dockWidgetArea(self._outline_dock):
            self.tabifyDockWidget(self._ai_dock, self._outline_dock)
        self._ai_dock.raise_()

    def _swap_layout(self):
        """交换 AI 和预览的位置。"""
        ai_area = self.dockWidgetArea(self._ai_dock)
        new_ai = Qt.RightDockWidgetArea if ai_area == Qt.LeftDockWidgetArea else Qt.LeftDockWidgetArea
        new_pv = Qt.RightDockWidgetArea if new_ai == Qt.LeftDockWidgetArea else Qt.LeftDockWidgetArea
        self.addDockWidget(new_ai, self._ai_dock)
        self.addDockWidget(new_pv, self._preview_dock)
        if new_ai == self.dockWidgetArea(self._outline_dock):
            self.tabifyDockWidget(self._ai_dock, self._outline_dock)
        self._ai_dock.raise_()

    def _reset_layout(self):
        """重置为默认布局：AI 左侧，预览右侧。"""
        self.addDockWidget(Qt.LeftDockWidgetArea, self._ai_dock)
        self.addDockWidget(Qt.RightDockWidgetArea, self._preview_dock)
        self.tabifyDockWidget(self._ai_dock, self._outline_dock)
        self._ai_dock.raise_()

    def _restore_geometry(self):
        w = config_manager.get("window.width", 1400)
        h = config_manager.get("window.height", 900)
        self.resize(min(w, 2560), min(h, 1440))
        self.move(max(0, config_manager.get("window.x", 100)),
                   max(0, config_manager.get("window.y", 100)))
        self.resizeDocks([self._ai_dock], [config_manager.get("window.ai_dock_width", 300)], Qt.Horizontal)
        self.resizeDocks([self._preview_dock], [config_manager.get("window.preview_dock_width", 450)], Qt.Horizontal)
        # 恢复 dock 区域
        self._restore_dock_areas()

    def _close_current_tab(self):
        idx = self._tab_manager.current_index()
        if idx >= 0:
            self._tab_manager._close_tab(idx)

    def _go_to_line(self):
        editor = self._editor
        if not editor:
            return
        from PySide6.QtWidgets import QInputDialog
        line, ok = QInputDialog.getInt(
            self, tr("find_title"), tr("go_to_line_label"),
            value=1, min=1, max=max(1, editor.document().blockCount())
        )
        if ok:
            editor.scroll_to_line(line)
            editor.setFocus()

    def _find_next(self):
        if hasattr(self, '_find_input') and self._find_input and self._find_input.text():
            self._do_find()

    def _find_previous(self):
        editor = self._editor
        if not editor or not self._find_input or not self._find_input.text():
            return
        case = self._find_case.isChecked()
        whole = self._find_whole.isChecked()
        regex = self._find_regex.isChecked()
        editor.find_text_ext(self._find_input.text(), case_sensitive=case,
                             whole_word=whole, regex=regex, backward=True)

    def closeEvent(self, event):
        if self._tab_manager.has_unsaved_changes():
            reply = QMessageBox.warning(
                self, tr("unsaved_title"), tr("unsaved_msg"),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if reply == QMessageBox.No:
                event.ignore()
                return

        # 关闭前停止后台线程，避免退出时 QThread 仍在使用已销毁对象
        try:
            self._ai_panel.stop()
        except Exception:
            pass
        if self._preview_worker is not None and self._preview_worker.isRunning():
            self._preview_worker.wait(2000)
        for worker in list(self._upload_workers):
            try:
                worker.wait(2000)
            except Exception:
                pass
        if self._find_dialog is not None:
            try:
                self._find_dialog.close()
            except RuntimeError:
                pass

        updates = {
            "window": {
                "width": self.width(),
                "height": self.height(),
                "x": self.x(),
                "y": self.y(),
            },
            "template": {"last_used": self._template_selector.current_template()},
            "outline_visible": self._outline_dock.isVisible(),
        }
        if self._ai_dock.isVisible():
            updates["window"]["ai_dock_width"] = self._ai_dock.width()
            updates["window"]["ai_dock_area"] = self._area_to_str(self.dockWidgetArea(self._ai_dock))
        if self._preview_dock.isVisible():
            updates["window"]["preview_dock_width"] = self._preview_dock.width()
        config_manager.update(updates)
        try:
            self._recovery_timer.stop()
            recovery.clear_session()
        except Exception:
            pass
        event.accept()
