import json
from pathlib import Path

import pytest
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget

from core import recovery, versions


class TestRecoverySession:
    def test_save_and_load_session(self, isolated_home):
        tabs = [{"file_path": "", "title": "未命名", "content": "# 草稿",
                 "modified": True}]
        assert recovery.save_session(tabs, active_index=0) is True
        data = recovery.load_session()
        assert data is not None
        assert data["tabs"][0]["content"] == "# 草稿"
        assert data["active_index"] == 0
        assert data["clean_exit"] is False

    def test_clean_exit_session_not_loaded(self, isolated_home):
        recovery.save_session([{"content": "x"}], clean_exit=True)
        assert recovery.load_session() is None

    def test_missing_and_corrupted_session(self, isolated_home):
        assert recovery.load_session() is None
        path = recovery.session_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{broken", encoding="utf-8")
        assert recovery.load_session() is None

    def test_clear_session(self, isolated_home):
        recovery.save_session([{"content": "x"}])
        assert recovery.session_path().exists()
        recovery.clear_session()
        assert not recovery.session_path().exists()
        assert recovery.load_session() is None


class TestVersionHistory:
    def test_save_list_load_and_dedupe(self, isolated_home, tmp_path):
        doc = str(tmp_path / "a.md")
        assert versions.save_version(doc, "v1", "manual") is not None
        assert versions.save_version(doc, "v1", "manual") is None  # 相同内容跳过
        assert versions.save_version(doc, "v2", "auto") is not None
        items = versions.list_versions(doc)
        assert len(items) == 2
        assert items[0]["label"] == "auto"  # 新版本在前
        assert items[1]["label"] == "manual"
        assert versions.load_version(doc, items[0]["id"]) == "v2"
        assert versions.load_version(doc, items[1]["id"]) == "v1"
        assert versions.load_version(doc, "missing") is None

    def test_versions_are_isolated_by_file(self, isolated_home, tmp_path):
        a = str(tmp_path / "a.md")
        b = str(tmp_path / "b.md")
        versions.save_version(a, "A")
        versions.save_version(b, "B")
        assert versions.load_version(a, versions.list_versions(a)[0]["id"]) == "A"
        assert versions.load_version(b, versions.list_versions(b)[0]["id"]) == "B"

    def test_prune_max_versions(self, isolated_home, tmp_path):
        doc = str(tmp_path / "a.md")
        for i in range(5):
            versions.save_version(doc, f"content-{i}", "auto", max_versions=3)
        items = versions.list_versions(doc)
        assert len(items) == 3
        # 最新的 3 个保留
        contents = [versions.load_version(doc, it["id"]) for it in items]
        assert contents == ["content-4", "content-3", "content-2"]

    def test_empty_path_or_none_content(self, isolated_home):
        assert versions.save_version("", "x") is None
        assert versions.save_version("a.md", None) is None


class _DummyPreview(QWidget):
    scroll_percent_changed = Signal(float)

    def display_html(self, html, base_path=None):
        pass

    def set_scroll_percent(self, pct):
        pass

    def capture_to_clipboard(self, *a, **k):
        pass

    def apply_theme(self):
        pass


class TestMainWindowRecoveryAndVersions:
    def _window(self, qapp, monkeypatch):
        import ui.main_window as mw
        monkeypatch.setattr(mw, "Preview", _DummyPreview)
        w = mw.MainWindow()
        w._preview_timer.stop()
        w._recovery_timer.stop()
        return w

    def test_restores_crashed_session(self, qapp, monkeypatch):
        import ui.main_window as mw
        monkeypatch.setattr(mw.QMessageBox, "question",
                            lambda *a, **k: mw.QMessageBox.Yes)
        recovery.save_session([
            {"file_path": "", "title": "恢复草稿",
             "content": "# 恢复内容\n\n正文", "modified": True},
        ], active_index=0)
        w = self._window(qapp, monkeypatch)
        try:
            assert w._editor.get_markdown() == "# 恢复内容\n\n正文"
            assert w._editor.document().isModified() is True
            assert not recovery.session_path().exists()
        finally:
            w._tab_manager.has_unsaved_changes = lambda: False
            w.close()

    def test_declining_recovery_discards_session(self, qapp, monkeypatch):
        import ui.main_window as mw
        monkeypatch.setattr(mw.QMessageBox, "question",
                            lambda *a, **k: mw.QMessageBox.No)
        recovery.save_session([{"content": "draft", "modified": True}])
        w = self._window(qapp, monkeypatch)
        try:
            assert w._editor.get_markdown() == ""
            assert not recovery.session_path().exists()
        finally:
            w._tab_manager.has_unsaved_changes = lambda: False
            w.close()

    def test_manual_save_records_version(self, qapp, monkeypatch, tmp_path):
        w = self._window(qapp, monkeypatch)
        try:
            path = tmp_path / "article.md"
            w._editor.setPlainText("first version")
            w._tab_manager.set_tab_file_path(str(path))
            assert w._save_to_path(str(path)) is True
            w._editor.setPlainText("second version")
            assert w._save_to_path(str(path)) is True
            items = versions.list_versions(str(path))
            assert len(items) == 2
            assert versions.load_version(str(path), items[0]["id"]) == "second version"
            assert versions.load_version(str(path), items[1]["id"]) == "first version"
        finally:
            w._tab_manager.has_unsaved_changes = lambda: False
            w.close()
