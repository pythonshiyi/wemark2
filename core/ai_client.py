import os
import threading
import time
from dataclasses import dataclass
from typing import Generator, List, Dict, Optional, Union

import httpx
from openai import OpenAI

from core.config import config_manager
from core.logger import get_logger

logger = get_logger("ai_client")

# 可重试的 HTTP 状态码
RETRYABLE_STATUS = {429, 500, 502, 503, 504}
MAX_RETRIES = 3
BASE_DELAY = 1.0

# 自动模式下，Responses API 不可用时回退到 Chat Completions 的状态码
FALLBACK_STATUS = {400, 404, 405, 422, 501}
_FALLBACK_HINTS = (
    "responses", "max_output_tokens", "reasoning", "not found",
    "unsupported", "not supported", "unknown parameter",
    "unrecognized", "extra inputs", "invalid endpoint", "no route",
)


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
    def __init__(self):
        self._lock = threading.Lock()
        self._client: Optional[OpenAI] = None
        self._api_mode = "auto"
        self._auto_prefer_chat = False
        self._init_client()

    def _init_client(self):
        cfg = config_manager.get("ai")
        if cfg is None:
            cfg = {}
        api_key = (cfg.get("api_key", "") or os.environ.get("OPENAI_API_KEY", "")).strip()
        base_url = (cfg.get("base_url", "") or "https://api.deepseek.com").strip()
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

        if api_key:
            try:
                self._client = OpenAI(api_key=api_key, base_url=base_url, timeout=60.0)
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
        self._init_client()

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
                    delay = BASE_DELAY * (2 ** attempt)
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

    # ── 对外聊天入口 ────────────────────────────────────────────────

    def chat(
        self,
        messages: List[Dict[str, str]],
        stream: bool = False,
        temperature: float = None,
        reasoning_effort: str = None,
        thinking_enabled: bool = None,
        max_tokens: int = None,
    ) -> Union[ChatResponse, Generator]:
        with self._lock:
            client = self._client
            api_mode = self._api_mode
            prefer_chat = self._auto_prefer_chat
        if not client:
            raise RuntimeError("AI 客户端未配置，请在设置中填写 API Key")

        temp = temperature if temperature is not None else self._temperature
        effort = reasoning_effort if reasoning_effort is not None else self._reasoning_effort
        think = thinking_enabled if thinking_enabled is not None else self._thinking_enabled
        mt = max_tokens if max_tokens is not None else self._max_tokens

        if api_mode == "chat_completions" or (api_mode == "auto" and prefer_chat):
            return self._chat_completions(client, messages, stream, temp, think, mt)

        try:
            return self._chat_responses(client, messages, stream, temp, effort, think, mt)
        except Exception as e:
            status = self._extract_status(e)
            if api_mode == "auto" and self._should_fallback_to_chat(e, status):
                logger.warning(
                    "Responses API unavailable (status=%s), fallback to Chat Completions: %s",
                    status, e,
                )
                with self._lock:
                    self._auto_prefer_chat = True
                return self._chat_completions(client, messages, stream, temp, think, mt)
            raise

    # ── Responses API ──────────────────────────────────────────────

    def _chat_responses(self, client, messages, stream, temp, effort, think, mt):
        kwargs = dict(
            model=self._model,
            input=messages,
            stream=stream,
            temperature=temp,
            top_p=self._top_p,
            max_output_tokens=mt,
        )
        kwargs["reasoning"] = {"effort": effort if think else "none"}
        response = self._call_with_retry_fn(client.responses.create, **kwargs)
        if stream:
            return self._stream_response(response)
        return self._parse_response(response)

    def _parse_response(self, response) -> ChatResponse:
        content = getattr(response, "output_text", "") or ""
        reasoning = ""
        for item in getattr(response, "output", None) or []:
            if getattr(item, "type", None) != "reasoning":
                continue
            for part in getattr(item, "summary", None) or []:
                text = getattr(part, "text", None)
                if text:
                    reasoning += text
            for part in getattr(item, "content", None) or []:
                text = getattr(part, "text", None)
                if text:
                    reasoning += text
        usage = None
        if getattr(response, "usage", None):
            usage = UsageInfo(
                prompt_tokens=getattr(response.usage, "input_tokens", 0) or 0,
                completion_tokens=getattr(response.usage, "output_tokens", 0) or 0,
                total_tokens=getattr(response.usage, "total_tokens", 0) or 0,
            )
        return ChatResponse(
            content=content,
            reasoning_content=reasoning,
            usage=usage,
        )

    def _stream_response(self, response) -> Generator[dict, None, None]:
        final_usage = None
        try:
            for event in response:
                event_type = getattr(event, "type", "")
                if event_type == "response.output_text.delta":
                    delta = getattr(event, "delta", "") or ""
                    if delta:
                        yield {"delta_content": delta}
                elif event_type == "response.reasoning_text.delta":
                    delta = getattr(event, "delta", "") or ""
                    if delta:
                        yield {"delta_reasoning": delta}
                elif event_type in ("response.completed", "response.incomplete"):
                    resp = getattr(event, "response", None)
                    if resp is not None and getattr(resp, "usage", None):
                        u = resp.usage
                        final_usage = UsageInfo(
                            prompt_tokens=getattr(u, "input_tokens", 0) or 0,
                            completion_tokens=getattr(u, "output_tokens", 0) or 0,
                            total_tokens=getattr(u, "total_tokens", 0) or 0,
                        )
                elif event_type == "response.failed":
                    resp = getattr(event, "response", None)
                    error = getattr(resp, "error", None) if resp is not None else None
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

    def _chat_completions(self, client, messages, stream, temp, think, mt):
        kwargs = dict(
            model=self._model,
            messages=messages,
            stream=stream,
            temperature=temp,
            top_p=self._top_p,
            max_tokens=mt,
        )
        response = self._call_with_retry_fn(client.chat.completions.create, **kwargs)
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
                raw = getattr(msg, "content", None)
                if isinstance(raw, str):
                    content = raw
                elif isinstance(raw, list):
                    content = "".join(
                        str(getattr(part, "text", "") or "")
                        for part in raw
                        if getattr(part, "text", None)
                    )
                reasoning = (
                    getattr(msg, "reasoning_content", None)
                    or getattr(msg, "reasoning", None)
                    or ""
                )
        usage = None
        u = getattr(response, "usage", None)
        if u is not None:
            usage = UsageInfo(
                prompt_tokens=getattr(u, "prompt_tokens", 0) or 0,
                completion_tokens=getattr(u, "completion_tokens", 0) or 0,
                total_tokens=getattr(u, "total_tokens", 0) or 0,
            )
        return ChatResponse(content=content, reasoning_content=reasoning, usage=usage)

    def _stream_chat_response(self, response) -> Generator[dict, None, None]:
        final_usage = None
        try:
            for chunk in response:
                u = getattr(chunk, "usage", None)
                if u is not None:
                    final_usage = UsageInfo(
                        prompt_tokens=getattr(u, "prompt_tokens", 0) or 0,
                        completion_tokens=getattr(u, "completion_tokens", 0) or 0,
                        total_tokens=getattr(u, "total_tokens", 0) or 0,
                    )
                choices = getattr(chunk, "choices", None) or []
                if not choices:
                    continue
                delta = getattr(choices[0], "delta", None)
                if delta is None:
                    continue
                rc = getattr(delta, "reasoning_content", None) or getattr(delta, "reasoning", None)
                if rc:
                    yield {"delta_reasoning": rc}
                dc = getattr(delta, "content", None)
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
        if not isinstance(data, dict):
            return []
        items = data.get("data")
        if not isinstance(items, list):
            items = data.get("models")
        if not isinstance(items, list):
            return []
        result = []
        for item in items:
            if isinstance(item, str):
                result.append(item)
            elif isinstance(item, dict):
                mid = item.get("id") or item.get("name") or item.get("model")
                if isinstance(mid, str) and mid:
                    result.append(mid)
        return result

    def fetch_models(self, base_url: str, api_key: str = None) -> List[str]:
        base = base_url.rstrip("/")
        urls = [base + "/models"]
        if not base.endswith("/v1"):
            urls.append(base + "/v1/models")
        headers = {}
        if api_key and api_key not in ("ollama", "lm-studio"):
            headers["Authorization"] = f"Bearer {api_key}"
        try:
            with httpx.Client(timeout=5.0) as client:
                for idx, url in enumerate(urls):
                    resp = client.get(url, headers=headers)
                    if resp.status_code == 200:
                        models = self._parse_models(resp.json())
                        if models:
                            return models
                        return []
                    if resp.status_code not in (404, 405) or idx == len(urls) - 1:
                        break
        except Exception as e:
            logger.error(f"Failed to fetch models: {e}")
        return []


ai_client = AIClient()
