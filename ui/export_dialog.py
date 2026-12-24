from PySide6.QtCore import QMarginsF, Qt
from PySide6.QtGui import (
    QPixmap, QPainter, QColor, QTextDocument, QPageLayout, QPageSize,
)
from PySide6.QtPrintSupport import QPrinter
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QPushButton,
    QLabel, QProgressBar, QFileDialog, QMessageBox, QApplication,
    QCheckBox,
)

from core.config import config_manager
from core.i18n import tr
from core.renderer import render_html, build_export_html
from core.pipeline import RenderPipeline
from core.logger import get_logger
from ui.upload_worker import ImageUploadWorker

logger = get_logger("export_dialog")


class ExportDialog(QDialog):
    """导出中心：统一承载 PDF / 长图 / 图片复制 / HTML 源码复制。

    「复制到微信公众号」是主工具栏的主操作，这里不再重复放置。
    """

    def __init__(self, parent, markdown: str, template: str, base_path: str = None):
        super().__init__(parent)
        self.setObjectName("ExportDialog")
        self.setWindowTitle(f"📦 {tr('export_title')}")
        self.setMinimumWidth(440)

        self._markdown = markdown
        self._template = template
        self._base_path = base_path
        self._pipeline = RenderPipeline(markdown, template, base_path)
        self._html = render_html(markdown, template, base_path)
        self._exporting = False
        self._upload_workers = []
        self._option_buttons = []
        self._cancel_token = None

        layout = QVBoxLayout(self)
        layout.setSpacing(8)
        layout.setContentsMargins(24, 20, 24, 20)

        title = QLabel(f"📦 {tr('export_title')}")
        title.setProperty("role", "dialogTitle")
        layout.addWidget(title)
        subtitle = QLabel(tr("export_select"))
        subtitle.setProperty("role", "dialogDesc")
        layout.addWidget(subtitle)
        layout.addSpacing(6)

        from core import image_hosting
        self._upload_cb = QCheckBox(tr("export_upload_images"))
        self._upload_cb.setChecked(
            image_hosting.is_enabled()
            and config_manager.get("image_host.auto_upload_on_export", True))
        self._upload_cb.setEnabled(image_hosting.is_enabled())
        layout.addWidget(self._upload_cb)
        layout.addSpacing(4)

        self._add_option(layout, f"📄 {tr('export_pdf_btn')}",
                         lambda: self._export("pdf"))
        self._add_option(layout, f"🖼 {tr('export_image_btn')}",
                         lambda: self._export("image"))
        self._add_option(layout, f"📋 {tr('btn_copy_image')}",
                         self._copy_image_to_clipboard)
        self._add_option(layout, f"📝 {tr('export_html_btn')}",
                         self._copy_html)

        self._progress = QProgressBar()
        self._progress.setVisible(False)
        progress_row = QHBoxLayout()
        progress_row.setSpacing(8)
        progress_row.addWidget(self._progress, 1)
        self._cancel_btn = QPushButton(tr("export_cancel"))
        self._cancel_btn.setProperty("role", "danger")
        self._cancel_btn.setVisible(False)
        self._cancel_btn.setCursor(Qt.PointingHandCursor)
        self._cancel_btn.clicked.connect(self._cancel_export)
        progress_row.addWidget(self._cancel_btn)
        layout.addLayout(progress_row)
        layout.addStretch(1)

        self._close_btn = QPushButton(tr("export_close"))
        self._close_btn.setProperty("role", "ghost")
        self._close_btn.setCursor(self.cursor())
        self._close_btn.clicked.connect(self.close)
        layout.addWidget(self._close_btn)

    def _add_option(self, layout, label: str, slot):
        btn = QPushButton(label)
        btn.setProperty("role", "option")
        btn.setCursor(Qt.PointingHandCursor)
        btn.setMinimumHeight(46)
        btn.clicked.connect(slot)
        layout.addWidget(btn)
        self._option_buttons.append(btn)
        return btn

    def _set_busy(self, busy: bool):
        self._exporting = busy
        for btn in self._option_buttons:
            btn.setEnabled(not busy)
        from core import image_hosting
        self._upload_cb.setEnabled(not busy and image_hosting.is_enabled())
        self._close_btn.setEnabled(not busy)
        self._progress.setVisible(busy)
        if busy:
            self._progress.setRange(0, 0)
        self._cancel_btn.setVisible(busy)

    def _cancel_export(self):
        token = self._cancel_token
        if token is not None:
            token.cancel()
            self._cancel_btn.setEnabled(False)

    def _export(self, fmt: str):
        if self._exporting:
            return
        if fmt == "pdf":
            path, _ = QFileDialog.getSaveFileName(self, tr("save_pdf_dialog"), "", "PDF (*.pdf)")
        else:
            path, _ = QFileDialog.getSaveFileName(self, tr("image_export_dialog"), "", "PNG (*.png)")
        if not path:
            return

        from ui import web_export
        self._cancel_token = web_export.CancelToken()
        self._set_busy(True)
        self._cancel_btn.setEnabled(True)
        QApplication.processEvents()

        try:
            if fmt == "pdf":
                self._export_pdf(path)
            else:
                self._export_image(path)
            self._on_export_done(path)
        except web_export.ExportCancelled:
            self._on_export_cancelled()
        except Exception as e:
            self._on_export_error(str(e))

    def _export_pdf(self, path: str):
        from ui import web_export
        try:
            page_html = self._pipeline.export_page(width=650)
            web_export.export_pdf(page_html, path, base_path=self._base_path,
                                  parent=self, cancel_token=self._cancel_token)
            return
        except web_export.ExportCancelled:
            raise
        except Exception as e:
            logger.warning("WebEngine PDF export failed, fallback to QTextDocument: %s", e)
        self._export_pdf_fallback(path)

    def _export_pdf_fallback(self, path: str):
        full_html = build_export_html(self._markdown, self._template, 650,
                                      self._base_path, include_scripts=False)
        doc = QTextDocument()
        doc.setHtml(full_html)
        doc.setTextWidth(650)

        printer = QPrinter()
        printer.setOutputFormat(QPrinter.PdfFormat)
        printer.setOutputFileName(path)
        layout = QPageLayout(
            QPageSize(QPageSize.A4), QPageLayout.Portrait,
            QMarginsF(20, 20, 20, 20), QPageLayout.Millimeter)
        printer.setPageLayout(layout)
        doc.print_(printer)

    def _export_image(self, path: str):
        width = 540
        from ui import web_export
        try:
            page_html = self._pipeline.export_page(width=width)
            web_export.export_png(page_html, path, width=width, dpi=2,
                                  base_path=self._base_path, parent=self,
                                  cancel_token=self._cancel_token)
            return
        except web_export.ExportCancelled:
            raise
        except Exception as e:
            logger.warning("WebEngine image export failed, fallback to QTextDocument: %s", e)
        self._export_image_fallback(path)

    def _export_image_fallback(self, path: str):
        width = 540
        full_html = build_export_html(self._markdown, self._template, width,
                                      self._base_path, include_scripts=False)
        doc = QTextDocument()
        doc.setHtml(full_html)
        doc.setTextWidth(width)

        dpi = 2
        doc_w = int(doc.size().width())
        doc_h = int(doc.size().height())
        if doc_w < 1 or doc_h < 1:
            raise RuntimeError("Empty document, nothing to export")
        img_w = doc_w * dpi
        img_h = doc_h * dpi
        if img_w * img_h * 4 > 256 * 1024 * 1024:
            raise RuntimeError("导出图片过大，请降低清晰度或拆分文档后导出")

        pixmap = QPixmap(img_w, img_h)
        pixmap.fill(QColor("#ffffff"))
        painter = None
        try:
            painter = QPainter(pixmap)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setRenderHint(QPainter.TextAntialiasing)
            painter.scale(dpi, dpi)
            doc.drawContents(painter)
        finally:
            if painter:
                painter.end()

        if not pixmap.save(path, "PNG"):
            raise RuntimeError(f"Failed to save image: {path}")

    def _on_export_done(self, path: str):
        self._set_busy(False)
        self._cancel_token = None
        QMessageBox.information(self, tr("export_success"), tr("export_success_msg").format(path))
        self.accept()

    def _on_export_error(self, err: str):
        self._set_busy(False)
        self._cancel_token = None
        QMessageBox.warning(self, tr("export_failed"), tr("export_failed_msg").format(err))

    def _on_export_cancelled(self):
        self._set_busy(False)
        self._cancel_token = None

    def _copy_image_to_clipboard(self):
        from ui import web_export
        try:
            page_html = self._pipeline.export_page(width=540)
            pix = web_export.export_pixmap(page_html, width=540, dpi=2,
                                           base_path=self._base_path, parent=self)
            QApplication.clipboard().setPixmap(pix)
            QMessageBox.information(self, tr("copy_done"), tr("status_copied_image"))
            return
        except Exception as e:
            logger.warning("WebEngine clipboard image failed, fallback to QTextDocument: %s", e)
        self._copy_image_fallback()
        QMessageBox.information(self, tr("copy_done"), tr("status_copied_image"))

    def _copy_image_fallback(self):
        width = 540
        full_html = build_export_html(self._markdown, self._template, width,
                                      self._base_path, include_scripts=False)
        doc = QTextDocument()
        doc.setHtml(full_html)
        doc.setTextWidth(width)
        doc_w = int(doc.size().width())
        doc_h = int(doc.size().height())
        if doc_w < 1 or doc_h < 1:
            QApplication.clipboard().setText("")
            return
        dpi = 2
        if doc_w * dpi * doc_h * dpi * 4 > 256 * 1024 * 1024:
            raise RuntimeError("导出图片过大，请降低清晰度或拆分文档后导出")
        pixmap = QPixmap(doc_w * dpi, doc_h * dpi)
        pixmap.fill(QColor("#ffffff"))
        painter = None
        try:
            painter = QPainter(pixmap)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setRenderHint(QPainter.TextAntialiasing)
            painter.scale(dpi, dpi)
            doc.drawContents(painter)
        finally:
            if painter:
                painter.end()
        QApplication.clipboard().setPixmap(pixmap)

    def _copy_html(self):
        if self._upload_cb.isChecked():
            self._start_upload(self._html, self._finish_copy_html)
        else:
            self._finish_copy_html(self._html)

    def _finish_copy_html(self, html: str):
        QApplication.clipboard().setText(html)
        QMessageBox.information(self, tr("copy_done"), tr("copy_html_done"))

    def _start_upload(self, html: str, on_done):
        self._exporting = True
        self._progress.setVisible(True)
        self._progress.setRange(0, 0)
        self.setEnabled(False)
        QApplication.processEvents()
        worker = ImageUploadWorker(html, self._base_path)
        worker.done.connect(lambda new_html, count: self._on_upload_done(new_html, on_done))
        worker.error.connect(lambda err: self._on_upload_error(err))
        worker.finished.connect(lambda w=worker: self._release_worker(w))
        self._upload_workers.append(worker)
        worker.start()

    def _release_worker(self, worker):
        if worker in self._upload_workers:
            self._upload_workers.remove(worker)
        worker.deleteLater()

    def _on_upload_done(self, html: str, on_done):
        self._progress.setVisible(False)
        self.setEnabled(True)
        self._exporting = False
        on_done(html)

    def _on_upload_error(self, err: str):
        self._progress.setVisible(False)
        self.setEnabled(True)
        self._exporting = False
        QMessageBox.warning(self, tr("error_title"), tr("image_host_upload_failed", error=err))
