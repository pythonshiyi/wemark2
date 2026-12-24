from PySide6.QtCore import Qt as _Qt
from PySide6.QtGui import QFont, QCursor
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QTabWidget, QWidget, QFrame,
    QLabel, QLineEdit, QSpinBox, QComboBox, QDoubleSpinBox,
    QPushButton, QFormLayout, QGroupBox, QCheckBox, QMessageBox,
    QPlainTextEdit, QScrollArea, QApplication,
)

from core.config import config_manager
from core.i18n import tr, set_language
from core.ai_client import ai_client


class SettingsDialog(QDialog):
    """设置中心：按「AI 助手 / 编辑器 / 外观与排版 / 图床」四个主题分组。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("settings"))
        self.setObjectName("SettingsDialog")
        self.setMinimumSize(660, 560)
        self.resize(720, 740)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(10)

        header = QLabel(f"⚙  {tr('settings')}")
        header.setProperty("role", "dialogTitle")
        layout.addWidget(header)
        sections = QLabel("  ·  ".join([
            tr("settings_tab_ai"), tr("settings_tab_editor"),
            tr("settings_tab_appearance"), tr("settings_tab_image_host"),
        ]))
        sections.setProperty("role", "dialogDesc")
        layout.addWidget(sections)

        tabs = QTabWidget()
        tabs.setDocumentMode(True)
        tabs.addTab(self._wrap_scroll(self._create_ai_tab()), tr("settings_tab_ai"))
        tabs.addTab(self._wrap_scroll(self._create_editor_tab()), tr("settings_tab_editor"))
        tabs.addTab(self._wrap_scroll(self._create_appearance_tab()), tr("settings_tab_appearance"))
        tabs.addTab(self._wrap_scroll(self._create_image_host_tab()), tr("settings_tab_image_host"))
        layout.addWidget(tabs, 1)

        btn_layout = QHBoxLayout()
        btn_layout.addStretch()
        cancel_btn = QPushButton(tr("settings_cancel"))
        cancel_btn.setProperty("role", "outline")
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton(tr("settings_save"))
        save_btn.setProperty("role", "accent")
        save_btn.setDefault(True)
        save_btn.clicked.connect(self._save)
        btn_layout.addWidget(cancel_btn)
        btn_layout.addWidget(save_btn)
        layout.addLayout(btn_layout)

        self._load()

    @staticmethod
    def _wrap_scroll(widget: QWidget) -> QScrollArea:
        area = QScrollArea()
        area.setObjectName("SettingsScroll")
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setHorizontalScrollBarPolicy(_Qt.ScrollBarAlwaysOff)
        area.setWidget(widget)
        return area

    @staticmethod
    def _form_group(title: str) -> tuple:
        group = QGroupBox(title)
        form = QFormLayout(group)
        form.setContentsMargins(14, 12, 14, 10)
        form.setSpacing(7)
        return group, form

    # ── AI 助手 ──

    def _create_ai_tab(self):
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(12)

        conn, cl = self._form_group(tr("settings_group_conn"))
        self._ai_key = QLineEdit()
        self._ai_key.setEchoMode(QLineEdit.Password)
        self._ai_key.setPlaceholderText("sk-...")
        cl.addRow(tr("settings_ai_key"), self._ai_key)

        self._ai_url = QLineEdit()
        self._ai_url.setPlaceholderText("https://api.deepseek.com")
        cl.addRow(tr("settings_ai_url"), self._ai_url)

        self._ai_api_mode = QComboBox()
        self._ai_api_mode.addItem(tr("settings_api_mode_auto"), "auto")
        self._ai_api_mode.addItem(tr("settings_api_mode_responses"), "responses")
        self._ai_api_mode.addItem(tr("settings_api_mode_chat"), "chat_completions")
        cl.addRow(tr("settings_api_mode"), self._ai_api_mode)

        model_row = QHBoxLayout()
        model_row.setSpacing(6)
        self._ai_model = QComboBox()
        self._ai_model.setEditable(True)
        self._ai_model.addItem("deepseek-flash", "deepseek-flash")
        self._ai_model.addItem("deepseek-v4-pro", "deepseek-v4-pro")
        model_row.addWidget(self._ai_model, 1)
        self._fetch_models_btn = QPushButton(tr("settings_fetch_models"))
        self._fetch_models_btn.setProperty("role", "outline")
        self._fetch_models_btn.clicked.connect(self._fetch_models)
        model_row.addWidget(self._fetch_models_btn)
        cl.addRow(tr("settings_ai_model"), model_row)

        test_btn = QPushButton(tr("settings_test_conn"))
        test_btn.setProperty("role", "outline")
        test_btn.clicked.connect(self._test_connection)
        cl.addRow("", test_btn)
        layout.addWidget(conn)

        params, pl = self._form_group(tr("settings_group_params"))
        self._ai_reasoning = QComboBox()
        self._ai_reasoning.addItem(tr("settings_reasoning_low"), "low")
        self._ai_reasoning.addItem(tr("settings_reasoning_high"), "high")
        self._ai_reasoning.addItem(tr("settings_reasoning_max"), "max")
        pl.addRow(tr("settings_reasoning_label"), self._ai_reasoning)

        self._ai_thinking = QCheckBox(tr("settings_thinking"))
        pl.addRow("", self._ai_thinking)

        self._ai_thinking_hint = QLabel(tr("settings_thinking_hint"))
        self._ai_thinking_hint.setProperty("role", "warning")
        self._ai_thinking_hint.setVisible(False)
        self._ai_thinking_hint.setWordWrap(True)
        pl.addRow("", self._ai_thinking_hint)
        self._ai_thinking.toggled.connect(self._on_thinking_toggled)

        self._ai_auto_title = QCheckBox(tr("settings_deepseek_auto_title"))
        self._ai_auto_title.setToolTip(tr("settings_deepseek_auto_title_tip"))
        self._ai_auto_title.setChecked(True)
        pl.addRow("", self._ai_auto_title)

        self._ai_safety = QCheckBox(tr("settings_deepseek_safety"))
        self._ai_safety.setToolTip(tr("settings_deepseek_safety_tip"))
        pl.addRow("", self._ai_safety)

        self._ai_image_detail = QComboBox()
        for key, data in (
            ("settings_image_detail_auto", "auto"),
            ("settings_image_detail_high", "high"),
            ("settings_image_detail_low", "low"),
            ("settings_image_detail_original", "original"),
        ):
            self._ai_image_detail.addItem(tr(key), data)
        self._ai_image_detail.setToolTip(tr("settings_image_detail_tip"))
        pl.addRow(tr("settings_image_detail"), self._ai_image_detail)

        self._ai_doc_mode = QComboBox()
        self._ai_doc_mode.addItem(tr("settings_document_parse_rich"),
                                  "rich_layout_recognition")
        self._ai_doc_mode.addItem(tr("settings_document_parse_text"),
                                  "text_recognition")
        self._ai_doc_mode.setToolTip(tr("settings_document_parse_tip"))
        pl.addRow(tr("settings_document_parse_mode"), self._ai_doc_mode)

        self._ai_temp = QDoubleSpinBox()
        self._ai_temp.setRange(0.0, 2.0)
        self._ai_temp.setSingleStep(0.1)
        self._ai_temp.setValue(1.3)
        pl.addRow("Temperature:", self._ai_temp)

        self._ai_top_p = QDoubleSpinBox()
        self._ai_top_p.setRange(0.0, 1.0)
        self._ai_top_p.setSingleStep(0.05)
        self._ai_top_p.setValue(1.0)
        pl.addRow("Top P:", self._ai_top_p)

        self._ai_max_tokens = QSpinBox()
        self._ai_max_tokens.setRange(1, 393216)
        self._ai_max_tokens.setSingleStep(1024)
        self._ai_max_tokens.setValue(65536)
        self._ai_max_tokens.setToolTip(tr("settings_max_tokens_tip"))
        pl.addRow("Max Tokens:", self._ai_max_tokens)

        self._ai_max_turns = QSpinBox()
        self._ai_max_turns.setRange(2, 100)
        self._ai_max_turns.setValue(20)
        self._ai_max_turns.setToolTip(tr("settings_max_turns_tip"))
        pl.addRow(tr("settings_max_turns"), self._ai_max_turns)

        self._ai_context_max = QSpinBox()
        self._ai_context_max.setRange(1000, 200000)
        self._ai_context_max.setSingleStep(1000)
        self._ai_context_max.setValue(12000)
        self._ai_context_max.setSuffix(tr("settings_context_suffix"))
        self._ai_context_max.setToolTip(tr("settings_context_tip"))
        pl.addRow(tr("settings_context_max"), self._ai_context_max)

        self._ai_timeout = QSpinBox()
        self._ai_timeout.setRange(10, 900)
        self._ai_timeout.setSingleStep(10)
        self._ai_timeout.setValue(120)
        self._ai_timeout.setSuffix(tr("settings_request_timeout_suffix"))
        self._ai_timeout.setToolTip(tr("settings_request_timeout_tip"))
        pl.addRow(tr("settings_request_timeout"), self._ai_timeout)
        layout.addWidget(params)
        layout.addStretch()
        return w

    # ── 编辑器（含专注/打字机） ──

    def _create_editor_tab(self):
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(12)

        font_group, fl = self._form_group(tr("settings_group_font"))
        self._font_family = QComboBox()
        self._font_family.setEditable(True)
        for f in ["Consolas", "Microsoft YaHei", "Courier New", "Monaco", "Fira Code", "JetBrains Mono"]:
            self._font_family.addItem(f)
        fl.addRow(tr("settings_font_family"), self._font_family)

        self._font_size = QSpinBox()
        self._font_size.setRange(10, 36)
        self._font_size.setValue(16)
        fl.addRow(tr("settings_font_size"), self._font_size)

        self._line_spacing = QDoubleSpinBox()
        self._line_spacing.setRange(1.0, 3.0)
        self._line_spacing.setSingleStep(0.1)
        self._line_spacing.setValue(1.8)
        fl.addRow(tr("settings_line_spacing"), self._line_spacing)
        layout.addWidget(font_group)

        behaviour, bl = self._form_group(tr("settings_group_behavior"))
        self._tab_width = QSpinBox()
        self._tab_width.setRange(2, 8)
        self._tab_width.setValue(4)
        self._tab_width.setSuffix(tr("settings_tab_suffix"))
        bl.addRow(tr("settings_tab_width"), self._tab_width)

        self._para_spacing = QComboBox()
        self._para_spacing.addItem(tr("settings_para_compact"), "compact")
        self._para_spacing.addItem(tr("settings_para_normal"), "normal")
        self._para_spacing.addItem(tr("settings_para_loose"), "loose")
        bl.addRow(tr("settings_para_spacing"), self._para_spacing)

        self._word_wrap = QCheckBox(tr("settings_word_wrap"))
        self._word_wrap.setChecked(True)
        bl.addRow("", self._word_wrap)
        self._auto_pair = QCheckBox(tr("settings_auto_pair"))
        self._auto_pair.setChecked(True)
        bl.addRow("", self._auto_pair)
        self._snippet_expand = QCheckBox(tr("settings_snippet"))
        self._snippet_expand.setChecked(True)
        bl.addRow("", self._snippet_expand)
        self._show_line_nums = QCheckBox(tr("settings_show_line_nums"))
        self._show_line_nums.setChecked(True)
        bl.addRow("", self._show_line_nums)
        layout.addWidget(behaviour)

        save_group, sl = self._form_group(tr("settings_group_autosave"))
        self._auto_save = QCheckBox(tr("settings_autosave"))
        sl.addRow("", self._auto_save)
        self._auto_save_interval = QSpinBox()
        self._auto_save_interval.setRange(10, 600)
        self._auto_save_interval.setValue(60)
        self._auto_save_interval.setSuffix(tr("settings_autosave_suffix"))
        self._auto_save_interval.setToolTip(tr("settings_autosave_tip"))
        sl.addRow(tr("settings_autosave_interval"), self._auto_save_interval)
        layout.addWidget(save_group)

        tw_group, tl = self._form_group(tr("settings_tab_typewriter"))
        self._focus_default = QCheckBox(tr("settings_focus_default"))
        tl.addRow("", self._focus_default)
        self._focus_opacity = QSpinBox()
        self._focus_opacity.setRange(30, 255)
        self._focus_opacity.setValue(160)
        self._focus_opacity.setToolTip(tr("settings_focus_opacity_tip"))
        tl.addRow(tr("settings_focus_opacity"), self._focus_opacity)
        self._scroll_default = QCheckBox(tr("settings_scroll_default"))
        tl.addRow("", self._scroll_default)
        self._scroll_pos = QSpinBox()
        self._scroll_pos.setRange(10, 90)
        self._scroll_pos.setValue(35)
        self._scroll_pos.setSuffix(" %")
        self._scroll_pos.setToolTip(tr("settings_scroll_pos_tip"))
        tl.addRow(tr("settings_scroll_pos"), self._scroll_pos)
        layout.addWidget(tw_group)
        layout.addStretch()
        return w

    # ── 外观与排版 ──

    def _create_appearance_tab(self):
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(12)

        general, gl = self._form_group(tr("settings_tab_general"))
        self._language = QComboBox()
        self._language.addItem(tr("settings_zh"), "zh-CN")
        self._language.addItem("English", "en-US")
        gl.addRow(tr("settings_language"), self._language)
        self._theme = QComboBox()
        self._theme.addItem(tr("settings_light"), "light")
        self._theme.addItem(tr("settings_dark"), "dark")
        gl.addRow(tr("settings_theme"), self._theme)
        self._outline_default = QCheckBox(tr("settings_outline_default"))
        gl.addRow("", self._outline_default)
        layout.addWidget(general)

        template_group, tl = self._form_group(tr("settings_tab_template"))
        self._default_template = QComboBox()
        from ui.template_selector import TEMPLATE_ORDER, TEMPLATE_LABELS
        for name in TEMPLATE_ORDER:
            self._default_template.addItem(TEMPLATE_LABELS.get(name, name), name)
        tl.addRow(tr("settings_default_template"), self._default_template)

        css_label = QLabel(tr("settings_custom_css"))
        css_label.setProperty("role", "muted")
        tl.addRow(css_label)
        hint = QLabel(tr("settings_custom_css_hint"))
        hint.setWordWrap(True)
        hint.setProperty("role", "warning")
        tl.addRow(hint)
        self._custom_css = QPlainTextEdit()
        self._custom_css.setObjectName("CssEditor")
        self._custom_css.setPlaceholderText(tr("settings_css_placeholder"))
        self._custom_css.setFont(QFont("Consolas", 11))
        self._custom_css.setMinimumHeight(170)
        tl.addRow(self._custom_css)
        layout.addWidget(template_group)
        return w

    # ── 图床 ──

    def _create_image_host_tab(self):
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(12)

        group, gl = self._form_group(tr("settings_group_image_host"))
        self._ih_uploader = QComboBox()
        self._ih_uploader.addItem(tr("settings_uploader_none"), "none")
        self._ih_uploader.addItem(tr("settings_uploader_catbox"), "catbox")
        self._ih_uploader.addItem(tr("settings_uploader_custom"), "custom")
        gl.addRow(tr("settings_image_uploader"), self._ih_uploader)

        self._ih_custom_url = QLineEdit()
        self._ih_custom_url.setPlaceholderText("https://your-host.com/upload")
        gl.addRow(tr("settings_custom_url"), self._ih_custom_url)

        self._ih_custom_field = QLineEdit("file")
        gl.addRow(tr("settings_custom_field"), self._ih_custom_field)

        self._ih_auto_insert = QCheckBox(tr("settings_auto_upload_insert"))
        gl.addRow("", self._ih_auto_insert)
        self._ih_auto_export = QCheckBox(tr("settings_auto_upload_export"))
        gl.addRow("", self._ih_auto_export)

        hint = QLabel(tr("settings_image_host_hint"))
        hint.setProperty("role", "hint")
        hint.setWordWrap(True)
        gl.addRow(hint)
        layout.addWidget(group)
        layout.addStretch()

        self._ih_uploader.currentIndexChanged.connect(self._on_uploader_changed)
        return w

    def _on_uploader_changed(self, index: int):
        is_custom = self._ih_uploader.itemData(index) == "custom"
        self._ih_custom_url.setEnabled(is_custom)
        self._ih_custom_field.setEnabled(is_custom)

    # ── 逻辑 ──

    def _on_thinking_toggled(self, checked: bool):
        self._ai_thinking_hint.setVisible(checked)
        self._ai_temp.setEnabled(not checked)
        self._ai_top_p.setEnabled(not checked)

    def _load(self):
        c = config_manager
        self._ai_key.setText(c.get("ai.api_key", ""))
        self._ai_url.setText(c.get("ai.base_url", "https://api.deepseek.com"))

        model = c.get("ai.model", "deepseek-flash")
        midx = self._ai_model.findData(model)
        if midx >= 0:
            self._ai_model.setCurrentIndex(midx)
        else:
            self._ai_model.setEditText(model)

        api_mode = c.get("ai.api_mode", "auto")
        mode_idx = self._ai_api_mode.findData(api_mode)
        if mode_idx >= 0:
            self._ai_api_mode.setCurrentIndex(mode_idx)

        effort = c.get("ai.reasoning_effort", "high")
        eidx = self._ai_reasoning.findData(effort)
        if eidx >= 0:
            self._ai_reasoning.setCurrentIndex(eidx)

        self._ai_thinking.setChecked(c.get("ai.thinking_enabled", True))
        self._ai_auto_title.setChecked(c.get("ai.deepseek_auto_title", True))
        self._ai_safety.setChecked(
            str(c.get("ai.deepseek_safety_check", "low")).lower() == "high")
        detail = str(c.get("ai.image_detail", "auto") or "auto").lower()
        didx = self._ai_image_detail.findData(detail)
        if didx >= 0:
            self._ai_image_detail.setCurrentIndex(didx)
        doc_mode = c.get("ai.document_parse_mode", "rich_layout_recognition")
        dmidx = self._ai_doc_mode.findData(doc_mode)
        if dmidx >= 0:
            self._ai_doc_mode.setCurrentIndex(dmidx)
        self._ai_temp.setValue(c.get("ai.temperature", 1.3))
        self._ai_top_p.setValue(c.get("ai.top_p", 1.0))
        self._ai_max_tokens.setValue(c.get("ai.max_tokens", 65536))
        self._ai_max_turns.setValue(c.get("ai.max_conversation_turns", 20))
        self._ai_context_max.setValue(int(c.get("ai.context_max_chars", 12000) or 12000))
        self._ai_timeout.setValue(int(c.get("ai.request_timeout", 120) or 120))

        family = c.get("editor.font_family", "Consolas")
        idx = self._font_family.findText(family)
        if idx >= 0:
            self._font_family.setCurrentIndex(idx)
        else:
            self._font_family.setEditText(family)

        self._font_size.setValue(c.get("editor.font_size", 16))
        self._line_spacing.setValue(c.get("editor.line_spacing", 1.8))
        self._tab_width.setValue(c.get("editor.tab_width", 4))
        self._word_wrap.setChecked(c.get("editor.word_wrap", True))
        self._auto_pair.setChecked(c.get("editor.auto_pair", True))
        self._snippet_expand.setChecked(c.get("editor.snippet_expand", True))
        self._show_line_nums.setChecked(c.get("editor.show_line_numbers", True))

        spacing = c.get("editor.paragraph_spacing", "normal")
        sidx = self._para_spacing.findData(spacing)
        if sidx >= 0:
            self._para_spacing.setCurrentIndex(sidx)

        self._auto_save.setChecked(c.get("editor.auto_save", True))
        self._auto_save_interval.setValue(c.get("editor.auto_save_interval", 60))

        self._focus_default.setChecked(c.get("typewriter.focus_mode", False))
        self._focus_opacity.setValue(c.get("typewriter.focus_opacity", 160))
        self._scroll_default.setChecked(c.get("typewriter.typewriter_scroll", False))
        self._scroll_pos.setValue(int(c.get("typewriter.scroll_position", 0.35) * 100))

        default_tmpl = c.get("template.default", "default")
        tidx = self._default_template.findData(default_tmpl)
        if tidx >= 0:
            self._default_template.setCurrentIndex(tidx)
        self._custom_css.setPlainText(c.get("template.custom_css", ""))

        lang = c.get("language", "zh-CN")
        lidx = self._language.findData(lang)
        if lidx >= 0:
            self._language.setCurrentIndex(lidx)

        theme = c.get("theme", "light")
        tidx = self._theme.findData(theme)
        if tidx >= 0:
            self._theme.setCurrentIndex(tidx)

        self._outline_default.setChecked(c.get("outline_visible", False))

        uploader = c.get("image_host.uploader", "none")
        uidx = self._ih_uploader.findData(uploader)
        if uidx >= 0:
            self._ih_uploader.setCurrentIndex(uidx)
        self._ih_custom_url.setText(c.get("image_host.custom_url", ""))
        self._ih_custom_field.setText(c.get("image_host.custom_field", "file"))
        self._ih_auto_insert.setChecked(c.get("image_host.auto_upload_on_insert", False))
        self._ih_auto_export.setChecked(c.get("image_host.auto_upload_on_export", True))
        self._on_uploader_changed(self._ih_uploader.currentIndex())

    def _save(self):
        updates = {
            "ai": {
                "api_key": self._ai_key.text().strip(),
                "base_url": self._ai_url.text().strip(),
                "model": self._ai_model.currentText().strip() or "deepseek-flash",
                "reasoning_effort": self._ai_reasoning.currentData(),
                "thinking_enabled": self._ai_thinking.isChecked(),
                "deepseek_auto_title": self._ai_auto_title.isChecked(),
                "deepseek_safety_check": "high" if self._ai_safety.isChecked() else "low",
                "image_detail": self._ai_image_detail.currentData() or "auto",
                "document_parse_mode": self._ai_doc_mode.currentData() or "rich_layout_recognition",
                "temperature": self._ai_temp.value(),
                "top_p": self._ai_top_p.value(),
                "max_tokens": self._ai_max_tokens.value(),
                "max_conversation_turns": self._ai_max_turns.value(),
                "api_mode": self._ai_api_mode.currentData() or "auto",
                "context_max_chars": self._ai_context_max.value(),
                "request_timeout": self._ai_timeout.value(),
            },
            "editor": {
                "font_family": self._font_family.currentText(),
                "font_size": self._font_size.value(),
                "line_spacing": self._line_spacing.value(),
                "tab_width": self._tab_width.value(),
                "word_wrap": self._word_wrap.isChecked(),
                "auto_pair": self._auto_pair.isChecked(),
                "snippet_expand": self._snippet_expand.isChecked(),
                "show_line_numbers": self._show_line_nums.isChecked(),
                "paragraph_spacing": self._para_spacing.currentData(),
                "auto_save": self._auto_save.isChecked(),
                "auto_save_interval": self._auto_save_interval.value(),
            },
            "typewriter": {
                "focus_mode": self._focus_default.isChecked(),
                "focus_opacity": self._focus_opacity.value(),
                "typewriter_scroll": self._scroll_default.isChecked(),
                "scroll_position": self._scroll_pos.value() / 100.0,
            },
            "template": {
                "default": self._default_template.currentData(),
                "custom_css": self._custom_css.toPlainText(),
            },
            "language": self._language.currentData(),
            "theme": self._theme.currentData(),
            "outline_visible": self._outline_default.isChecked(),
            "image_host": {
                "uploader": self._ih_uploader.currentData(),
                "custom_url": self._ih_custom_url.text().strip(),
                "custom_field": self._ih_custom_field.text().strip() or "file",
                "auto_upload_on_insert": self._ih_auto_insert.isChecked(),
                "auto_upload_on_export": self._ih_auto_export.isChecked(),
            },
        }
        config_manager.update(updates)
        set_language(self._language.currentData())
        ai_client.reload()
        self.accept()

    def _fetch_models(self):
        base_url = self._ai_url.text().strip()
        if not base_url:
            QMessageBox.warning(self, tr("settings_fetch_models"), tr("settings_fill_url"))
            return
        QApplication.setOverrideCursor(QCursor(_Qt.WaitCursor))
        QApplication.processEvents()
        try:
            models = ai_client.fetch_models(base_url, self._ai_key.text().strip())
        finally:
            QApplication.restoreOverrideCursor()
        if not models:
            QMessageBox.warning(self, tr("settings_fetch_models"),
                                tr("settings_fetch_models_failed"))
            return
        current = self._ai_model.currentText().strip()
        self._ai_model.blockSignals(True)
        self._ai_model.clear()
        for m in models:
            self._ai_model.addItem(m, m)
        if current and current in models:
            self._ai_model.setCurrentIndex(models.index(current))
        elif current:
            self._ai_model.setEditText(current)
        else:
            self._ai_model.setCurrentIndex(0)
        self._ai_model.blockSignals(False)
        QMessageBox.information(self, tr("settings_fetch_models"),
                                tr("settings_fetch_models_done").format(count=len(models)))

    def _test_connection(self):
        api_key = self._ai_key.text()
        base_url = self._ai_url.text()
        if not api_key:
            QMessageBox.warning(self, tr("settings_test_conn"), tr("settings_fill_key"))
            return
        if not base_url:
            QMessageBox.warning(self, tr("settings_test_conn"), tr("settings_fill_url"))
            return

        from core.ai_client import AIClient
        QApplication.setOverrideCursor(QCursor(_Qt.WaitCursor))
        QApplication.processEvents()
        try:
            model = self._ai_model.currentText().strip() or "deepseek-flash"
            thinking = self._ai_thinking.isChecked()
            cfg = {
                "api_key": api_key.strip(),
                "base_url": base_url.strip(),
                "model": model,
                "api_mode": self._ai_api_mode.currentData() or "auto",
                "temperature": self._ai_temp.value(),
                "top_p": self._ai_top_p.value(),
                "max_tokens": 64,
                "thinking_enabled": thinking,
                "reasoning_effort": self._ai_reasoning.currentData() or "high",
                "request_timeout": self._ai_timeout.value(),
            }
            client = AIClient(cfg)
            client.chat([{"role": "user", "content": "Hi"}], max_tokens=64)
            QApplication.restoreOverrideCursor()
            QMessageBox.information(self, tr("settings_test_conn"), tr("settings_test_ok"))
        except Exception as e:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, tr("settings_test_conn"), tr("settings_test_fail").format(error=str(e)))
