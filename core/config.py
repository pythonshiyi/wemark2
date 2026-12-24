import copy
import json
import os
import threading
from pathlib import Path
from typing import Any, Dict

from core.logger import get_logger
from core import secret_store

logger = get_logger("config")

DEFAULT_CONFIG: Dict[str, Any] = {
    "window": {
        "width": 1400, "height": 900, "x": 100, "y": 100,
        "ai_dock_width": 300, "preview_dock_width": 450,
        "ai_dock_area": "left",
    },
    "editor": {
        "font_size": 16,
        "font_family": "Consolas",
        "line_spacing": 1.8,
        "paragraph_spacing": "normal",
        "tab_width": 4,
        "word_wrap": True,
        "show_line_numbers": True,
        "auto_pair": True,
        "snippet_expand": True,
        "auto_save": True,
        "auto_save_interval": 60,
    },
    "typewriter": {
        "focus_mode": False,
        "typewriter_scroll": False,
        "focus_opacity": 160,
        "scroll_position": 0.35,
    },
    "template": {"default": "default", "last_used": "default", "custom_css": ""},
    "preview": {"auto_refresh": True, "refresh_delay": 250},
    "ai": {
        "api_key": "",
        "base_url": "https://api.deepseek.com",
        "provider": "auto",
        "model": "deepseek-flash",
        "temperature": 1.3,
        "top_p": 1.0,
        "reasoning_effort": "high",
        "thinking_enabled": True,
        "max_tokens": 65536,
        "max_conversation_turns": 20,
        "api_mode": "auto",
        "context_scope": "smart",
        "context_max_chars": 12000,
        "request_timeout": 120,
        "custom_headers": {},
        "user_id": "",
        "deepseek_web_search": False,
        "deepseek_auto_title": True,
        "deepseek_safety_check": "low",
        "image_detail": "auto",
        "document_parse_mode": "rich_layout_recognition",
    },
    "language": "zh-CN",
    "theme": "light",
    "recent_files": [],
    "outline_visible": False,
    "image_host": {
        "uploader": "none",
        "custom_url": "",
        "custom_field": "file",
        "auto_upload_on_insert": False,
        "auto_upload_on_export": True,
    },
}


def _config_path() -> Path:
    d = Path.home() / ".wemark2"
    d.mkdir(parents=True, exist_ok=True)
    return d / "config.json"


def _deep_merge(base: dict, override: dict) -> dict:
    result = copy.deepcopy(base)
    for k, v in override.items():
        if k in result and isinstance(result[k], dict) and isinstance(v, dict):
            result[k] = _deep_merge(result[k], v)
        else:
            result[k] = copy.deepcopy(v) if isinstance(v, dict) else v
    return result


class ConfigManager:
    def __init__(self):
        self._lock = threading.Lock()
        self._needs_secret_migration = False
        self._config = self._load()
        if self._needs_secret_migration:
            with self._lock:
                self._save_locked()

    def _load(self) -> Dict[str, Any]:
        path = _config_path()
        merged = None
        if path.exists():
            try:
                with open(path, "r", encoding="utf-8") as f:
                    user = json.load(f)
                merged = _deep_merge(DEFAULT_CONFIG, user)
            except Exception as e:
                logger.error(f"Failed to load config: {e}")
        if merged is None:
            merged = copy.deepcopy(DEFAULT_CONFIG)
        ai = merged.get("ai")
        if isinstance(ai, dict):
            key = ai.get("api_key", "")
            if isinstance(key, str) and key:
                if secret_store.is_protected(key):
                    ai["api_key"] = secret_store.unprotect(key)
                else:
                    self._needs_secret_migration = True
        return merged

    def save(self) -> bool:
        with self._lock:
            return self._save_locked()

    def _save_locked(self) -> bool:
        try:
            data_obj = copy.deepcopy(self._config)
            ai = data_obj.get("ai")
            if isinstance(ai, dict):
                key = ai.get("api_key", "")
                if isinstance(key, str) and key:
                    ai["api_key"] = secret_store.protect(key)
            data = json.dumps(data_obj, ensure_ascii=False, indent=2)
            path = _config_path()
            tmp = path.with_name(path.name + ".tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(data)
            os.replace(tmp, path)
            self._needs_secret_migration = False
            return True
        except Exception as e:
            logger.error(f"Failed to save config: {e}")
            return False

    def get(self, key: str, default=None):
        with self._lock:
            keys = key.split(".")
            val = self._config
            for k in keys:
                if isinstance(val, dict) and k in val:
                    val = val[k]
                else:
                    return default
            if isinstance(val, (dict, list)):
                return copy.deepcopy(val)
            return val

    def set(self, key: str, value) -> bool:
        with self._lock:
            keys = key.split(".")
            ref = self._config
            for k in keys[:-1]:
                if k not in ref:
                    ref[k] = {}
                ref = ref[k]
            ref[keys[-1]] = value
            return self._save_locked()

    def update(self, updates: Dict[str, Any]) -> bool:
        with self._lock:
            self._config = _deep_merge(self._config, updates)
            return self._save_locked()

    def as_dict(self) -> Dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._config)


config_manager = ConfigManager()
