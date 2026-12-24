from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QPlainTextEdit, QPushButton, QVBoxLayout,
)

from core.i18n import tr
from core import versions


class VersionHistoryDialog(QDialog):
    """查看并恢复当前文档的本地历史版本。"""

    def __init__(self, file_path: str, parent=None):
        super().__init__(parent)
        self.setObjectName("VersionHistoryDialog")
        self.setWindowTitle(tr("version_history_title"))
        self.setMinimumSize(720, 480)
        self._file_path = file_path
        self._versions = versions.list_versions(file_path)
        self._selected_content = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)

        title = QLabel(tr("version_history_title"))
        title.setProperty("role", "dialogTitle")
        layout.addWidget(title)
        desc = QLabel(tr("version_history_desc").format(
            name=file_path.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]))
        desc.setProperty("role", "dialogDesc")
        layout.addWidget(desc)

        body = QHBoxLayout()
        body.setSpacing(10)

        self._list = QListWidget()
        self._list.setObjectName("VersionList")
        self._list.setMinimumWidth(220)
        self._list.currentRowChanged.connect(self._on_selected)
        body.addWidget(self._list, 0)

        self._preview = QPlainTextEdit()
        self._preview.setReadOnly(True)
        self._preview.setPlaceholderText(tr("version_history_empty"))
        body.addWidget(self._preview, 1)
        layout.addLayout(body, 1)

        btns = QHBoxLayout()
        btns.addStretch(1)
        self._restore_btn = QPushButton(tr("version_restore"))
        self._restore_btn.setProperty("role", "accent")
        self._restore_btn.setEnabled(False)
        self._restore_btn.clicked.connect(self._on_restore)
        btns.addWidget(self._restore_btn)
        close_btn = QPushButton(tr("export_close"))
        close_btn.setProperty("role", "ghost")
        close_btn.clicked.connect(self.reject)
        btns.addWidget(close_btn)
        layout.addLayout(btns)

        for v in self._versions:
            ts = v.get("timestamp", 0)
            dt = datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S") if ts else "-"
            label = v.get("label", "auto")
            item = QListWidgetItem(f"{dt}  ·  {label}")
            item.setData(Qt.UserRole, v.get("id"))
            self._list.addItem(item)
        if self._versions:
            self._list.setCurrentRow(0)

    def _on_selected(self, row: int):
        if row < 0 or row >= len(self._versions):
            self._preview.clear()
            self._restore_btn.setEnabled(False)
            return
        v = self._versions[row]
        content = versions.load_version(self._file_path, v.get("id"))
        self._preview.setPlainText(content or "")
        self._selected_content = content
        self._restore_btn.setEnabled(content is not None)

    def _on_restore(self):
        if self._selected_content is not None:
            self.accept()

    def selected_content(self):
        return self._selected_content
