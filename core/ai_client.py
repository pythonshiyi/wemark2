import mimetypes
import os
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Generator, List, Dict, Optional, Union
from urllib.parse import urlparse

import httpx
from openai import OpenAI

from core.config import config_manager
from core.logger import get_logger

logger = get_logger("ai_client")

# 明确的客户端标识：OpenCode Go 等网关要求非通用 SDK 的 User-Agent
USER_AGENT = "WeMark/2.0 (+https://github.com/pythonshiyi/wemark2)"

# 可重试的 HTTP 状态码
RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504, 529}
MAX_RETRIES = 3
BASE_DELAY = 1.0

# 自动模式下，Responses API 不可用时回退到 Chat Completions 的状态码
FALLBACK_STATUS = {400, 404, 405, 422, 501}
_FALLBACK_HINTS = (
    "responses", "max_output_tokens", "reasoning", "not found",
    "unsupported", "not supported", "unknown parameter",
    "unrecognized", "extra inputs", "invalid endpoint", "no route",
)
_UNSUPPORTED_HINTS = (
    "unsupported", "not supported", "does not support", "unknown parameter",
    "unrecognized", "extra inputs", "not permitted", "unexpected", "invalid",
    "unknown field", "additional properties", "cannot be used together",
)

# OpenAI 兼容服务常见别名：用户可能粘贴完整端点地址而非 Base URL
_ENDPOINT_SUFFIXES = (
    "/chat/completions", "/completions", "/responses",
)


def make_session_id() -> str:
    return f"wemark-{uuid.uuid4().hex}"


def normalize_base_url(base_url: str) -> str:
    """规范化 Base URL：去尾部斜杠，并剥离用户误粘贴的完整端点路径。"""
    url = (base_url or "").strip().rstrip("/")
    for suffix in _ENDPOINT_SUFFIXES:
        if url.lower().endswith(suffix):
            url = url[: -len(suffix)].rstrip("/")
            break
    return url


def alternate_base_url(base_url: str) -> Optional[str]:
    """未带 /v1 的 Base URL 提供 /v1 备选路径（很多兼容服务要求 /v1）。"""
    url = normalize_base_url(base_url)
    if not url:
        return None
    parsed = urlparse(url)
    if not parsed.scheme or not parsed.netloc:
        return None
    path = parsed.path.rstrip("/")
    if path.endswith("/v1"):
        return None
    new_path = f"{path}/v1" if path else "/v1"
    return parsed._replace(path=new_path, params="", query="", fragment="").geturl()


def is_opencode_base_url(base_url: str) -> bool:
    """判断是否为 OpenCode 网关（需要 x-opencode-session 与独立 User-Agent）。"""
    try:
        host = (urlparse(base_url or "").hostname or "").lower()
    except Exception:
        return False
    return host == "opencode.ai" or host.endswith(".opencode.ai")


def is_deepseek_base_url(base_url: str) -> bool:
    """判断是否为 DeepSeek 官方 API（用于启用 DeepSeek 原生扩展能力）。"""
    try:
        host = (urlparse(normalize_base_url(base_url or "")).hostname or "").lower()
    except Exception:
        return False
    return host == "deepseek.com" or host.endswith(".deepseek.com")


def map_deepseek_effort(effort: Optional[str], enabled: bool = True) -> str:
    """按 DeepSeek 文档映射思考强度到 low/high/max/none。"""
    if not enabled:
        return "none"
    value = str(effort or "high").strip().lower()
    mapping = {
        "none": "none",
        "minimal": "low",
        "low": "low",
        "medium": "high",
        "high": "high",
        "xhigh": "high",
        "max": "max",
        "ultra": "max",
    }
    return mapping.get(value, "high")


def is_openrouter_base_url(base_url: str) -> bool:
    try:
        host = (urlparse(base_url or "").hostname or "").lower()
    except Exception:
        return False
    return host == "openrouter.ai" or host.endswith(".openrouter.ai")


def request_headers(base_url: str, session_id: Optional[str] = None,
                    custom_headers: Optional[dict] = None) -> dict:
    """构建网关/客户端请求头，兼容 OpenCode、OpenRouter 与自定义请求头。"""
    headers: Dict[str, str] = {"User-Agent": USER_AGENT}
    if is_opencode_base_url(base_url):
        headers["x-opencode-session"] = session_id or make_session_id()
    if is_openrouter_base_url(base_url):
        headers.setdefault("HTTP-Referer", "https://github.com/pythonshiyi/wemark2")
        headers.setdefault("X-Title", "WeMark")
    if isinstance(custom_headers, dict):
        for key, value in custom_headers.items():
            if isinstance(key, str) and key.strip() and isinstance(value, str):
                headers[key.strip()] = value
    return headers


def create_openai_client(api_key: str, base_url: str, timeout: float = 60.0,
                         session_id: Optional[str] = None,
                         custom_headers: Optional[dict] = None) -> OpenAI:
    """创建 OpenAI 兼容客户端，自动附加网关所需请求头。"""
    headers = request_headers(base_url, session_id, custom_headers)
    return OpenAI(
        api_key=api_key,
        base_url=base_url,
        timeout=timeout,
        default_headers=headers,
    )


_UNSET = object()


def _attr(obj: Any, key: str, default: Any = None) -> Any:
    """同时兼容对象属性、Pydantic extra 字段与 dict 字段。"""
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    val = getattr(obj, key, _UNSET)
    if val is not _UNSET:
        return val
    extra = getattr(obj, "model_extra", None)
    if isinstance(extra, dict) and key in extra:
        return extra[key]
    return default


def _content_to_text(raw: Any) -> str:
    """把各服务商不同的 content（str / part 列表 / dict）统一成纯文本。"""
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw
    if isinstance(raw, list):
        parts = []
        for part in raw:
            if isinstance(part, str):
                parts.append(part)
                continue
            text = _attr(part, "text", None)
            if text is None:
                text = _attr(part, "content", None)
            if isinstance(text, str):
                parts.append(text)
            elif isinstance(part, dict):
                for key in ("text", "content", "refusal"):
                    val = part.get(key)
                    if isinstance(val, str):
                        parts.append(val)
                        break
        return "".join(parts)
    if isinstance(raw, dict):
        for key in ("text", "content", "value"):
            val = raw.get(key)
            if isinstance(val, str):
                return val
        return ""
    return ""


def _reasoning_to_text(obj: Any) -> str:
    """兼容 reasoning_content / reasoning / reasoning_details / thinking 等字段。"""
    if obj is None:
        return ""
    for key in ("reasoning_content", "reasoning", "thinking"):
        val = _attr(obj, key, None)
        if isinstance(val, str) and val:
            return val
        if isinstance(val, list):
            text = _content_to_text(val)
            if text:
                return text
    details = _attr(obj, "reasoning_details", None)
    if isinstance(details, list):
        parts = []
        for item in details:
            if isinstance(item, str):
                parts.append(item)
                continue
            text = _attr(item, "text", None) or _attr(item, "summary", None)
            if isinstance(text, str) and text:
                parts.append(text)
        if parts:
            return "".join(parts)
    return ""


def _to_plain(obj: Any) -> Any:
    """把 SDK Pydantic 对象递归转换为可 JSON 序列化的纯 Python 结构。"""
    if obj is None or isinstance(obj, (str, int, float, bool)):
        return obj
    if isinstance(obj, list):
        return [_to_plain(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _to_plain(v) for k, v in obj.items()}
    dump = getattr(obj, "model_dump", None)
    if callable(dump):
        try:
            dumped = _to_plain(dump())
            if isinstance(dumped, dict):
                extra = getattr(obj, "model_extra", None)
                if isinstance(extra, dict):
                    for k, v in extra.items():
                        dumped.setdefault(k, _to_plain(v))
            return dumped
        except Exception:
            pass
    if hasattr(obj, "__dict__"):
        try:
            return {k: _to_plain(v) for k, v in vars(obj).items()
                    if not k.startswith("_")}
        except Exception:
            pass
    return obj


def _convert_messages_for_responses(messages):
    """把 Chat Completions 风格的多模态 content 块转换为 Responses API 格式。"""
    changed = False
    out = []
    for m in messages:
        if not isinstance(m, dict) or not isinstance(m.get("content"), list):
            out.append(m)
            continue
        blocks = []
        for part in m.get("content") or []:
            if not isinstance(part, dict):
                blocks.append(part)
                continue
            typ = part.get("type")
            if typ == "text":
                blocks.append({"type": "input_text", "text": part.get("text", "")})
            elif typ == "image_url":
                raw = part.get("image_url")
                if isinstance(raw, dict):
                    block = {"type": "input_image", "image_url": raw.get("url", "")}
                    if raw.get("detail"):
                        block["detail"] = raw.get("detail")
                else:
                    block = {"type": "input_image", "image_url": raw or ""}
                    if part.get("detail"):
                        block["detail"] = part.get("detail")
                blocks.append(block)
            elif typ == "file":
                if part.get("file_id"):
                    blocks.append({"type": "input_file", "file_id": part["file_id"]})
                elif part.get("file_data"):
                    blocks.append({
                        "type": "input_file",
                        "file_data": part["file_data"],
                        "filename": part.get("filename", "file"),
                    })
                else:
                    blocks.append(part)
            else:
                blocks.append(part)
        new_m = dict(m)
        new_m["content"] = blocks
        out.append(new_m)
        changed = True
    return out if changed else messages


def _parse_usage(u: Any) -> Optional["UsageInfo"]:
    if u is None:
        return None
    prompt = (_attr(u, "prompt_tokens", None)
              if _attr(u, "prompt_tokens", None) is not None
              else _attr(u, "input_tokens", 0)) or 0
    completion = (_attr(u, "completion_tokens", None)
                  if _attr(u, "completion_tokens", None) is not None
                  else _attr(u, "output_tokens", 0)) or 0
    total = _attr(u, "total_tokens", None)
    if total is None:
        total = prompt + completion
    prompt_details = (_attr(u, "prompt_tokens_details", None)
                      or _attr(u, "input_tokens_details", None))
    completion_details = (_attr(u, "completion_tokens_details", None)
                          or _attr(u, "output_tokens_details", None))
    cached = _attr(u, "prompt_cache_hit_tokens", None)
    if cached is None:
        cached = _attr(prompt_details, "cached_tokens", 0)
    cache_miss = _attr(u, "prompt_cache_miss_tokens", 0)
    reasoning = _attr(completion_details, "reasoning_tokens", 0)
    safety = _attr(completion_details, "safety_tokens", 0)
    tool_use = _attr(u, "server_tool_use", None)
    searches = (_attr(tool_use, "tool_search", None)
                if _attr(tool_use, "tool_search", None) is not None
                else _attr(tool_use, "web_search_requests", 0))
    fetches = (_attr(tool_use, "tool_fetch", None)
               if _attr(tool_use, "tool_fetch", None) is not None
               else _attr(tool_use, "web_fetch_requests", 0))
    return UsageInfo(
        prompt_tokens=prompt,
        completion_tokens=completion,
        total_tokens=total,
        cached_tokens=int(cached or 0),
        cache_miss_tokens=int(cache_miss or 0),
        reasoning_tokens=int(reasoning or 0),
        safety_tokens=int(safety or 0),
        search_count=int(searches or 0),
        fetch_count=int(fetches or 0),
    )


@dataclass
class UsageInfo:
    """Token 用量信息（含 DeepSeek 缓存、推理与联网工具统计）。"""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cached_tokens: int = 0
    cache_miss_tokens: int = 0
    reasoning_tokens: int = 0
    safety_tokens: int = 0
    search_count: int = 0
    fetch_count: int = 0


class StreamCancelled(RuntimeError):
    """流式请求被用户取消。"""
    pass


class StreamCancelToken:
    """跨线程取消令牌，可关闭底层流式响应以尽快中断网络读取。"""

    def __init__(self):
        self._event = threading.Event()
        self._closer = None
        self._lock = threading.Lock()

    def attach_closer(self, closer):
        with self._lock:
            self._closer = closer
            cancelled = self._event.is_set()
        if cancelled and callable(closer):
            try:
                closer()
            except Exception:
                pass

    def detach_closer(self, closer=None):
        with self._lock:
            if closer is None or self._closer is closer:
                self._closer = None

    def cancel(self):
        self._event.set()
        with self._lock:
            closer = self._closer
        if callable(closer):
            try:
                closer()
            except Exception:
                pass

    def is_cancelled(self) -> bool:
        return self._event.is_set()

    def raise_if_cancelled(self):
        if self._event.is_set():
            raise StreamCancelled("已取消")


@dataclass
class AIErrorInfo:
    code: str
    message: str
    detail: str = ""
    retryable: bool = False


def classify_ai_error(exc: Exception) -> AIErrorInfo:
    """把各服务商异常归类为可展示的错误信息。"""
    status = AIClient._extract_status(exc) if isinstance(exc, Exception) else None
    raw = str(exc) or type(exc).__name__
    low = raw.lower()
    detail = raw.strip()
    if len(detail) > 400:
        detail = detail[:400] + "…"
    retryable = bool(AIClient._is_retryable(exc, status)) if isinstance(exc, Exception) else False
    code, message = "unknown", "AI 请求失败"
    if status in (401, 403) or "invalid api key" in low or "unauthorized" in low or "incorrect api key" in low:
        code, message = "auth", "API Key 无效或没有访问权限，请检查设置中的 API Key 与接口地址"
    elif status == 402 or "insufficient balance" in low or "insufficient_quota" in low or "余额不足" in raw:
        code, message = "insufficient_balance", "账户余额不足或额度已用尽"
    elif status == 429 or "rate limit" in low or "too many requests" in low:
        code, message = "rate_limit", "请求过于频繁或触发限流，请稍后重试"
    elif status == 413 or "too large" in low or "request entity" in low:
        code, message = "too_large", "请求内容过大，请减少图片、文件或上下文后重试"
    elif ("context" in low and ("length" in low or "too long" in low or "maximum" in low)) \
            or "maximum context" in low or "token limit" in low or "上下文" in raw:
        code, message = "context_too_long", "上下文长度超过模型上限，请精简内容或缩短对话"
    elif "content_filter" in low or "content filter" in low or "safety" in low \
            or "content exists risk" in low or "risk" in low and "content" in low:
        code, message = "content_filter", "内容触发安全审核，请修改后重试"
    elif "model" in low and ("not found" in low or "does not exist" in low or "not available" in low) \
            or status == 404 and "model" in low:
        code, message = "model_not_found", "模型不存在或当前账号不可用，请检查模型名称"
    elif status == 400 or status == 422:
        code, message = "invalid_request", "请求参数不被当前模型或接口支持"
    elif retryable or status in (408, 500, 502, 503, 504, 529) \
            or any(k in low for k in ("timeout", "timed out", "connection", "network", "overloaded")):
        code, message = "network", "网络连接失败或服务暂时不可用，请检查网络或稍后重试"
    if detail and detail not in message:
        message = f"{message}\n{detail}"
    return AIErrorInfo(code=code, message=message, detail=detail, retryable=retryable)


def format_ai_error(exc: Exception) -> str:
    return classify_ai_error(exc).message


@dataclass
class ChatResponse:
    """非流式聊天响应，包含主内容、思考过程、标题、工具信息与用量。"""
    content: str
    reasoning_content: str = ""
    usage: Optional[UsageInfo] = None
    title: str = ""
    server_tool_calls: Optional[list] = None
    annotations: Optional[list] = None


class AIClient:
    def __init__(self, cfg: Optional[dict] = None, session_id: Optional[str] = None):
        self._lock = threading.Lock()
        self._client: Optional[OpenAI] = None
        self._alt_client: Optional[OpenAI] = None
        self._api_mode = "auto"
        self._auto_prefer_chat = False
        self._use_alt_base = False
        self._quirks: set = set()
        self._explicit_cfg = dict(cfg) if isinstance(cfg, dict) else None
        self._session_id = session_id or make_session_id()
        self._base_url = ""
        self._alt_base_url: Optional[str] = None
        self._api_key = ""
        self._timeout = 120.0
        self._custom_headers: dict = {}
        self._opencode_request = False
        self._is_deepseek = False
        self._deepseek_safety = "low"
        self._user_id = ""
        self._model = "deepseek-flash"
        self._init_client()

    def _init_client(self):
        if self._explicit_cfg is not None:
            cfg = self._explicit_cfg
        else:
            cfg = config_manager.get("ai")
        if cfg is None:
            cfg = {}
        api_key = (cfg.get("api_key", "") or os.environ.get("OPENAI_API_KEY", "")).strip()
        base_url = normalize_base_url(
            cfg.get("base_url", "") or "https://api.deepseek.com")
        self._api_key = api_key
        self._base_url = base_url
        self._alt_base_url = alternate_base_url(base_url)
        try:
            timeout = float(cfg.get("request_timeout", 120) or 120)
        except (TypeError, ValueError):
            timeout = 120.0
        self._timeout = max(5.0, min(900.0, timeout))
        custom_headers = cfg.get("custom_headers", {})
        self._custom_headers = dict(custom_headers) if isinstance(custom_headers, dict) else {}
        self._opencode_request = is_opencode_base_url(base_url)
        provider = str(cfg.get("provider", "auto") or "auto").strip().lower()
        self._is_deepseek = (
            is_deepseek_base_url(base_url)
            or provider == "deepseek"
        )
        self._deepseek_safety = str(
            cfg.get("deepseek_safety_check", "low") or "low").strip().lower()
        self._user_id = str(cfg.get("user_id", "") or "").strip()
        self._model = (cfg.get("model", "") or "deepseek-flash").strip()
        self._temperature = cfg.get("temperature", 1.3)
        self._top_p = cfg.get("top_p", 1.0)
        self._reasoning_effort = cfg.get("reasoning_effort", "high")
        self._thinking_enabled = cfg.get("thinking_enabled", True)
        self._max_tokens = cfg.get("max_tokens", 16384)
        mode = str(cfg.get("api_mode", "auto") or "auto").strip().lower()
        if mode not in ("auto", "responses", "chat_completions"):
            mode = "auto"
        self._api_mode = mode
        self._auto_prefer_chat = False
        self._use_alt_base = False
        self._quirks = set()
        self._alt_client = None

        if api_key:
            try:
                self._client = create_openai_client(
                    api_key, base_url, timeout=self._timeout,
                    session_id=self._session_id, custom_headers=self._custom_headers)
            except Exception as e:
                logger.error(f"Failed to initialize AI client: {e}")
                self._client = None
        else:
            self._client = None

    @property
    def available(self) -> bool:
        with self._lock:
            return self._client is not None

    @property
    def model(self) -> str:
        return self._model

    @property
    def reasoning_effort(self) -> str:
        return self._reasoning_effort

    @property
    def thinking_enabled(self) -> bool:
        return self._thinking_enabled

    @property
    def api_mode(self) -> str:
        return self._api_mode

    @property
    def is_deepseek(self) -> bool:
        return self._is_deepseek

    @property
    def supports_web_search(self) -> bool:
        return self._is_deepseek

    def reload(self):
        # 保留显式传入的配置（用于临时连接测试）；否则重新读取全局配置
        self._init_client()

    def _request_headers(self, session_id: Optional[str] = None) -> dict:
        return request_headers(
            self._base_url, session_id or self._session_id, self._custom_headers)

    # ── 客户端与端点回退 ────────────────────────────────────────────

    def _active_client(self) -> Optional[OpenAI]:
        with self._lock:
            if self._use_alt_base and self._alt_client is not None:
                return self._alt_client
            return self._client

    def _ensure_alt_client(self) -> Optional[OpenAI]:
        if not self._api_key or not self._alt_base_url:
            return None
        with self._lock:
            if self._alt_client is None:
                try:
                    self._alt_client = create_openai_client(
                        self._api_key, self._alt_base_url, timeout=self._timeout,
                        session_id=self._session_id,
                        custom_headers=self._custom_headers)
                except Exception as e:
                    logger.error(f"Failed to create alternate AI client: {e}")
                    return None
            return self._alt_client

    @staticmethod
    def _looks_like_wrong_base_path(exc: Exception, status: Optional[int]) -> bool:
        if status not in (400, 404, 405):
            return False
        msg = str(exc).lower()
        if "model" in msg and "not found" in msg:
            return False
        return any(k in msg for k in (
            "not found", "invalid url", "no route", "404", "invalid endpoint",
            "unknown path", "cannot post", "wrong url",
        ))

    def _call_endpoint(self, kind: str, kwargs: dict, session_id: Optional[str] = None):
        """调用 Responses / Chat Completions，并在 Base URL 缺少 /v1 时自动重试。"""
        def _fn(client):
            if kind == "chat":
                return client.chat.completions.create
            return client.responses.create

        client = self._active_client()
        if client is None:
            raise RuntimeError("AI 客户端未配置，请在设置中填写 API Key")
        try:
            return self._call_with_retry_fn(_fn(client), **kwargs)
        except Exception as e:
            status = self._extract_status(e)
            if (not self._use_alt_base and self._alt_base_url
                    and self._looks_like_wrong_base_path(e, status)):
                alt = self._ensure_alt_client()
                if alt is not None:
                    logger.warning(
                        "Endpoint %s not found, retry with %s",
                        self._base_url, self._alt_base_url)
                    try:
                        result = self._call_with_retry_fn(_fn(alt), **kwargs)
                    except Exception:
                        raise e
                    with self._lock:
                        self._use_alt_base = True
                    return result
            raise

    # ── 错误与重试辅助 ──────────────────────────────────────────────

    @staticmethod
    def _extract_status(exc: Exception) -> Optional[int]:
        for attr in ("status_code", "status"):
            val = getattr(exc, attr, None)
            if isinstance(val, int):
                return val
        resp = getattr(exc, "response", None)
        code = getattr(resp, "status_code", None) if resp is not None else None
        return code if isinstance(code, int) else None

    @staticmethod
    def _is_retryable(exc: Exception, status: Optional[int]) -> bool:
        if status is not None:
            return status in RETRYABLE_STATUS
        if isinstance(exc, (httpx.TimeoutException, httpx.TransportError)):
            return True
        name = type(exc).__name__.lower()
        return any(k in name for k in (
            "timeout", "connection", "network", "serviceunavailable",
            "internalserver", "apiconnection", "apitimeout", "overloaded",
        ))

    @staticmethod
    def _retry_delay(exc: Exception, attempt: int) -> float:
        delay = BASE_DELAY * (2 ** attempt)
        retry_after = getattr(exc, "retry_after", None)
        if retry_after is None:
            resp = getattr(exc, "response", None)
            headers = getattr(resp, "headers", None) if resp is not None else None
            if headers is not None:
                try:
                    retry_after = headers.get("retry-after")
                except Exception:
                    retry_after = None
        try:
            if retry_after is not None:
                delay = max(delay, float(retry_after))
        except (TypeError, ValueError):
            pass
        return min(30.0, delay)

    @staticmethod
    def _should_fallback_to_chat(exc: Exception, status: Optional[int]) -> bool:
        if status not in FALLBACK_STATUS:
            return False
        msg = str(exc).lower()
        return status in (404, 405, 501, 422) or any(h in msg for h in _FALLBACK_HINTS)

    def _call_with_retry_fn(self, fn, **kwargs):
        last_error = None
        for attempt in range(MAX_RETRIES + 1):
            try:
                return fn(**kwargs)
            except Exception as e:
                last_error = e
                status = self._extract_status(e)
                if self._is_retryable(e, status) and attempt < MAX_RETRIES:
                    delay = self._retry_delay(e, attempt)
                    shown = status if status is not None else type(e).__name__
                    logger.warning(
                        f"API retry {attempt + 1}/{MAX_RETRIES} after {delay:.1f}s "
                        f"({shown}): {e}"
                    )
                    time.sleep(delay)
                else:
                    raise
        raise last_error

    def _call_with_retry(self, client: OpenAI, **kwargs):
        """兼容旧调用：Responses API 重试封装。"""
        return self._call_with_retry_fn(client.responses.create, **kwargs)

    # ── 参数自适应：根据兼容服务报错自动降级不支持的参数 ────────────

    @staticmethod
    def _is_param_error(exc: Exception) -> bool:
        status = AIClient._extract_status(exc)
        return status in (400, 422)

    def _adapt_kwargs(self, protocol: str, kwargs: dict, exc: Exception) -> bool:
        """根据报错修改 kwargs；返回是否发生修改（可重试）。"""
        msg = str(exc).lower()
        if not any(h in msg for h in _UNSUPPORTED_HINTS):
            return False
        changed = False
        handled = set()
        if protocol == "chat":
            if "stream_options" in msg and "stream_options" in kwargs:
                kwargs.pop("stream_options", None)
                self._quirks.add("no_stream_options")
                handled.add("stream_options")
                changed = True
            extra_body = kwargs.get("extra_body")
            if (isinstance(extra_body, dict) and "thinking" in extra_body
                    and "thinking" in msg):
                extra_body = dict(extra_body)
                extra_body.pop("thinking", None)
                if extra_body:
                    kwargs["extra_body"] = extra_body
                else:
                    kwargs.pop("extra_body", None)
                self._quirks.add("no_thinking")
                changed = True
            if "max_completion_tokens" in msg and "max_tokens" in kwargs:
                kwargs["max_completion_tokens"] = kwargs.pop("max_tokens")
                self._quirks.add("max_completion_tokens")
                handled.update(("max_tokens", "max_completion_tokens"))
                changed = True
            elif "max_tokens" in msg and "max_completion_tokens" in kwargs:
                kwargs["max_tokens"] = kwargs.pop("max_completion_tokens")
                self._quirks.add("max_tokens")
                handled.update(("max_tokens", "max_completion_tokens"))
                changed = True
        if protocol == "responses":
            if "reasoning" in msg and "reasoning" in kwargs:
                kwargs.pop("reasoning", None)
                self._quirks.add("no_reasoning")
                handled.add("reasoning")
                changed = True
        known = ("temperature", "top_p", "max_tokens", "max_completion_tokens",
                 "max_output_tokens", "reasoning", "stream_options",
                 "reasoning_effort", "response_format", "title",
                 "safety_check")
        for key in known:
            if key in handled or key not in kwargs:
                continue
            if key in msg:
                kwargs.pop(key, None)
                self._quirks.add(f"no_{key}")
                changed = True
        return changed

    def _call_adaptive(self, protocol: str, kwargs: dict,
                       session_id: Optional[str] = None):
        for _ in range(6):
            try:
                return self._call_endpoint(protocol, kwargs, session_id)
            except Exception as e:
                if self._is_param_error(e) and self._adapt_kwargs(protocol, kwargs, e):
                    logger.warning(
                        "AI endpoint rejected a parameter (%s), retrying adapted request: %s",
                        protocol, e)
                    continue
                raise
        return self._call_endpoint(protocol, kwargs, session_id)

    # ── 对外聊天入口 ────────────────────────────────────────────────

    def chat(
        self,
        messages: List[Dict[str, str]],
        stream: bool = False,
        temperature: float = None,
        reasoning_effort: str = None,
        thinking_enabled: bool = None,
        max_tokens: int = None,
        session_id: str = None,
        web_search: bool = None,
        enable_title: bool = False,
        response_format=None,
        stop=None,
        tools=None,
        tool_choice=None,
        safety_check: str = None,
        user_id: str = None,
        cancel_token: StreamCancelToken = None,
    ) -> Union[ChatResponse, Generator]:
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        if self._active_client() is None:
            raise RuntimeError("AI 客户端未配置，请在设置中填写 API Key")

        temp = temperature if temperature is not None else self._temperature
        effort = reasoning_effort if reasoning_effort is not None else self._reasoning_effort
        think = thinking_enabled if thinking_enabled is not None else self._thinking_enabled
        mt = max_tokens if max_tokens is not None else self._max_tokens
        if self._is_deepseek:
            mt = min(mt, 393216)
        use_web = bool(web_search)
        if safety_check is None:
            safety_level = self._deepseek_safety
        else:
            safety_level = str(safety_check or "low").strip().lower()
        uid = user_id if user_id is not None else self._user_id

        api_mode = self._api_mode
        prefer_chat = self._auto_prefer_chat
        force_chat = (
            self._is_deepseek and use_web and api_mode in ("auto", "responses")
        )
        if (api_mode == "chat_completions" or force_chat
                or (api_mode == "auto" and prefer_chat)):
            return self._chat_completions(
                messages, stream, temp, think, mt, session_id,
                effort=effort, web_search=use_web, enable_title=enable_title,
                response_format=response_format, stop=stop, tools=tools,
                tool_choice=tool_choice, safety_check=safety_level,
                user_id=uid, cancel_token=cancel_token)

        try:
            return self._chat_responses(
                messages, stream, temp, effort, think, mt, session_id,
                enable_title=enable_title, response_format=response_format,
                tools=tools, tool_choice=tool_choice,
                safety_check=safety_level, user_id=uid,
                cancel_token=cancel_token)
        except Exception as e:
            status = self._extract_status(e)
            if api_mode == "auto" and self._should_fallback_to_chat(e, status):
                logger.warning(
                    "Responses API unavailable (status=%s), fallback to Chat Completions: %s",
                    status, e,
                )
                with self._lock:
                    self._auto_prefer_chat = True
                return self._chat_completions(
                    messages, stream, temp, think, mt, session_id,
                    effort=effort, web_search=use_web,
                    enable_title=enable_title,
                    response_format=response_format, stop=stop, tools=tools,
                    tool_choice=tool_choice, safety_check=safety_level,
                    user_id=uid, cancel_token=cancel_token)
            raise

    # ── Responses API ──────────────────────────────────────────────

    def _chat_responses(self, messages, stream, temp, effort, think, mt,
                        session_id=None, enable_title=False,
                        response_format=None, tools=None, tool_choice=None,
                        safety_check="low", user_id="", cancel_token=None):
        kwargs = dict(
            model=self._model,
            input=_convert_messages_for_responses(messages),
            stream=stream,
            extra_headers=self._request_headers(session_id),
        )
        if "no_temperature" not in self._quirks and not (self._is_deepseek and think):
            kwargs["temperature"] = temp
        if "no_top_p" not in self._quirks:
            kwargs["top_p"] = self._top_p
        if "no_max_output_tokens" not in self._quirks:
            kwargs["max_output_tokens"] = mt
        if "no_reasoning" not in self._quirks:
            if self._is_deepseek:
                kwargs["reasoning"] = {"effort": map_deepseek_effort(effort, think)}
            else:
                kwargs["reasoning"] = {"effort": effort if think else "none"}
        if tools:
            kwargs["tools"] = list(tools)
            if tool_choice is not None:
                kwargs["tool_choice"] = tool_choice
        if response_format:
            fmt = ({"type": response_format} if isinstance(response_format, str)
                   else dict(response_format))
            kwargs["text"] = {"format": fmt}
        if self._is_deepseek:
            if safety_check == "high":
                kwargs["safety_check"] = {"level": "high"}
            if enable_title:
                kwargs["title"] = {"enabled": True}
            if user_id:
                kwargs["user"] = user_id
        response = self._call_adaptive("responses", kwargs, session_id)
        if stream:
            return self._stream_response(response, cancel_token=cancel_token)
        return self._parse_response(response)

    def _parse_response(self, response) -> ChatResponse:
        content = _attr(response, "output_text", "") or ""
        reasoning = ""
        output = _attr(response, "output", None) or []
        if not content and output:
            parts = []
            for item in output:
                if _attr(item, "type", None) == "message":
                    parts.append(_content_to_text(_attr(item, "content", None)))
                elif _attr(item, "type", None) in ("output_text", "text"):
                    parts.append(_content_to_text(item))
            content = "".join(parts)
        for item in output:
            if _attr(item, "type", None) != "reasoning":
                continue
            for part in _attr(item, "summary", None) or []:
                text = _attr(part, "text", None)
                if text:
                    reasoning += text
            for part in _attr(item, "content", None) or []:
                text = _attr(part, "text", None)
                if text:
                    reasoning += text
        title = _attr(response, "title", "") or ""
        return ChatResponse(
            content=content or "",
            reasoning_content=reasoning,
            usage=_parse_usage(_attr(response, "usage", None)),
            title=str(title) if title else "",
        )

    def _stream_response(self, response,
                         cancel_token: StreamCancelToken = None) -> Generator[dict, None, None]:
        final_usage = None
        final_title = ""
        closer = getattr(response, "close", None)
        if cancel_token is not None and callable(closer):
            cancel_token.attach_closer(closer)
        try:
            for event in response:
                if cancel_token is not None:
                    cancel_token.raise_if_cancelled()
                event_type = getattr(event, "type", "") or ""
                if event_type == "response.output_text.delta":
                    delta = getattr(event, "delta", "") or ""
                    if delta:
                        yield {"delta_content": delta}
                elif event_type in (
                    "response.reasoning_text.delta",
                    "response.reasoning_summary_text.delta",
                    "response.reasoning.delta",
                    "response.reasoning_summary.delta",
                ):
                    delta = getattr(event, "delta", "") or getattr(event, "text", "") or ""
                    if delta:
                        yield {"delta_reasoning": delta}
                elif event_type in ("response.completed", "response.incomplete"):
                    resp = getattr(event, "response", None)
                    usage = _parse_usage(_attr(resp, "usage", None))
                    if usage is not None:
                        final_usage = usage
                    title = _attr(resp, "title", "") or ""
                    if title:
                        final_title = str(title)
                elif event_type == "response.failed":
                    resp = getattr(event, "response", None)
                    error = getattr(resp, "error", None) if resp is not None else None
                    if error is not None:
                        raise RuntimeError(f"API error: {error}")
                elif event_type == "error":
                    error = getattr(event, "error", None) or getattr(event, "message", None)
                    if error is not None:
                        raise RuntimeError(f"API error: {error}")
            if final_title:
                yield {"_meta": {"title": final_title}}
            if final_usage:
                yield {"_usage": final_usage}
        finally:
            if cancel_token is not None and callable(closer):
                cancel_token.detach_closer(closer)
            try:
                response.close()
            except Exception:
                pass

    # ── Chat Completions API（兼容任意 OpenAI 兼容端点）─────────────

    def _chat_completions(self, messages, stream, temp, think, mt,
                          session_id=None, effort="high", web_search=False,
                          enable_title=False, response_format=None, stop=None,
                          tools=None, tool_choice=None, safety_check="low",
                          user_id="", cancel_token=None):
        ds = self._is_deepseek
        kwargs = dict(
            model=self._model,
            messages=messages,
            stream=stream,
            extra_headers=self._request_headers(session_id),
        )
        if "no_temperature" not in self._quirks and not (ds and think):
            kwargs["temperature"] = temp
        if "no_top_p" not in self._quirks:
            kwargs["top_p"] = self._top_p
        if "no_max_tokens" not in self._quirks:
            if "max_completion_tokens" in self._quirks:
                kwargs["max_completion_tokens"] = mt
            else:
                kwargs["max_tokens"] = mt
        if stream and "no_stream_options" not in self._quirks:
            kwargs["stream_options"] = {"include_usage": True}
        if stop is not None:
            kwargs["stop"] = stop
        if response_format:
            kwargs["response_format"] = (
                {"type": response_format} if isinstance(response_format, str)
                else dict(response_format))

        tool_list = list(tools) if tools else []
        if ds and web_search:
            existing = {str(t.get("type")) for t in tool_list
                        if isinstance(t, dict)}
            if "deepseek_web_search" not in existing:
                tool_list.append({"type": "deepseek_web_search",
                                  "name": "deepseek_web_search"})
            if "deepseek_read_url" not in existing:
                tool_list.append({"type": "deepseek_read_url",
                                  "name": "deepseek_read_url"})
        if tool_list:
            kwargs["tools"] = tool_list
            if tool_choice is not None:
                kwargs["tool_choice"] = tool_choice

        if ds:
            extra_body = dict(kwargs.get("extra_body") or {})
            if "no_thinking" not in self._quirks:
                extra_body["thinking"] = {
                    "type": "enabled" if think else "disabled"}
                kwargs["extra_body"] = extra_body
            if "no_reasoning_effort" not in self._quirks and think:
                kwargs["reasoning_effort"] = map_deepseek_effort(effort, True)
            if safety_check == "high":
                kwargs["safety_check"] = {"level": "high"}
            if enable_title:
                kwargs["title"] = {"enabled": True}
            if user_id:
                kwargs["user_id"] = user_id
            if tool_choice is not None:
                kwargs["tool_choice"] = self._normalize_deepseek_tool_choice(
                    think, tool_choice)
        elif user_id:
            kwargs["user"] = user_id

        response = self._call_adaptive("chat", kwargs, session_id)
        if stream:
            return self._stream_chat_response(
                response,
                include_reasoning_meta=bool(ds),
                cancel_token=cancel_token)
        return self._parse_chat_response(response)

    @staticmethod
    def _normalize_deepseek_tool_choice(think: bool, tool_choice):
        """DeepSeek 思考模式不支持 required/指定工具；联网工具也不能被强制指定。"""
        web_names = {"deepseek_web_search", "deepseek_read_url"}
        if isinstance(tool_choice, str):
            if tool_choice in web_names:
                logger.warning(
                    "DeepSeek 联网工具不能被 tool_choice 强制指定，已改为 auto")
                return "auto"
            if think and tool_choice == "required":
                logger.warning(
                    "DeepSeek 思考模式不支持 tool_choice=required，已改为 auto")
                return "auto"
            return tool_choice
        if isinstance(tool_choice, dict):
            name = tool_choice.get("name")
            fn = tool_choice.get("function")
            if not name and isinstance(fn, dict):
                name = fn.get("name")
            if name in web_names:
                logger.warning(
                    "DeepSeek 联网工具不能被 tool_choice 强制指定，已改为 auto")
                return "auto"
            if think and tool_choice.get("type") in ("function", None):
                logger.warning(
                    "DeepSeek 思考模式不支持指定具体 tool_choice，已改为 auto")
                return "auto"
        return tool_choice

    @staticmethod
    def _parse_chat_response(response) -> ChatResponse:
        content = ""
        reasoning = ""
        title = ""
        calls = None
        annotations = None
        choices = getattr(response, "choices", None) or []
        if choices:
            choice = choices[0]
            msg = getattr(choice, "message", None)
            if msg is not None:
                content = _content_to_text(_attr(msg, "content", None))
                reasoning = _reasoning_to_text(msg)
                raw_calls = _attr(msg, "server_tool_calls", None)
                if raw_calls:
                    calls = _to_plain(raw_calls)
                raw_ann = _attr(msg, "annotations", None)
                if raw_ann:
                    annotations = _to_plain(raw_ann)
                raw_title = _attr(msg, "title", None)
                if raw_title:
                    title = str(raw_title)
            choice_title = _attr(choice, "title", None)
            if choice_title and not title:
                title = str(choice_title)
        top_title = _attr(response, "title", None)
        if top_title:
            title = str(top_title)
        return ChatResponse(
            content=content,
            reasoning_content=reasoning,
            usage=_parse_usage(_attr(response, "usage", None)),
            title=title,
            server_tool_calls=calls,
            annotations=annotations,
        )

    def _stream_chat_response(self, response,
                              include_reasoning_meta: bool = False,
                              cancel_token: StreamCancelToken = None) -> Generator[dict, None, None]:
        final_usage = None
        final_title = ""
        final_calls = None
        final_annotations = None
        reasoning_all = ""
        current_reasoning = ""
        closer = getattr(response, "close", None)
        if cancel_token is not None and callable(closer):
            cancel_token.attach_closer(closer)
        try:
            for chunk in response:
                if cancel_token is not None:
                    cancel_token.raise_if_cancelled()
                err = _attr(chunk, "error", None)
                if err:
                    raise RuntimeError(f"API error: {err}")
                u = _attr(chunk, "usage", None)
                if u is not None:
                    final_usage = _parse_usage(u)
                chunk_title = _attr(chunk, "title", None)
                if chunk_title:
                    final_title = str(chunk_title)
                choices = _attr(chunk, "choices", None) or []
                if not choices:
                    continue
                event = _attr(choices[0], "server_tool_event", None)
                if event is not None:
                    event_type = (_attr(event, "type", "") or
                                  (event.get("type", "") if isinstance(event, dict) else ""))
                    tool_info = {"type": event_type}
                    call = _attr(event, "call", None)
                    if isinstance(event, dict):
                        call = event.get("call", call)
                    if call is not None:
                        tool_info["name"] = (_attr(call, "type", None) or
                                             _attr(call, "name", "") or "")
                        tool_info["kind"] = _attr(call, "kind", "") or ""
                        action = _attr(call, "action", None)
                        if isinstance(action, dict):
                            tool_info["action"] = action.get("type", "")
                        elif action is not None:
                            tool_info["action"] = _attr(action, "type", "") or ""
                    yield {"_tool_event": tool_info}
                    if event_type == "step_reasoning_done":
                        current_reasoning = ""
                delta = _attr(choices[0], "delta", None)
                if delta is None:
                    continue
                title_delta = _attr(delta, "title", None)
                if title_delta:
                    final_title = str(title_delta)
                rc = _reasoning_to_text(delta)
                if rc:
                    reasoning_all += rc
                    current_reasoning += rc
                    yield {"delta_reasoning": rc}
                calls_delta = _attr(delta, "server_tool_calls", None)
                if calls_delta:
                    final_calls = _to_plain(calls_delta)
                ann_delta = _attr(delta, "annotations", None)
                if ann_delta:
                    final_annotations = _to_plain(ann_delta)
                dc = _content_to_text(_attr(delta, "content", None))
                if dc:
                    yield {"delta_content": dc}
            meta = {}
            if final_title:
                meta["title"] = final_title
            if final_calls:
                meta["server_tool_calls"] = final_calls
            if final_annotations:
                meta["annotations"] = final_annotations
            if include_reasoning_meta and (current_reasoning or final_calls):
                meta["reasoning_content"] = current_reasoning
            if meta:
                yield {"_meta": meta}
            if final_usage:
                yield {"_usage": final_usage}
        finally:
            if cancel_token is not None and callable(closer):
                cancel_token.detach_closer(closer)
            try:
                response.close()
            except Exception:
                pass

    # ── Files API / 多模态文件 / OCR ───────────────────────────────

    def upload_file(self, path: str, purpose: str = "user_data",
                    expires_after: dict = None,
                    session_id: str = None) -> str:
        """上传图片/文档到 Files API，返回 file_id。"""
        client = self._active_client()
        if client is None:
            raise RuntimeError("AI 客户端未配置，请在设置中填写 API Key")
        path = str(path)
        if not os.path.exists(path):
            raise FileNotFoundError(path)
        kwargs = {
            "file": None,
            "purpose": purpose,
        }
        if expires_after:
            kwargs["expires_after"] = expires_after
        if session_id:
            kwargs["extra_headers"] = self._request_headers(session_id)
        with open(path, "rb") as fh:
            kwargs["file"] = fh
            resp = client.files.create(**kwargs)
        file_id = _attr(resp, "id", "") or ""
        return str(file_id)

    def upload_image(self, path: str, detail: str = "auto",
                     session_id: str = None) -> dict:
        """上传图片并以 files API file_id 内容块返回，供对话引用。"""
        file_id = self.upload_file(path, purpose="user_data",
                                   session_id=session_id)
        block = {"type": "file", "file_id": file_id}
        if detail in ("low", "high", "original", "auto"):
            block["detail"] = detail
        return block

    def upload_document(self, path: str, rich_layout: bool = False,
                        session_id: str = None) -> dict:
        """上传文档用于文件解析，返回 Files API 引用内容块。"""
        purpose = ("rich_layout_recognition" if rich_layout
                   else "text_recognition")
        file_id = self.upload_file(path, purpose=purpose,
                                   session_id=session_id)
        return {"type": "file", "file_id": file_id}

    def list_files(self, purpose: str = None, limit: int = None,
                   order: str = None, after: str = None,
                   session_id: str = None) -> list:
        client = self._active_client()
        if client is None:
            raise RuntimeError("AI 客户端未配置，请在设置中填写 API Key")
        params = {}
        if purpose:
            params["purpose"] = purpose
        if limit is not None:
            params["limit"] = limit
        if order in ("asc", "desc"):
            params["order"] = order
        if after:
            params["after"] = after
        if session_id:
            params["extra_headers"] = self._request_headers(session_id)
        resp = client.files.list(**params)
        data = _attr(resp, "data", None)
        if data is None and isinstance(resp, list):
            data = resp
        return _to_plain(list(data or []))

    def retrieve_file(self, file_id: str, session_id: str = None) -> dict:
        client = self._active_client()
        if client is None:
            raise RuntimeError("AI 客户端未配置，请在设置中填写 API Key")
        kwargs = {}
        if session_id:
            kwargs["extra_headers"] = self._request_headers(session_id)
        resp = client.files.retrieve(file_id, **kwargs)
        return _to_plain(resp)

    def delete_file(self, file_id: str, session_id: str = None) -> dict:
        client = self._active_client()
        if client is None:
            raise RuntimeError("AI 客户端未配置，请在设置中填写 API Key")
        kwargs = {}
        if session_id:
            kwargs["extra_headers"] = self._request_headers(session_id)
        resp = client.files.delete(file_id, **kwargs)
        plain = _to_plain(resp)
        return plain if isinstance(plain, dict) else {"deleted": True}

    def _api_v1_url(self, path: str) -> str:
        base = normalize_base_url(self._base_url)
        if base.endswith("/beta"):
            base = base[:-5].rstrip("/")
        if not base.endswith("/v1"):
            base = base + "/v1"
        return base + path

    def ocr_file(self, path: str, purpose: str = "text_recognition",
                 session_id: str = None, timeout: float = None) -> dict:
        """调用 DeepSeek OCR API，返回逐页识别结果 JSON。"""
        if purpose not in ("text_recognition", "rich_layout_recognition"):
            purpose = "text_recognition"
        if not self._api_key:
            raise RuntimeError("AI 客户端未配置，请在设置中填写 API Key")
        path_obj = Path(path)
        if not path_obj.exists():
            raise FileNotFoundError(path)
        headers = self._request_headers(session_id)
        headers["Authorization"] = f"Bearer {self._api_key}"
        mime = mimetypes.guess_type(str(path_obj))[0] or "application/octet-stream"
        with open(path_obj, "rb") as fh:
            data = fh.read()
        files = [
            ("purpose", (None, purpose)),
            ("file", (path_obj.name, data, mime)),
        ]
        url = self._api_v1_url("/tools/ocr")
        resp = httpx.post(
            url, headers=headers, files=files,
            timeout=timeout if timeout is not None else max(self._timeout, 120.0))
        if resp.status_code != 200:
            try:
                detail = resp.json()
            except Exception:
                detail = resp.text[:300]
            raise RuntimeError(f"OCR failed ({resp.status_code}): {detail}")
        return resp.json()

    def ocr_text(self, path: str, purpose: str = "text_recognition",
                 session_id: str = None) -> str:
        data = self.ocr_file(path, purpose=purpose, session_id=session_id)
        pages = data.get("pages", []) if isinstance(data, dict) else []
        return "\n\n".join(str(p.get("text", "")) for p in pages
                           if isinstance(p, dict))

    def _tool_headers(self, session_id: str = None) -> dict:
        headers = self._request_headers(session_id)
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    @staticmethod
    def _tool_json(resp, name: str):
        if resp.status_code != 200:
            try:
                detail = resp.json()
            except Exception:
                detail = getattr(resp, "text", "")[:300]
            raise RuntimeError(f"{name} failed ({resp.status_code}): {detail}")
        return resp.json()

    def tts(self, text: str, voice_id: str = "stella", fmt: str = "wav",
            filter_markdown: bool = True, timeout: float = None) -> bytes:
        """DeepSeek 语音合成，返回 WAV（或 PCM 原始字节）。"""
        if not self._api_key:
            raise RuntimeError("AI 客户端未配置，请在设置中填写 API Key")
        if not text or not text.strip():
            raise ValueError("TTS 文本不能为空")
        payload = {
            "text": text,
            "voice_id": "tide" if voice_id == "tide" else "stella",
            "format": "pcm" if fmt == "pcm" else "wav",
            "filter_markdown": bool(filter_markdown),
        }
        resp = httpx.post(
            self._api_v1_url("/tools/tts"),
            headers={**self._tool_headers(), "Content-Type": "application/json"},
            json=payload,
            timeout=timeout if timeout is not None else self._timeout)
        if resp.status_code != 200:
            try:
                detail = resp.json()
            except Exception:
                detail = getattr(resp, "text", "")[:300]
            raise RuntimeError(f"TTS failed ({resp.status_code}): {detail}")
        return resp.content

    def tts_to_file(self, path: str, text: str, voice_id: str = "stella",
                    fmt: str = "wav", filter_markdown: bool = True,
                    timeout: float = None) -> str:
        data = self.tts(text, voice_id=voice_id, fmt=fmt,
                        filter_markdown=filter_markdown, timeout=timeout)
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return str(target)

    def asr_transcribe(self, path: str, timeout: float = None) -> dict:
        """DeepSeek 语音识别，支持 16-bit PCM WAV / Ogg Opus。"""
        if not self._api_key:
            raise RuntimeError("AI 客户端未配置，请在设置中填写 API Key")
        p = Path(path)
        if not p.exists():
            raise FileNotFoundError(path)
        mime = mimetypes.guess_type(str(p))[0] or "application/octet-stream"
        with open(p, "rb") as fh:
            data = fh.read()
        resp = httpx.post(
            self._api_v1_url("/tools/asr"),
            headers=self._tool_headers(),
            files=[("file", (p.name, data, mime))],
            timeout=timeout if timeout is not None else max(self._timeout, 120.0))
        return self._tool_json(resp, "ASR")

    def asr_text(self, path: str, timeout: float = None) -> str:
        data = self.asr_transcribe(path, timeout=timeout)
        return str(data.get("text", "")) if isinstance(data, dict) else ""

    def web_search(self, query: str, count: int = 10,
                   ori_question: str = None, localization: str = "",
                   need_content: bool = False,
                   timeout: float = None) -> list:
        """DeepSeek 网页搜索工具 API，返回结构化搜索结果列表。"""
        if not self._api_key:
            raise RuntimeError("AI 客户端未配置，请在设置中填写 API Key")
        payload = {
            "query": query,
            "count": max(1, min(50, int(count or 10))),
            "localization": localization or "",
            "need_content": bool(need_content),
        }
        if ori_question:
            payload["ori_question"] = ori_question
        resp = httpx.post(
            self._api_v1_url("/tools/search"),
            headers={**self._tool_headers(), "Content-Type": "application/json"},
            json=payload,
            timeout=timeout if timeout is not None else self._timeout)
        data = self._tool_json(resp, "Search")
        results = data.get("results", []) if isinstance(data, dict) else []
        return results if isinstance(results, list) else []

    def fetch_url(self, url: str, timeout: float = None) -> dict:
        """DeepSeek 网页抓取工具 API，返回 {title, content(Markdown)}。"""
        if not self._api_key:
            raise RuntimeError("AI 客户端未配置，请在设置中填写 API Key")
        resp = httpx.post(
            self._api_v1_url("/tools/fetch"),
            headers={**self._tool_headers(), "Content-Type": "application/json"},
            json={"url": url},
            timeout=timeout if timeout is not None else self._timeout)
        data = self._tool_json(resp, "Fetch")
        return data if isinstance(data, dict) else {"title": "", "content": ""}

    # ── DeepSeek Beta 能力（前缀续写 / FIM）────────────────────────

    def _beta_base_url(self) -> str:
        base = normalize_base_url(self._base_url)
        if base.endswith("/beta"):
            return base
        if base.endswith("/v1"):
            base = base[:-3].rstrip("/")
        return base + "/beta"

    def prefix_continue(self, messages: list, max_tokens: int = None,
                        stop=None, model: str = None, session_id: str = None):
        """DeepSeek 对话前缀续写（Beta）：最后一条须为 assistant 消息。"""
        if not messages or messages[-1].get("role") != "assistant":
            raise ValueError("prefix_continue 要求最后一条消息为 assistant 前缀")
        api_key = self._api_key
        if not api_key:
            raise RuntimeError("AI 客户端未配置，请在设置中填写 API Key")
        beta_client = create_openai_client(
            api_key, self._beta_base_url(), timeout=self._timeout,
            session_id=session_id or self._session_id,
            custom_headers=self._custom_headers)
        msgs = [dict(m) for m in messages]
        msgs[-1]["prefix"] = True
        kwargs = dict(
            model=model or self._model,
            messages=msgs,
            max_tokens=max_tokens or self._max_tokens,
            extra_headers=self._request_headers(session_id),
        )
        if stop is not None:
            kwargs["stop"] = stop
        if self._is_deepseek:
            extra_body = {}
            if "no_thinking" not in self._quirks and "thinking" not in msgs[-1]:
                extra_body["thinking"] = {
                    "type": "enabled" if self._thinking_enabled else "disabled"}
            if self._thinking_enabled and "no_reasoning_effort" not in self._quirks:
                kwargs["reasoning_effort"] = map_deepseek_effort(
                    self._reasoning_effort, True)
            if extra_body:
                kwargs["extra_body"] = extra_body
            if self._deepseek_safety == "high":
                kwargs["safety_check"] = {"level": "high"}
        response = self._call_with_retry_fn(beta_client.chat.completions.create, **kwargs)
        return self._parse_chat_response(response)

    def fim_complete(self, prompt: str, suffix: str = "",
                     max_tokens: int = 1024, model: str = None,
                     session_id: str = None, stream: bool = False):
        """DeepSeek FIM 补全（Beta），需要模型支持 fill-in-the-middle。"""
        client = self._active_client()
        if client is None:
            raise RuntimeError("AI 客户端未配置，请在设置中填写 API Key")
        beta_base = self._beta_base_url()
        api_key = self._api_key
        if not api_key:
            raise RuntimeError("AI 客户端未配置，请在设置中填写 API Key")
        beta_client = create_openai_client(
            api_key, beta_base, timeout=self._timeout,
            session_id=session_id or self._session_id,
            custom_headers=self._custom_headers)
        kwargs = dict(
            model=model or self._model,
            prompt=prompt,
            max_tokens=max_tokens,
            stream=stream,
            extra_headers=self._request_headers(session_id),
        )
        if suffix:
            kwargs["suffix"] = suffix
        response = self._call_with_retry_fn(beta_client.completions.create, **kwargs)
        if stream:
            def _gen():
                try:
                    for chunk in response:
                        choices = _attr(chunk, "choices", None) or []
                        if choices:
                            text = _attr(choices[0], "text", None)
                            if text:
                                yield text
                finally:
                    try:
                        response.close()
                    except Exception:
                        pass
            return _gen()
        choices = _attr(response, "choices", None) or []
        if not choices:
            return ""
        return _attr(choices[0], "text", "") or ""

    # ── 模型列表 ────────────────────────────────────────────────────

    @staticmethod
    def _parse_models(data) -> List[str]:
        items = None
        if isinstance(data, list):
            items = data
        elif isinstance(data, dict):
            items = data.get("data")
            if not isinstance(items, list):
                items = data.get("models")
        if not isinstance(items, list):
            return []
        result: List[str] = []
        seen = set()
        for item in items:
            mid = None
            if isinstance(item, str):
                mid = item
            elif isinstance(item, dict):
                mid = item.get("id") or item.get("name") or item.get("model")
            if isinstance(mid, str) and mid and mid not in seen:
                seen.add(mid)
                result.append(mid)
        return result

    def fetch_models(self, base_url: str, api_key: str = None,
                     session_id: str = None) -> List[str]:
        base = normalize_base_url(base_url)
        url_candidates = [base + "/models"]
        alt = alternate_base_url(base)
        if alt:
            url_candidates.append(alt + "/models")
        headers = request_headers(base, session_id, self._custom_headers)
        if api_key and api_key not in ("ollama", "lm-studio"):
            headers["Authorization"] = f"Bearer {api_key}"
        try:
            with httpx.Client(timeout=10.0) as client:
                for idx, url in enumerate(url_candidates):
                    resp = client.get(url, headers=headers)
                    if resp.status_code == 200:
                        return self._parse_models(resp.json())
                    if resp.status_code not in (404, 405) or idx == len(url_candidates) - 1:
                        break
        except Exception as e:
            logger.error(f"Failed to fetch models: {e}")
        return []


ai_client = AIClient()
