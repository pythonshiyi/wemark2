from pathlib import Path

import pytest
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QWidget

from core.config import config_manager
from core.renderer import (
    render_html, build_wechat_html, build_export_html,
    _expand_toc, _fix_local_image_paths,
)
from core import image_hosting


# ───────────────────────── renderer ─────────────────────────

class TestRendererBasePath:
    def test_relative_image_resolved_with_base_path(self, tmp_path):
        img = tmp_path / "pic.png"
        img.write_bytes(b"x")
        html = render_html("![x](pic.png)", "default", str(tmp_path))
        assert img.as_uri() in html

    def test_relative_image_unchanged_without_base_path(self):
        html = render_html("![x](missing.png)", "default")
        assert 'src="missing.png"' in html

    def test_fix_local_image_paths_file_uri_unchanged(self, tmp_path):
        img = tmp_path / "a.png"
        img.write_bytes(b"x")
        src = f'<img src="{img.as_uri()}">'
        assert _fix_local_image_paths(src) == src

    def test_wechat_html_resolves_relative_image(self, tmp_path):
        img = tmp_path / "pic.png"
        img.write_bytes(b"x")
        html = build_wechat_html("![x](pic.png)", "default", base_path=str(tmp_path))
        assert "file://" in html and "pic.png" in html

    def test_export_html_contains_template_and_custom_css(self, tmp_path):
        config_manager.set("template.custom_css", "p { color: red; }")
        html = build_export_html("# T\n\nhello", "default", 540, str(tmp_path))
        assert html.startswith("<!DOCTYPE html>")
        assert "width:540px" in html
        assert "p { color: red; }" in html

    def test_toc_ignores_fenced_headings(self):
        md = "[TOC]\n\n# Real\n\n```\n# Fake\n```\n"
        out = _expand_toc(md)
        assert 'href="#real"' in out
        assert 'href="#fake"' not in out


# ───────────────────────── image hosting ─────────────────────────

class TestFileUriImageUpload:
    def test_file_uri_local_image_uploaded(self, monkeypatch, tmp_path):
        img = tmp_path / "图 片.png"
        img.write_bytes(b"x")
        config_manager.set("image_host.uploader", "catbox")
        called = []

        def fake_upload(path, timeout=30.0):
            called.append(path)
            return "https://files.catbox.moe/ok.png"

        monkeypatch.setattr(image_hosting, "upload_with_cache", fake_upload)
        html = f'<p><img src="{img.as_uri()}"></p>'
        new_html, uploaded, failed = image_hosting.replace_local_images(html)
        assert uploaded == 1 and failed == 0
        assert 'src="https://files.catbox.moe/ok.png"' in new_html
        assert called and Path(called[0]) == img

    def test_single_quoted_src_replaced(self, monkeypatch, tmp_path):
        img = tmp_path / "a.png"
        img.write_bytes(b"x")
        monkeypatch.setattr(image_hosting, "upload_with_cache",
                            lambda path, timeout=30.0: "https://h/a.png")
        html = f"<p><img src='{img}'></p>"
        new_html, uploaded, failed = image_hosting.replace_local_images(html)
        assert uploaded == 1 and failed == 0
        assert "src='https://h/a.png'" in new_html

    def test_file_uri_missing_file_is_skipped(self):
        html = '<img src="file:///no/such/file.png">'
        new_html, uploaded, failed = image_hosting.replace_local_images(html)
        assert uploaded == 0 and failed == 0
        assert new_html == html


# ───────────────────────── editor ─────────────────────────

def _editor_with(text=""):
    from ui.editor import Editor
    ed = Editor()
    if text:
        ed.setPlainText(text)
        c = ed.textCursor()
        c.movePosition(QTextCursor.End)
        ed.setTextCursor(c)
    return ed


class TestEditorConfigHonored:
    def test_auto_pair_can_be_disabled(self, qapp):
        config_manager.set("editor.auto_pair", False)
        ed = _editor_with()
        QTest.keyClick(ed, Qt.Key_ParenLeft)
        assert ed.toPlainText() == "("

    def test_typing_closing_bracket_skips_over_existing(self, qapp):
        ed = _editor_with()
        QTest.keyClick(ed, Qt.Key_ParenLeft)
        QTest.keyClick(ed, Qt.Key_ParenRight)
        assert ed.toPlainText() == "()"

    def test_apostrophe_inside_word_not_paired(self, qapp):
        ed = _editor_with("don")
        QTest.keyClick(ed, Qt.Key_Apostrophe)
        assert ed.toPlainText() == "don'"

    def test_quote_pairs_at_end_of_text(self, qapp):
        ed = _editor_with()
        QTest.keyClick(ed, Qt.Key_QuoteDbl)
        assert ed.toPlainText() == '""'
        assert ed.textCursor().position() == 1

    def test_snippet_expansion_can_be_disabled(self, qapp):
        config_manager.set("editor.snippet_expand", False)
        ed = _editor_with()
        for ch in "-->":
            QTest.keyClick(ed, ch)
        assert ed.toPlainText() == "-->"

    def test_indent_uses_configured_tab_width(self, qapp):
        config_manager.set("editor.tab_width", 2)
        ed = _editor_with("hello")
        c = ed.textCursor()
        c.setPosition(0)
        ed.setTextCursor(c)
        QTest.keyClick(ed, Qt.Key_Tab)
        assert ed.toPlainText() == "  hello"

    def test_reset_zoom_uses_configured_font_size(self, qapp):
        config_manager.set("editor.font_size", 12)
        ed = _editor_with("hello")
        ed.zoom_in()
        ed.reset_zoom()
        assert ed.font().pointSize() == 12

    def test_line_spacing_is_really_applied(self, qapp):
        ed = _editor_with("line 1\nline 2")
        ed.update_settings({"line_spacing": 2.0, "paragraph_spacing": "loose"})
        fmt = ed.document().firstBlock().blockFormat()
        assert abs(fmt.lineHeight() - 200.0) < 0.01
        assert abs(fmt.bottomMargin() - 10.0) < 0.01
        assert ed.document().isModified() is False


class TestEditorSearchAndFormat:
    def test_backward_search_wraps_around(self, qapp):
        ed = _editor_with("alpha beta alpha gamma alpha")
        assert ed.find_text_ext("alpha", backward=True) is True
        assert ed.textCursor().selectionStart() == 23
        assert ed.find_text_ext("alpha", backward=True) is True
        assert ed.textCursor().selectionStart() == 11
        assert ed.find_text_ext("alpha", backward=True) is True
        assert ed.textCursor().selectionStart() == 0
        # wrap to last occurrence
        assert ed.find_text_ext("alpha", backward=True) is True
        assert ed.textCursor().selectionStart() == 23

    def test_regex_whole_word_option(self, qapp):
        ed = _editor_with("foo foobar foo")
        assert ed.find_text_ext("foo", regex=True, whole_word=True) is True
        assert ed.textCursor().selectionStart() == 0
        assert ed.find_text_ext("foo", regex=True, whole_word=True) is True
        assert ed.textCursor().selectionStart() == 11

    def test_replace_all_case_insensitive_keeps_backslashes(self, qapp):
        ed = _editor_with("a A a")
        assert ed.find_replace_all("a", r"\1", case_sensitive=False) == 3
        assert ed.toPlainText() == r"\1 \1 \1"

    def test_replace_all_whole_word(self, qapp):
        ed = _editor_with("cat scatter cat")
        assert ed.find_replace_all("cat", "dog", whole_word=True) == 2
        assert ed.toPlainText() == "dog scatter dog"

    def test_regex_replace_one_supports_group_reference(self, qapp):
        ed = _editor_with("hello world")
        assert ed.find_replace_one(r"(\w+) (\w+)", r"\2 \1", regex=True) is True
        assert ed.toPlainText() == "world hello"

    def test_apply_heading_toggles_off(self, qapp):
        ed = _editor_with("# Title")
        c = ed.textCursor()
        c.setPosition(0)
        ed.setTextCursor(c)
        ed.apply_heading(1)
        assert ed.toPlainText() == "Title"

    def test_apply_heading_switches_level(self, qapp):
        ed = _editor_with("## Title")
        c = ed.textCursor()
        c.setPosition(0)
        ed.setTextCursor(c)
        ed.apply_heading(3)
        assert ed.toPlainText() == "### Title"

    def test_apply_list_on_empty_line_has_no_leading_newline(self, qapp):
        ed = _editor_with()
        ed.apply_list(False)
        assert ed.toPlainText() == "- "


# ───────────────────────── outline & highlighter ─────────────────────────

class TestOutlineAndHighlighter:
    def test_outline_ignores_headings_in_code_fence(self, qapp):
        from ui.outline_panel import OutlinePanel
        panel = OutlinePanel()
        panel.update_outline("# Real\n\n```\n# Fake\n```\n\n## Real 2")
        assert panel._tree.topLevelItemCount() == 1
        root = panel._tree.topLevelItem(0)
        assert root.text(0) == "Real"
        assert root.childCount() == 1
        assert root.child(0).text(0) == "Real 2"

    def test_highlighter_dark_palette_differs_from_light(self, qapp):
        from PySide6.QtGui import QTextDocument
        from ui.markdown_highlighter import MarkdownHighlighter, _LIGHT_COLORS, _DARK_COLORS
        doc = QTextDocument()
        doc.setPlainText("# Heading\n**bold**\n`code`")
        hl = MarkdownHighlighter(doc)
        assert hl._hdr_fmts[0].foreground().color().name() == _LIGHT_COLORS["heading"]
        hl.set_theme(True)
        assert hl._hdr_fmts[0].foreground().color().name() == _DARK_COLORS["heading"]
        assert hl._bold_fmt.foreground().color().name() == _DARK_COLORS["bold"]
        hl.set_theme(False)
        assert hl._hdr_fmts[0].foreground().color().name() == _LIGHT_COLORS["heading"]


# ───────────────────────── AI panel ─────────────────────────

class _Sig:
    def __init__(self):
        self.cbs = []

    def connect(self, cb):
        self.cbs.append(cb)

    def emit(self, *args):
        for cb in list(self.cbs):
            cb(*args)

    def disconnect(self):
        self.cbs.clear()


class _FakeWorker:
    def __init__(self, messages, parent=None):
        self.messages = messages
        self.chunk_received = _Sig()
        self.reasoning_chunk = _Sig()
        self.usage_received = _Sig()
        self.finished = _Sig()
        self.error_occurred = _Sig()

    def start(self):
        pass

    def isRunning(self):
        return False

    def stop(self):
        pass


def _bubbles(panel):
    from ui.ai_panel import ChatBubble
    out = []
    for i in range(panel._msg_layout.count()):
        item = panel._msg_layout.itemAt(i)
        if item and item.widget() and isinstance(item.widget(), ChatBubble):
            out.append(item.widget())
    return out


class TestAIPanelFixes:
    def test_delete_message_removes_paired_bubbles(self, qapp):
        from ui.ai_panel import AIPanel
        panel = AIPanel()
        panel._conversation_messages = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "q1"},
            {"role": "assistant", "content": "a1"},
            {"role": "user", "content": "q2"},
            {"role": "assistant", "content": "a2"},
        ]
        panel._load_messages(panel._conversation_messages)
        assert len(_bubbles(panel)) == 4
        panel._delete_message(_bubbles(panel)[1])
        assert [m["content"] for m in panel._conversation_messages] == ["sys", "q2", "a2"]
        assert len(_bubbles(panel)) == 2
        assert [b._conversation_index for b in _bubbles(panel)] == [1, 2]

    def test_regenerate_error_keeps_conversation(self, qapp, monkeypatch):
        import ui.ai_panel as ap_mod
        from ui.ai_panel import AIPanel
        monkeypatch.setattr(ap_mod, "AIStreamWorker", _FakeWorker)
        panel = AIPanel()
        panel._conversation_messages = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "q"},
            {"role": "assistant", "content": "old"},
        ]
        panel._load_messages(panel._conversation_messages)
        panel._regenerate(_bubbles(panel)[1])
        assert [m["content"] for m in panel._conversation_messages] == ["sys", "q", "old"]
        assert panel._pending_is_regenerate is True
        panel._on_error("boom")
        assert [m["content"] for m in panel._conversation_messages] == ["sys", "q", "old"]

    def test_regenerate_success_replaces_assistant(self, qapp, monkeypatch):
        import ui.ai_panel as ap_mod
        from ui.ai_panel import AIPanel
        monkeypatch.setattr(ap_mod, "AIStreamWorker", _FakeWorker)
        panel = AIPanel()
        panel._conversation_messages = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "q"},
            {"role": "assistant", "content": "old"},
        ]
        panel._load_messages(panel._conversation_messages)
        panel._regenerate(_bubbles(panel)[1])
        panel._on_chunk("new reply")
        panel._on_finished("new reply")
        assert [m["content"] for m in panel._conversation_messages] == ["sys", "q", "new reply"]

    def test_truncate_history_uses_config_turns(self, qapp):
        from ui.ai_panel import AIPanel
        config_manager.set("ai.max_conversation_turns", 2)
        panel = AIPanel()
        panel._conversation_messages = [{"role": "system", "content": "sys"}]
        for i in range(6):
            panel._conversation_messages.append({"role": "user", "content": f"u{i}"})
            panel._conversation_messages.append({"role": "assistant", "content": f"a{i}"})
        panel._truncate_history()
        # system + last 2 turns (4 messages)
        assert len(panel._conversation_messages) == 5
        assert panel._conversation_messages[0]["role"] == "system"
        assert panel._conversation_messages[-1]["content"] == "a5"

    def test_chat_bubble_markdown_shields_code_and_html(self):
        from ui.ai_panel import ChatBubble
        html = ChatBubble._render_markdown(
            "**bold** `<b>x</b>`\n\n```python\nprint('**x**')\n```\n- item\n[x](https://e.com)")
        assert "<b>bold</b>" in html
        assert "&lt;b&gt;x&lt;/b&gt;" in html.replace("<code", "").replace("</code>", "") or "&lt;b&gt;x&lt;/b&gt;" in html
        assert "<b>x</b>" not in html
        assert "print('**x**')" in html
        assert "• item" in html
        assert 'href="https://e.com"' in html

    def test_chat_bubble_blocks_unsafe_links(self):
        from ui.ai_panel import ChatBubble
        html = ChatBubble._render_markdown("[x](javascript:alert(1))")
        assert "<a " not in html

    def test_prompt_change_starts_new_conversation_id(self, qapp):
        from ui.ai_panel import AIPanel
        panel = AIPanel()
        old_id = panel._current_conv_id
        panel._conversation_messages = [
            {"role": "system", "content": "s"},
            {"role": "user", "content": "u"},
            {"role": "assistant", "content": "a"},
        ]
        panel._on_prompt_changed()
        assert panel._conversation_messages == []
        assert panel._current_conv_id and panel._current_conv_id != old_id

    def test_ensure_system_message_inserts_and_reindexes(self, qapp):
        from ui.ai_panel import AIPanel
        panel = AIPanel()
        panel._conversation_messages = [
            {"role": "user", "content": "u"},
            {"role": "assistant", "content": "a"},
        ]
        panel._load_messages(panel._conversation_messages)
        assert [b._conversation_index for b in _bubbles(panel)] == [0, 1]
        panel._ensure_system_message()
        assert panel._conversation_messages[0]["role"] == "system"
        assert [b._conversation_index for b in _bubbles(panel)] == [1, 2]

    def test_on_copy_fallback_uses_qt_clipboard(self, qapp):
        from ui.ai_panel import AIPanel
        from PySide6.QtWidgets import QApplication
        panel = AIPanel()
        panel._on_copy("clip-text")
        assert QApplication.clipboard().text() == "clip-text"

    def test_context_collect_modes_and_truncation(self, qapp):
        from ui.ai_panel import AIPanel
        panel = AIPanel()
        panel.set_context_getter(lambda: "选中文本")
        panel.set_document_getter(lambda: "文档内容" * 300)
        kind, text, truncated = panel._collect_context()
        assert kind == "selected" and text == "选中文本" and truncated is False
        combo = panel._context_scope_combo
        combo.setCurrentIndex(combo.findData("document"))
        assert config_manager.get("ai.context_scope") == "document"
        config_manager.set("ai.context_max_chars", 600)
        kind, text, truncated = panel._collect_context()
        assert kind == "document" and truncated is True and len(text) == 600
        assert "…" in text
        combo.setCurrentIndex(combo.findData("off"))
        assert panel._collect_context() == ("", "", False)
        combo.setCurrentIndex(combo.findData("selection"))
        panel.set_context_getter(lambda: "")
        assert panel._collect_context() == ("", "", False)

    def test_send_includes_document_context_without_selection(self, qapp, monkeypatch):
        import ui.ai_panel as ap_mod
        from ui.ai_panel import AIPanel
        monkeypatch.setattr(ap_mod, "AIStreamWorker", _FakeWorker)
        monkeypatch.setattr(ap_mod.ai_client, "_client", object())
        panel = AIPanel()
        panel.set_context_getter(lambda: "")
        panel.set_document_getter(lambda: "# 文档标题\n\n正文内容")
        panel._context_scope_combo.setCurrentIndex(
            panel._context_scope_combo.findData("smart"))
        panel._input.setPlainText("帮我总结")
        panel._send()
        content = panel._conversation_messages[-1]["content"]
        assert "当前文档全文" in content and "文档标题" in content
        assert "帮我总结" in content

    def test_skill_execution_uses_prompt_library(self, qapp, monkeypatch):
        import ui.ai_panel as ap_mod
        from ui.ai_panel import AIPanel
        captured = {}

        class W(_FakeWorker):
            def __init__(self, messages, parent=None):
                captured["messages"] = messages
                super().__init__(messages, parent)

        monkeypatch.setattr(ap_mod, "AIStreamWorker", W)
        panel = AIPanel()
        panel._conversation_messages = [{"role": "system", "content": "sys"}]
        ok = panel.execute_skill("builtin_wechat_headline", "", "# 文章标题\n正文")
        assert ok is True
        assert captured["messages"][0]["role"] == "system"
        assert "微信公众号" in captured["messages"][0]["content"]
        assert captured["messages"][1]["content"] == "# 文章标题\n正文"
        assert panel._pending_bubble._action_type == "skill:builtin_wechat_headline"
        panel._on_chunk("生成的标题")
        panel._on_action_finished("生成的标题")
        assert panel._conversation_messages[-1]["role"] == "assistant"
        assert "生成的标题" in panel._conversation_messages[-1]["content"]

    def test_skill_menu_groups_prompts_by_category(self, qapp):
        from ui.ai_panel import AIPanel
        panel = AIPanel()
        menu = panel.build_skill_menu()
        titles = [a.text() for a in menu.actions()]
        assert "公众号" in titles and "写作" in titles
        assert "角色" not in titles
        sub = next(a.menu() for a in menu.actions() if a.text() == "公众号")
        assert any(a.text() == "公众号标题" for a in sub.actions())
        menu.deleteLater()

    def test_send_passes_web_search_and_title_on_first_turn(self, qapp, monkeypatch):
        import ui.ai_panel as ap_mod
        from ui.ai_panel import AIPanel
        monkeypatch.setattr(ap_mod, "AIStreamWorker", _FakeWorker)
        monkeypatch.setattr(ap_mod.ai_client, "_client", object())
        panel = AIPanel()
        panel._web_btn.setChecked(True)
        panel._input.setPlainText("第一问")
        panel._send()
        assert panel._worker.web_search is True
        assert panel._worker.enable_title is True
        panel._on_chunk("回答")
        panel._on_finished("回答")
        panel._input.setPlainText("第二问")
        panel._send()
        assert panel._worker.enable_title is False
        panel._on_chunk("回答2")
        panel._on_finished("回答2")

    def test_meta_title_and_tool_metadata_are_persisted(self, qapp, monkeypatch):
        import ui.ai_panel as ap_mod
        from ui.ai_panel import AIPanel
        from core import conversation_manager as cm
        monkeypatch.setattr(ap_mod, "AIStreamWorker", _FakeWorker)
        monkeypatch.setattr(ap_mod.ai_client, "_client", object())
        panel = AIPanel()
        panel._current_conv_id = "conv_meta_test"
        panel._input.setPlainText("带联网的问题")
        panel._send()
        panel._on_meta({
            "title": "自动生成的标题",
            "server_tool_calls": [{"type": "deepseek_read_url", "kind": "read_link"}],
            "annotations": [{"type": "url_citation"}],
            "reasoning_content": "思考内容",
        })
        panel._on_chunk("最终回答")
        panel._on_finished("最终回答")
        assert panel._current_conv_title == "自动生成的标题"
        last = panel._conversation_messages[-1]
        assert last["server_tool_calls"] == [
            {"type": "deepseek_read_url", "kind": "read_link"}]
        assert last["reasoning_content"] == "思考内容"
        api_msgs = panel._api_messages()
        assert api_msgs[-1]["server_tool_calls"] == last["server_tool_calls"]
        convs = cm.list_conversations()
        meta_conv = next(c for c in convs if c["id"] == "conv_meta_test")
        assert meta_conv["title"] == "自动生成的标题"
        saved = cm.load_conversation("conv_meta_test")
        assert saved[-1]["annotations"] == [{"type": "url_citation"}]

    def test_image_attachment_converted_to_data_url_and_cleared(
            self, qapp, monkeypatch, tmp_path):
        from PySide6.QtGui import QImage, QColor
        import ui.ai_panel as ap_mod
        from ui.ai_panel import AIPanel
        monkeypatch.setattr(ap_mod, "AIStreamWorker", _FakeWorker)
        monkeypatch.setattr(ap_mod.ai_client, "_client", object())
        img = tmp_path / "pic.png"
        im = QImage(8, 8, QImage.Format_RGB32)
        im.fill(QColor("#ff0000"))
        assert im.save(str(img))
        bad = tmp_path / "note.txt"
        bad.write_text("x", encoding="utf-8")
        config_manager.set("ai.image_detail", "low")
        panel = AIPanel()
        assert panel._add_attachment(str(tmp_path / "missing.png")) is False
        assert panel._add_attachment(str(bad)) is False
        assert panel._add_attachment(str(img)) is True
        assert len(panel._attachments) == 1
        assert panel._attach_bar.isHidden() is False
        panel._input.setPlainText("请描述这张图")
        panel._send()
        assert panel._attachments == []
        assert panel._attach_bar.isHidden() is True
        sent = panel._worker.messages[-1]["content"]
        assert isinstance(sent, list) and sent[0]["type"] == "text"
        block = sent[1]
        assert block["type"] == "image_url"
        assert block["image_url"]["url"].startswith("data:image/png;base64,")
        assert block["image_url"]["detail"] == "low"
        stored = panel._conversation_messages[-1]["content"]
        assert stored[1]["type"] == "local_image"
        assert stored[1]["path"] == str(img)
        assert "图片" in panel._message_display_text(
            panel._conversation_messages[-1])
        panel._on_chunk("红色方块")
        panel._on_finished("红色方块")

    def test_ai_state_machine_and_tool_event(self, qapp, monkeypatch):
        import ui.ai_panel as ap_mod
        from ui.ai_panel import AIPanel
        monkeypatch.setattr(ap_mod, "AIStreamWorker", _FakeWorker)
        monkeypatch.setattr(ap_mod.ai_client, "_client", object())
        panel = AIPanel()
        panel._input.setPlainText("查一下")
        panel._send()
        assert panel._ai_state == "thinking"
        panel._on_reasoning_chunk("分析")
        assert panel._ai_state == "thinking"
        panel._on_tool_event({"type": "call_started",
                              "name": "deepseek_web_search",
                              "action": "search"})
        assert panel._ai_state == "tool"
        assert "搜索" in panel._ai_state_label.text()
        panel._on_tool_event({"type": "call_completed"})
        assert panel._ai_state == "tool"
        panel._on_chunk("结果")
        assert panel._ai_state == "streaming"
        panel._on_finished("结果")
        assert panel._ai_state == "idle"
        assert panel._ai_state_label.isHidden() is True

    def test_chat_bubble_renders_citations_and_blocks_unsafe(self, qapp):
        from ui.ai_panel import ChatBubble
        bubble = ChatBubble("", False)
        bubble.set_text("回答正文")
        bubble.set_citations([
            {"type": "url_citation", "url_citation": {
                "url": "https://example.com/a", "title": "来源 A"}},
            {"type": "url_citation", "url": "https://example.com/b"},
            {"type": "url_citation", "url": "javascript:alert(1)"},
        ])
        text = bubble.label.text()
        assert "回答正文" in text
        assert "参考来源" in text
        assert "https://example.com/a" in text
        assert "https://example.com/b" in text
        assert "javascript:" not in text

    def test_document_attachment_sends_file_block(
            self, qapp, monkeypatch, tmp_path):
        import ui.ai_panel as ap_mod
        from ui.ai_panel import AIPanel
        monkeypatch.setattr(ap_mod, "AIStreamWorker", _FakeWorker)
        monkeypatch.setattr(ap_mod.ai_client, "_client", object())
        doc = tmp_path / "report.pdf"
        doc.write_bytes(b"%PDF-1.4")
        panel = AIPanel()
        panel._doc_attachments.append({
            "path": str(doc), "name": "report.pdf", "status": "ready",
            "file_id": "file-api-123", "error": "",
            "purpose": "rich_layout_recognition",
        })
        panel._refresh_attach_bar()
        assert panel._attach_bar.isHidden() is False
        panel._input.setPlainText("总结这个文档")
        panel._send()
        assert panel._doc_attachments == []
        sent = panel._worker.messages[-1]["content"]
        assert sent[0]["type"] == "text"
        assert sent[1] == {"type": "file", "file_id": "file-api-123"}
        stored = panel._conversation_messages[-1]["content"]
        assert stored[1]["type"] == "file"
        assert stored[1]["file_id"] == "file-api-123"
        panel._on_chunk("文档摘要")
        panel._on_finished("文档摘要")

    def test_paste_image_from_clipboard(self, qapp):
        from PySide6.QtGui import QImage, QColor
        from PySide6.QtWidgets import QApplication
        from ui.ai_panel import AIPanel
        im = QImage(4, 4, QImage.Format_RGB32)
        im.fill(QColor("#00ff00"))
        QApplication.clipboard().setImage(im)
        panel = AIPanel()
        assert panel._paste_image_from_clipboard() is True
        assert len(panel._attachments) == 1
        assert panel._attachments[0]["path"].endswith(".png")

    def test_usage_detail_enriches_token_summary(self, qapp):
        from types import SimpleNamespace
        from ui.ai_panel import AIPanel
        from core.i18n import tr, load_language
        load_language("zh-CN")
        panel = AIPanel()
        usage = SimpleNamespace(
            prompt_tokens=100, completion_tokens=50, cached_tokens=60,
            reasoning_tokens=30, search_count=2, fetch_count=1,
        )
        panel._on_usage(100, 50)
        panel._on_usage_detail(usage)
        text = panel._token_summary_label.text()
        assert tr("usage_cached", tokens=60) in text
        assert tr("usage_reasoning", tokens=30) in text
        assert tr("usage_search", count=3) in text


# ───────────────────────── tabs & settings ─────────────────────────

class TestTabAndSettingsFixes:
    def test_add_tab_with_content_is_not_modified(self, qapp):
        from ui.tab_manager import TabManager
        tm = TabManager()
        ed = tm.add_tab("file.md", "# Hello\nWorld")
        assert ed.get_markdown() == "# Hello\nWorld"
        assert tm.get_current_tab().is_modified() is False

    def test_switching_to_untitled_emits_empty_file_path(self, qapp):
        from ui.tab_manager import TabManager
        tm = TabManager()
        tm.add_tab("a.md", "a")
        tm.set_tab_file_path("/tmp/a.md")
        tm.add_tab("b.md", "b")
        paths = []
        tm.file_changed.connect(paths.append)
        tm._tab_bar.setCurrentIndex(0)
        assert paths and paths[-1] == "/tmp/a.md"
        tm.add_tab("untitled", "c")
        assert paths[-1] == ""
        tm._tab_bar.setCurrentIndex(0)
        tm._tab_bar.setCurrentIndex(2)
        assert paths[-1] == ""

    def test_closing_current_tab_emits_new_editor(self, qapp):
        from ui.tab_manager import TabManager
        tm = TabManager()
        e1 = tm.add_tab("one", "1")
        tm.add_tab("two", "2")
        editors = []
        tm.editor_changed.connect(editors.append)
        assert tm._close_tab(1) is True
        assert editors and editors[-1] is e1
        assert tm.count() == 1

    def test_settings_dialog_saves_all_sections(self, qapp):
        from ui.settings_dialog import SettingsDialog
        dlg = SettingsDialog()
        dlg._font_size.setValue(18)
        dlg._theme.setCurrentIndex(dlg._theme.findData("dark"))
        dlg._outline_default.setChecked(True)
        dlg._custom_css.setPlainText("p{color:red}")
        dlg._ai_api_mode.setCurrentIndex(
            dlg._ai_api_mode.findData("chat_completions"))
        dlg._ai_context_max.setValue(8000)
        dlg._ai_timeout.setValue(150)
        dlg._ai_auto_title.setChecked(False)
        dlg._ai_safety.setChecked(True)
        dlg._ai_image_detail.setCurrentIndex(
            dlg._ai_image_detail.findData("low"))
        dlg._ai_doc_mode.setCurrentIndex(
            dlg._ai_doc_mode.findData("text_recognition"))
        dlg._save()
        assert config_manager.get("editor.font_size") == 18
        assert config_manager.get("theme") == "dark"
        assert config_manager.get("outline_visible") is True
        assert config_manager.get("template.custom_css") == "p{color:red}"
        assert config_manager.get("ai.api_mode") == "chat_completions"
        assert config_manager.get("ai.context_max_chars") == 8000
        assert config_manager.get("ai.request_timeout") == 150
        assert config_manager.get("ai.deepseek_auto_title") is False
        assert config_manager.get("ai.deepseek_safety_check") == "high"
        assert config_manager.get("ai.image_detail") == "low"
        assert config_manager.get("ai.document_parse_mode") == "text_recognition"

    def test_test_connection_uses_configured_api_mode(self, qapp, monkeypatch):
        from PySide6.QtWidgets import QMessageBox
        from ui.settings_dialog import SettingsDialog
        captured = {}

        class FakeClient:
            def __init__(self, cfg):
                captured["cfg"] = cfg

            def chat(self, messages, **kwargs):
                captured["messages"] = messages
                return object()

        monkeypatch.setattr("core.ai_client.AIClient", FakeClient)
        monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
        monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
        dlg = SettingsDialog()
        dlg._ai_key.setText("sk-test")
        dlg._ai_url.setText("https://opencode.ai/zen/go/v1/")
        dlg._ai_model.setEditText("gpt-test")
        dlg._ai_api_mode.setCurrentIndex(
            dlg._ai_api_mode.findData("chat_completions"))
        dlg._ai_timeout.setValue(180)
        dlg._test_connection()
        assert captured["cfg"]["base_url"] == "https://opencode.ai/zen/go/v1/"
        assert captured["cfg"]["api_mode"] == "chat_completions"
        assert captured["cfg"]["model"] == "gpt-test"
        assert captured["cfg"]["request_timeout"] == 180
        assert captured["messages"] == [{"role": "user", "content": "Hi"}]


class TestNewTemplateSet:
    EXPECTED = {
        "default", "jade", "paper", "magazine", "news", "tech", "academic",
        "minimal", "card", "sunset", "ocean", "lavender", "ink", "business", "course",
    }

    def test_exactly_fifteen_new_templates(self):
        from core.renderer import get_template_names
        assert set(get_template_names()) == self.EXPECTED

    def test_template_selector_matches_files(self):
        from ui.template_selector import TEMPLATE_ORDER, TEMPLATE_LABELS, TEMPLATE_DESCRIPTIONS
        assert set(TEMPLATE_ORDER) == self.EXPECTED
        assert set(TEMPLATE_LABELS) == self.EXPECTED
        assert set(TEMPLATE_DESCRIPTIONS) == self.EXPECTED

    @pytest.mark.parametrize("name", sorted(EXPECTED))
    def test_each_template_styles_core_elements(self, name):
        from core.renderer import _load_template
        t = _load_template(name)
        assert t.get("h1") and "font-size" in t["h1"]
        assert "_page_style" in t and "body{" in t["_page_style"]
        assert t.get("blockquote") and t.get("table") and t.get("pre")


class TestExportFallback:
    def test_pdf_and_image_fallback_render(self, qapp, tmp_path):
        from PySide6.QtGui import QPixmap
        from ui.export_dialog import ExportDialog
        md = "# 标题\n\n正文 **加粗**\n\n> 引用\n\n| A | B |\n|---|---|\n| 1 | 2 |\n"
        dlg = ExportDialog(None, md, "jade")
        pdf = tmp_path / "out.pdf"
        dlg._export_pdf_fallback(str(pdf))
        assert pdf.exists() and pdf.stat().st_size > 500
        assert pdf.read_bytes()[:4] == b"%PDF"
        png = tmp_path / "out.png"
        dlg._export_image_fallback(str(png))
        pix = QPixmap(str(png))
        assert not pix.isNull()
        assert pix.width() >= 1000 and pix.height() > 100

    def test_export_fallback_supports_large_doc(self, qapp, tmp_path):
        from ui.export_dialog import ExportDialog
        dlg = ExportDialog(None, "# T\n\nhello", "jade")
        pdf = tmp_path / "ok.pdf"
        dlg._export_pdf_fallback(str(pdf))
        assert pdf.exists()
        png = tmp_path / "ok.png"
        dlg._export_image_fallback(str(png))
        assert png.exists()

    def test_cancel_token_and_canvas_guard(self, qapp, tmp_path):
        from ui import web_export
        token = web_export.CancelToken()
        token.cancel()
        assert token.is_cancelled() is True
        with pytest.raises(web_export.ExportCancelled):
            token.raise_if_cancelled()
        with pytest.raises(web_export.WebExportError):
            web_export._check_canvas_size(20000, 20000)
        with pytest.raises(web_export.ExportCancelled):
            web_export.export_pdf("<html></html>", str(tmp_path / "x.pdf"),
                                  cancel_token=token)

    def test_export_dialog_cancel_button_state(self, qapp):
        from ui.export_dialog import ExportDialog
        from ui import web_export
        dlg = ExportDialog(None, "# T\n\nhi", "default")
        assert hasattr(dlg, "_cancel_btn")
        dlg._set_busy(True)
        assert dlg._cancel_btn.isHidden() is False
        assert dlg._exporting is True
        dlg._cancel_token = web_export.CancelToken()
        dlg._cancel_export()
        assert dlg._cancel_token.is_cancelled() is True
        dlg._set_busy(False)
        assert dlg._cancel_btn.isHidden() is True
        assert dlg._exporting is False

    def test_web_export_layout_and_base_url(self, qapp, tmp_path):
        from ui import web_export
        layout = web_export._a4_layout()
        assert layout.pageSize().isValid()
        assert web_export._base_url(str(tmp_path)).isLocalFile()
        assert web_export._READY_JS.strip().startswith("(function")

    def test_tile_offsets_clamp_last_screen(self):
        from ui.web_export import _tile_offsets
        offsets = _tile_offsets(15000, 1400)
        assert offsets[:10] == list(range(0, 14000, 1400))
        # 最后一屏必须贴底滚动（13600），否则浏览器会夹紧滚动值导致拼接错位
        assert offsets[-1] == 13600
        assert _tile_offsets(14000, 1400)[-1] == 12600
        assert _tile_offsets(300, 1400) == [0]


class TestUIDesignSystem:
    def test_stylesheets_define_design_roles(self):
        from core.theme import get_stylesheet
        light = get_stylesheet("light")
        dark = get_stylesheet("dark")
        assert light != dark
        for sheet in (light, dark):
            assert 'QPushButton[role="primary"]' in sheet
            assert 'QPushButton[role="tool"]' in sheet
            assert 'QLabel[role="bubbleUser"]' in sheet
            assert "QToolBar#AppToolBar" in sheet
            assert "QTabBar#DocTabBar" in sheet

    def test_build_palette_matches_theme(self, qapp):
        from core.theme import build_palette, colors
        from PySide6.QtGui import QPalette, QColor
        for theme in ("light", "dark"):
            p = build_palette(theme)
            assert p.color(QPalette.Window) == QColor(colors(theme)["bg"])
            assert p.color(QPalette.WindowText) == QColor(colors(theme)["text"])

    def test_settings_dialog_consolidated_to_four_tabs(self, qapp):
        from PySide6.QtWidgets import QTabWidget
        from ui.settings_dialog import SettingsDialog
        dlg = SettingsDialog()
        tabs = dlg.findChild(QTabWidget)
        assert tabs is not None and tabs.count() == 4

    def test_theme_icons_exist_and_are_referenced(self):
        from core import theme
        icon_dir = Path(theme.__file__).resolve().parent.parent / "assets" / "icons"
        for name in ("app.svg", "close.svg", "check.svg", "chevron-down.svg", "chevron-up.svg"):
            assert (icon_dir / name).exists(), name
        for mode in ("light", "dark"):
            sheet = theme.get_stylesheet(mode)
            assert "check.svg" in sheet and "chevron-down.svg" in sheet
            assert 'role="tool"' in sheet and 'role="primary"' in sheet

    def test_ai_welcome_quick_action_chips_emit(self, qapp):
        from PySide6.QtWidgets import QPushButton
        from ui.ai_panel import AIPanel
        panel = AIPanel()
        chips = [b for b in panel.findChildren(QPushButton) if b.property("role") == "chip"]
        assert len(chips) == 4
        received = []
        panel.quick_action_requested.connect(received.append)
        chips[0].click()
        assert received == ["continue_writing"]

    def test_export_dialog_options_no_duplicate_wechat(self, qapp):
        from PySide6.QtWidgets import QPushButton
        from ui.export_dialog import ExportDialog
        dlg = ExportDialog(None, "# T\n\nhi", "default")
        options = [b.text() for b in dlg.findChildren(QPushButton) if b.property("role") == "option"]
        assert len(options) == 4
        assert any("PDF" in t for t in options)
        assert any("PNG" in t for t in options)
        assert any("HTML" in t for t in options)
        assert not any("公众号" in t for t in options)


class TestMainWindowSettingsApply:
    @pytest.fixture
    def window(self, qapp, monkeypatch):
        import ui.main_window as mw

        class DummyPreview(QWidget):
            scroll_percent_changed = Signal(float)

            def display_html(self, html, base_path=None):
                pass

            def set_scroll_percent(self, pct):
                pass

            def capture_to_clipboard(self, *a, **k):
                pass

        monkeypatch.setattr(mw, "Preview", DummyPreview)
        w = mw.MainWindow()
        w._preview_timer.stop()
        yield w
        w._preview_timer.stop()
        if w._preview_worker is not None and w._preview_worker.isRunning():
            w._preview_worker.wait(2000)
        w._tab_manager.has_unsaved_changes = lambda: False
        w.close()

    def test_apply_settings_changes_updates_ui(self, window):
        config_manager.update({
            "editor": {"font_size": 18, "auto_save_interval": 30, "auto_save": True},
            "theme": "dark",
            "outline_visible": True,
        })
        window._apply_settings_changes()
        assert window._editor.font().pointSize() == 18
        assert not window._outline_dock.isHidden()
        assert window._auto_save_timer.interval() == 30000
        assert window._editor.highlighter._dark is True
        assert window._menu_show_line_nums.isChecked() is True

    def test_show_settings_applies_without_attribute_error(self, window, monkeypatch):
        import ui.main_window as mw

        class FakeDialog:
            def __init__(self, parent=None):
                pass

            def setWindowModality(self, mode):
                pass

            def exec(self):
                config_manager.set("editor.font_size", 20)
                return 1

            def deleteLater(self):
                pass

        monkeypatch.setattr(mw, "SettingsDialog", FakeDialog)
        window._show_settings()
        assert window._editor.font().pointSize() == 20

    def test_title_resets_when_switching_to_untitled(self, window, tmp_path):
        p = tmp_path / "a.md"
        p.write_text("# A\n", encoding="utf-8")
        window._open_path(str(p))
        assert window.windowTitle().startswith("a.md")
        window._tab_manager.add_tab("untitled")
        assert window.windowTitle() == "微墨 WeMark"

    def test_opening_gbk_file(self, window, tmp_path):
        p = tmp_path / "gbk.md"
        p.write_bytes("# 标题\n\n中文内容".encode("gb18030"))
        window._open_path(str(p))
        assert "中文内容" in window._editor.get_markdown()
        assert window._tab_manager.get_current_tab().is_modified() is False

    def test_outline_tabified_with_ai_dock(self, window):
        window.show()
        window._outline_dock.setVisible(True)
        window._outline_dock.raise_()
        tabified = window.tabifiedDockWidgets(window._ai_dock)
        assert window._outline_dock in tabified
