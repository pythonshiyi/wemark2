"""基于 QtWebEngine 的同步导出引擎：PDF / 长图 / 剪贴板长图。

导出页与预览复用同一条渲染管线（RenderPipeline.export_page），因此公式、
Mermaid、模板 CSS、暗色覆盖与预览保持一致；QTextDocument 仅作为降级方案。
导出过程支持取消令牌与超大画布内存保护。
"""
import os
import tempfile
import threading
import time
from pathlib import Path

from PySide6.QtCore import QEventLoop, QMarginsF, QRect, QSize, QSizeF, QTimer, QUrl, Qt
from PySide6.QtGui import (
    QColor, QImage, QPageLayout, QPageSize, QPainter, QPixmap,
)
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView

from core.logger import get_logger

logger = get_logger("web_export")

try:
    from PySide6.QtPdf import QPdfDocument
except Exception:  # pragma: no cover - QtPdf 缺失时退回视口拼接
    QPdfDocument = None

LOAD_TIMEOUT_MS = 15000
READY_TIMEOUT_MS = 8000
PRINT_TIMEOUT_MS = 20000
# Qt/Chromium 单页 PDF 高度上限约 200in（≈19200 CSS px），留出余量
MAX_SINGLE_PAGE_CSS_HEIGHT = 14000
# 单张长图的 QImage/QPixmap 内存上限（RGB32 约 4 bytes/px）
MAX_CANVAS_BYTES = 256 * 1024 * 1024

_READY_JS = """
(function () {
  try {
    if (document.readyState !== 'complete') return false;
    if (typeof window.__wemarkMathDone !== 'undefined' && !window.__wemarkMathDone) return false;
    if (typeof window.__wemarkMermaidDone !== 'undefined' && !window.__wemarkMermaidDone) return false;
    var imgs = document.images || [];
    for (var i = 0; i < imgs.length; i++) { if (!imgs[i].complete) return false; }
    return true;
  } catch (e) { return true; }
})()
"""


class WebExportError(RuntimeError):
    pass


class ExportCancelled(WebExportError):
    """用户主动取消导出任务。"""
    pass


class CancelToken:
    """线程安全的导出取消令牌。"""

    def __init__(self):
        self._event = threading.Event()

    def cancel(self):
        self._event.set()

    def is_cancelled(self) -> bool:
        return self._event.is_set()

    def raise_if_cancelled(self):
        if self._event.is_set():
            raise ExportCancelled("导出已取消")


def _check_canvas_size(width: int, height: int):
    width = int(width)
    height = int(height)
    if width <= 0 or height <= 0:
        raise WebExportError("导出图片尺寸无效")
    if width * height * 4 > MAX_CANVAS_BYTES:
        mb = width * height * 4 / (1024 * 1024)
        raise WebExportError(
            f"导出图片过大（约 {mb:.0f} MB，超过 {MAX_CANVAS_BYTES // (1024 * 1024)} MB 上限），"
            "请降低清晰度或拆分文档后导出")


def _base_url(base_path: str = None) -> QUrl:
    if base_path:
        base_dir = base_path if os.path.isdir(base_path) else os.path.dirname(base_path)
        if base_dir:
            return QUrl.fromLocalFile(base_dir)
    return QUrl.fromLocalFile(str(Path.home() / ".wemark2"))


def _spin(ms: int, cancel_token: CancelToken = None):
    if cancel_token is not None:
        cancel_token.raise_if_cancelled()
    loop = QEventLoop()
    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(loop.quit)
    timer.start(max(0, int(ms)))
    poll = None
    if cancel_token is not None:
        poll = QTimer()
        poll.setInterval(40)
        poll.timeout.connect(lambda: loop.quit() if cancel_token.is_cancelled() else None)
        poll.start()
    try:
        loop.exec()
    finally:
        timer.stop()
        if poll is not None:
            poll.stop()
    if cancel_token is not None:
        cancel_token.raise_if_cancelled()


def _run_js(page, script: str, timeout_ms: int = 3000):
    loop = QEventLoop()
    result = {"v": None}

    def _cb(value):
        result["v"] = value
        loop.quit()

    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(loop.quit)
    timer.start(timeout_ms)
    try:
        page.runJavaScript(script, _cb)
        loop.exec()
    finally:
        timer.stop()
    return result["v"]


def _poll_loop(loop: QEventLoop, cancel_token: CancelToken = None):
    poll = None
    if cancel_token is not None:
        poll = QTimer()
        poll.setInterval(40)
        poll.timeout.connect(lambda: loop.quit() if cancel_token.is_cancelled() else None)
        poll.start()
    try:
        loop.exec()
    finally:
        if poll is not None:
            poll.stop()


def _load_html(page, html: str, base_url: QUrl, timeout_ms: int = LOAD_TIMEOUT_MS,
               cancel_token: CancelToken = None):
    if cancel_token is not None:
        cancel_token.raise_if_cancelled()
    loop = QEventLoop()
    state = {"fired": False, "ok": False}

    def _on_loaded(ok):
        state["fired"] = True
        state["ok"] = bool(ok)
        loop.quit()

    page.loadFinished.connect(_on_loaded)
    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(loop.quit)
    timer.start(timeout_ms)
    try:
        page.setHtml(html, base_url)
        _poll_loop(loop, cancel_token)
    finally:
        timer.stop()
        try:
            page.loadFinished.disconnect(_on_loaded)
        except Exception:
            pass
    if cancel_token is not None:
        cancel_token.raise_if_cancelled()
    if not state["fired"]:
        raise WebExportError("导出页面加载超时")
    if not state["ok"]:
        raise WebExportError("导出页面加载失败")


def _wait_ready(page, timeout_ms: int = READY_TIMEOUT_MS,
                cancel_token: CancelToken = None) -> bool:
    """等待公式 / Mermaid / 图片加载与渲染完成；超时则继续（保留源码文本）。"""
    deadline = time.monotonic() + timeout_ms / 1000.0
    while time.monotonic() < deadline:
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        if _run_js(page, _READY_JS, 1000):
            return True
        _spin(60, cancel_token)
    logger.warning("Export page not ready in %dms, continue anyway", timeout_ms)
    return False


def _print_to_pdf(page, path: str, layout: QPageLayout, timeout_ms: int = PRINT_TIMEOUT_MS,
                  cancel_token: CancelToken = None):
    if cancel_token is not None:
        cancel_token.raise_if_cancelled()
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f"{target.name}.tmp{os.getpid()}.pdf")
    loop = QEventLoop()
    state = {"ok": False, "fired": False}

    def _on_pdf(_file_path, success):
        state["fired"] = True
        state["ok"] = bool(success)
        loop.quit()

    page.pdfPrintingFinished.connect(_on_pdf)
    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(loop.quit)
    timer.start(timeout_ms)
    try:
        page.printToPdf(str(tmp), layout)
        _poll_loop(loop, cancel_token)
    finally:
        timer.stop()
        try:
            page.pdfPrintingFinished.disconnect(_on_pdf)
        except Exception:
            pass
    if cancel_token is not None and cancel_token.is_cancelled():
        _safe_unlink(tmp)
        cancel_token.raise_if_cancelled()
    if not state["fired"]:
        _safe_unlink(tmp)
        raise WebExportError("PDF 导出超时")
    if not state["ok"] or not tmp.exists() or tmp.stat().st_size == 0:
        _safe_unlink(tmp)
        raise WebExportError("PDF 导出失败")
    os.replace(tmp, target)


def _safe_unlink(path: Path):
    try:
        if path.exists():
            path.unlink()
    except OSError:
        pass


def _create_page(html: str, base_path: str = None, parent=None,
                 timeout_ms: int = LOAD_TIMEOUT_MS,
                 cancel_token: CancelToken = None):
    page = QWebEnginePage(parent)
    try:
        settings = page.settings()
        settings.setAttribute(QWebEngineSettings.LocalContentCanAccessFileUrls, True)
        settings.setAttribute(QWebEngineSettings.LocalContentCanAccessRemoteUrls, True)
        page.setBackgroundColor(QColor("#ffffff"))
    except Exception:
        pass
    _load_html(page, html, _base_url(base_path), timeout_ms, cancel_token)
    _wait_ready(page, cancel_token=cancel_token)
    return page


def _a4_layout() -> QPageLayout:
    return QPageLayout(
        QPageSize(QPageSize.A4),
        QPageLayout.Portrait,
        QMarginsF(12, 12, 12, 12),
        QPageLayout.Millimeter,
    )


def export_pdf(html: str, path: str, base_path: str = None,
               parent=None, timeout_ms: int = PRINT_TIMEOUT_MS,
               cancel_token: CancelToken = None) -> None:
    """把完整导出页打印为 A4 PDF（同步等待 WebEngine 完成，可取消）。"""
    page = _create_page(html, base_path, parent, cancel_token=cancel_token)
    try:
        _print_to_pdf(page, path, _a4_layout(), timeout_ms, cancel_token)
    finally:
        page.deleteLater()


def _content_height(page, cancel_token: CancelToken = None) -> int:
    if cancel_token is not None:
        cancel_token.raise_if_cancelled()
    val = _run_js(
        page,
        "Math.max(document.documentElement.scrollHeight, document.body.scrollHeight, "
        "document.body.offsetHeight)",
        3000,
    )
    try:
        return max(1, int(round(float(val))))
    except (TypeError, ValueError):
        return 0


def _render_pixmap_via_pdf(page, width: int, dpi: int, content_height: int,
                           cancel_token: CancelToken = None) -> QPixmap:
    if QPdfDocument is None:
        raise WebExportError("QtPdf 不可用")
    w_pt = float(width) * 0.75
    h_pt = max(1.0, float(content_height) * 0.75)
    page_size = QPageSize(QSizeF(w_pt, h_pt), QPageSize.Point, "wemark-long")
    layout = QPageLayout(page_size, QPageLayout.Portrait, QMarginsF(0, 0, 0, 0), QPageLayout.Point)
    fd, tmp_name = tempfile.mkstemp(suffix=".pdf", prefix="wemark_export_")
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        _print_to_pdf(page, str(tmp), layout, cancel_token=cancel_token)
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        doc = QPdfDocument()
        doc.load(str(tmp))
        if doc.pageCount() < 1:
            raise WebExportError("长图渲染失败（PDF 页数为 0）")
        size_pt = doc.pagePointSize(0)
        scale = (96.0 / 72.0) * dpi
        tw = max(1, int(round(size_pt.width() * scale)))
        th = max(1, int(round(size_pt.height() * scale)))
        _check_canvas_size(tw, th)
        rendered = doc.render(0, QSize(tw, th))
        if rendered.isNull():
            raise WebExportError("长图渲染失败（空图像）")
        if rendered.hasAlphaChannel():
            canvas = QImage(tw, th, QImage.Format_RGB32)
            canvas.fill(QColor("#ffffff"))
            painter = QPainter(canvas)
            try:
                painter.drawImage(0, 0, rendered)
            finally:
                painter.end()
            rendered = canvas
        return QPixmap.fromImage(rendered)
    finally:
        _safe_unlink(tmp)


def _tile_offsets(total_h: int, tile_h: int) -> list:
    """计算每一屏的滚动位置；最后一屏贴底滚动，避免被浏览器夹紧后错位。"""
    offsets = []
    y = 0
    while y < total_h:
        offsets.append(max(0, min(y, total_h - tile_h)))
        y += tile_h
    return offsets


def _render_pixmap_tiled(html: str, width: int, base_path: str = None,
                         parent=None, timeout_ms: int = PRINT_TIMEOUT_MS,
                         dpi: int = 2, cancel_token: CancelToken = None) -> QPixmap:
    """超长文档降级方案：隐藏 WebEngineView 分块滚动截图后纵向拼接。

    通过 zoomFactor 抵消屏幕缩放比例，保证输出宽度稳定为 ``width * dpi``；
    拼接时直接按物理像素绘制 QImage，避免高分屏下 DPR 造成缩放/错位。
    """
    if cancel_token is not None:
        cancel_token.raise_if_cancelled()
    view = QWebEngineView(parent)
    view.setAttribute(Qt.WA_DontShowOnScreen, True)
    tile_h = 1400
    view.resize(width, tile_h)
    view.show()
    try:
        dpr = view.devicePixelRatioF() or 1.0
        render_scale = max(0.1, float(dpi) / dpr)
        page = view.page()
        page.setZoomFactor(render_scale)
        view.resize(max(1, round(width * render_scale)),
                    max(1, round(tile_h * render_scale)))
        try:
            settings = page.settings()
            settings.setAttribute(QWebEngineSettings.LocalContentCanAccessFileUrls, True)
            settings.setAttribute(QWebEngineSettings.LocalContentCanAccessRemoteUrls, True)
            page.setBackgroundColor(QColor("#ffffff"))
        except Exception:
            pass
        _load_html(page, html, _base_url(base_path), cancel_token=cancel_token)
        _wait_ready(page, cancel_token=cancel_token)
        total_h = _content_height(page, cancel_token)
        if total_h <= 0:
            raise WebExportError("无法计算长图高度")
        _run_js(page, "window.scrollTo(0, 0);", 1000)
        _spin(120, cancel_token)
        first = view.grab().toImage()
        first.setDevicePixelRatio(1.0)
        px_per_css = first.width() / float(max(1, width)) or 1.0
        canvas_h = max(1, int(round(total_h * px_per_css)))
        _check_canvas_size(first.width(), canvas_h)
        canvas = QImage(first.width(), canvas_h, QImage.Format_RGB32)
        canvas.fill(QColor("#ffffff"))
        painter = QPainter(canvas)
        try:
            for actual_y in _tile_offsets(total_h, tile_h):
                if cancel_token is not None:
                    cancel_token.raise_if_cancelled()
                _run_js(page, f"window.scrollTo(0, {actual_y});", 1000)
                _spin(100, cancel_token)
                shot = view.grab().toImage()
                shot.setDevicePixelRatio(1.0)
                py = int(round(actual_y * px_per_css))
                ph = int(round(min(tile_h, total_h - actual_y) * px_per_css))
                if ph > 0:
                    painter.drawImage(
                        QRect(0, py, first.width(), ph),
                        shot,
                        QRect(0, 0, shot.width(), shot.height()),
                    )
        finally:
            painter.end()
        return QPixmap.fromImage(canvas)
    finally:
        view.hide()
        view.deleteLater()


def export_pixmap(html: str, width: int = 540, dpi: int = 2,
                  base_path: str = None, parent=None,
                  timeout_ms: int = PRINT_TIMEOUT_MS,
                  cancel_token: CancelToken = None) -> QPixmap:
    """把导出页渲染为高清长图 QPixmap（优先单页 PDF 矢量转位图，超长时回退分块截图）。"""
    page = _create_page(html, base_path, parent, cancel_token=cancel_token)
    try:
        content_h = _content_height(page, cancel_token)
        if content_h and content_h <= MAX_SINGLE_PAGE_CSS_HEIGHT and QPdfDocument is not None:
            try:
                return _render_pixmap_via_pdf(page, width, dpi, content_h,
                                              cancel_token=cancel_token)
            except ExportCancelled:
                raise
            except Exception as e:
                logger.warning("Long-image single-page PDF failed, fallback to tiling: %s", e)
    finally:
        page.deleteLater()
    return _render_pixmap_tiled(html, width, base_path, parent, timeout_ms,
                                dpi=dpi, cancel_token=cancel_token)


def export_png(html: str, path: str, width: int = 540, dpi: int = 2,
               base_path: str = None, parent=None,
               timeout_ms: int = PRINT_TIMEOUT_MS,
               cancel_token: CancelToken = None) -> QSize:
    """导出 PNG 长图，返回图片像素尺寸。"""
    pix = export_pixmap(html, width=width, dpi=dpi, base_path=base_path,
                        parent=parent, timeout_ms=timeout_ms,
                        cancel_token=cancel_token)
    if cancel_token is not None:
        cancel_token.raise_if_cancelled()
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if not pix.save(str(target), "PNG"):
        raise WebExportError(f"保存图片失败: {path}")
    return pix.size()
