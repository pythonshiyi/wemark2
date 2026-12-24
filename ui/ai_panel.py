import base64
import html
import mimetypes
import os
import re
import threading
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, Signal, QThread, QTimer, QPoint
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QTextEdit,
    QPushButton, QScrollArea, QLabel, QFrame, QComboBox,
    QListWidget, QListWidgetItem, QMessageBox, QApplication, QCheckBox,
    QLineEdit, QPlainTextEdit, QFileDialog, QInputDialog, QMenu,
)
from PySide6.QtGui import QFont, QIcon, QPixmap

_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
_IMAGE_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}
_IMAGE_MAX_BYTES = 32 * 1024 * 1024
_IMAGE_BLOCK_CACHE: dict = {}


def _encode_local_image_block(path: str, detail: str = "auto"):
    p = Path(path)
    ext = p.suffix.lower()
    mime = _IMAGE_MIME.get(ext)
    if not mime:
        return None
    try:
        st = p.stat()
    except OSError:
        return None
    if not p.is_file() or st.st_size > _IMAGE_MAX_BYTES:
        return None
    if detail not in ("low", "high", "original", "auto"):
        detail = "auto"
    key = (str(p.resolve()), st.st_mtime_ns, st.st_size, detail)
    cached = _IMAGE_BLOCK_CACHE.get(key)
    if cached is not None:
        return dict(cached)
    try:
        b64 = base64.b64encode(p.read_bytes()).decode("ascii")
    except OSError:
        return None
    img_url = {"url": f"data:{mime};base64,{b64}", "detail": detail}
    block = {"type": "image_url", "image_url": img_url}
    if len(_IMAGE_BLOCK_CACHE) > 16:
        _IMAGE_BLOCK_CACHE.clear()
    _IMAGE_BLOCK_CACHE[key] = block
    return dict(block)


def _convert_content_for_api(content):
    """把对话中的 local_image 块转换为 OpenAI 兼容 image_url 数据块。"""
    if not isinstance(content, list):
        return content
    blocks = []
    for part in content:
        if not isinstance(part, dict):
            blocks.append(part)
            continue
        typ = part.get("type")
        if typ == "local_image":
            path = part.get("path", "")
            block = _encode_local_image_block(path, part.get("detail", "auto"))
            if block is not None:
                blocks.append(block)
            else:
                blocks.append({
                    "type": "text",
                    "text": tr("ai_image_lost", name=os.path.basename(path)),
                })
        elif typ == "file":
            block = {"type": "file"}
            if part.get("file_id"):
                block["file_id"] = part["file_id"]
            if part.get("file_data"):
                block["file_data"] = part["file_data"]
                if part.get("filename"):
                    block["filename"] = part["filename"]
            blocks.append(block)
        elif typ == "text":
            blocks.append({"type": "text", "text": str(part.get("text", ""))})
        else:
            blocks.append(part)
    return blocks if blocks else ""


def _content_display_text(content) -> str:
    if not isinstance(content, list):
        return str(content or "")
    texts = []
    image_count = 0
    doc_count = 0
    for part in content:
        if not isinstance(part, dict):
            continue
        typ = part.get("type")
        if typ == "text":
            texts.append(str(part.get("text", "")))
        elif typ in ("local_image", "image_url"):
            image_count += 1
        elif typ == "file":
            doc_count += 1
    text = "\n".join(t for t in texts if t)
    notes = []
    if image_count:
        notes.append(f"🖼 {tr('ai_image_count', count=image_count)}")
    if doc_count:
        notes.append(f"📄 {tr('ai_doc_count', count=doc_count)}")
    if notes:
        note_text = "\n".join(notes)
        text = f"{text}\n\n{note_text}" if text else note_text
    return text

from core.i18n import tr
from core.config import config_manager
from core.theme import colors as _theme_colors
from core.ai_client import (
    ai_client, classify_ai_error, format_ai_error,
    StreamCancelToken, StreamCancelled,
)
from core import conversation_manager as cm
from core.prompt_manager import prompt_manager, Prompt


class ChatBubble(QFrame):
    insert_clicked = Signal(str)
    new_tab_clicked = Signal(str)
    copy_clicked = Signal(str)
    delete_clicked = Signal(object)
    regenerate_clicked = Signal(object)

    def __init__(self, text: str, is_user: bool, reasoning: str = "", parent=None):
        super().__init__(parent)
        self._text = text
        self._is_user = is_user
        self._reasoning = reasoning
        self._pending_display = ""
        self._conversation_index = -1
        self._is_action = False
        self._action_type = ""
        self._citations: list = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 2)
        layout.setSpacing(4)

        self._display_timer = QTimer(self)
        self._display_timer.setSingleShot(True)
        self._display_timer.setInterval(60)
        self._display_timer.timeout.connect(self._apply_display)

        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        time_label = QLabel(datetime.now().strftime("%H:%M"))
        time_label.setProperty("role", "timestamp")

        self._delete_btn = QPushButton("×")
        self._delete_btn.setObjectName("BubbleDeleteBtn")
        self._delete_btn.setFixedSize(18, 18)
        self._delete_btn.setCursor(Qt.PointingHandCursor)
        self._delete_btn.setVisible(False)
        self._delete_btn.clicked.connect(lambda: self.delete_clicked.emit(self))

        if is_user:
            top_row.addStretch()
            top_row.addWidget(time_label)
            top_row.addWidget(self._delete_btn)
        else:
            top_row.addWidget(time_label)
            top_row.addWidget(self._delete_btn)
            top_row.addStretch()
        layout.addLayout(top_row)

        self._reasoning_toggle = None
        self._reasoning_text = None
        if not is_user:
            self._setup_reasoning_section(layout)

        self.label = QLabel(text)
        self.label.setWordWrap(True)
        self.label.setTextFormat(Qt.PlainText)
        self.label.setOpenExternalLinks(True)
        self.label.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self.label.setProperty("role", "bubbleUser" if is_user else "bubbleAssistant")

        wrapper = QHBoxLayout()
        if is_user:
            wrapper.addStretch()
        wrapper.addWidget(self.label)
        if not is_user:
            wrapper.addStretch()
        layout.addLayout(wrapper)

        if not is_user and text:
            self._setup_actions(layout)

        self._usage_label = None
        if not is_user:
            self._usage_label = QLabel()
            self._usage_label.setProperty("role", "usage")
            self._usage_label.setAlignment(Qt.AlignRight)
            self._usage_label.setVisible(False)
            layout.addWidget(self._usage_label)

    def _setup_reasoning_section(self, parent_layout):
        self._reasoning_toggle = QPushButton(f"💭 {tr('ai_thinking_toggle')}")
        self._reasoning_toggle.setProperty("role", "reasoningToggle")
        self._reasoning_toggle.setCursor(Qt.PointingHandCursor)
        self._reasoning_toggle.setVisible(False)

        self._reasoning_text = QLabel()
        self._reasoning_text.setWordWrap(True)
        self._reasoning_text.setTextFormat(Qt.PlainText)
        self._reasoning_text.setFont(QFont("Microsoft YaHei", 9))
        self._reasoning_text.setProperty("role", "reasoningText")
        self._reasoning_text.setVisible(False)

        self._reasoning_toggle.clicked.connect(self._toggle_reasoning)
        parent_layout.addWidget(self._reasoning_toggle)
        parent_layout.addWidget(self._reasoning_text)

    def _toggle_reasoning(self):
        if self._reasoning_text and self._reasoning_toggle:
            visible = not self._reasoning_text.isVisible()
            self._reasoning_text.setVisible(visible)
            self._reasoning_toggle.setText(
                f"💭 {tr('ai_thinking_toggle_open')}" if visible else f"💭 {tr('ai_thinking_toggle')}"
            )

    def set_text(self, text: str):
        self._text = text
        self._pending_display = text
        if not self._display_timer.isActive():
            self._display_timer.start()

    def _apply_display(self):
        if not self._pending_display:
            return
        self.label.setTextFormat(Qt.RichText)
        body = self._render_markdown(self._pending_display)
        self.label.setText(body + self._citations_html())

    def set_citations(self, annotations: list):
        self._citations = self._extract_citations(annotations)
        if self._pending_display:
            self._apply_display()

    @staticmethod
    def _extract_citations(annotations) -> list:
        result = []
        seen = set()
        for ann in annotations or []:
            if not isinstance(ann, dict):
                continue
            data = ann.get("url_citation") if isinstance(ann.get("url_citation"), dict) else ann
            url = data.get("url") or data.get("link")
            if not isinstance(url, str) or not re.match(r"^https?://", url, re.I):
                continue
            if url in seen:
                continue
            seen.add(url)
            title = data.get("title") or url
            result.append((str(title), url))
        return result

    def _citations_html(self) -> str:
        if not self._citations:
            return ""
        pal = _theme_colors(config_manager.get("theme", "light"))
        items = []
        for title, url in self._citations:
            items.append(
                f'<a href="{html.escape(url, quote=True)}" '
                f'style="color:{pal["accent_text"]};text-decoration:none;">'
                f'{html.escape(title)}</a>')
        sources = " · ".join(items)
        return (
            f'<div style="margin-top:10px;padding-top:8px;'
            f'border-top:1px solid {pal["border"]};font-size:11px;'
            f'color:{pal["text_muted"]};">{html.escape(tr("ai_citations_label"))}{sources}</div>'
        )

    @staticmethod
    def _render_markdown(text: str) -> str:
        """轻量 Markdown → Qt 富文本 HTML（够用且不引入第三方依赖）。"""
        pal = _theme_colors(config_manager.get("theme", "light"))
        text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        stash: list = []

        def _put(html: str) -> str:
            token = f"\ue000{len(stash)}\ue001"
            stash.append(html)
            return token

        def _code_block_replacer(m):
            lang = (m.group(1) or "").strip()
            code = m.group(2)
            header = (
                f'<div style="font-size:10px;color:{pal["text_faint"]};'
                f'padding:3px 12px;background:{pal["surface_alt"]};'
                f'border:1px solid {pal["border"]};border-bottom:none;'
                f'border-radius:6px 6px 0 0;border-left:3px solid {pal["accent"]};">'
                f'{lang if lang else "code"}</div>'
            )
            body = (
                f'<pre style="background:{pal["code_bg"]};color:{pal["text"]};'
                f'padding:9px 12px;border-radius:0 0 6px 6px;'
                f'border:1px solid {pal["border"]};border-left:3px solid {pal["accent"]};'
                f'margin:0 0 8px 0;font-family:Consolas,monospace;font-size:12px;'
                f'white-space:pre-wrap;overflow-x:auto;">{code}</pre>'
            )
            return _put(f'<div style="margin:4px 0;">{header}{body}</div>')

        # 1) 先摘出代码块与行内代码，避免其中的 * _ ~ 等符号被后续规则改写
        text = re.sub(r'```([\w+-]*)[ \t]*\n?(.+?)```',
                      _code_block_replacer, text, flags=re.DOTALL)
        text = re.sub(
            r'`([^`\n]+)`',
            lambda m: _put(
                f'<code style="background:{pal["code_bg"]};color:{pal["accent_text"]};'
                f'padding:1px 5px;border-radius:3px;">{m.group(1)}</code>'),
            text,
        )

        # 2) 链接（仅允许安全协议）
        def _link_replacer(m):
            label, url = m.group(1), m.group(2).strip()
            if not re.match(r'^(https?://|mailto:)', url, re.I):
                return m.group(0)
            safe_url = url.replace('"', "&quot;")
            return _put(
                f'<a href="{safe_url}" style="color:{pal["accent_text"]};text-decoration:underline;">{label}</a>')

        text = re.sub(r'\[([^\]]+)\]\(([^)\s]+)\)', _link_replacer, text)

        # 3) 行内强调
        text = re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', text)
        text = re.sub(r'(?<!\*)\*(?!\*)(.+?)\*(?!\*)', r'<em>\1</em>', text)
        text = re.sub(r'~~(.+?)~~', r'<s>\1</s>', text)

        # 4) 逐行处理标题 / 列表 / 引用 / 分割线
        out_lines = []
        for raw in text.split("\n"):
            line = raw
            stripped = line.strip()
            hm = re.match(r'^(#{1,6})\s+(.*)$', stripped)
            if hm:
                level = len(hm.group(1))
                size = max(13, 19 - level)
                out_lines.append(
                    f'<div style="font-size:{size}px;font-weight:bold;color:{pal["text"]};'
                    f'margin:6px 0 2px 0;">{hm.group(2)}</div>')
                continue
            if re.match(r'^(-{3,}|\*{3,}|_{3,})$', stripped):
                out_lines.append(f'<hr style="border:none;border-top:1px solid {pal["border"]};margin:6px 0;">')
                continue
            bm = re.match(r'^(\s*)[-*+]\s+(.*)$', line)
            if bm:
                indent = len(bm.group(1)) * 12
                out_lines.append(
                    f'<div style="margin-left:{indent + 6}px;">• {bm.group(2)}</div>')
                continue
            om = re.match(r'^(\s*)(\d+)\.\s+(.*)$', line)
            if om:
                indent = len(om.group(1)) * 12
                out_lines.append(
                    f'<div style="margin-left:{indent + 6}px;">{om.group(2)}. {om.group(3)}</div>')
                continue
            qm = re.match(r'^\s*&gt;\s?(.*)$', line)
            if qm:
                out_lines.append(
                    f'<div style="border-left:3px solid {pal["border_strong"]};padding-left:8px;'
                    f'color:{pal["text_muted"]};margin:3px 0;">{qm.group(1)}</div>')
                continue
            out_lines.append(line)

        body = ""
        for i, line in enumerate(out_lines):
            is_block = line.startswith(("<div", "<hr"))
            if is_block:
                body += line
            else:
                body += line
                if i < len(out_lines) - 1 and not out_lines[i + 1].startswith(("<div", "<hr")):
                    body += "<br>"
                elif i < len(out_lines) - 1:
                    # 普通文本与块级元素之间保留一个换行间隔
                    body += "<br>"
        for idx, html in enumerate(stash):
            body = body.replace(f"\ue000{idx}\ue001", html)
        return f'<div style="line-height:1.6;">{body}</div>'

    def append_reasoning(self, text: str):
        self._reasoning += text
        if self._reasoning_text and self._reasoning.strip():
            self._reasoning_text.setText(self._reasoning)
            self._reasoning_toggle.setVisible(True)
            if not self._reasoning_text.isVisible():
                self._reasoning_text.setVisible(True)
                self._reasoning_toggle.setText(f"💭 {tr('ai_thinking_toggle_open')}")

    def set_reasoning(self, reasoning: str):
        self._reasoning = reasoning
        if self._reasoning_text and reasoning.strip():
            self._reasoning_text.setText(reasoning)
            self._reasoning_toggle.setVisible(True)

    def has_code_blocks(self) -> bool:
        return bool(re.search(r'```(.+?)```', self._text, re.DOTALL))

    def _get_code_blocks(self) -> list:
        blocks = []
        for m in re.finditer(r'```(\w*)\n(.+?)```', self._text, re.DOTALL):
            blocks.append(m.group(2))
        if not blocks:
            for m in re.finditer(r'```(.+?)```', self._text, re.DOTALL):
                blocks.append(m.group(1))
        return blocks

    def set_usage(self, prompt_tokens: int, completion_tokens: int,
                  cached: int = 0, reasoning: int = 0, searches: int = 0):
        if hasattr(self, "_usage_label") and self._usage_label:
            text = f"📊 {tr('usage_label', prompt=prompt_tokens, completion=completion_tokens)}"
            extra = []
            if cached:
                extra.append(tr("usage_cached", tokens=cached))
            if reasoning:
                extra.append(tr("usage_reasoning", tokens=reasoning))
            if searches:
                extra.append(tr("usage_search", count=searches))
            if extra:
                text += " · " + " · ".join(extra)
            self._usage_label.setText(text)
            self._usage_label.setVisible(True)

    def show_actions(self):
        if not self._is_user and self._text:
            lay = self.layout()
            if lay and not getattr(self, "_actions_added", False):
                self._setup_actions(lay)

    def enterEvent(self, event):
        self._delete_btn.setVisible(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._delete_btn.setVisible(False)
        super().leaveEvent(event)

    def _setup_actions(self, parent_layout):
        self._actions_added = True
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        row.addStretch()

        def _action_btn(label: str) -> QPushButton:
            b = QPushButton(label)
            b.setProperty("role", "action")
            b.setCursor(Qt.PointingHandCursor)
            return b

        def _make_handler(signal):
            return lambda: signal.emit(self._text)

        def _make_code_handler(code_text):
            return lambda: self.copy_clicked.emit(code_text)

        def _make_regenerate_handler():
            return lambda: self.regenerate_clicked.emit(self)

        btn = _action_btn(f"🔄 {tr('ai_regenerate')}")
        btn.clicked.connect(_make_regenerate_handler())
        row.addWidget(btn)

        btn = _action_btn(tr("ai_insert"))
        btn.clicked.connect(_make_handler(self.insert_clicked))
        row.addWidget(btn)

        btn = _action_btn(tr("ai_new_tab"))
        btn.clicked.connect(_make_handler(self.new_tab_clicked))
        row.addWidget(btn)

        if self.has_code_blocks():
            code_text = "\n\n".join(self._get_code_blocks())
            btn = _action_btn(tr("ai_copy_code"))
            btn.clicked.connect(_make_code_handler(code_text))
            row.addWidget(btn)

        btn = _action_btn(tr("ai_copy"))
        btn.clicked.connect(_make_handler(self.copy_clicked))
        row.addWidget(btn)

        parent_layout.addLayout(row)


class AIStreamWorker(QThread):
    chunk_received = Signal(str)
    reasoning_chunk = Signal(str)
    usage_received = Signal(int, int)
    usage_detail = Signal(object)
    meta_received = Signal(object)
    tool_event = Signal(object)
    finished = Signal(str)
    error_occurred = Signal(str)

    def __init__(self, messages: list, parent=None):
        super().__init__(parent)
        self._messages = messages
        self._stopped = threading.Event()
        self.cancel_token = StreamCancelToken()
        self.session_id = None
        self.web_search = False
        self.enable_title = False

    def stop(self):
        self._stopped.set()
        self.cancel_token.cancel()

    def run(self):
        try:
            kwargs = {"stream": True, "cancel_token": self.cancel_token}
            if self.session_id:
                kwargs["session_id"] = self.session_id
            if self.web_search:
                kwargs["web_search"] = True
            if self.enable_title:
                kwargs["enable_title"] = True
            try:
                gen = ai_client.chat(self._messages, **kwargs)
            except TypeError:
                gen = ai_client.chat(self._messages, stream=True)
            full = ""
            for item in gen:
                if self._stopped.is_set():
                    break
                if isinstance(item, str):
                    self.chunk_received.emit(item)
                    full += item
                elif isinstance(item, dict):
                    if "_usage" in item:
                        u = item["_usage"]
                        self.usage_received.emit(u.prompt_tokens, u.completion_tokens)
                        self.usage_detail.emit(u)
                        continue
                    if "_meta" in item:
                        self.meta_received.emit(item["_meta"])
                        continue
                    if "_tool_event" in item:
                        self.tool_event.emit(item["_tool_event"])
                        continue
                    rc = item.get("delta_reasoning", "")
                    dc = item.get("delta_content", "")
                    if rc:
                        self.reasoning_chunk.emit(rc)
                    if dc:
                        full += dc
                        self.chunk_received.emit(dc)
                else:
                    s = str(item)
                    self.chunk_received.emit(s)
                    full += s
            if not self._stopped.is_set() and not self.cancel_token.is_cancelled():
                self.finished.emit(full)
        except StreamCancelled:
            return
        except Exception as e:
            if self._stopped.is_set() or self.cancel_token.is_cancelled():
                return
            self.error_occurred.emit(format_ai_error(e))


class DocumentUploadWorker(QThread):
    done_upload = Signal(str)
    failed = Signal(str)

    def __init__(self, path: str, purpose: str, parent=None):
        super().__init__(parent)
        self._path = path
        self._purpose = purpose

    def run(self):
        try:
            fid = ai_client.upload_file(self._path, purpose=self._purpose)
            self.done_upload.emit(str(fid))
        except Exception as e:
            if not self.isInterruptionRequested():
                self.failed.emit(format_ai_error(e))


class AIPanel(QWidget):
    insert_requested = Signal(str)
    new_tab_requested = Signal(str)
    quick_action_requested = Signal(str)
    action_started = Signal(str)

    MAX_CONVERSATION_TURNS = 20

    def __init__(self, parent=None):
        super().__init__(parent)
        self._context_getter = None
        self._document_getter = None
        self._worker = None
        self._retired_workers: list = []
        self._pending_bubble = None
        self._pending_content = ""
        self._pending_reasoning = ""
        self._conversation_messages: list = []
        self._current_conv_id: str = ""
        self._showing_history = False
        self._total_prompt_tokens = 0
        self._total_completion_tokens = 0
        self._pending_content_index = -1
        self._pending_is_regenerate = False
        self._pending_regen_idx = -1
        self._pm_dialog = None
        self._pending_meta = None
        self._current_conv_title = ""
        self._attachments: list = []
        self._doc_attachments: list = []
        self._doc_upload_threads: list = []
        self._ai_state = "idle"

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self._build_prompt_selector(layout)
        self._build_conversation_toolbar(layout)
        self._build_history_panel(layout)
        self._build_message_area(layout)
        self._build_context_preview(layout)
        self._build_token_summary(layout)
        self._build_input_area(layout)

        self._start_new_conversation()

    def _build_conversation_toolbar(self, parent):
        bar = QFrame()
        bar.setObjectName("AiToolbar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(8, 6, 8, 6)
        bl.setSpacing(6)

        self._new_chat_btn = QPushButton(f"+ {tr('ai_new_chat')}")
        self._new_chat_btn.setToolTip(tr("ai_tip_new_chat"))
        self._new_chat_btn.setProperty("role", "accent")
        self._new_chat_btn.setCursor(Qt.PointingHandCursor)
        self._new_chat_btn.clicked.connect(self._start_new_conversation)

        self._history_btn = QPushButton(tr("ai_history"))
        self._history_btn.setToolTip(tr("ai_tip_history"))
        self._history_btn.setCheckable(True)
        self._history_btn.setProperty("role", "outline")
        self._history_btn.setCursor(Qt.PointingHandCursor)
        self._history_btn.toggled.connect(self._toggle_history)

        self._export_btn = QPushButton(f"📥 {tr('ai_export')}")
        self._export_btn.setToolTip(tr("ai_tip_export"))
        self._export_btn.setProperty("role", "ghost")
        self._export_btn.setCursor(Qt.PointingHandCursor)
        self._export_btn.clicked.connect(self._export_conversation)

        self._skills_btn = QPushButton(f"✦ {tr('ai_skills')}")
        self._skills_btn.setToolTip(tr("ai_skills_tip"))
        self._skills_btn.setProperty("role", "outline")
        self._skills_btn.setCursor(Qt.PointingHandCursor)
        self._skills_btn.clicked.connect(
            lambda: self.show_skills_menu(self._skills_btn))

        bl.addWidget(self._new_chat_btn)
        bl.addWidget(self._skills_btn)
        bl.addWidget(self._history_btn)
        bl.addStretch()
        bl.addWidget(self._export_btn)
        parent.addWidget(bar)

    def _build_prompt_selector(self, parent):
        row = QHBoxLayout()
        row.setContentsMargins(8, 6, 8, 2)
        row.setSpacing(6)

        self._prompt_combo = QComboBox()
        self._prompt_combo.setObjectName("PromptCombo")
        self._refresh_prompt_combo()
        self._prompt_combo.currentIndexChanged.connect(self._on_prompt_index_changed)
        row.addWidget(self._prompt_combo, 1)

        self._web_btn = QPushButton(f"🌐 {tr('ai_web_search')}")
        self._web_btn.setToolTip(tr("ai_web_search_tip"))
        self._web_btn.setProperty("role", "ghost")
        self._web_btn.setCheckable(True)
        self._web_btn.setChecked(bool(config_manager.get("ai.deepseek_web_search", False)))
        self._web_btn.setCursor(Qt.PointingHandCursor)
        self._web_btn.toggled.connect(
            lambda checked: config_manager.set("ai.deepseek_web_search", bool(checked)))
        row.addWidget(self._web_btn)

        self._manage_presets_btn = QPushButton(f"⚙ {tr('ai_manage_presets')}")
        self._manage_presets_btn.setToolTip(tr("prompt_mgr_title"))
        self._manage_presets_btn.setProperty("role", "ghost")
        self._manage_presets_btn.setCursor(Qt.PointingHandCursor)
        self._manage_presets_btn.clicked.connect(self._show_prompt_manager)
        row.addWidget(self._manage_presets_btn)
        parent.addLayout(row)

    def _refresh_prompt_combo(self):
        current_id = getattr(self, '_current_prompt_id', None)
        self._prompt_combo.blockSignals(True)
        self._prompt_combo.clear()
        all_prompts = prompt_manager.all()
        favorites = [p for p in all_prompts if p.is_favorite]
        others = [p for p in all_prompts if not p.is_favorite]
        idx = 0
        selected_idx = 0
        for p in favorites:
            display = f"⭐ {p.name}" if p.is_favorite else p.name
            self._prompt_combo.addItem(display, p.id)
            if current_id and p.id == current_id:
                selected_idx = idx
            idx += 1
        if favorites and others:
            self._prompt_combo.insertSeparator(idx)
            idx += 1
        for p in others:
            self._prompt_combo.addItem(p.name, p.id)
            if current_id and p.id == current_id:
                selected_idx = idx
            idx += 1
        if not current_id and self._prompt_combo.count() > 0:
            first = prompt_manager.all()
            if first:
                for i in range(self._prompt_combo.count()):
                    if self._prompt_combo.itemData(i) == first[0].id:
                        selected_idx = i
                        break
        self._prompt_combo.setCurrentIndex(selected_idx)
        self._current_prompt_id = self._prompt_combo.currentData()
        self._prompt_combo.blockSignals(False)

    def _current_system_prompt(self) -> str:
        pid = self._prompt_combo.currentData()
        p = prompt_manager.get(pid) if pid else None
        if p:
            return p.render_system_prompt()
        all_p = prompt_manager.all()
        if all_p:
            return all_p[0].render_system_prompt()
        return ""

    def _on_prompt_index_changed(self, index: int):
        prev_id = getattr(self, '_current_prompt_id', None)
        self._current_prompt_id = self._prompt_combo.itemData(index)
        if self._conversation_messages and len(self._conversation_messages) > 1:
            reply = QMessageBox.question(
                self, tr("ai_confirm_switch_title"),
                tr("ai_confirm_switch_msg"),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No
            )
            if reply != QMessageBox.Yes:
                self._current_prompt_id = prev_id
                self._prompt_combo.blockSignals(True)
                for i in range(self._prompt_combo.count()):
                    if self._prompt_combo.itemData(i) == prev_id:
                        self._prompt_combo.setCurrentIndex(i)
                        break
                self._prompt_combo.blockSignals(False)
                return
        self._on_prompt_changed()

    def _show_prompt_manager(self):
        from PySide6.QtWidgets import (
            QDialog, QSplitter, QGroupBox, QFormLayout,
        )

        dialog = QDialog(self)
        self._pm_dialog = dialog
        self._pm_prev_prompt_id = getattr(self, "_current_prompt_id", None)
        dialog.setWindowTitle(tr("prompt_mgr_title"))
        dialog.setMinimumSize(780, 540)
        dialog.resize(820, 580)

        main_layout = QVBoxLayout(dialog)
        main_layout.setSpacing(6)

        # ── 顶部工具栏 ──
        toolbar = QHBoxLayout()

        self._pm_search = QLineEdit()
        self._pm_search.setPlaceholderText(f"🔍 {tr('prompt_mgr_search')}")
        toolbar.addWidget(self._pm_search, 1)

        self._pm_cat_filter = QComboBox()
        self._pm_cat_filter.addItem(tr("prompt_mgr_all"))
        for cat in prompt_manager.get_categories():
            self._pm_cat_filter.addItem(cat)
        toolbar.addWidget(self._pm_cat_filter)

        self._pm_fav_only = QCheckBox(f"⭐ {tr('prompt_mgr_fav_only')}")
        toolbar.addWidget(self._pm_fav_only)

        main_layout.addLayout(toolbar)

        # ── 搜索/过滤信号 ──
        def _refresh_pm_list():
            self._pm_refresh_list()

        self._pm_search.textChanged.connect(_refresh_pm_list)
        self._pm_cat_filter.currentTextChanged.connect(_refresh_pm_list)
        self._pm_fav_only.toggled.connect(_refresh_pm_list)

        # ── 分割面板 ──
        splitter = QSplitter(Qt.Horizontal)

        left_widget = QWidget()
        left_layout = QVBoxLayout(left_widget)
        left_layout.setContentsMargins(0, 0, 0, 0)

        self._pm_list = QListWidget()
        self._pm_list.setObjectName("PromptList")
        left_layout.addWidget(self._pm_list, 1)

        left_buttons = QHBoxLayout()
        left_buttons.setSpacing(6)
        new_btn = QPushButton(f"➕ {tr('prompt_mgr_new')}")
        new_btn.setProperty("role", "accent")
        new_btn.setCursor(Qt.PointingHandCursor)
        new_btn.clicked.connect(lambda: self._pm_new_prompt(dialog))
        left_buttons.addWidget(new_btn)

        import_btn = QPushButton(f"📥 {tr('prompt_mgr_import')}")
        import_btn.setProperty("role", "outline")
        import_btn.setCursor(Qt.PointingHandCursor)
        import_btn.clicked.connect(lambda: self._pm_import(dialog))
        left_buttons.addWidget(import_btn)

        export_btn = QPushButton(f"📤 {tr('prompt_mgr_export')}")
        export_btn.setProperty("role", "outline")
        export_btn.setCursor(Qt.PointingHandCursor)
        export_btn.clicked.connect(lambda: self._pm_export(dialog))
        left_buttons.addWidget(export_btn)

        left_buttons.addStretch()
        left_layout.addLayout(left_buttons)

        splitter.addWidget(left_widget)

        # ── 右侧编辑面板 ──
        right_widget = QWidget()
        right_layout = QVBoxLayout(right_widget)
        right_layout.setContentsMargins(8, 0, 0, 0)

        form = QFormLayout()
        form.setSpacing(6)

        self._pm_name = QLineEdit()
        self._pm_name.setPlaceholderText(tr("prompt_mgr_name_ph"))
        form.addRow(tr("prompt_mgr_name_label"), self._pm_name)

        self._pm_category = QComboBox()
        self._pm_category.setEditable(True)
        self._pm_category.addItem("")
        for cat in prompt_manager.get_categories():
            self._pm_category.addItem(cat)
        form.addRow(tr("prompt_mgr_cat_label"), self._pm_category)

        self._pm_fav = QCheckBox(f"⭐ {tr('prompt_mgr_fav_only')}")
        form.addRow("", self._pm_fav)

        self._pm_desc = QLineEdit()
        self._pm_desc.setPlaceholderText(tr("prompt_mgr_desc_ph"))
        form.addRow(tr("prompt_mgr_desc_label"), self._pm_desc)

        right_layout.addLayout(form)

        self._pm_content = QPlainTextEdit()
        self._pm_content.setObjectName("PromptContent")
        self._pm_content.setPlaceholderText(tr("prompt_mgr_content_ph"))
        self._pm_content.setFont(QFont("Consolas", 11))
        right_layout.addWidget(QLabel(tr("prompt_mgr_content_label")), 0)
        right_layout.addWidget(self._pm_content, 1)

        # ── 搜索防抖（定时器挂在对话框上，对话框销毁时自动停止） ──
        self._pm_search_timer = QTimer(dialog)
        self._pm_search_timer.setSingleShot(True)
        self._pm_search_timer.setInterval(200)
        self._pm_search_timer.timeout.connect(_refresh_pm_list)
        self._pm_search.textChanged.connect(lambda: self._pm_search_timer.start())

        # ── 角色卡 ──
        self._pm_char_group = QGroupBox(f"🎭 {tr('prompt_mgr_char_group')}")
        char_group = self._pm_char_group
        char_group.setObjectName("CharGroup")
        char_group.setCheckable(True)
        char_group.setChecked(False)
        char_layout = QFormLayout(char_group)

        self._pm_char_name = QLineEdit()
        self._pm_char_name.setPlaceholderText(tr("prompt_mgr_char_name_ph"))
        char_layout.addRow(tr("prompt_mgr_char_name_label"), self._pm_char_name)

        self._pm_char_icon = QLineEdit()
        self._pm_char_icon.setPlaceholderText("🎭")
        self._pm_char_icon.setMaxLength(4)
        char_layout.addRow(tr("prompt_mgr_char_icon_label"), self._pm_char_icon)

        self._pm_char_greeting = QTextEdit()
        self._pm_char_greeting.setObjectName("PromptGreeting")
        self._pm_char_greeting.setPlaceholderText(tr("prompt_mgr_char_greeting_ph"))
        self._pm_char_greeting.setMaximumHeight(60)
        char_layout.addRow(tr("prompt_mgr_char_greeting_label"), self._pm_char_greeting)

        right_layout.addWidget(char_group)

        # ── 底部操作按钮 ──
        btn_row = QHBoxLayout()

        save_btn = QPushButton(f"💾 {tr('prompt_mgr_save')}")
        save_btn.setProperty("role", "accent")
        save_btn.setCursor(Qt.PointingHandCursor)
        save_btn.clicked.connect(lambda: self._pm_save(dialog))
        btn_row.addWidget(save_btn)

        self._pm_delete_btn = QPushButton(f"🗑 {tr('prompt_mgr_delete')}")
        self._pm_delete_btn.setProperty("role", "danger")
        self._pm_delete_btn.setCursor(Qt.PointingHandCursor)
        self._pm_delete_btn.clicked.connect(lambda: self._pm_delete(dialog))
        btn_row.addWidget(self._pm_delete_btn)

        btn_row.addStretch()

        close_btn = QPushButton(tr("prompt_mgr_close"))
        close_btn.setProperty("role", "outline")
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.clicked.connect(dialog.accept)
        btn_row.addWidget(close_btn)

        right_layout.addLayout(btn_row)

        splitter.addWidget(right_widget)
        splitter.setSizes([300, 480])

        main_layout.addWidget(splitter, 1)

        # ── 列表选择信号 ──
        self._pm_selected_id = None
        self._pm_list.currentItemChanged.connect(lambda cur, prev: self._pm_on_select(cur))

        self._pm_refresh_list()
        if self._pm_list.count() > 0:
            self._pm_list.setCurrentRow(0)

        try:
            dialog.exec()
        finally:
            self._pm_cleanup()
            dialog.deleteLater()

    def _pm_cleanup(self):
        """对话框关闭后清理对内部控件的引用，避免定时器/信号访问已销毁控件。"""
        timer = getattr(self, "_pm_search_timer", None)
        if timer is not None:
            try:
                timer.stop()
            except RuntimeError:
                pass
        for attr in ("_pm_list", "_pm_search", "_pm_cat_filter", "_pm_fav_only",
                     "_pm_name", "_pm_category", "_pm_fav", "_pm_desc",
                     "_pm_content", "_pm_char_group", "_pm_char_name",
                     "_pm_char_icon", "_pm_char_greeting", "_pm_delete_btn",
                     "_pm_search_timer"):
            if hasattr(self, attr):
                setattr(self, attr, None)
        self._pm_dialog = None
        self._pm_selected_id = None
        if hasattr(self, "_prompt_combo") and self._prompt_combo is not None:
            self._refresh_prompt_combo()
        prev = getattr(self, "_pm_prev_prompt_id", None)
        new_id = getattr(self, "_current_prompt_id", None)
        if prev and new_id and new_id != prev:
            if prompt_manager.get(prev) is not None and len(self._conversation_messages) > 1:
                reply = QMessageBox.question(
                    self, tr("ai_confirm_switch_title"),
                    tr("ai_confirm_switch_msg"),
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
                if reply != QMessageBox.Yes:
                    self._current_prompt_id = prev
                    self._refresh_prompt_combo()
                    return
            self._on_prompt_changed()

    def _pm_refresh_list(self):
        self._pm_list.blockSignals(True)
        self._pm_list.clear()
        query = self._pm_search.text().strip()
        cat = self._pm_cat_filter.currentText()
        fav_only = self._pm_fav_only.isChecked()

        prompts = prompt_manager.search(query) if query else prompt_manager.all()
        if cat and cat != tr("prompt_mgr_all"):
            prompts = [p for p in prompts if p.category == cat]
        if fav_only:
            prompts = [p for p in prompts if p.is_favorite]

        for p in prompts:
            fav = "⭐ " if p.is_favorite else ""
            cat_tag = f" [{p.category}]" if p.category else ""
            display = f"{fav}{p.name}{cat_tag}"
            item = QListWidgetItem(display)
            item.setData(Qt.UserRole, p.id)
            if p.is_builtin:
                item.setToolTip(f"{p.description}\n{tr('prompt_mgr_builtin_hint')}")
            else:
                item.setToolTip(p.description or "")
            if p.is_character:
                item.setIcon(self._char_icon(p.character_icon))
            self._pm_list.addItem(item)
        self._pm_list.blockSignals(False)

    @staticmethod
    def _char_icon(icon_text: str) -> "QIcon":
        from PySide6.QtGui import QIcon, QPixmap, QPainter, QFont
        pix = QPixmap(20, 20)
        pix.fill(Qt.transparent)
        p = QPainter(pix)
        p.setFont(QFont("Segoe UI Emoji", 12))
        p.drawText(pix.rect(), Qt.AlignCenter, icon_text or "🎭")
        p.end()
        return QIcon(pix)

    def _pm_on_select(self, item):
        if not item:
            return
        pid = item.data(Qt.UserRole)
        if not pid:
            return
        p = prompt_manager.get(pid)
        if not p:
            return
        self._pm_selected_id = pid
        self._pm_name.setText(p.name)
        self._pm_name.setReadOnly(p.is_builtin)
        idx = self._pm_category.findText(p.category)
        if idx >= 0:
            self._pm_category.setCurrentIndex(idx)
        else:
            self._pm_category.setEditText(p.category)
        self._pm_category.setEnabled(not p.is_builtin)
        self._pm_fav.setChecked(p.is_favorite)
        self._pm_fav.setEnabled(not p.is_builtin)
        self._pm_desc.setText(p.description)
        self._pm_desc.setReadOnly(p.is_builtin)
        self._pm_content.setPlainText(p.content)
        self._pm_content.setReadOnly(p.is_builtin)
        self._pm_delete_btn.setEnabled(not p.is_builtin)
        if hasattr(self, '_pm_char_group') and self._pm_char_group:
            self._pm_char_group.setChecked(p.is_character)
            self._pm_char_group.setEnabled(not p.is_builtin)
            for child in (list(self._pm_char_group.findChildren(QLineEdit))
                          + list(self._pm_char_group.findChildren(QTextEdit))):
                child.setEnabled(not p.is_builtin)
            self._pm_char_name.setText(p.character_name)
            self._pm_char_icon.setText(p.character_icon)
            self._pm_char_greeting.setPlainText(p.character_greeting)

    def _pm_new_prompt(self, dialog):
        p = prompt_manager.add(Prompt(name=tr("prompt_mgr_new_prompt"), content=""))
        self._current_prompt_id = p.id
        self._pm_refresh_list()
        self._refresh_prompt_combo()
        for i in range(self._pm_list.count()):
            item = self._pm_list.item(i)
            if item and item.data(Qt.UserRole) == p.id:
                self._pm_list.setCurrentItem(item)
                break

    def _pm_save(self, dialog):
        pid = self._pm_selected_id
        if not pid:
            return
        p = prompt_manager.get(pid)
        if not p or p.is_builtin:
            return
        name = self._pm_name.text().strip()
        content = self._pm_content.toPlainText().strip()
        if not name or not content:
            QMessageBox.warning(dialog, tr("prompt_mgr_title"), tr("prompt_mgr_empty_name_content"))
            return
        p.name = name
        p.content = content
        p.category = self._pm_category.currentText().strip()
        p.is_favorite = self._pm_fav.isChecked()
        p.description = self._pm_desc.text().strip()
        char_group = getattr(self, '_pm_char_group', None)
        if char_group and char_group.isChecked():
            p.is_character = True
            p.character_name = self._pm_char_name.text().strip()
            p.character_icon = self._pm_char_icon.text().strip() or "🎭"
            p.character_greeting = self._pm_char_greeting.toPlainText().strip()
        else:
            p.is_character = False
        prompt_manager.update(p)
        self._current_prompt_id = pid
        self._pm_refresh_list()
        self._refresh_prompt_combo()

    def _pm_delete(self, dialog):
        pid = self._pm_selected_id
        if not pid:
            return
        p = prompt_manager.get(pid)
        if not p or p.is_builtin:
            return
        reply = QMessageBox.question(
            dialog, tr("prompt_mgr_title"), tr("prompt_mgr_delete_confirm").format(name=p.name),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        )
        if reply != QMessageBox.Yes:
            return
        prompt_manager.delete(pid)
        self._pm_selected_id = None
        self._current_prompt_id = None
        self._pm_refresh_list()
        self._refresh_prompt_combo()
        if self._pm_list.count() > 0:
            self._pm_list.setCurrentRow(0)

    def _pm_import(self, dialog):
        path, _ = QFileDialog.getOpenFileName(
            dialog, tr("prompt_mgr_import_title"), "", "JSON (*.json);;All Files (*)"
        )
        if not path:
            return
        try:
            count = prompt_manager.import_json(path)
            QMessageBox.information(dialog, tr("prompt_mgr_import_success"), tr("prompt_mgr_import_success_msg").format(count=count))
            self._current_prompt_id = None
            self._pm_refresh_list()
            self._refresh_prompt_combo()
            self._pm_cat_filter.clear()
            self._pm_cat_filter.addItem(tr("prompt_mgr_all"))
            for cat in prompt_manager.get_categories():
                self._pm_cat_filter.addItem(cat)
        except Exception as e:
            QMessageBox.warning(dialog, tr("prompt_mgr_import_failed"), str(e))

    def _pm_export(self, dialog):
        pid = self._pm_selected_id
        if not pid:
            QMessageBox.information(dialog, tr("prompt_mgr_title"), tr("prompt_mgr_select_first"))
            return
        path, _ = QFileDialog.getSaveFileName(
            dialog, tr("prompt_mgr_export_title"), "", "JSON (*.json);;All Files (*)"
        )
        if not path:
            return
        try:
            prompt_manager.export_json([pid], path)
            QMessageBox.information(dialog, tr("prompt_mgr_export_success"), tr("prompt_mgr_export_success_msg").format(path=path))
        except Exception as e:
            QMessageBox.warning(dialog, tr("prompt_mgr_export_failed"), str(e))

    def _build_history_panel(self, parent):
        self._history_search = QLineEdit()
        self._history_search.setObjectName("HistorySearch")
        self._history_search.setPlaceholderText(f"🔍 {tr('ai_search_history')}")
        self._history_search.setVisible(False)
        self._history_search.textChanged.connect(self._filter_history)
        parent.addWidget(self._history_search)

        self._history_list = QListWidget()
        self._history_list.setObjectName("HistoryList")
        self._history_list.setVisible(False)
        self._history_list.itemClicked.connect(self._on_history_item_clicked)
        self._history_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self._history_list.customContextMenuRequested.connect(self._on_history_context_menu)
        parent.addWidget(self._history_list, 1)

        # 清空全部历史属于破坏性操作，收进历史面板底部，避免主工具栏过于拥挤
        self._delete_all_btn = QPushButton(f"🗑 {tr('ai_delete_all')}")
        self._delete_all_btn.setToolTip(tr("ai_tip_delete_all"))
        self._delete_all_btn.setProperty("role", "link")
        self._delete_all_btn.setCursor(Qt.PointingHandCursor)
        self._delete_all_btn.clicked.connect(self._delete_all_conversations)
        self._delete_all_btn.setVisible(False)
        parent.addWidget(self._delete_all_btn)

    def _build_message_area(self, parent):
        self._welcome = QFrame()
        self._welcome.setObjectName("WelcomePanel")
        wl = QVBoxLayout(self._welcome)
        wl.setContentsMargins(22, 28, 22, 22)
        wl.setSpacing(8)
        icon = QLabel("✦")
        icon.setProperty("role", "welcomeIcon")
        icon.setFixedSize(44, 44)
        icon.setAlignment(Qt.AlignCenter)
        wl.addWidget(icon, 0, Qt.AlignHCenter)
        wl.addSpacing(4)
        t = QLabel(tr("ai_welcome_title"))
        t.setProperty("role", "welcomeTitle")
        t.setAlignment(Qt.AlignCenter)
        wl.addWidget(t)
        d = QLabel(tr("ai_welcome_desc"))
        d.setProperty("role", "welcomeDesc")
        d.setAlignment(Qt.AlignCenter)
        d.setWordWrap(True)
        wl.addWidget(d)
        wl.addSpacing(14)

        # 快捷动作芯片：与主工具栏共享同一套 AI 动作，降低新用户上手成本
        wl.addWidget(self._build_welcome_quick_actions())
        wl.addStretch()

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._msg_container = QWidget()
        self._msg_container.setObjectName("MessageContainer")
        self._msg_layout = QVBoxLayout(self._msg_container)
        self._msg_layout.setAlignment(Qt.AlignTop)
        self._msg_layout.setContentsMargins(8, 8, 8, 8)
        self._msg_layout.setSpacing(6)
        self._msg_layout.addStretch()
        self._scroll.setWidget(self._msg_container)

        self._chat_stack = QFrame()
        cs = QVBoxLayout(self._chat_stack)
        cs.setContentsMargins(0, 0, 0, 0)
        cs.addWidget(self._welcome)
        cs.addWidget(self._scroll, 1)
        parent.addWidget(self._chat_stack, 1)

    def _build_welcome_quick_actions(self):
        box = QWidget()
        grid = QVBoxLayout(box)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(8)
        chips = [
            ("✍", "menu_ai_continue", "continue_writing"),
            ("✨", "menu_ai_polish", "polish"),
            ("🌐", "menu_ai_translate", "translate"),
            ("📋", "menu_ai_summarize", "summarize"),
        ]
        for row_start in range(0, len(chips), 2):
            row = QHBoxLayout()
            row.setSpacing(8)
            row.addStretch()
            for icon, key, action in chips[row_start:row_start + 2]:
                btn = QPushButton(f"{icon} {tr(key)}")
                btn.setProperty("role", "chip")
                btn.setCursor(Qt.PointingHandCursor)
                btn.setToolTip(tr("ai_welcome_desc"))
                btn.clicked.connect(lambda checked=False, a=action: self.quick_action_requested.emit(a))
                row.addWidget(btn)
            row.addStretch()
            grid.addLayout(row)
        return box

    def _build_context_preview(self, parent):
        bar = QFrame()
        bar.setObjectName("ContextBar")
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(10, 5, 10, 5)
        layout.setSpacing(6)

        ctx_label = QLabel(tr("ai_context"))
        ctx_label.setProperty("role", "hint")
        layout.addWidget(ctx_label)

        self._context_scope_combo = QComboBox()
        self._context_scope_combo.setObjectName("ContextScopeCombo")
        self._context_scope_combo.setToolTip(tr("ai_context_tip"))
        for key, value in (
            ("ai_ctx_smart", "smart"),
            ("ai_ctx_selection", "selection"),
            ("ai_ctx_document", "document"),
            ("ai_ctx_off", "off"),
        ):
            self._context_scope_combo.addItem(tr(key), value)
        scope = config_manager.get("ai.context_scope", "smart")
        idx = self._context_scope_combo.findData(scope)
        if idx >= 0:
            self._context_scope_combo.setCurrentIndex(idx)
        self._context_scope_combo.currentIndexChanged.connect(
            self._on_context_scope_changed)
        self._context_scope_combo.setFixedHeight(24)
        layout.addWidget(self._context_scope_combo)

        self._context_label = QLabel()
        self._context_label.setObjectName("ContextLabel")
        self._context_label.setTextInteractionFlags(Qt.NoTextInteraction)
        layout.addWidget(self._context_label, 1)

        self._ai_state_label = QLabel("")
        self._ai_state_label.setObjectName("AiStateLabel")
        self._ai_state_label.setVisible(False)
        layout.addWidget(self._ai_state_label)
        parent.addWidget(bar)
        self._update_context_preview()

    def _on_context_scope_changed(self, _index: int):
        scope = self._context_scope_combo.currentData() or "smart"
        config_manager.set("ai.context_scope", scope)
        self._update_context_preview()

    def _context_scope(self) -> str:
        combo = getattr(self, "_context_scope_combo", None)
        return (combo.currentData() if combo is not None else None) or "smart"

    def _collect_context(self):
        """按当前上下文范围返回 (类型, 文本, 是否截断)。

        类型为 "selected" / "document" / ""；智能模式优先选区，无选区时回退全文。
        """
        scope = self._context_scope()
        if scope == "off":
            return "", "", False
        selection = ""
        document = ""
        if scope in ("smart", "selection") and self._context_getter:
            try:
                selection = self._context_getter() or ""
            except Exception:
                selection = ""
        if scope in ("smart", "document") and self._document_getter:
            try:
                document = self._document_getter() or ""
            except Exception:
                document = ""
        if scope == "selection":
            kind, text = ("selected", selection) if selection.strip() else ("", "")
        elif scope == "document":
            kind, text = ("document", document) if document.strip() else ("", "")
        else:
            if selection.strip():
                kind, text = "selected", selection
            elif document.strip():
                kind, text = "document", document
            else:
                kind, text = "", ""
        if not text.strip():
            return "", "", False
        try:
            max_chars = int(config_manager.get(
                "ai.context_max_chars", 12000) or 12000)
        except (TypeError, ValueError):
            max_chars = 12000
        max_chars = max(500, min(200000, max_chars))
        truncated = len(text) > max_chars
        if truncated:
            marker = "\n\n…（中间内容已省略）…\n\n"
            if max_chars <= len(marker) + 100:
                text = text[:max_chars]
            else:
                budget = max_chars - len(marker)
                head = budget * 3 // 5
                tail = budget - head
                text = text[:head] + marker + text[-tail:]
        return kind, text, truncated

    def _update_context_preview(self):
        if not hasattr(self, "_context_label") or self._context_label is None:
            return
        scope = self._context_scope()
        if scope == "off":
            self._context_label.setText(tr("ai_ctx_empty"))
            return
        kind, text, truncated = self._collect_context()
        if not text:
            self._context_label.setText(tr("ai_ctx_empty"))
            return
        if kind == "selected":
            preview = text[:50].replace("\n", " ")
            suffix = "…" if len(text) > 50 or truncated else ""
            self._context_label.setText(
                tr("ai_ctx_selected", chars=len(text), preview=preview + suffix))
        else:
            self._context_label.setText(
                tr("ai_ctx_document_bound", chars=len(text)))

    def _build_context_message(self, user_text: str) -> str:
        kind, text, truncated = self._collect_context()
        if not kind or not text:
            return user_text
        intro_key = ("ai_ctx_selected_intro" if kind == "selected"
                     else "ai_ctx_document_intro")
        block = f"{tr(intro_key)}\n\n{text}"
        if truncated:
            block += f"\n\n{tr('ai_ctx_truncated')}"
        return f"{block}\n\n---\n\n{user_text}"

    def _build_token_summary(self, parent):
        self._token_summary_label = QLabel()
        self._token_summary_label.setObjectName("TokenSummaryLabel")
        self._token_summary_label.setVisible(False)
        parent.addWidget(self._token_summary_label)

    def _build_input_area(self, parent):
        input_frame = QFrame()
        input_frame.setObjectName("InputBar")
        outer = QVBoxLayout(input_frame)
        outer.setContentsMargins(10, 8, 10, 10)
        outer.setSpacing(6)

        self._attach_bar = QWidget()
        self._attach_bar.setObjectName("AttachBar")
        self._attach_layout = QHBoxLayout(self._attach_bar)
        self._attach_layout.setContentsMargins(0, 0, 0, 0)
        self._attach_layout.setSpacing(6)
        self._attach_bar.setVisible(False)
        outer.addWidget(self._attach_bar)

        il = QHBoxLayout()
        il.setContentsMargins(0, 0, 0, 0)
        il.setSpacing(8)

        self._input = QTextEdit()
        self._input.setObjectName("AiInput")
        self._input.setPlaceholderText(tr("ai_input_placeholder"))
        self._input.setMaximumHeight(88)
        self._input.setAcceptRichText(False)
        self._input.installEventFilter(self)
        il.addWidget(self._input, 1)

        bl = QVBoxLayout()
        bl.setSpacing(4)

        self._attach_btn = QPushButton(f"📎 {tr('ai_attach_image')}")
        self._attach_btn.setToolTip(tr("ai_attach_tip"))
        self._attach_btn.setFixedSize(62, 24)
        self._attach_btn.setProperty("role", "outline")
        self._attach_btn.setCursor(Qt.PointingHandCursor)
        self._attach_btn.clicked.connect(self._choose_images)
        bl.addWidget(self._attach_btn)

        self._doc_btn = QPushButton(f"📄 {tr('ai_attach_document')}")
        self._doc_btn.setToolTip(tr("ai_attach_document_tip"))
        self._doc_btn.setFixedSize(62, 24)
        self._doc_btn.setProperty("role", "outline")
        self._doc_btn.setCursor(Qt.PointingHandCursor)
        self._doc_btn.clicked.connect(self._choose_documents)
        bl.addWidget(self._doc_btn)

        self._send_btn = QPushButton(tr("ai_send"))
        self._send_btn.setToolTip(tr("ai_tip_send"))
        self._send_btn.setFixedSize(62, 32)
        self._send_btn.setProperty("role", "accent")
        self._send_btn.setCursor(Qt.PointingHandCursor)
        self._send_btn.clicked.connect(self._send)
        bl.addWidget(self._send_btn)

        self._stop_btn = QPushButton(f"■ {tr('ai_stop')}")
        self._stop_btn.setToolTip(tr("ai_tip_stop"))
        self._stop_btn.setFixedSize(62, 32)
        self._stop_btn.setVisible(False)
        self._stop_btn.setProperty("role", "danger")
        self._stop_btn.setCursor(Qt.PointingHandCursor)
        self._stop_btn.clicked.connect(self._stop_generation)
        bl.addWidget(self._stop_btn)

        self._clear_btn = QPushButton(tr("ai_clear"))
        self._clear_btn.setToolTip(tr("ai_tip_clear"))
        self._clear_btn.setFixedSize(62, 22)
        self._clear_btn.setProperty("role", "ghost")
        self._clear_btn.setCursor(Qt.PointingHandCursor)
        self._clear_btn.clicked.connect(lambda: self._clear() if self._confirm_clear() else None)
        bl.addWidget(self._clear_btn)
        il.addLayout(bl)
        outer.addLayout(il)
        parent.addWidget(input_frame)

    # ── 多模态附件（图片 + 文档）──

    _DOC_EXTS = {".pdf", ".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx",
                 ".txt", ".md", ".csv", ".json", ".epub", ".mobi"}
    _DOC_MAX_BYTES = 100 * 1024 * 1024

    def _image_detail(self) -> str:
        detail = str(config_manager.get("ai.image_detail", "auto") or "auto").lower()
        return detail if detail in ("auto", "low", "high", "original") else "auto"

    def _doc_parse_mode(self) -> str:
        mode = str(config_manager.get("ai.document_parse_mode",
                                      "rich_layout_recognition") or "")
        return "text_recognition" if mode == "text_recognition" else "rich_layout_recognition"

    def _validate_document(self, path: str) -> str:
        if not path or not os.path.isfile(path):
            return tr("ai_attach_missing", name=os.path.basename(path or ""))
        ext = Path(path).suffix.lower()
        if ext not in self._DOC_EXTS:
            return tr("ai_attach_unsupported_doc", name=os.path.basename(path))
        try:
            size = os.path.getsize(path)
        except OSError:
            return tr("ai_attach_missing", name=os.path.basename(path))
        limit = self._DOC_MAX_BYTES if ext in (".pdf", ".doc", ".docx", ".ppt", ".pptx") \
            else 32 * 1024 * 1024
        if size > limit:
            return tr("ai_attach_doc_too_large", name=os.path.basename(path))
        return ""

    def _choose_documents(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, tr("ai_attach_document"), "",
            "Documents (*.pdf *.doc *.docx *.ppt *.pptx *.xls *.xlsx "
            "*.txt *.md *.csv *.json *.epub *.mobi);;All Files (*)")
        if not paths:
            return
        if not ai_client.available:
            QMessageBox.warning(self, tr("ai_not_configured_title"),
                                tr("ai_not_configured_msg"))
            return
        errors = []
        purpose_mode_rich = self._doc_parse_mode() == "rich_layout_recognition"
        for path in paths:
            if len(self._doc_attachments) >= 5:
                break
            err = self._validate_document(path)
            if err:
                errors.append(err)
                continue
            ext = Path(path).suffix.lower()
            if ext in (".xls", ".xlsx", ".txt", ".md", ".csv", ".json",
                       ".epub", ".mobi"):
                purpose = "user_data"
            else:
                purpose = ("rich_layout_recognition" if purpose_mode_rich
                           else "text_recognition")
            att = {"path": path, "name": os.path.basename(path),
                   "status": "uploading", "file_id": "", "error": "",
                   "purpose": purpose}
            self._doc_attachments.append(att)
            self._refresh_attach_bar()

            th = DocumentUploadWorker(path, purpose, self)
            self._doc_upload_threads.append(th)
            th.done_upload.connect(
                lambda fid, a=att: self._on_doc_uploaded(a, fid))
            th.failed.connect(
                lambda err, a=att: self._on_doc_upload_failed(a, err))
            th.finished.connect(lambda t=th: self._release_doc_upload(t))
            th.start()
        if errors:
            QMessageBox.warning(self, tr("ai_attach_document"), "\n".join(errors))

    def _on_doc_uploaded(self, att: dict, file_id: str):
        att["status"] = "ready"
        att["file_id"] = file_id
        self._refresh_attach_bar()

    def _on_doc_upload_failed(self, att: dict, err: str):
        att["status"] = "error"
        att["error"] = err
        self._refresh_attach_bar()

    def _release_doc_upload(self, thread):
        if thread in self._doc_upload_threads:
            self._doc_upload_threads.remove(thread)
        thread.deleteLater()

    def _remove_document_attachment(self, index: int):
        if 0 <= index < len(self._doc_attachments):
            self._doc_attachments.pop(index)
            self._refresh_attach_bar()

    def _clear_document_attachments(self):
        self._doc_attachments = []
        self._refresh_attach_bar()

    def _validate_attachment(self, path: str) -> str:
        if not path or not os.path.isfile(path):
            return tr("ai_attach_missing", name=os.path.basename(path or ""))
        ext = Path(path).suffix.lower()
        if ext not in _IMAGE_EXTS:
            return tr("ai_attach_unsupported", name=os.path.basename(path))
        try:
            size = os.path.getsize(path)
        except OSError:
            return tr("ai_attach_missing", name=os.path.basename(path))
        if size > _IMAGE_MAX_BYTES:
            return tr("ai_attach_too_large", name=os.path.basename(path))
        return ""

    def _add_attachment(self, path: str) -> bool:
        if len(self._attachments) >= 10:
            return False
        if any(a.get("path") == path for a in self._attachments):
            return True
        if self._validate_attachment(path):
            return False
        self._attachments.append({
            "path": path,
            "name": os.path.basename(path),
        })
        self._refresh_attach_bar()
        return True

    def _remove_attachment(self, index: int):
        if 0 <= index < len(self._attachments):
            self._attachments.pop(index)
            self._refresh_attach_bar()

    def _clear_attachments(self):
        self._attachments = []
        self._refresh_attach_bar()

    def _choose_images(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, tr("ai_attach_image"), "",
            "Images (*.png *.jpg *.jpeg *.gif *.webp);;All Files (*)")
        if not paths:
            return
        errors = []
        for path in paths:
            err = self._validate_attachment(path)
            if err:
                errors.append(err)
                continue
            self._add_attachment(path)
        if errors:
            QMessageBox.warning(self, tr("ai_attach_image"), "\n".join(errors))

    def _refresh_attach_bar(self):
        if not hasattr(self, "_attach_layout"):
            return
        while self._attach_layout.count() > 0:
            item = self._attach_layout.takeAt(0)
            w = item.widget() if item else None
            if w is not None:
                w.deleteLater()
        for idx, att in enumerate(self._attachments):
            chip = QFrame()
            chip.setObjectName("AttachmentChip")
            hl = QHBoxLayout(chip)
            hl.setContentsMargins(4, 4, 6, 4)
            hl.setSpacing(4)
            thumb = QLabel()
            thumb.setFixedSize(32, 32)
            thumb.setAlignment(Qt.AlignCenter)
            pix = QPixmap(att["path"])
            if not pix.isNull():
                thumb.setPixmap(pix.scaled(32, 32, Qt.KeepAspectRatio,
                                           Qt.SmoothTransformation))
            hl.addWidget(thumb)
            name = QLabel(att["name"])
            name.setToolTip(att["path"])
            name.setMaximumWidth(80)
            hl.addWidget(name)
            rm = QPushButton("×")
            rm.setProperty("role", "ghost")
            rm.setFixedSize(18, 18)
            rm.setCursor(Qt.PointingHandCursor)
            rm.clicked.connect(
                lambda checked=False, i=idx: self._remove_attachment(i))
            hl.addWidget(rm)
            self._attach_layout.addWidget(chip)
        for idx, att in enumerate(self._doc_attachments):
            chip = QFrame()
            chip.setObjectName("AttachmentChip")
            hl = QHBoxLayout(chip)
            hl.setContentsMargins(4, 4, 6, 4)
            hl.setSpacing(4)
            icon = QLabel("📄")
            icon.setFixedSize(22, 32)
            icon.setAlignment(Qt.AlignCenter)
            hl.addWidget(icon)
            suffix = ""
            if att.get("status") == "uploading":
                suffix = "…"
            elif att.get("status") == "error":
                suffix = " !"
            name = QLabel(att["name"] + suffix)
            tip = att.get("path", "")
            if att.get("error"):
                tip += "\n" + str(att["error"])
            name.setToolTip(tip)
            name.setMaximumWidth(100)
            hl.addWidget(name)
            rm = QPushButton("×")
            rm.setProperty("role", "ghost")
            rm.setFixedSize(18, 18)
            rm.setCursor(Qt.PointingHandCursor)
            rm.clicked.connect(
                lambda checked=False, i=idx: self._remove_document_attachment(i))
            hl.addWidget(rm)
            self._attach_layout.addWidget(chip)
        self._attach_layout.addStretch(1)
        self._attach_bar.setVisible(
            bool(self._attachments) or bool(self._doc_attachments))

    def _paste_image_from_clipboard(self) -> bool:
        clip = QApplication.clipboard()
        img = clip.image()
        if img is None or img.isNull():
            return False
        cache_dir = Path.home() / ".wemark2" / "paste_cache"
        try:
            cache_dir.mkdir(parents=True, exist_ok=True)
            ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            path = cache_dir / f"ai_img_{ts}.png"
            if not img.save(str(path), "PNG"):
                return False
        except Exception:
            return False
        return self._add_attachment(str(path))

    # ── 对话管理 ──

    def _start_new_conversation(self):
        if not self._confirm_clear():
            return
        self._clear()
        self._current_conv_id = cm.new_id()
        self._history_btn.setChecked(False)
        self._toggle_history(False)

    def _toggle_history(self, checked: bool):
        self._showing_history = checked
        if checked:
            self._refresh_history_list()
            self._history_search.clear()
        self._history_search.setVisible(checked)
        self._history_list.setVisible(checked)
        self._delete_all_btn.setVisible(checked)
        self._chat_stack.setVisible(not checked)

    def _filter_history(self, text: str):
        for i in range(self._history_list.count()):
            item = self._history_list.item(i)
            if item:
                item.setHidden(text and text.lower() not in item.text().lower())

    def _refresh_history_list(self):
        self._history_list.clear()
        convs = cm.list_conversations()
        if not convs:
            item = QListWidgetItem(tr("ai_no_history"))
            item.setFlags(Qt.NoItemFlags)
            self._history_list.addItem(item)
            return
        for c in convs:
            title = c.get("title", tr("ai_unnamed"))
            ts = datetime.fromtimestamp(c.get("created_at", 0)).strftime("%m/%d %H:%M")
            msg_count = c.get("message_count", 0)
            display = f"{title}\n{ts} · {tr('ai_message_count').format(count=msg_count)}"
            item = QListWidgetItem(display)
            item.setData(Qt.UserRole, c["id"])
            self._history_list.addItem(item)

    def _on_history_item_clicked(self, item: QListWidgetItem):
        conv_id = item.data(Qt.UserRole)
        if not conv_id:
            return
        messages = cm.load_conversation(conv_id)
        if messages is None:
            return
        if not self._confirm_clear():
            return
        self._current_conv_id = conv_id
        saved_title = item.text().split("\n")[0].strip()
        self._load_messages(messages)
        self._current_conv_title = saved_title
        self._history_btn.setChecked(False)
        self._input.setFocus()

    def _on_history_context_menu(self, pos):
        item = self._history_list.itemAt(pos)
        if not item or not item.data(Qt.UserRole):
            return
        conv_id = item.data(Qt.UserRole)
        menu = QMenu(self)
        rename_action = menu.addAction(tr("ai_rename"))
        delete_action = menu.addAction(tr("ai_delete"))
        action = menu.exec(self._history_list.mapToGlobal(pos))
        if action == rename_action:
            current_title = item.text().split("\n")[0].strip()
            new_name, ok = QInputDialog.getText(
                self, tr("ai_rename_title"), tr("ai_rename_label"),
                QLineEdit.Normal, current_title
            )
            if ok and new_name:
                cm.rename_conversation(conv_id, new_name)
                if conv_id == self._current_conv_id:
                    self._current_conv_title = new_name
                self._refresh_history_list()
        elif action == delete_action:
            reply = QMessageBox.question(
                self, tr("ai_delete_conv_title"), tr("ai_delete_conv_msg"),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No
            )
            if reply == QMessageBox.Yes:
                cm.delete_conversation(conv_id)
                self._refresh_history_list()
                if conv_id == self._current_conv_id:
                    self._start_new_conversation()

    def _delete_all_conversations(self):
        reply = QMessageBox.question(
            self, tr("ai_delete_all_title"), tr("ai_delete_all_msg"),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        )
        if reply == QMessageBox.Yes:
            cm.delete_all()
            self._refresh_history_list()
            self._start_new_conversation()

    @staticmethod
    def _to_api_message(m: dict) -> dict:
        content = m.get("content", "")
        if isinstance(content, list):
            content = _convert_content_for_api(content)
        clean = {"role": m.get("role", "user"), "content": content}
        for key in ("reasoning_content", "server_tool_calls", "annotations",
                    "tool_calls", "tool_call_id", "name"):
            if key == "reasoning_content":
                if key in m:
                    clean[key] = m[key]
            elif m.get(key):
                clean[key] = m[key]
        return clean

    @staticmethod
    def _to_storage_message(m: dict) -> dict:
        clean = {"role": m.get("role", "user"),
                 "content": m.get("content", "")}
        for key in ("reasoning_content", "server_tool_calls", "annotations",
                    "tool_calls", "tool_call_id", "name"):
            if key == "reasoning_content":
                if key in m:
                    clean[key] = m[key]
            elif m.get(key):
                clean[key] = m[key]
        return clean

    @staticmethod
    def _message_display_text(m: dict) -> str:
        return _content_display_text(m.get("content", ""))

    def _api_messages(self, upto: int = None) -> list:
        seq = (self._conversation_messages if upto is None
               else self._conversation_messages[:upto])
        return [self._to_api_message(m) for m in seq]

    @staticmethod
    def _meta_to_message_extra(meta: dict = None) -> dict:
        extra = {}
        if not isinstance(meta, dict):
            return extra
        for key in ("reasoning_content", "server_tool_calls", "annotations"):
            if key == "reasoning_content":
                if key in meta:
                    extra[key] = meta[key]
            elif meta.get(key):
                extra[key] = meta[key]
        return extra

    def _save_current_conversation(self):
        if not self._current_conv_id or not self._conversation_messages:
            return
        title = self._current_conv_title or ""
        if not title:
            for m in self._conversation_messages:
                if m.get("role") == "user":
                    title = self._message_display_text(m)[:40]
                    break
        messages_to_save = [self._to_storage_message(m)
                            for m in self._conversation_messages]
        cm.save_conversation(self._current_conv_id, messages_to_save, title)

    def _load_messages(self, messages: list):
        self._clear()
        self._conversation_messages = list(messages)
        for idx, m in enumerate(messages):
            if m["role"] == "system":
                continue
            bubble = self._add_bubble(self._message_display_text(m),
                                      m["role"] == "user", conversation_index=idx)
            if m.get("annotations") and bubble is not None:
                bubble.set_citations(m.get("annotations"))
            if m.get("reasoning_content") and bubble is not None and m["role"] != "user":
                bubble.set_reasoning(str(m.get("reasoning_content") or ""))
        if self._msg_layout.count() > 1:
            self._welcome.setVisible(False)
        self._scroll_bottom()

    # ── 事件 ──

    def eventFilter(self, obj, event):
        if event.type() == event.Type.KeyPress:
            if event.key() == Qt.Key_Escape:
                if self._worker and self._worker.isRunning():
                    self._stop_generation()
                    return True
            if obj is self._input:
                if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not event.modifiers():
                    self._send()
                    return True
                if (event.key() == Qt.Key_V
                        and bool(event.modifiers() & Qt.ControlModifier)
                        and self._paste_image_from_clipboard()):
                    return True
        elif event.type() == event.Type.FocusIn and obj is self._input:
            self._update_context_preview()
        return super().eventFilter(obj, event)

    def set_context_getter(self, getter):
        self._context_getter = getter

    def set_document_getter(self, getter):
        self._document_getter = getter
        self._update_context_preview()

    def refresh_context_preview(self):
        """文档内容/选区变化时刷新上下文提示条。"""
        self._update_context_preview()

    def _ensure_visible(self):
        self._welcome.setVisible(False)
        self._scroll.setVisible(True)
        self._history_list.setVisible(False)
        self._history_btn.setChecked(False)
        self._chat_stack.setVisible(True)

    AI_ACTION_PROMPTS = {
        "continue_writing": "你是一个专业写作助手。根据用户提供的文本，续写后续内容，保持风格和语气一致。直接输出续写内容，不要解释。",
        "polish": "你是一个专业文字润色专家。优化用户提供的文本，使其更流畅、专业、有表现力。保持原意不变。直接返回润色结果，不要解释。",
        "translate": "你是一个专业翻译。将用户文本翻译为另一种语言（自动检测源语言）。保留 Markdown 格式。直接返回译文，如有必要可在译文后加简短注释。",
        "summarize": "你是一个专业摘要助手。将用户提供的文本提炼为精炼摘要，控制原文 1/5 以内。提取核心观点。直接输出摘要。",
    }

    def execute_action(self, action_type: str, selected_text: str, full_document: str):
        if self._worker and self._worker.isRunning():
            return
        default_prompt = prompt_manager.all()[0].render_system_prompt() if prompt_manager.all() else ""
        system_prompt = self.AI_ACTION_PROMPTS.get(action_type, default_prompt)
        messages = [{"role": "system", "content": system_prompt}]
        if action_type == "summarize" and not selected_text:
            messages.append({"role": "user", "content": f"请为以下全文生成摘要：\n\n{full_document}"})
        elif selected_text:
            messages.append({"role": "user", "content": selected_text})
        else:
            messages.append({"role": "user", "content": full_document})

        action_labels = {
            "continue_writing": "✍ 续写", "polish": "✨ 润色",
            "translate": "🌐 翻译", "summarize": "📋 摘要",
        }
        action_results = {
            "continue_writing": "✍ 续写结果", "polish": "✨ 润色结果",
            "translate": "🌐 翻译结果", "summarize": "📋 摘要结果",
        }
        label = action_labels.get(action_type, action_type)
        result_label = action_results.get(action_type, f"{label} 结果")
        user_content = messages[-1]["content"] if messages else ""
        self._launch_action(messages, label, action_type, user_content,
                            result_label=result_label)

    def _launch_action(self, messages: list, label: str, action_type: str,
                       user_content: str, bubble=None, result_label: str = ""):
        """启动一次性 AI 动作/技能流式任务，并把结果写入对话历史。"""
        self._ensure_visible()
        self._ensure_system_message()
        self._conversation_messages.append(
            {"role": "user", "content": f"**[{label}]**\n\n{user_content}"})
        if bubble is None:
            bubble = ChatBubble("", False)
            bubble.set_text(f"**[{label}]**\n\n⏳ {tr('loading')}")
        bubble._conversation_index = -1
        bubble._is_action = True
        bubble._action_type = action_type
        bubble._action_label = label
        bubble._action_result_label = result_label or f"{label} 结果"
        bubble.insert_clicked.connect(self._on_insert)
        bubble.new_tab_clicked.connect(self._on_new_tab)
        bubble.copy_clicked.connect(self._on_copy)
        self._msg_layout.insertWidget(self._msg_layout.count() - 1, bubble)
        self._scroll_bottom()

        self._send_btn.setVisible(False)
        self._stop_btn.setVisible(True)
        self._input.setEnabled(False)
        self._clear_btn.setEnabled(False)
        self._pending_bubble = bubble
        self._pending_content = ""
        self._pending_reasoning = ""
        self._pending_meta = None
        self.action_started.emit(label)
        self._set_ai_state("thinking")
        self._worker = self._create_worker(messages)
        self._connect_worker(self._worker, self._on_action_finished,
                             self._on_action_error)
        self._worker.start()

    def execute_skill(self, prompt_id: str, selected_text: str = "",
                      full_document: str = "") -> bool:
        """使用提示词库中的技能对选中文本或全文执行一次性生成。"""
        if self._worker and self._worker.isRunning():
            return False
        prompt = prompt_manager.get(prompt_id)
        if not prompt:
            return False
        content = (selected_text or "").strip() or (full_document or "").strip()
        if not content:
            self._ensure_visible()
            self._add_bubble(tr("ai_skill_no_content"), False)
            return False
        label = f"✦ {prompt.name}"
        messages = [
            {"role": "system", "content": prompt.render_system_prompt()},
            {"role": "user", "content": content},
        ]
        self._launch_action(messages, label, f"skill:{prompt.id}", content,
                            result_label=label)
        return True

    def build_skill_menu(self) -> QMenu:
        menu = QMenu(self)
        prompts = [p for p in prompt_manager.all() if not p.is_character]
        groups: dict = {}
        for p in prompts:
            cat = p.category or tr("prompt_mgr_all")
            groups.setdefault(cat, []).append(p)
        preferred = ["公众号", "写作", "翻译", "创意", "编程", "学习",
                     "商务", "营销", "效率"]
        ordered = [c for c in preferred if c in groups]
        ordered += sorted(c for c in groups if c not in ordered)
        for cat in ordered:
            submenu = menu.addMenu(cat)
            for p in groups[cat]:
                act = submenu.addAction(p.name)
                if p.description:
                    act.setToolTip(p.description)
                act.triggered.connect(
                    lambda checked=False, pid=p.id: self._run_skill_by_id(pid))
        if not ordered:
            act = menu.addAction(tr("ai_no_skills"))
            act.setEnabled(False)
        return menu

    def show_skills_menu(self, anchor):
        menu = self.build_skill_menu()
        try:
            pos = anchor.mapToGlobal(QPoint(0, anchor.height() + 2))
            menu.exec(pos)
        finally:
            menu.deleteLater()

    def _run_skill_by_id(self, prompt_id: str):
        selection = ""
        document = ""
        if self._context_getter:
            try:
                selection = self._context_getter() or ""
            except Exception:
                selection = ""
        if self._document_getter:
            try:
                document = self._document_getter() or ""
            except Exception:
                document = ""
        return self.execute_skill(prompt_id, selection, document)

    def _on_action_finished(self, full: str):
        self._send_btn.setVisible(True)
        self._stop_btn.setVisible(False)
        self._input.setEnabled(True)
        self._clear_btn.setEnabled(True)
        self._set_ai_state("idle")
        meta = self._pending_meta if isinstance(self._pending_meta, dict) else {}
        if self._pending_bubble:
            if self._pending_content:
                text = self._pending_content
                label = (getattr(self._pending_bubble, '_action_result_label', '')
                         or "AI 结果")
                self._pending_bubble.set_text(f"**[{label}]**\n\n{text}")
                if meta.get("annotations"):
                    self._pending_bubble.set_citations(meta.get("annotations"))
                idx = len(self._conversation_messages)
                self._pending_bubble._conversation_index = idx
                assistant_msg = {
                    "role": "assistant",
                    "content": f"**[{label}]**\n\n{text}",
                }
                assistant_msg.update(self._meta_to_message_extra(meta))
                self._conversation_messages.append(assistant_msg)
                self._save_current_conversation()
            if self._pending_reasoning:
                self._pending_bubble.set_reasoning(self._pending_reasoning)
            self._pending_bubble.show_actions()
        self._pending_bubble = None
        self._pending_content = ""
        self._pending_reasoning = ""
        self._pending_meta = None

    def _on_action_error(self, err: str):
        self._send_btn.setVisible(True)
        self._stop_btn.setVisible(False)
        self._input.setEnabled(True)
        self._clear_btn.setEnabled(True)
        self._set_ai_state("error")
        if self._pending_bubble:
            self._pending_bubble.set_text(f"**{tr('error_title')}:** {err}")
        self._pending_bubble = None
        self._pending_content = ""
        self._pending_reasoning = ""
        self._pending_meta = None

    def _regenerate(self, bubble):
        if self._worker and self._worker.isRunning():
            return
        idx = bubble._conversation_index
        if idx < 0 or idx >= len(self._conversation_messages):
            return
        if self._conversation_messages[idx]["role"] != "assistant":
            return

        # 旧回复先保留在对话历史中，只有新回复成功返回时才替换；
        # 生成失败或中途停止时不会丢失原回复，也不会误删用户消息。
        api_messages = self._api_messages(idx)
        self._pending_meta = None

        insert_pos = self._msg_layout.indexOf(bubble)
        if insert_pos >= 0:
            self._msg_layout.removeWidget(bubble)
        bubble.deleteLater()

        self._pending_content = ""
        self._pending_reasoning = ""
        self._pending_is_regenerate = True
        self._pending_regen_idx = idx

        self._pending_bubble = ChatBubble("", False)
        self._pending_bubble._conversation_index = idx
        self._pending_bubble.insert_clicked.connect(self._on_insert)
        self._pending_bubble.new_tab_clicked.connect(self._on_new_tab)
        self._pending_bubble.copy_clicked.connect(self._on_copy)
        self._pending_bubble.delete_clicked.connect(self._delete_message)
        self._pending_bubble.regenerate_clicked.connect(self._regenerate)

        if insert_pos >= 0:
            self._msg_layout.insertWidget(insert_pos, self._pending_bubble)
        else:
            self._msg_layout.insertWidget(self._msg_layout.count() - 1, self._pending_bubble)

        self._send_btn.setVisible(False)
        self._stop_btn.setVisible(True)
        self._input.setEnabled(False)
        self._set_ai_state("thinking")

        self._worker = self._create_worker(api_messages)
        self._connect_worker(self._worker, self._on_finished, self._on_error)
        self._worker.start()

    def _scroll_bottom(self):
        self._scroll.verticalScrollBar().setValue(
            self._scroll.verticalScrollBar().maximum()
        )

    def _truncate_history(self):
        try:
            max_turns = int(config_manager.get(
                "ai.max_conversation_turns", self.MAX_CONVERSATION_TURNS) or self.MAX_CONVERSATION_TURNS)
        except (TypeError, ValueError):
            max_turns = self.MAX_CONVERSATION_TURNS
        max_turns = max(1, min(200, max_turns))
        if len(self._conversation_messages) <= max_turns * 2 + 1:
            return
        system = self._conversation_messages[0] if self._conversation_messages and self._conversation_messages[0]["role"] == "system" else None
        keep = self._conversation_messages[-(max_turns * 2):]
        if system:
            keep.insert(0, system)
        self._conversation_messages = keep

    def _clear(self):
        self._stop_generation()
        while self._msg_layout.count() > 0:
            item = self._msg_layout.takeAt(0)
            if item and item.widget():
                item.widget().deleteLater()
        self._msg_layout.addStretch()
        self._welcome.setVisible(True)
        self._conversation_messages = []
        self._pending_bubble = None
        self._pending_content = ""
        self._pending_reasoning = ""
        self._pending_meta = None
        self._current_conv_title = ""
        self._total_prompt_tokens = 0
        self._total_completion_tokens = 0
        self._pending_is_regenerate = False
        self._pending_regen_idx = -1
        self._token_summary_label.setVisible(False)
        self._clear_attachments()
        self._clear_document_attachments()
        self._set_ai_state("idle")

    def _confirm_clear(self) -> bool:
        if self._conversation_messages and len(self._conversation_messages) > 1:
            reply = QMessageBox.question(
                self, tr("ai_confirm_clear_title"),
                tr("ai_confirm_clear_msg"),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No
            )
            return reply == QMessageBox.Yes
        return True

    def _on_prompt_changed(self):
        self._clear()
        # 切换提示词后开启新对话，避免新对话覆盖旧提示词下的历史记录文件
        self._current_conv_id = cm.new_id()

    def _ensure_system_message(self) -> None:
        """确保对话历史头部包含 system 消息（动作生成/旧历史可能缺少）。"""
        sys_msg = {"role": "system", "content": self._current_system_prompt()}
        if not self._conversation_messages:
            self._conversation_messages.append(sys_msg)
        elif self._conversation_messages[0].get("role") != "system":
            self._conversation_messages.insert(0, sys_msg)
            self._rebuild_bubble_indices()

    def _send(self):
        text = self._input.toPlainText().strip()
        has_images = bool(self._attachments)
        has_docs = bool(self._doc_attachments)
        if ((not text and not has_images and not has_docs)
                or (self._worker and self._worker.isRunning())):
            return
        if has_docs:
            if any(d.get("status") == "uploading" for d in self._doc_attachments):
                QMessageBox.information(self, tr("ai_attach_document"),
                                        tr("ai_doc_uploading_wait"))
                return
            failed = [f"{d.get('name')}: {d.get('error')}"
                      for d in self._doc_attachments
                      if d.get("status") != "ready" or not d.get("file_id")]
            if failed:
                QMessageBox.warning(self, tr("ai_attach_document"),
                                    tr("ai_doc_upload_failed_msg").format(
                                        errors="\n".join(failed)))
                return
        self._welcome.setVisible(False)
        self._input.clear()

        if not ai_client.available:
            self._add_bubble(tr("ai_not_configured"), False)
            return

        self._ensure_system_message()

        text_for_user = text or tr("ai_image_default_prompt")
        context_text = self._build_context_message(text_for_user)
        if has_images or has_docs:
            detail = self._image_detail()
            user_content = [{"type": "text", "text": context_text}]
            for att in self._attachments:
                user_content.append({
                    "type": "local_image",
                    "path": att["path"],
                    "detail": detail,
                })
            for doc in self._doc_attachments:
                user_content.append({
                    "type": "file",
                    "file_id": doc["file_id"],
                    "name": doc.get("name", ""),
                })
            display_text = self._content_display_text_for(
                text_for_user, len(self._attachments), len(self._doc_attachments))
        else:
            user_content = context_text
            display_text = text_for_user

        self._update_context_preview()
        self._conversation_messages.append({"role": "user", "content": user_content})
        self._clear_attachments()
        self._clear_document_attachments()
        self._truncate_history()

        api_messages = self._api_messages()
        user_count = sum(1 for m in self._conversation_messages
                         if m.get("role") == "user")
        enable_title = (user_count == 1
                        and bool(config_manager.get("ai.deepseek_auto_title", True)))

        user_idx = len(self._conversation_messages) - 1
        self._add_bubble(display_text, True, conversation_index=user_idx)
        self._pending_content = ""
        self._pending_reasoning = ""
        self._pending_meta = None
        self._pending_is_regenerate = False
        self._pending_regen_idx = -1

        self._pending_content_index = len(self._conversation_messages)
        self._pending_bubble = ChatBubble("", False)
        self._pending_bubble._conversation_index = self._pending_content_index
        self._pending_bubble.insert_clicked.connect(self._on_insert)
        self._pending_bubble.new_tab_clicked.connect(self._on_new_tab)
        self._pending_bubble.copy_clicked.connect(self._on_copy)
        self._pending_bubble.delete_clicked.connect(self._delete_message)
        self._pending_bubble.regenerate_clicked.connect(self._regenerate)
        self._msg_layout.insertWidget(self._msg_layout.count() - 1, self._pending_bubble)

        self._send_btn.setVisible(False)
        self._stop_btn.setVisible(True)
        self._input.setEnabled(False)
        self._clear_btn.setEnabled(False)
        self._set_ai_state("thinking")

        self._worker = self._create_worker(api_messages, enable_title=enable_title)
        self._connect_worker(self._worker, self._on_finished, self._on_error)
        self._worker.start()

    @staticmethod
    def _content_display_text_for(text: str, image_count: int,
                                  doc_count: int = 0) -> str:
        text = text or ""
        notes = []
        if image_count:
            notes.append(f"🖼 {tr('ai_image_count', count=image_count)}")
        if doc_count:
            notes.append(f"📄 {tr('ai_doc_count', count=doc_count)}")
        if not notes:
            return text
        note_text = "\n".join(notes)
        return f"{text}\n\n{note_text}" if text else note_text

    def _create_worker(self, messages: list, enable_title: bool = False):
        worker = AIStreamWorker(messages)
        conv_id = getattr(self, "_current_conv_id", "") or None
        if conv_id:
            worker.session_id = conv_id
        try:
            worker.web_search = bool(self._web_btn.isChecked())
        except Exception:
            worker.web_search = False
        worker.enable_title = bool(enable_title)
        return worker

    def _set_ai_state(self, state: str):
        self._ai_state = state
        texts = {
            "thinking": tr("ai_state_thinking"),
            "streaming": tr("ai_state_streaming"),
            "tool": tr("ai_state_tool"),
            "uploading": tr("ai_state_uploading"),
            "stopped": tr("ai_state_stopped"),
            "error": tr("ai_state_error"),
        }
        label = getattr(self, "_ai_state_label", None)
        if label is None:
            return
        text = texts.get(state, "")
        label.setText(text)
        label.setProperty("state", state)
        try:
            label.style().unpolish(label)
            label.style().polish(label)
        except Exception:
            pass
        label.setVisible(bool(text))

    def _connect_worker(self, worker, finished_slot, error_slot):
        worker.chunk_received.connect(self._on_chunk)
        worker.reasoning_chunk.connect(self._on_reasoning_chunk)
        worker.usage_received.connect(self._on_usage)
        detail_sig = getattr(worker, "usage_detail", None)
        if detail_sig is not None:
            detail_sig.connect(self._on_usage_detail)
        meta_sig = getattr(worker, "meta_received", None)
        if meta_sig is not None:
            meta_sig.connect(self._on_meta)
        tool_sig = getattr(worker, "tool_event", None)
        if tool_sig is not None:
            tool_sig.connect(self._on_tool_event)
        worker.finished.connect(finished_slot)
        worker.error_occurred.connect(error_slot)

    def _on_chunk(self, text: str):
        self._pending_content += text
        if self._pending_bubble:
            self._pending_bubble.set_text(self._pending_content)
        if self._ai_state in ("thinking", "tool"):
            self._set_ai_state("streaming")
        self._scroll_bottom()

    def _on_reasoning_chunk(self, text: str):
        self._pending_reasoning += text
        if self._pending_bubble:
            self._pending_bubble.append_reasoning(text)
        if self._ai_state not in ("streaming", "tool"):
            self._set_ai_state("thinking")

    def _on_tool_event(self, event):
        if not isinstance(event, dict):
            return
        etype = str(event.get("type", ""))
        if etype == "call_started":
            action = str(event.get("action", "") or "")
            name = str(event.get("name", "") or "")
            if action in ("read_link", "open_page", "find_in_page") \
                    or name == "deepseek_read_url":
                self._set_ai_state("tool")
                self._ai_state_label.setText(tr("ai_state_reading_url"))
            else:
                self._set_ai_state("tool")
                self._ai_state_label.setText(tr("ai_state_searching"))
        elif etype == "call_completed":
            self._set_ai_state("tool")
            self._ai_state_label.setText(tr("ai_state_tool_done"))
        elif etype == "step_reasoning_done":
            self._set_ai_state("thinking")

    def _on_usage(self, prompt_tokens: int, completion_tokens: int):
        if self._pending_bubble:
            self._pending_bubble.set_usage(prompt_tokens, completion_tokens)
        self._total_prompt_tokens += prompt_tokens
        self._total_completion_tokens += completion_tokens
        total = self._total_prompt_tokens + self._total_completion_tokens
        self._token_summary_label.setText(
            f"📊 {tr('usage_summary', prompt=self._total_prompt_tokens, completion=self._total_completion_tokens, total=total)}"
        )
        self._token_summary_label.setVisible(True)

    def _on_usage_detail(self, usage):
        prompt = int(getattr(usage, "prompt_tokens", 0) or 0)
        completion = int(getattr(usage, "completion_tokens", 0) or 0)
        cached = int(getattr(usage, "cached_tokens", 0) or 0)
        reasoning = int(getattr(usage, "reasoning_tokens", 0) or 0)
        searches = int(getattr(usage, "search_count", 0) or 0)
        fetches = int(getattr(usage, "fetch_count", 0) or 0)
        total = self._total_prompt_tokens + self._total_completion_tokens
        text = f"📊 {tr('usage_summary', prompt=self._total_prompt_tokens, completion=self._total_completion_tokens, total=total)}"
        extras = []
        if cached:
            extras.append(tr("usage_cached", tokens=cached))
        if reasoning:
            extras.append(tr("usage_reasoning", tokens=reasoning))
        if searches or fetches:
            extras.append(tr("usage_search", count=searches + fetches))
        if extras:
            text += " · " + " · ".join(extras)
        self._token_summary_label.setText(text)
        self._token_summary_label.setVisible(True)
        if self._pending_bubble and hasattr(self._pending_bubble, "set_usage"):
            try:
                self._pending_bubble.set_usage(
                    prompt, completion, cached=cached, reasoning=reasoning,
                    searches=searches + fetches)
            except TypeError:
                pass

    def _on_meta(self, meta):
        if not isinstance(meta, dict):
            return
        if not isinstance(self._pending_meta, dict):
            self._pending_meta = {}
        self._pending_meta.update(meta)

    def _on_finished(self, full: str):
        self._send_btn.setVisible(True)
        self._stop_btn.setVisible(False)
        self._input.setEnabled(True)
        self._input.setFocus()
        self._clear_btn.setEnabled(True)
        meta = self._pending_meta if isinstance(self._pending_meta, dict) else {}
        if self._pending_bubble:
            if self._pending_content:
                self._pending_bubble.set_text(self._pending_content)
            if self._pending_reasoning:
                self._pending_bubble.set_reasoning(self._pending_reasoning)
            if meta.get("annotations"):
                self._pending_bubble.set_citations(meta.get("annotations"))
            self._pending_bubble.show_actions()
        self._set_ai_state("idle")
        title = meta.get("title", "")
        if full:
            assistant_msg = {"role": "assistant", "content": full}
            assistant_msg.update(self._meta_to_message_extra(meta))
            if (self._pending_is_regenerate
                    and 0 <= self._pending_regen_idx < len(self._conversation_messages)):
                self._conversation_messages[self._pending_regen_idx] = assistant_msg
            else:
                insert_idx = self._pending_bubble._conversation_index if self._pending_bubble else -1
                if 0 <= insert_idx <= len(self._conversation_messages):
                    self._conversation_messages.insert(insert_idx, assistant_msg)
                else:
                    self._conversation_messages.append(assistant_msg)
        if title:
            self._current_conv_title = str(title)
            if self._showing_history:
                self._refresh_history_list()
        self._pending_bubble = None
        self._pending_content = ""
        self._pending_reasoning = ""
        self._pending_meta = None
        self._pending_is_regenerate = False
        self._pending_regen_idx = -1
        self._save_current_conversation()

    def _on_error(self, err: str):
        self._send_btn.setVisible(True)
        self._stop_btn.setVisible(False)
        self._input.setEnabled(True)
        self._clear_btn.setEnabled(True)
        self._set_ai_state("error")
        if self._pending_bubble:
            self._pending_bubble.set_text(f"**{tr('error_title')}:** {err}")
            self._pending_bubble.show_actions()
        else:
            self._add_bubble(f"{tr('error_title')}: {err}", False)
        if (not self._pending_is_regenerate and self._conversation_messages
                and self._conversation_messages[-1]["role"] == "user"):
            self._conversation_messages.pop()
        self._pending_is_regenerate = False
        self._pending_regen_idx = -1
        self._pending_bubble = None
        self._pending_content = ""
        self._pending_reasoning = ""
        self._pending_meta = None

    def _delete_message(self, bubble):
        idx = bubble._conversation_index
        if idx < 0 or idx >= len(self._conversation_messages):
            bubble.deleteLater()
            return
        role = self._conversation_messages[idx]["role"]
        indices_to_remove = {idx}
        if role == "user" and idx + 1 < len(self._conversation_messages):
            indices_to_remove.add(idx + 1)
        elif role == "assistant" and idx - 1 >= 0:
            indices_to_remove.add(idx - 1)
        for i in sorted(indices_to_remove, reverse=True):
            self._conversation_messages.pop(i)
        # 同时移除被删除消息对应的所有气泡（成对的 user/assistant 两条都要消失）。
        # 注意先收集快照再删除，边遍历边 removeWidget 会导致索引错位漏删。
        stale_bubbles = []
        for i in range(self._msg_layout.count()):
            item = self._msg_layout.itemAt(i)
            w = item.widget() if item else None
            if isinstance(w, ChatBubble) and w._conversation_index in indices_to_remove:
                stale_bubbles.append(w)
        for w in stale_bubbles:
            self._msg_layout.removeWidget(w)
            w.deleteLater()
        self._rebuild_bubble_indices()
        self._save_current_conversation()
        if not self._conversation_messages or (
                len(self._conversation_messages) == 1
                and self._conversation_messages[0].get("role") == "system"):
            self._welcome.setVisible(True)

    def _rebuild_bubble_indices(self):
        conv_idx = 1 if (self._conversation_messages and self._conversation_messages[0].get("role") == "system") else 0
        for i in range(self._msg_layout.count()):
            item = self._msg_layout.itemAt(i)
            if item and item.widget() and isinstance(item.widget(), ChatBubble):
                if conv_idx < len(self._conversation_messages):
                    item.widget()._conversation_index = conv_idx
                else:
                    item.widget()._conversation_index = -1
                conv_idx += 1
        if self._msg_layout.count() <= 1:
            self._welcome.setVisible(True)

    def _on_insert(self, text: str): self.insert_requested.emit(text)

    def _on_new_tab(self, text: str): self.new_tab_requested.emit(text)

    def _on_copy(self, text: str):
        try:
            QApplication.clipboard().setText(text)
        except Exception:
            try:
                import pyperclip
                pyperclip.copy(text)
            except Exception:
                pass

    def _export_conversation(self):
        if not self._conversation_messages:
            QMessageBox.information(self, tr("conv_export_title"), tr("conv_export_empty"))
            return
        from pathlib import Path
        path, selected_filter = QFileDialog.getSaveFileName(
            self, tr("conv_export_title"), str(Path.home() / tr("conv_export_filename")),
            "Markdown (*.md);;JSON (*.json)"
        )
        if not path:
            return
        if path.endswith(".json"):
            import json
            try:
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(self._conversation_messages, f, ensure_ascii=False, indent=2)
                QMessageBox.information(self, tr("export_success"), tr("conv_export_success").format(path=path))
            except Exception as e:
                QMessageBox.warning(self, tr("conv_export_fail"), str(e))
            return
        lines = ["# AI 对话记录\n"]
        for m in self._conversation_messages:
            role = m.get("role", "")
            content = self._message_display_text(m)
            if role == "system":
                lines.append(f"> **系统提示词:**\n>\n> {content.replace(chr(10), chr(10) + '> ')}\n")
            elif role == "user":
                lines.append(f"## 用户\n\n{content}\n")
            elif role == "assistant":
                lines.append(f"## AI 助手\n\n{content}\n")
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(lines))
            QMessageBox.information(self, tr("export_success"), tr("conv_export_success").format(path=path))
        except Exception as e:
            QMessageBox.warning(self, tr("conv_export_fail"), str(e))

    def _stop_generation(self):
        if self._worker and self._worker.isRunning():
            self._worker.stop()
            self._worker.quit()
            if not self._worker.wait(800):
                signals = [
                    self._worker.chunk_received,
                    self._worker.reasoning_chunk,
                    self._worker.usage_received,
                    self._worker.finished,
                    self._worker.error_occurred,
                ]
                for attr in ("usage_detail", "meta_received", "tool_event"):
                    sig = getattr(self._worker, attr, None)
                    if sig is not None:
                        signals.append(sig)
                for sig in signals:
                    try:
                        sig.disconnect()
                    except (TypeError, RuntimeError):
                        pass
                self._retired_workers.append(self._worker)
        self._send_btn.setVisible(True)
        self._stop_btn.setVisible(False)
        self._input.setEnabled(True)
        self._input.setFocus()
        self._clear_btn.setEnabled(True)
        self._set_ai_state("stopped")
        if self._pending_bubble:
            if self._pending_content:
                self._pending_bubble.set_text(self._pending_content + f"\n\n*{tr('ai_stopped')}*")
                if (self._pending_is_regenerate
                        and 0 <= self._pending_regen_idx < len(self._conversation_messages)):
                    self._conversation_messages[self._pending_regen_idx] = {
                        "role": "assistant", "content": self._pending_content}
                else:
                    insert_idx = self._pending_bubble._conversation_index
                    if 0 <= insert_idx <= len(self._conversation_messages):
                        self._conversation_messages.insert(insert_idx, {"role": "assistant", "content": self._pending_content})
                    else:
                        self._conversation_messages.append({"role": "assistant", "content": self._pending_content})
                self._save_current_conversation()
            self._pending_bubble.show_actions()
        self._pending_bubble = None
        self._pending_content = ""
        self._pending_reasoning = ""
        self._pending_meta = None
        self._pending_is_regenerate = False
        self._pending_regen_idx = -1

    def stop(self):
        self._stop_generation()
        for worker in list(self._retired_workers):
            try:
                worker.wait(1000)
            except Exception:
                pass
        for th in list(self._doc_upload_threads):
            try:
                th.wait(1000)
            except Exception:
                pass

    def _add_bubble(self, text: str, is_user: bool, conversation_index: int = -1):
        bubble = ChatBubble(text, is_user)
        bubble._conversation_index = conversation_index
        bubble.delete_clicked.connect(self._delete_message)
        if not is_user:
            bubble.insert_clicked.connect(self._on_insert)
            bubble.new_tab_clicked.connect(self._on_new_tab)
            bubble.copy_clicked.connect(self._on_copy)
            bubble.regenerate_clicked.connect(self._regenerate)
        self._msg_layout.insertWidget(self._msg_layout.count() - 1, bubble)
        self._scroll_bottom()
        return bubble
