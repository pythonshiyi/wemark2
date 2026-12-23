import re
import shutil
import warnings
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtGui import (
    QTextCursor,
    QTextDocument,
    QTextOption,
    QPainter,
    QColor,
    QFont,
    QPen,
    QTextFormat,
    QTextBlockFormat,
    QPixmap,
    QFontMetrics,
)
from PySide6.QtWidgets import QTextEdit, QMenu, QFileDialog, QWidget, QApplication

from core.config import config_manager as _cfg
from core.i18n import tr


_IMAGE_EXTS = {'.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp'}


def _is_image_file(path: str) -> bool:
    return Path(path).suffix.lower() in _IMAGE_EXTS


class LineNumberArea(QWidget):
    def __init__(self, editor):
        super().__init__(editor)
        self._editor = editor
        self.setObjectName("LineNumberArea")
        self.setCursor(Qt.ArrowCursor)

    def paintEvent(self, event):
        self._editor._draw_line_numbers(event)
        super().paintEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._editor._line_number_press(event.position().y(),
                                           bool(event.modifiers() & Qt.ShiftModifier))
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.LeftButton:
            self._editor._line_number_drag(event.position().y())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._editor._line_drag_anchor = -1
        super().mouseReleaseEvent(event)


class Editor(QTextEdit):
    scroll_changed = Signal(float)
    cursor_line_changed = Signal(int, int)
    mode_changed = Signal()
    ai_action_requested = Signal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Editor")
        self.setAcceptRichText(False)
        self.setWordWrapMode(QTextOption.WordWrap)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFrameShape(QTextEdit.NoFrame)

        self._line_number_area = LineNumberArea(self)
        self.document().setDocumentMargin(16)

        self._auto_pairs = {
            "(": ")", "[": "]", "{": "}", '"': '"', "*": "*", "_": "_", "`": "`",
            "「": "」", "《": "》", "'": "'", "『": "』", "【": "】",
        }
        self._dark = _cfg.get("theme", "light") == "dark"
        self._current_line_bg = QColor("#2a2a3c" if self._dark else "#e8f4fd")
        self._focus_mode = False
        self._typewriter_scroll = False
        self._last_typed = ""
        self._typing = False
        self._line_drag_anchor = -1
        self._fmt_applied = None

        from ui.markdown_highlighter import MarkdownHighlighter
        self.highlighter = MarkdownHighlighter(self.document(), dark=self._dark)

        self.verticalScrollBar().valueChanged.connect(self._on_scroll)
        self.textChanged.connect(self._on_text_changed)
        self.cursorPositionChanged.connect(self._on_cursor_moved)

        self._change_timer = QTimer(self)
        self._change_timer.setSingleShot(True)
        self._change_timer.setInterval(250)

        self.setCursorWidth(2)
        self._highlight_current_line()
        self._update_line_number_area()

    def _on_scroll(self, value: int):
        mx = self.verticalScrollBar().maximum()
        if mx > 0:
            self.scroll_changed.emit(value / mx)
        self._line_number_area.update()

    def _on_text_changed(self):
        self._change_timer.start()
        self._update_line_number_area()

    def _on_cursor_moved(self):
        self._highlight_current_line()
        self._line_number_area.update()
        if not self._typing:
            self._last_typed = ""
        if self._typewriter_scroll:
            self._center_cursor()
        cursor = self.textCursor()
        self.cursor_line_changed.emit(
            cursor.blockNumber() + 1,
            max(1, self.document().blockCount()),
        )

    def _center_cursor(self):
        cursor = self.textCursor()
        block_rect = self.cursorRect(cursor)
        viewport_height = self.viewport().height()
        sb = self.verticalScrollBar()
        cursor_center = block_rect.top() + block_rect.height() / 2
        try:
            ratio = float(_cfg.get("typewriter.scroll_position", 0.35))
        except (TypeError, ValueError):
            ratio = 0.35
        ratio = max(0.1, min(0.9, ratio))
        target_center = viewport_height * ratio
        sb.setValue(int(sb.value() + cursor_center - target_center))

    def apply_theme(self):
        """主题切换后刷新编辑器配色（高亮器、当前行背景）。"""
        self._dark = _cfg.get("theme", "light") == "dark"
        self._current_line_bg = QColor("#2a2a3c" if self._dark else "#e8f4fd")
        if hasattr(self, "highlighter") and self.highlighter:
            self.highlighter.set_theme(self._dark)
        self._highlight_current_line()
        self._line_number_area.update()
        self.viewport().update()

    def set_on_change_callback(self, cb):
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                self._change_timer.timeout.disconnect()
        except (TypeError, RuntimeError):
            pass
        self._change_timer.timeout.connect(cb)

    def get_markdown(self) -> str:
        return self.toPlainText()

    def _line_number_width(self) -> int:
        show = _cfg.get("editor.show_line_numbers", True)
        if not show:
            return 0
        line_font = QFont(self.font())
        line_font.setPointSize(max(8, self.font().pointSize() - 1))
        fm = QFontMetrics(line_font)
        digits = max(3, len(str(max(1, self.document().blockCount()))))
        return fm.horizontalAdvance("0" * digits) + 24

    def _update_line_number_area(self):
        width = self._line_number_width()
        self.setViewportMargins(width, 0, 0, 0)
        self._line_number_area.setFixedWidth(width)
        self._line_number_area.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        cr = self.contentsRect()
        self._line_number_area.setGeometry(
            cr.left(), cr.top(), self._line_number_width(), cr.height()
        )

    def update_settings(self, config: dict):
        font_family = config.get("font_family")
        font_size = config.get("font_size")
        if font_family or font_size:
            font = self.font()
            if font_family:
                font.setFamily(font_family)
            if font_size:
                font.setPointSize(font_size)
            self.setFont(font)

        word_wrap = config.get("word_wrap")
        if word_wrap is not None:
            self.setWordWrapMode(QTextOption.WordWrap if word_wrap else QTextOption.NoWrap)

        tab_width = config.get("tab_width")
        if tab_width is not None:
            font = self.font()
            self.setTabStopDistance(QFontMetrics(font).horizontalAdvance("0") * tab_width)

        line_spacing = config.get("line_spacing")
        para_spacing = config.get("paragraph_spacing")
        if line_spacing is not None or para_spacing is not None:
            bottom_margin = {"compact": 0.0, "normal": 4.0, "loose": 10.0}.get(
                para_spacing, 4.0)
            fmt_key = (round(float(line_spacing), 3) if line_spacing is not None else None,
                       bottom_margin if para_spacing is not None else None)
            # 避免每次切换标签/重复应用设置时都重写全部 block 格式（会污染撤销栈）
            first_fmt = self.document().firstBlock().blockFormat()
            already = (
                getattr(self, "_fmt_applied", None) == fmt_key
                and (line_spacing is None
                     or abs(first_fmt.lineHeight() - float(line_spacing) * 100) < 0.01)
                and (para_spacing is None
                     or abs(first_fmt.bottomMargin() - bottom_margin) < 0.01)
            )
            if already:
                self._update_line_number_area()
                return
            was_modified = self.document().isModified()
            doc = self.document()
            tc = QTextCursor(doc)
            tc.beginEditBlock()
            block = doc.begin()
            while block.isValid():
                fmt = block.blockFormat()
                if line_spacing is not None:
                    fmt.setLineHeight(float(line_spacing) * 100,
                                      QTextBlockFormat.ProportionalHeight.value)
                if para_spacing is not None:
                    fmt.setBottomMargin(bottom_margin)
                tc.setPosition(block.position())
                tc.setBlockFormat(fmt)
                block = block.next()
            tc.endEditBlock()
            doc.setModified(was_modified)
            self._fmt_applied = fmt_key

        self._update_line_number_area()

    def _draw_line_numbers(self, event):
        show = _cfg.get("editor.show_line_numbers", True)
        if not show or self.toPlainText() == "":
            return

        is_dark = _cfg.get("theme", "light") == "dark"
        w = self._line_number_area.width()
        line_font = QFont(self.font())
        line_font.setPointSize(max(8, self.font().pointSize() - 1))
        fm = QFontMetrics(line_font)
        line_height = fm.height()

        block_count = self.document().blockCount()
        cursor_block = self.textCursor().blockNumber()
        scroll_top = self.verticalScrollBar().value()
        viewport_height = self.viewport().height()
        doc_layout = self.document().documentLayout()

        if is_dark:
            line_bg = QColor("#2a2a3c")
            line_bg_current = QColor("#3a3a5c")
            num_color_current = QColor("#89b4fa")
            num_color = QColor("#a6adc8")
        else:
            line_bg = QColor("#f5f6f8")
            line_bg_current = QColor("#e8f0fe")
            num_color_current = QColor("#1565c0")
            num_color = QColor("#555555")

        p = QPainter(self._line_number_area)
        try:
            p.setRenderHint(QPainter.Antialiasing)
            p.fillRect(event.rect(), line_bg)

            # 按实际 block 布局位置定位可见行，兼容自定义行距（不能按字体行高估算）
            for i in range(block_count):
                block = self.document().findBlockByNumber(i)
                if not block.isValid():
                    continue
                rect = doc_layout.blockBoundingRect(block)
                y_pos = rect.top() - scroll_top
                h = rect.height()
                if y_pos + h < 0:
                    continue
                if y_pos > viewport_height:
                    break
                line1_h = line_height
                try:
                    if block.layout() and block.layout().lineCount() > 0:
                        line1_h = int(block.layout().lineAt(0).height()) or line_height
                except Exception:
                    line1_h = line_height
                if h < 1:
                    h = line1_h

                num_str = str(i + 1)
                is_current = (i == cursor_block)

                if is_current:
                    p.fillRect(0, int(y_pos), w, int(h), line_bg_current)
                    p.setPen(QPen(num_color_current, 2))
                else:
                    p.setPen(QPen(num_color, 1))

                num_w = fm.horizontalAdvance(num_str)
                text_h = min(int(h), line1_h)
                p.drawText(
                    w - 10 - num_w, int(y_pos),
                    num_w, max(text_h, line_height),
                    Qt.AlignRight | Qt.AlignVCenter,
                    num_str,
                )
        finally:
            p.end()

    def _highlight_current_line(self):
        extra = QTextEdit.ExtraSelection()
        extra.format.setBackground(self._current_line_bg)
        extra.format.setProperty(QTextFormat.FullWidthSelection, True)
        extra.cursor = self.textCursor()
        extra.cursor.clearSelection()
        self.setExtraSelections([extra])

    def _insert_image(self, filepath: str):
        cache_dir = Path.home() / ".wemark2" / "paste_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        suffix = Path(filepath).suffix.lower()
        if suffix == ".gif":
            # 保留 GIF 动画，不做 PNG 重编码
            dest = cache_dir / f"img_{ts}.gif"
            shutil.copy2(filepath, dest)
        else:
            dest = cache_dir / f"img_{ts}.png"
            pixmap = QPixmap(filepath)
            if not pixmap.isNull():
                pixmap.save(str(dest), "PNG")
            else:
                shutil.copy2(filepath, dest)

        from core import image_hosting
        from core.i18n import tr
        src = str(dest)
        if image_hosting.is_enabled():
            should_upload = bool(_cfg.get("image_host.auto_upload_on_insert", False))
            if not should_upload:
                from PySide6.QtWidgets import QMessageBox
                reply = QMessageBox.question(
                    self, tr("image_host_ask_title"), tr("image_host_ask_msg"),
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
                should_upload = reply == QMessageBox.Yes
            if should_upload:
                from PySide6.QtGui import QCursor
                QApplication.setOverrideCursor(QCursor(Qt.WaitCursor))
                try:
                    src = image_hosting.upload_with_cache(str(dest))
                except Exception as e:
                    QMessageBox.warning(self, tr("error_title"),
                                        tr("image_host_upload_failed", error=str(e)))
                finally:
                    QApplication.restoreOverrideCursor()

        cursor = self.textCursor()
        cursor.insertText(f"![]({src})\n")

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile() and _is_image_file(url.toLocalFile()):
                    event.acceptProposedAction()
                    return
        super().dragEnterEvent(event)

    def dropEvent(self, event):
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile() and _is_image_file(url.toLocalFile()):
                    self._insert_image(url.toLocalFile())
                    event.acceptProposedAction()
                    return
        super().dropEvent(event)

    def _line_number_at(self, y: int) -> int:
        """根据行号区内的 y 坐标定位 block 序号。"""
        if self._line_number_width() <= 0:
            return -1
        scroll_top = self.verticalScrollBar().value()
        layout = self.document().documentLayout()
        best = -1
        best_dist = None
        for i in range(self.document().blockCount()):
            block = self.document().findBlockByNumber(i)
            if not block.isValid():
                continue
            rect = layout.blockBoundingRect(block)
            top = int(rect.top() - scroll_top)
            bottom = top + max(1, int(rect.height()))
            if top <= y <= bottom:
                return i
            dist = min(abs(y - top), abs(y - bottom))
            if best_dist is None or dist < best_dist:
                best, best_dist = i, dist
        return best if best_dist is not None and best_dist < 28 else -1

    def _line_number_press(self, y: float, extend_selection: bool = False):
        block_num = self._line_number_at(int(y))
        if block_num < 0:
            return
        if extend_selection and self._line_drag_anchor >= 0:
            self._line_drag_to(block_num)
        else:
            self._apply_line_selection(block_num, block_num)
            self._line_drag_anchor = block_num

    def _line_number_drag(self, y: float):
        if self._line_drag_anchor < 0:
            return
        block_num = self._line_number_at(int(y))
        if block_num >= 0:
            self._line_drag_to(block_num)

    def _line_drag_to(self, block_num: int):
        start = min(self._line_drag_anchor, block_num)
        end = max(self._line_drag_anchor, block_num)
        self._apply_line_selection(start, end)

    def _apply_line_selection(self, start: int, end: int):
        start_block = self.document().findBlockByNumber(start)
        end_block = self.document().findBlockByNumber(end)
        if not start_block.isValid() or not end_block.isValid():
            return
        cursor = QTextCursor(self.document())
        cursor.setPosition(start_block.position())
        cursor.setPosition(end_block.position(), QTextCursor.KeepAnchor)
        cursor.movePosition(QTextCursor.EndOfBlock, QTextCursor.KeepAnchor)
        self.setTextCursor(cursor)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            pos = event.position().toPoint()
            margin = self.viewportMargins().left()
            if pos.x() < margin:
                block_num = self._line_number_at(pos.y())
                if block_num >= 0:
                    self._apply_line_selection(block_num, block_num)
                    self._line_drag_anchor = block_num
                    return
        self._line_drag_anchor = -1
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.LeftButton and self._line_drag_anchor >= 0:
            pos = event.position().toPoint()
            margin = self.viewportMargins().left()
            if pos.x() < margin:
                block_num = self._line_number_at(pos.y())
                if block_num >= 0:
                    self._line_drag_to(block_num)
                    return
        super().mouseMoveEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)

        if self.toPlainText() == "":
            p = QPainter(self.viewport())
            try:
                p.setPen(QColor(180, 180, 190, 80))
                font = self.font()
                font.setPointSize(15)
                p.setFont(font)
                rect = self.viewport().rect().adjusted(60, 28, -40, -24)
                p.drawText(rect, Qt.TextWordWrap, tr("editor_placeholder"))
            finally:
                p.end()
            if self._line_number_width() == 0:
                return

        if self._focus_mode:
            is_dark = _cfg.get("theme", "light") == "dark"
            block_count = self.document().blockCount()
            cursor_block = self.textCursor().blockNumber()
            if block_count > 1:
                viewport_height = self.viewport().height()
                scroll_top = self.verticalScrollBar().value()
                focus_alpha = _cfg.get("typewriter.focus_opacity", 160)
                overlay = QColor(255, 255, 255, focus_alpha) if not is_dark else QColor(0, 0, 0, focus_alpha)
                doc_layout = self.document().documentLayout()
                p = QPainter(self.viewport())
                try:
                    p.setPen(Qt.NoPen)
                    for i in range(block_count):
                        if i == cursor_block:
                            continue
                        block = self.document().findBlockByNumber(i)
                        if not block.isValid():
                            continue
                        rect = doc_layout.blockBoundingRect(block)
                        y = int(rect.top() - scroll_top)
                        h = int(rect.height())
                        if y + h < 0:
                            continue
                        if y > viewport_height:
                            break
                        p.fillRect(0, y, self.viewport().width(), max(h, 1), overlay)
                finally:
                    p.end()

    _SNIPPETS = sorted([
        ("-->", "→"),
        ("==>", "⇒"),
        ("->>", "↠"),
        ("...", "…"),
        ("!=", "≠"),
        ("<=", "≤"),
        (">=", "≥"),
        ("+-", "±"),
        ("<<", "«"),
        (">>", "»"),
        ("(tm)", "™"),
        ("(c)", "©"),
        ("(r)", "®"),
    ], key=lambda x: -len(x[0]))

    @staticmethod
    def _check_snippet(text: str):
        for trigger, result in Editor._SNIPPETS:
            if text.endswith(trigger):
                return (trigger, result)
        return None

    def _show_slash_command_menu(self):
        line_so_far = self.textCursor().block().text()[:self.textCursor().positionInBlock()]
        line_start = line_so_far[:line_so_far.rfind("/")] if "/" in line_so_far else ""
        if line_start.strip():
            return
        cursor_at = self.textCursor()
        cr = self.cursorRect(cursor_at)
        global_pos = self.viewport().mapToGlobal(cr.bottomLeft())
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu { background: #fff; border: 1px solid #ddd; border-radius: 6px; padding: 4px; }"
            "QMenu::item { padding: 6px 20px; border-radius: 4px; font-size: 13px; }"
            "QMenu::item:selected { background: #e8f0fe; color: #1a73e8; }"
        )
        actions = [
            ("H1  一级标题", lambda: self._replace_slash("# ")),
            ("H2  二级标题", lambda: self._replace_slash("## ")),
            ("H3  三级标题", lambda: self._replace_slash("### ")),
            ("", None),
            ("-  无序列表", lambda: self._replace_slash("- ")),
            ("1.  有序列表", lambda: self._replace_slash("1. ")),
            (">  引用", lambda: self._replace_slash("> ")),
            ("```  代码块", lambda: self._replace_slash("```\n\n```") or self._move_cursor_up(1)),
            ("---  分割线", lambda: self._replace_slash("\n---\n")),
            ("", None),
            ("🔗  链接", lambda: self._replace_slash("") or self.apply_link()),
            ("🖼  图片", lambda: self._replace_slash("") or self.apply_image()),
            ("⊞  表格", lambda: self._replace_slash("") or self.apply_table()),
        ]
        for label, slot in actions:
            if not label:
                menu.addSeparator()
                continue
            a = menu.addAction(label)
            if slot:
                a.triggered.connect(slot)
        menu.exec(global_pos)

    def _replace_slash(self, text: str):
        cursor = self.textCursor()
        pos = cursor.positionInBlock()
        cursor.movePosition(QTextCursor.StartOfBlock)
        cursor.movePosition(QTextCursor.Right, QTextCursor.KeepAnchor, pos)
        sel = cursor.selectedText()
        slash_pos = sel.rfind("/")
        if slash_pos >= 0:
            cursor.setPosition(cursor.selectionStart() + slash_pos)
            cursor.movePosition(QTextCursor.Right, QTextCursor.KeepAnchor, 1)
            cursor.removeSelectedText()
            cursor.insertText(text)
            self.setTextCursor(cursor)

    def _move_cursor_up(self, n: int):
        cursor = self.textCursor()
        for _ in range(n):
            cursor.movePosition(QTextCursor.Up)
        self.setTextCursor(cursor)

    def keyPressEvent(self, event):
        modifiers = event.modifiers()
        key = event.key()

        if modifiers == Qt.ControlModifier:
            if key == Qt.Key_B:
                self.apply_bold(); return
            elif key == Qt.Key_I:
                self.apply_italic(); return
            elif key == Qt.Key_D:
                self.duplicate_line(); return
            elif key == Qt.Key_K:
                self.apply_code_block(); return
            elif key == Qt.Key_J:
                self._toggle_focus_mode(); return
            elif key == Qt.Key_L:
                self._toggle_typewriter_scroll(); return
        elif modifiers == (Qt.ControlModifier | Qt.ShiftModifier):
            if key == Qt.Key_K:
                self.apply_link(); return
            elif key == Qt.Key_C:
                self.apply_code(); return
            elif key == Qt.Key_S:
                self.apply_strikethrough(); return
        elif modifiers == Qt.AltModifier:
            if key == Qt.Key_Up:
                self.move_line_up(); return
            elif key == Qt.Key_Down:
                self.move_line_down(); return

        key_text = event.text()

        if key_text == "/":
            cursor = self.textCursor()
            block_start = cursor.block().text()[:cursor.positionInBlock() - 1]
            if not block_start.strip():
                super().keyPressEvent(event)
                self._show_slash_command_menu()
                return

        if key_text == "[" and not (modifiers & Qt.ControlModifier):
            prev_char = ""
            c = self.textCursor()
            if c.positionInBlock() > 0:
                tc = QTextCursor(c)
                tc.movePosition(QTextCursor.Left, QTextCursor.KeepAnchor)
                prev_char = tc.selectedText()
            if prev_char == "!":
                path, _ = QFileDialog.getOpenFileName(
                    self.window(), tr("insert_image"), "",
                    f"Images (*{' *'.join(_IMAGE_EXTS)});;All Files (*)")
                if path:
                    cursor = self.textCursor()
                    cursor.movePosition(QTextCursor.Left, QTextCursor.KeepAnchor, 1)
                    cursor.removeSelectedText()
                    self._insert_image(path)
                return

        auto_pair = _cfg.get("editor.auto_pair", True)
        if auto_pair and key_text:
            cursor = self.textCursor()
            closing = self._auto_pairs.get(key_text)
            next_char = ""
            prev_char = ""
            if not cursor.hasSelection():
                pos = cursor.position()
                if pos < len(self.toPlainText()):
                    c = QTextCursor(cursor)
                    c.movePosition(QTextCursor.Right, QTextCursor.KeepAnchor)
                    next_char = c.selectedText()
                if cursor.positionInBlock() > 0:
                    c = QTextCursor(cursor)
                    c.movePosition(QTextCursor.Left, QTextCursor.KeepAnchor)
                    prev_char = c.selectedText()
            should_pair = False
            if closing is not None:
                if cursor.hasSelection():
                    should_pair = True
                elif next_char == closing:
                    # 光标后面已经是配对的闭符号：直接跳过，避免重复输入
                    cursor.movePosition(QTextCursor.Right)
                    self.setTextCursor(cursor)
                    return
                elif key_text == "'" and prev_char.isalnum():
                    # don't / it's 这类撇号不自动配对
                    should_pair = False
                else:
                    # 仅在空白、行尾或闭合标点前自动补全，避免破坏已有文本
                    should_pair = (next_char == "" or next_char.isspace()
                                   or next_char in ")]}>,.;:!?，。；：！？")
            elif key_text in self._auto_pairs.values() and next_char == key_text:
                # 输入闭符号时，如果后面已经有同一个闭符号则跳过
                cursor.movePosition(QTextCursor.Right)
                self.setTextCursor(cursor)
                return
            if should_pair:
                self._typing = True
                if cursor.hasSelection():
                    sel = cursor.selectedText()
                    cursor.insertText(key_text + sel + self._auto_pairs[key_text])
                else:
                    cursor.insertText(key_text + self._auto_pairs[key_text])
                    cursor.setPosition(cursor.position() - len(self._auto_pairs[key_text]))
                    self.setTextCursor(cursor)
                self._typing = False
                return

        if key == Qt.Key_Tab:
            self._indent()
            return
        if key == Qt.Key_Backtab:
            self._unindent()
            return
        if key in (Qt.Key_Return, Qt.Key_Enter):
            self._smart_return(event)
            return

        self._typing = True
        super().keyPressEvent(event)
        self._typing = False

        if (key_text and key_text.isprintable()
                and not (modifiers & (Qt.ControlModifier | Qt.AltModifier))
                and _cfg.get("editor.snippet_expand", True)):
            self._last_typed += key_text
            self._last_typed = self._last_typed[-6:]
            result = self._check_snippet(self._last_typed)
            if result:
                trigger, replacement = result
                cursor = self.textCursor()
                cursor.movePosition(QTextCursor.Left, QTextCursor.KeepAnchor, len(trigger))
                cursor.removeSelectedText()
                cursor.insertText(replacement)
                self.setTextCursor(cursor)

    def insertFromMimeData(self, source):
        if source.hasUrls():
            local_images = [u.toLocalFile() for u in source.urls()
                            if u.isLocalFile() and _is_image_file(u.toLocalFile())]
            if local_images:
                for path in local_images:
                    self._insert_image(path)
                return
        if source.hasImage():
            image = source.imageData()
            if image:
                cache_dir = Path.home() / ".wemark2" / "paste_cache"
                cache_dir.mkdir(parents=True, exist_ok=True)
                ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                filepath = cache_dir / f"paste_{ts}.png"
                image.save(str(filepath), "PNG")
                cursor = self.textCursor()
                cursor.insertText(f"![]({filepath})\n")
                return
        if source.hasText():
            text = source.text().strip()
            url_re = re.compile(
                r'^https?://[^\s]+$', re.I
            )
            if url_re.match(text):
                cursor = self.textCursor()
                if cursor.hasSelection():
                    sel = cursor.selectedText()
                    cursor.insertText(f"[{sel}]({text})")
                    return
        super().insertFromMimeData(source)

    def _indent_unit(self) -> str:
        try:
            width = int(_cfg.get("editor.tab_width", 4) or 4)
        except (TypeError, ValueError):
            width = 4
        return " " * max(2, min(8, width))

    def _indent(self):
        unit = self._indent_unit()
        cursor = self.textCursor()
        if cursor.hasSelection():
            start = cursor.selectionStart()
            end = cursor.selectionEnd()
            c = QTextCursor(self.document())
            c.setPosition(start)
            sb = c.block().blockNumber()
            c.setPosition(end)
            eb = c.block().blockNumber()
            if c.atBlockStart() and eb > sb:
                eb -= 1
            cursor.beginEditBlock()
            for i in range(sb, eb + 1):
                block = self.document().findBlockByNumber(i)
                tc = QTextCursor(block)
                tc.movePosition(QTextCursor.StartOfBlock)
                tc.insertText(unit)
            cursor.endEditBlock()
        else:
            cursor.insertText(unit)

    def _unindent(self):
        width = len(self._indent_unit())
        pattern = re.compile(r"^(?:\t| {1,%d})" % width)

        def _strip_block(block):
            text = block.text()
            m = pattern.match(text)
            if m:
                tc = QTextCursor(block)
                tc.movePosition(QTextCursor.StartOfBlock)
                tc.movePosition(QTextCursor.Right, QTextCursor.KeepAnchor, m.end())
                tc.removeSelectedText()

        cursor = self.textCursor()
        if cursor.hasSelection():
            start = cursor.selectionStart()
            end = cursor.selectionEnd()
            c = QTextCursor(self.document())
            c.setPosition(start)
            sb = c.block().blockNumber()
            c.setPosition(end)
            eb = c.block().blockNumber()
            if c.atBlockStart() and eb > sb:
                eb -= 1
            cursor.beginEditBlock()
            for i in range(sb, eb + 1):
                block = self.document().findBlockByNumber(i)
                _strip_block(block)
            cursor.endEditBlock()
        else:
            _strip_block(cursor.block())

    def _smart_return(self, event):
        cursor = self.textCursor()
        line = cursor.block().text()[:cursor.positionInBlock()]

        for prefix in ("- ", "* ", "+ "):
            if line.lstrip().startswith(prefix):
                indent = line[:line.find(prefix)]
                if line.strip() == prefix.strip():
                    cursor.select(QTextCursor.LineUnderCursor)
                    cursor.removeSelectedText()
                    cursor.deletePreviousChar()
                else:
                    cursor.insertText("\n" + indent + prefix)
                return

        om = re.match(r"^(\s*)(\d+)\.\s?(.*)", line)
        if om:
            indent, num, rest = om.group(1), om.group(2), om.group(3)
            if not rest:
                cursor.select(QTextCursor.LineUnderCursor)
                cursor.removeSelectedText()
                cursor.deletePreviousChar()
            else:
                cursor.insertText(f"\n{indent}{int(num) + 1}. ")
            return

        if line.lstrip().startswith("> ") or line.strip() == ">":
            indent = line[:len(line) - len(line.lstrip())]
            if line.strip() == ">":
                cursor.select(QTextCursor.LineUnderCursor)
                cursor.removeSelectedText()
                cursor.deletePreviousChar()
            else:
                cursor.insertText(f"\n{indent}> ")
            return

        super().keyPressEvent(event)

    def scroll_to_line(self, line: int):
        block = self.document().findBlockByNumber(line - 1)
        if block.isValid():
            cursor = QTextCursor(block)
            self.setTextCursor(cursor)
            self.ensureCursorVisible()

    def scroll_to_percent(self, pct: float):
        sb = self.verticalScrollBar()
        sb.setValue(int(pct * sb.maximum()))

    def find_text(self, text: str, case_sensitive=False) -> bool:
        return self.find_text_ext(text, case_sensitive=case_sensitive)

    def find_text_ext(self, text: str, case_sensitive=False, whole_word=False,
                      regex=False, backward=False) -> bool:
        if not text:
            return False
        if regex:
            try:
                flags = 0
                if not case_sensitive:
                    flags = re.IGNORECASE
                pattern_src = r'\b(?:' + text + r')\b' if whole_word else text
                pattern = re.compile(pattern_src, flags)
                content = self.toPlainText()
                matches = list(pattern.finditer(content))
                if not matches:
                    return False
                cursor = self.textCursor()
                target = None
                if backward:
                    sel_start = cursor.selectionStart()
                    for m in matches:
                        if m.end() <= sel_start:
                            target = m
                    if target is None:
                        target = matches[-1]
                else:
                    search_start = cursor.selectionEnd() if cursor.hasSelection() else cursor.position()
                    for m in matches:
                        if m.start() >= search_start:
                            target = m
                            break
                    if target is None:
                        target = matches[0]
                cursor.setPosition(target.start())
                cursor.setPosition(target.end(), QTextCursor.KeepAnchor)
                self.setTextCursor(cursor)
                return True
            except re.error:
                return False

        flags = QTextDocument.FindFlag(0)
        if case_sensitive:
            flags |= QTextDocument.FindFlag.FindCaseSensitively
        if whole_word:
            flags |= QTextDocument.FindFlag.FindWholeWords
        cursor = self.textCursor()
        if backward:
            flags |= QTextDocument.FindFlag.FindBackward
            if cursor.hasSelection():
                cursor.setPosition(cursor.selectionStart())
            found = self.document().find(text, cursor, flags)
            if found.isNull():
                end = QTextCursor(self.document())
                end.movePosition(QTextCursor.End)
                found = self.document().find(text, end, flags)
        else:
            found = self.document().find(text, cursor, flags)
            if found.isNull():
                start = QTextCursor(self.document())
                start.movePosition(QTextCursor.Start)
                found = self.document().find(text, start, flags)
        if not found.isNull():
            self.setTextCursor(found)
            return True
        return False

    @staticmethod
    def _unescape_replacement(replace_text: str) -> str:
        return replace_text.replace("\\n", "\n").replace("\\t", "\t")

    def find_replace_one(self, find_text: str, replace_text: str, case_sensitive=False,
                         whole_word=False, regex=False) -> bool:
        if self.find_text_ext(find_text, case_sensitive=case_sensitive,
                              whole_word=whole_word, regex=regex):
            cursor = self.textCursor()
            if regex:
                # 支持 \1..\9 等分组引用
                import re as _re
                flags = 0 if case_sensitive else _re.IGNORECASE
                pattern_src = r'\b(?:' + find_text + r')\b' if whole_word else find_text
                try:
                    m = _re.compile(pattern_src, flags).match(
                        self.toPlainText(), cursor.selectionStart())
                    if m is not None and m.end() != cursor.selectionEnd():
                        m = None
                except _re.error:
                    m = None
                if m:
                    try:
                        replacement = m.expand(replace_text)
                    except _re.error:
                        replacement = self._unescape_replacement(replace_text)
                else:
                    replacement = self._unescape_replacement(replace_text)
                cursor.insertText(replacement)
            else:
                cursor.insertText(self._unescape_replacement(replace_text))
            return True
        return False

    def find_replace_all(self, find_text: str, replace_text: str, case_sensitive=False,
                         whole_word=False, regex=False) -> int:
        if not find_text:
            return 0
        text = self.toPlainText()
        if regex:
            try:
                flags = 0 if case_sensitive else re.IGNORECASE
                pattern_src = r'\b(?:' + find_text + r')\b' if whole_word else find_text
                pattern = re.compile(pattern_src, flags)
                new_text, count = pattern.subn(
                    self._unescape_replacement(replace_text), text)
            except re.error:
                return 0
        else:
            replacement = self._unescape_replacement(replace_text)
            if whole_word:
                flags = 0 if case_sensitive else re.IGNORECASE
                pattern = re.compile(r'\b' + re.escape(find_text) + r'\b', flags)
                new_text, count = pattern.subn(lambda _m: replacement, text)
            elif case_sensitive:
                count = text.count(find_text)
                new_text = text.replace(find_text, replacement)
            else:
                pattern = re.compile(re.escape(find_text), re.IGNORECASE)
                new_text, count = pattern.subn(lambda _m: replacement, text)
        if count > 0:
            cursor = self.textCursor()
            cursor.beginEditBlock()
            cursor.select(QTextCursor.Document)
            cursor.insertText(new_text)
            cursor.endEditBlock()
        return count

    def apply_bold(self): self._wrap("**")
    def apply_italic(self): self._wrap("*")
    def apply_strikethrough(self): self._wrap("~~")
    def apply_code(self): self._wrap("`")

    def apply_heading(self, level=1):
        cursor = self.textCursor()
        block = cursor.block()
        text = block.text()
        m = re.match(r"^(#{1,6})\s+", text)
        cursor.beginEditBlock()
        if m:
            existing = len(m.group(1))
            tc = QTextCursor(block)
            tc.movePosition(QTextCursor.StartOfBlock)
            tc.movePosition(QTextCursor.Right, QTextCursor.KeepAnchor, m.end())
            tc.removeSelectedText()
            if existing == level:
                cursor.endEditBlock()
                return
            cursor = self.textCursor()
            cursor.movePosition(QTextCursor.StartOfBlock)
        cursor.insertText("#" * level + " ")
        cursor.endEditBlock()

    def apply_quote(self):
        cursor = self.textCursor()
        if cursor.hasSelection():
            text = cursor.selectedText().replace("\u2029", "\n")
            lines = text.split("\n")
            cursor.insertText("\n".join("> " + l for l in lines))
        else:
            cursor.insertText("> ")

    def apply_list(self, ordered=False):
        marker = "1. " if ordered else "- "
        cursor = self.textCursor()
        block_text = cursor.block().text()
        if not block_text.strip():
            cursor.movePosition(QTextCursor.StartOfBlock)
            cursor.insertText(marker)
        else:
            cursor.insertText("\n" + marker)

    def apply_link(self):
        cursor = self.textCursor()
        if cursor.hasSelection():
            cursor.insertText(f"[{cursor.selectedText()}](url)")
        else:
            cursor.insertText(f"[{tr('link_text')}](url)")

    def apply_table(self):
        c1, c2, c3 = tr("table_col1"), tr("table_col2"), tr("table_col3")
        self.textCursor().insertText(f"\n| {c1} | {c2} | {c3} |\n| --- | --- | --- |\n|  |  |  |\n")

    def apply_hr(self):
        self.textCursor().insertText("\n---\n")

    def format_markdown(self):
        text = self.toPlainText()
        if not text:
            return
        lines = text.split("\n")
        result = []
        in_code_block = False
        for line in lines:
            if line.strip().startswith("```"):
                in_code_block = not in_code_block
                result.append(line)
                continue
            if not in_code_block:
                line = line.rstrip()
                if line == "" and result and result[-1] == "":
                    continue
            result.append(line)
        while result and result[-1] == "":
            result.pop()
        text = "\n".join(result) + "\n"

        table_lines = []
        output = []
        for line in text.split("\n"):
            if "|" in line and "--" in line and line.strip().startswith("|"):
                table_lines.append(line)
            elif table_lines and ("|" in line):
                table_lines.append(line)
            else:
                if table_lines:
                    output.extend(self._align_table(table_lines))
                    table_lines = []
                output.append(line)
        if table_lines:
            output.extend(self._align_table(table_lines))
        text = "\n".join(output)

        cursor = self.textCursor()
        cursor.beginEditBlock()
        cursor.select(QTextCursor.Document)
        cursor.insertText(text)
        cursor.endEditBlock()

    @staticmethod
    def _align_table(rows):
        if not rows:
            return rows
        parts = [col.strip() for col in rows[0].split("|")[1:-1]]
        widths = [len(p) for p in parts]
        for row in rows[1:]:
            cols = [c.strip() for c in row.split("|")[1:-1]]
            for i, c in enumerate(cols):
                if i < len(widths):
                    widths[i] = max(widths[i], len(c))
        out = []
        for row in rows:
            cols = [c.strip() for c in row.split("|")]
            formatted = []
            for i, c in enumerate(cols):
                if i == 0 or i == len(cols) - 1:
                    formatted.append(c)
                elif i - 1 < len(widths):
                    w = widths[i - 1]
                    if ":" in c.replace("-", "").strip():
                        formatted.append(" " + "-" * max(w, 3) + " ")
                    else:
                        formatted.append(" " + c.ljust(w) + " ")
            out.append("|".join(formatted))
        return out

    def _wrap(self, marker: str):
        cursor = self.textCursor()
        if cursor.hasSelection():
            text = cursor.selectedText()
            cursor.insertText(f"{marker}{text}{marker}")
        else:
            cursor.insertText(marker * 2)
            cursor.setPosition(cursor.position() - len(marker))
            self.setTextCursor(cursor)

    def apply_code_block(self, language=""):
        cursor = self.textCursor()
        line = cursor.block().text()
        indent = re.match(r"^(\s*)", line).group(1) if line else ""
        if cursor.hasSelection():
            text = cursor.selectedText().replace("\u2029", "\n")
            cursor.insertText(f"{indent}```{language}\n{text}\n{indent}```")
        else:
            cursor.insertText(f"{indent}```{language}\n\n{indent}```")
            cursor.movePosition(QTextCursor.Up)
            self.setTextCursor(cursor)

    def apply_image(self):
        path, _ = QFileDialog.getOpenFileName(
            self.window(), tr("insert_image"), "",
            f"Images (*{' *'.join(_IMAGE_EXTS)});;All Files (*)")
        if path:
            self._insert_image(path)

    def duplicate_line(self):
        cursor = self.textCursor()
        cursor.beginEditBlock()
        if cursor.hasSelection():
            text = cursor.selectedText().replace("\u2029", "\n")
            cursor.clearSelection()
            cursor.insertText("\n" + text)
        else:
            cursor.movePosition(QTextCursor.StartOfBlock)
            cursor.movePosition(QTextCursor.EndOfBlock, QTextCursor.KeepAnchor)
            text = cursor.selectedText()
            cursor.clearSelection()
            cursor.insertText("\n" + text)
        cursor.endEditBlock()

    def move_line_up(self):
        cursor = self.textCursor()
        block = cursor.block()
        prev = block.previous()
        if not prev.isValid():
            return
        block_num = block.blockNumber()
        prev_num = prev.blockNumber()
        cursor.beginEditBlock()
        block_text = self.document().findBlockByNumber(block_num).text()
        prev_text = self.document().findBlockByNumber(prev_num).text()
        tc = QTextCursor(self.document().findBlockByNumber(prev_num))
        tc.movePosition(QTextCursor.StartOfBlock)
        tc.movePosition(QTextCursor.EndOfBlock, QTextCursor.KeepAnchor)
        tc.insertText(block_text)
        tc = QTextCursor(self.document().findBlockByNumber(block_num))
        tc.movePosition(QTextCursor.StartOfBlock)
        tc.movePosition(QTextCursor.EndOfBlock, QTextCursor.KeepAnchor)
        tc.insertText(prev_text)
        cursor.endEditBlock()
        cursor.movePosition(QTextCursor.Up)
        self.setTextCursor(cursor)

    def move_line_down(self):
        cursor = self.textCursor()
        block = cursor.block()
        nxt = block.next()
        if not nxt.isValid():
            return
        block_num = block.blockNumber()
        next_num = nxt.blockNumber()
        cursor.beginEditBlock()
        block_text = self.document().findBlockByNumber(block_num).text()
        next_text = self.document().findBlockByNumber(next_num).text()
        tc = QTextCursor(self.document().findBlockByNumber(block_num))
        tc.movePosition(QTextCursor.StartOfBlock)
        tc.movePosition(QTextCursor.EndOfBlock, QTextCursor.KeepAnchor)
        tc.insertText(next_text)
        tc = QTextCursor(self.document().findBlockByNumber(next_num))
        tc.movePosition(QTextCursor.StartOfBlock)
        tc.movePosition(QTextCursor.EndOfBlock, QTextCursor.KeepAnchor)
        tc.insertText(block_text)
        cursor.endEditBlock()
        cursor.movePosition(QTextCursor.Down)
        self.setTextCursor(cursor)

    def zoom_in(self):
        font = self.font()
        font.setPointSize(max(8, font.pointSize() + 1))
        self.setFont(font)
        self._update_line_number_area()

    def zoom_out(self):
        font = self.font()
        font.setPointSize(max(8, font.pointSize() - 1))
        self.setFont(font)
        self._update_line_number_area()

    def reset_zoom(self):
        font = self.font()
        try:
            size = int(_cfg.get("editor.font_size", 16) or 16)
        except (TypeError, ValueError):
            size = 16
        font.setPointSize(size)
        self.setFont(font)
        self._update_line_number_area()

    def _toggle_focus_mode(self):
        self._focus_mode = not self._focus_mode
        self.viewport().update()
        self.mode_changed.emit()

    def _toggle_typewriter_scroll(self):
        self._typewriter_scroll = not self._typewriter_scroll
        if self._typewriter_scroll:
            self._center_cursor()
        self.mode_changed.emit()

    def contextMenuEvent(self, event):
        menu = self.createStandardContextMenu()
        menu.addSeparator()
        fmt_menu = menu.addMenu(tr("ctx_markdown"))
        fmt_actions = [
            (tr("ctx_bold"), lambda: self.apply_bold()),
            (tr("ctx_italic"), lambda: self.apply_italic()),
            (tr("ctx_strikethrough"), lambda: self.apply_strikethrough()),
            (tr("ctx_code"), lambda: self.apply_code()),
            (tr("ctx_link"), lambda: self.apply_link()),
        ]
        for label, slot in fmt_actions:
            a = fmt_menu.addAction(label)
            a.triggered.connect(slot)
        block_menu = menu.addMenu(tr("ctx_block"))
        block_actions = [
            (tr("ctx_heading1"), lambda: self.apply_heading(1)),
            (tr("ctx_heading2"), lambda: self.apply_heading(2)),
            (tr("ctx_heading3"), lambda: self.apply_heading(3)),
            (tr("ctx_quote"), lambda: self.apply_quote()),
            (tr("ctx_ulist"), lambda: self.apply_list(False)),
            (tr("ctx_olist"), lambda: self.apply_list(True)),
            (tr("ctx_codeblock"), lambda: self.apply_code_block()),
            (tr("ctx_table"), lambda: self.apply_table()),
            (tr("ctx_image"), lambda: self.apply_image()),
            (tr("ctx_hr"), lambda: self.apply_hr()),
        ]
        for label, slot in block_actions:
            a = block_menu.addAction(label)
            a.triggered.connect(slot)
        menu.addSeparator()
        line_menu = menu.addMenu(tr("ctx_line_ops"))
        line_actions = [
            (tr("ctx_duplicate"), lambda: self.duplicate_line()),
            (tr("ctx_move_up"), lambda: self.move_line_up()),
            (tr("ctx_move_down"), lambda: self.move_line_down()),
        ]
        for label, slot in line_actions:
            a = line_menu.addAction(label)
            a.triggered.connect(slot)
        menu.addSeparator()
        ai_menu = menu.addMenu(tr("ctx_ai_write"))
        cursor = self.textCursor()
        has_selection = cursor.hasSelection()
        selection = cursor.selectedText().replace("\u2029", "\n")[:80] + ("…" if len(cursor.selectedText()) > 80 else "") if has_selection else ""
        ai_actions = [
            (tr("ctx_ai_continue") + (f" 「{selection}」" if selection else ""), "continue_writing"),
            (tr("ctx_ai_polish") + (f" 「{selection}」" if selection else " 全文"), "polish"),
            (tr("ctx_ai_translate") + (f" 「{selection}」" if selection else " 全文"), "translate"),
            (tr("ctx_ai_summarize") + (" 全文" if not has_selection else " 选中"), "summarize"),
        ]
        for label, action in ai_actions:
            a = ai_menu.addAction(label)
            a.triggered.connect(lambda checked=False, act=action: self.ai_action_requested.emit(act, self.textCursor().selectedText().replace("\u2029", "\n") if self.textCursor().hasSelection() else ""))
        menu.addSeparator()
        menu.addAction(tr("ctx_slash_cmd"), lambda: self._show_slash_command_menu())
        menu.exec(event.globalPos())
