"""本地文章版本历史：按文件路径保存最近若干版本，支持查看与恢复。"""
import hashlib
import json
import os
import time
import uuid
from pathlib import Path
from typing import List, Optional

DEFAULT_MAX_VERSIONS = 20


def versions_root() -> Path:
    return Path.home() / ".wemark2" / "versions"


def _file_key(file_path: str) -> str:
    real = os.path.normcase(os.path.abspath(str(file_path)))
    return hashlib.sha1(real.encode("utf-8")).hexdigest()[:20]


def _versions_dir(file_path: str) -> Path:
    return versions_root() / _file_key(file_path)


def _read_meta(path: Path) -> Optional[dict]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return None
        return data
    except Exception:
        return None


def _version_files(file_path: str) -> List[Path]:
    d = _versions_dir(file_path)
    if not d.exists():
        return []
    files = [p for p in d.glob("*.json") if p.is_file()]
    files.sort(key=lambda p: p.name, reverse=True)
    return files


def save_version(file_path: str, content: str, label: str = "auto",
                 max_versions: int = DEFAULT_MAX_VERSIONS) -> Optional[Path]:
    """保存一个版本；内容与最新版本相同则跳过，返回版本文件路径或 None。"""
    if not file_path or content is None:
        return None
    content = str(content)
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    d = _versions_dir(file_path)
    files = _version_files(file_path)
    if files:
        latest = _read_meta(files[0])
        if latest and latest.get("hash") == digest:
            return None
    try:
        d.mkdir(parents=True, exist_ok=True)
        version_id = f"{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}"
        safe_label = "".join(ch for ch in (label or "auto")
                             if ch.isalnum() or ch in ("_", "-")) or "auto"
        target = d / f"{version_id}.json"
        tmp = target.with_name(target.name + ".tmp")
        payload = {
            "id": version_id,
            "timestamp": time.time(),
            "label": safe_label,
            "path": os.path.abspath(str(file_path)),
            "hash": digest,
            "size": len(content),
            "content": content,
        }
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp, target)
        files = _version_files(file_path)
        limit = max(1, int(max_versions or DEFAULT_MAX_VERSIONS))
        for old in files[limit:]:
            try:
                old.unlink()
            except OSError:
                pass
        return target
    except Exception:
        return None


def list_versions(file_path: str) -> List[dict]:
    """返回版本元数据列表（新版本在前），不含正文内容。"""
    result = []
    for p in _version_files(file_path):
        meta = _read_meta(p)
        if not meta:
            continue
        result.append({
            "id": meta.get("id") or p.stem,
            "timestamp": meta.get("timestamp", 0),
            "label": meta.get("label", "auto"),
            "size": meta.get("size", len(meta.get("content", ""))),
            "path": meta.get("path", ""),
            "_file": p,
        })
    return result


def load_version(file_path: str, version_id: str) -> Optional[str]:
    if not version_id:
        return None
    target = _versions_dir(file_path) / f"{version_id}.json"
    meta = _read_meta(target)
    if not meta:
        return None
    content = meta.get("content")
    return content if isinstance(content, str) else None
