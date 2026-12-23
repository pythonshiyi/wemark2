from PySide6.QtGui import QPixmap, QPainter, QColor, QTextDocument
from PySide6.QtPrintSupport import QPrinter
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QPushButton,
    QLabel, QProgressBar, QFileDialog, QMessageBox, QApplication,
    QCheckBox,
)

from core.config import config_manager
from core.i18n import tr
from core.renderer import render_html, build_export_html
from ui.upload_worker import ImageUploadWorker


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
        self._html = render_html(markdown, template, base_path)
        self._exporting = False
        self._upload_workers = []

        layout = QVBoxLayout(self)
        layout.setSpacing(8)
        layout.setContentsMargins(22, 18, 22, 18)

        title = QLabel(tr("export_select"))
        title.setProperty("role", "dialogTitle")
        layout.addWidget(title)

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
        layout.addWidget(self._progress)
        layout.addStretch()

        btn_close = QPushButton(tr("export_close"))
        btn_close.setProperty("role", "ghost")
        btn_close.setCursor(self.cursor())
        btn_close.clicked.connect(self.close)
        layout.addWidget(btn_close)

    @staticmethod
    def _add_option(layout, label: str, slot):
        btn = QPushButton(label)
        btn.setProperty("role", "option")
        btn.clicked.connect(slot)
        layout.addWidget(btn)
        return btn

    def _export(self, fmt: str):
        if self._exporting:
            return
        if fmt == "pdf":
            path, _ = QFileDialog.getSaveFileName(self, tr("save_pdf_dialog"), "", "PDF (*.pdf)")
        else:
            path, _ = QFileDialog.getSaveFileName(self, tr("image_export_dialog"), "", "PNG (*.png)")
        if not path:
            return

        self._exporting = True
        self._progress.setVisible(True)
        self._progress.setRange(0, 0)
        self.setEnabled(False)

        QApplication.processEvents()

        try:
            if fmt == "pdf":
                self._export_pdf(path)
            else:
                self._export_image(path)
            self._on_export_done(path)
        except Exception as e:
            self._on_export_error(str(e))

    def _export_pdf(self, path: str):
        full_html = build_export_html(self._markdown, self._template, 650, self._base_path)
        doc = QTextDocument()
        doc.setHtml(full_html)
        doc.setTextWidth(650)

        printer = QPrinter()
        printer.setOutputFormat(QPrinter.PdfFormat)
        printer.setOutputFileName(path)
        printer.setPageSize(QPrinter.A4)
        printer.setPageMargins(20, 20, 20, 20, QPrinter.Millimeter)
        doc.print(printer)

    def _export_image(self, path: str):
        width = 540
        full_html = build_export_html(self._markdown, self._template, width, self._base_path)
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
        self._progress.setVisible(False)
        self.setEnabled(True)
        self._exporting = False
        QMessageBox.information(self, tr("export_success"), tr("export_success_msg").format(path))
        self.accept()

    def _on_export_error(self, err: str):
        self._progress.setVisible(False)
        self.setEnabled(True)
        self._exporting = False
        QMessageBox.warning(self, tr("export_failed"), tr("export_failed_msg").format(err))

    def _copy_image_to_clipboard(self):
        parent = self.parent()
        if parent is not None and hasattr(parent, "_copy_preview_image"):
            parent._copy_preview_image()
            QMessageBox.information(self, tr("copy_done"), tr("status_copied_image"))
            return
        # 独立使用（例如测试）时回退为本地渲染
        from ui.preview import Preview
        preview = Preview()
        preview.capture_to_clipboard(self._markdown, self._template, self._base_path)
        QMessageBox.information(self, tr("copy_done"), tr("status_copied_image"))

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
