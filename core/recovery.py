"""崩溃恢复：保存 / 读取当前编辑会话快照。"""
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, Optional


def recovery_dir() -> Path:
    return Path.home() / ".wemark2" / "recovery"


def session_path() -> Path:
    return recovery_dir() / "session.json"


def _atomic_write(path: Path, data: Any):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def save_session(tabs: list, active_index: int = 0, clean_exit: bool = False) -> bool:
    """保存当前标签页会话快照。"""
    try:
        payload = {
            "version": 1,
            "timestamp": time.time(),
            "clean_exit": bool(clean_exit),
            "active_index": int(active_index),
            "tabs": list(tabs or []),
        }
        _atomic_write(session_path(), payload)
        return True
    except Exception:
        return False


def load_session() -> Optional[Dict[str, Any]]:
    """读取未正常退出的会话快照；文件不存在/损坏/已正常退出返回 None。"""
    path = session_path()
    if not path.exists():
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return None
        if data.get("clean_exit"):
            return None
        tabs = data.get("tabs")
        if not isinstance(tabs, list):
            return None
        return data
    except Exception:
        return None


def clear_session():
    try:
        path = session_path()
        if path.exists():
            path.unlink()
    except OSError:
        pass
