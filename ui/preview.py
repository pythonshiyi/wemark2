import os
from pathlib import Path

from PySide6.QtCore import QUrl, Signal, QObject, QThread, QTimer
from PySide6.QtGui import QPixmap, QPainter, QColor, QTextDocument
from PySide6.QtWidgets import QWidget, QVBoxLayout, QApplication
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWebEngineCore import QWebEngineSettings
from PySide6.QtWebChannel import QWebChannel

from core.config import config_manager as _cfg
from core.logger import get_logger
from core.renderer import (
    render_html, strip_max_width, _fix_local_image_paths,
    _get_extra_css, _load_template,
)
from core.pipeline import RenderPipeline, resolve_template_name


class PreviewRenderWorker(QThread):
    rendered = Signal(int, str)

    def __init__(self, markdown: str, template: str, gen: int, parent=None,
                 base_path: str = None):
        super().__init__(parent)
        self._markdown = markdown
        self._template = template
        self._gen = gen
        self._base_path = base_path

    def run(self):
        try:
            html = RenderPipeline(self._markdown, self._template, self._base_path).preview()
            self.rendered.emit(self._gen, html)
        except Exception as e:
            get_logger("preview").error(f"Preview render failed: {e}", exc_info=True)


class _ScrollBridge(QObject):
    scroll_changed = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)

    def notify_scroll(self, pct: float):
        self.scroll_changed.emit(pct)


class Preview(QWidget):
    IMG_DPI = 2
    IMG_WIDTH = 540

    scroll_percent_changed = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("PreviewContainer")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(0)

        self._webview = QWebEngineView()
        self._webview.setObjectName("PreviewWebView")
        layout.addWidget(self._webview)

        self._scroll_bridge = _ScrollBridge()
        self._scroll_bridge.scroll_changed.connect(self._on_web_scroll)
        self._channel = QWebChannel()
        self._channel.registerObject("bridge", self._scroll_bridge)
        self._webview.page().setWebChannel(self._channel)

        settings = self._webview.settings()
        settings.setAttribute(QWebEngineSettings.LocalContentCanAccessFileUrls, True)
        settings.setAttribute(QWebEngineSettings.LocalContentCanAccessRemoteUrls, True)
        settings.setAttribute(QWebEngineSettings.ErrorPageEnabled, False)

        self._current_template = resolve_template_name(
            _cfg.get("template.last_used", "default"))
        self._scroll_pct = 0.0
        self._restore_scroll = False
        self._last_html = None
        self._last_base_path = None
        self._webview.loadFinished.connect(self._on_page_loaded)
        self._webview.setHtml(self._full_page_html(""))

    def _on_page_loaded(self, ok: bool):
        if ok:
            self._inject_scroll_js()
            if self._restore_scroll and self._scroll_pct > 0:
                # 重新渲染后保持滚动位置，避免编辑时预览跳回顶部
                QTimer.singleShot(0, lambda: self.set_scroll_percent(self._scroll_pct))
            self._restore_scroll = False

    def _on_web_scroll(self, pct: float):
        self._scroll_pct = pct
        self.scroll_percent_changed.emit(pct)

    def _full_page_html(self, markdown: str) -> str:
        html = RenderPipeline(markdown, self._current_template).preview()
        return self._apply_theme_css(html)

    def _apply_theme_css(self, html: str) -> str:
        if _cfg.get("theme", "light") != "dark":
            return html
        # 模板样式多为内联 color/background，必须用 !important 才能在暗色预览中覆盖
        dark_css = (
            "<style>"
            "html,body{background:#1e1e2e !important;}"
            "body,p,li,td,th,span,strong,em,del,figcaption,caption,div{color:#cdd6f4 !important;}"
            "h1,h2,h3,h4,h5,h6{color:#89b4fa !important;}"
            "a{color:#89b4fa !important;}"
            "code{background:#313244 !important;color:#cdd6f4 !important;}"
            "pre,pre code{background:#2a2a3c !important;color:#cdd6f4 !important;}"
            "blockquote{background:#2a2a3c !important;color:#bac2de !important;border-left-color:#89b4fa !important;}"
            "hr{border-color:#45475a !important;}"
            "table{background:#1e1e2e !important;}"
            "table tr{background:#1e1e2e !important;}"
            "table tr:nth-child(even){background:#262637 !important;}"
            "table th{background:#2a2a3c !important;color:#cdd6f4 !important;}"
            "table td,table th{border-color:#45475a !important;}"
            ".mermaid{background:#2a2a3c !important;}"
            "img{opacity:0.9;}"
            "</style>"
        )
        return html.replace("</head>", dark_css + "</head>", 1)

    def render(self, markdown: str, template_name: str = None, base_path: str = None):
        if template_name is not None:
            self._current_template = resolve_template_name(template_name)
        html = RenderPipeline(markdown, self._current_template, base_path).preview()
        self.display_html(html, base_path)

    @staticmethod
    def _resolve_base_dir(base_path: str = None) -> str:
        if base_path:
            base_dir = base_path if os.path.isdir(base_path) else os.path.dirname(base_path)
            if base_dir:
                return base_dir
        return str(Path.home() / ".wemark2")

    @staticmethod
    def _with_bridge_script(html: str) -> str:
        """注入 Qt WebChannel 客户端脚本，滚动同步依赖它在页面内创建 QWebChannel。"""
        tag = '<script src="qrc:///qtwebchannel/qwebchannel.js"></script>'
        if "qwebchannel.js" in html or "</head>" not in html:
            return html
        return html.replace("</head>", tag + "</head>", 1)

    def _load_page(self, html: str, base_path: str = None):
        self._restore_scroll = self._scroll_pct > 0
        page_html = self._with_bridge_script(self._apply_theme_css(html))
        self._webview.setHtml(page_html, QUrl.fromLocalFile(self._resolve_base_dir(base_path)))

    def display_html(self, html: str, base_path: str = None):
        self._last_html = html
        self._last_base_path = base_path
        self._load_page(html, base_path)

    def apply_theme(self):
        """亮/暗主题切换时立即重载当前预览内容。"""
        if self._last_html is None:
            return
        self._load_page(self._last_html, self._last_base_path)

    def capture_to_clipboard(self, markdown: str, template_name: str = None,
                             base_path: str = None):
        """把 Markdown 按当前模板渲染为长图并复制到剪贴板（WebEngine 优先，降级 QTextDocument）。"""
        tmpl = resolve_template_name(template_name or self._current_template)
        pipeline = RenderPipeline(markdown, tmpl, base_path)
        try:
            from ui import web_export
            pix = web_export.export_pixmap(
                pipeline.export_page(self.IMG_WIDTH), width=self.IMG_WIDTH,
                dpi=self.IMG_DPI, base_path=base_path, parent=self)
            QApplication.clipboard().setPixmap(pix)
            return
        except Exception as e:
            get_logger("preview").warning(
                "WebEngine clipboard image failed, fallback to QTextDocument: %s", e)
        self._render_to_clipboard(render_html(markdown, tmpl, base_path))

    def _render_to_clipboard(self, body_html: str):
        """兼容旧接口：传入已渲染的正文 HTML 并附加当前模板样式后复制。"""
        body_html = _fix_local_image_paths(body_html)
        template = _load_template(self._current_template) or {}
        page_style = strip_max_width(template.get("_page_style", ""))
        extra_css = _get_extra_css(template) if template else ""
        custom = _cfg.get("template.custom_css", "")
        styles = (f"html,body{{margin:0;padding:0;}}"
                  f"body{{width:{self.IMG_WIDTH}px;{page_style}}}"
                  f"img{{display:block;margin-left:auto;margin-right:auto;max-width:100%;}}")
        if extra_css:
            styles += "\n" + extra_css
        if custom:
            styles += "\n" + custom
        full_html = (
            f"<html><head><meta charset='utf-8'><style>{styles}</style></head>"
            f"<body>{body_html}</body></html>"
        )
        self._draw_html_to_clipboard(full_html)

    def _draw_html_to_clipboard(self, full_html: str):
        doc = QTextDocument()
        doc.setDefaultFont(self.font())
        doc.setHtml(full_html)
        doc.setTextWidth(self.IMG_WIDTH)

        doc_w = int(doc.size().width())
        doc_h = int(doc.size().height())
        if doc_w < 1 or doc_h < 1:
            QApplication.clipboard().setText("")
            return

        img_w = doc_w * self.IMG_DPI
        img_h = doc_h * self.IMG_DPI

        pixmap = QPixmap(img_w, img_h)
        pixmap.fill(QColor("#ffffff"))
        painter = None
        try:
            painter = QPainter(pixmap)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setRenderHint(QPainter.TextAntialiasing)
            painter.scale(self.IMG_DPI, self.IMG_DPI)
            doc.drawContents(painter)
        finally:
            if painter:
                painter.end()

        QApplication.clipboard().setPixmap(pixmap)

    def _inject_scroll_js(self):
        js = """
        (function() {
            if (window.__wemarkBridgeReady) return;
            window.__wemarkBridgeReady = true;
            window.__wemarkScrollPct = 0;
            window.__wemarkChannel = null;
            window.__wemarkNotifyScroll = function(pct) {
                if (window.__wemarkChannel) {
                    try { window.__wemarkChannel.objects.bridge.notify_scroll(pct); } catch(e) {}
                }
            };
            window.__wemarkScrollSync = function(pct) {
                var doc = document.documentElement;
                var body = document.body;
                var maxScroll = Math.max(
                    doc.scrollHeight - doc.clientHeight,
                    body.scrollHeight - body.clientHeight
                );
                window.scrollTo(0, maxScroll * pct);
                window.__wemarkScrollPct = pct;
            };
            try {
                new QWebChannel(qt.webChannelTransport, function(ch) {
                    window.__wemarkChannel = ch;
                });
            } catch(e) {}
            var ticking = false;
            window.addEventListener('scroll', function() {
                if (!ticking) {
                    window.requestAnimationFrame(function() {
                        var doc = document.documentElement;
                        var body = document.body;
                        var maxScroll = Math.max(
                            doc.scrollHeight - doc.clientHeight,
                            body.scrollHeight - body.clientHeight
                        );
                        var pct = maxScroll > 0 ? window.scrollY / maxScroll : 0;
                        window.__wemarkScrollPct = pct;
                        window.__wemarkNotifyScroll(pct);
                        ticking = false;
                    });
                    ticking = true;
                }
            }, {passive: true});
        })();
        """
        self._webview.page().runJavaScript(js)

    def set_scroll_percent(self, pct: float):
        pct = max(0.0, min(1.0, pct))
        js = f"window.__wemarkScrollSync({pct});"
        self._webview.page().runJavaScript(js)
