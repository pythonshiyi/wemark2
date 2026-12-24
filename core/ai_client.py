import os
import threading
import time
import uuid
from dataclasses import dataclass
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
    "unknown field", "additional properties",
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


def _attr(obj: Any, key: str, default: Any = None) -> Any:
    """同时兼容对象属性与 dict 字段（不同 SDK/网关返回形式不一致）。"""
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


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
    return UsageInfo(prompt_tokens=prompt, completion_tokens=completion,
                     total_tokens=total)


@dataclass
class UsageInfo:
    """Token 用量信息。"""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


@dataclass
class ChatResponse:
    """非流式聊天响应，包含主内容、思考过程和用量。"""
    content: str
    reasoning_content: str = ""
    usage: Optional[UsageInfo] = None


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
        self._model = (cfg.get("model", "") or "deepseek-v4-flash").strip()
        self._temperature = cfg.get("temperature", 1.3)
        self._top_p = cfg.get("top_p", 1.0)
        self._reasoning_effort = cfg.get("reasoning_effort", "high")
        self._thinking_enabled = cfg.get("thinking_enabled", True)
        self._max_tokens = cfg.get("max_tokens", 4096)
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
                 "reasoning_effort")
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
    ) -> Union[ChatResponse, Generator]:
        if self._active_client() is None:
            raise RuntimeError("AI 客户端未配置，请在设置中填写 API Key")

        temp = temperature if temperature is not None else self._temperature
        effort = reasoning_effort if reasoning_effort is not None else self._reasoning_effort
        think = thinking_enabled if thinking_enabled is not None else self._thinking_enabled
        mt = max_tokens if max_tokens is not None else self._max_tokens

        api_mode = self._api_mode
        prefer_chat = self._auto_prefer_chat

        if api_mode == "chat_completions" or (api_mode == "auto" and prefer_chat):
            return self._chat_completions(messages, stream, temp, think, mt, session_id)

        try:
            return self._chat_responses(
                messages, stream, temp, effort, think, mt, session_id)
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
                    messages, stream, temp, think, mt, session_id)
            raise

    # ── Responses API ──────────────────────────────────────────────

    def _chat_responses(self, messages, stream, temp, effort, think, mt,
                        session_id=None):
        kwargs = dict(
            model=self._model,
            input=messages,
            stream=stream,
            extra_headers=self._request_headers(session_id),
        )
        if "no_temperature" not in self._quirks:
            kwargs["temperature"] = temp
        if "no_top_p" not in self._quirks:
            kwargs["top_p"] = self._top_p
        if "no_max_output_tokens" not in self._quirks:
            kwargs["max_output_tokens"] = mt
        if "no_reasoning" not in self._quirks:
            kwargs["reasoning"] = {"effort": effort if think else "none"}
        response = self._call_adaptive("responses", kwargs, session_id)
        if stream:
            return self._stream_response(response)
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
        return ChatResponse(
            content=content or "",
            reasoning_content=reasoning,
            usage=_parse_usage(_attr(response, "usage", None)),
        )

    def _stream_response(self, response) -> Generator[dict, None, None]:
        final_usage = None
        try:
            for event in response:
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
                elif event_type == "response.failed":
                    resp = getattr(event, "response", None)
                    error = getattr(resp, "error", None) if resp is not None else None
                    if error is not None:
                        raise RuntimeError(f"API error: {error}")
                elif event_type == "error":
                    error = getattr(event, "error", None) or getattr(event, "message", None)
                    if error is not None:
                        raise RuntimeError(f"API error: {error}")
            if final_usage:
                yield {"_usage": final_usage}
        finally:
            try:
                response.close()
            except Exception:
                pass

    # ── Chat Completions API（兼容任意 OpenAI 兼容端点）─────────────

    def _chat_completions(self, messages, stream, temp, think, mt,
                          session_id=None):
        kwargs = dict(
            model=self._model,
            messages=messages,
            stream=stream,
            extra_headers=self._request_headers(session_id),
        )
        if "no_temperature" not in self._quirks:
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
        response = self._call_adaptive("chat", kwargs, session_id)
        if stream:
            return self._stream_chat_response(response)
        return self._parse_chat_response(response)

    @staticmethod
    def _parse_chat_response(response) -> ChatResponse:
        content = ""
        reasoning = ""
        choices = getattr(response, "choices", None) or []
        if choices:
            msg = getattr(choices[0], "message", None)
            if msg is not None:
                content = _content_to_text(_attr(msg, "content", None))
                reasoning = _reasoning_to_text(msg)
        return ChatResponse(
            content=content,
            reasoning_content=reasoning,
            usage=_parse_usage(_attr(response, "usage", None)),
        )

    def _stream_chat_response(self, response) -> Generator[dict, None, None]:
        final_usage = None
        try:
            for chunk in response:
                err = _attr(chunk, "error", None)
                if err:
                    raise RuntimeError(f"API error: {err}")
                u = _attr(chunk, "usage", None)
                if u is not None:
                    final_usage = _parse_usage(u)
                choices = _attr(chunk, "choices", None) or []
                if not choices:
                    continue
                delta = _attr(choices[0], "delta", None)
                if delta is None:
                    continue
                rc = _reasoning_to_text(delta)
                if rc:
                    yield {"delta_reasoning": rc}
                dc = _content_to_text(_attr(delta, "content", None))
                if dc:
                    yield {"delta_content": dc}
            if final_usage:
                yield {"_usage": final_usage}
        finally:
            try:
                response.close()
            except Exception:
                pass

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
