from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch, PropertyMock

import pytest

from core.ai_client import (
    AIClient, UsageInfo, ChatResponse, RETRYABLE_STATUS,
    normalize_base_url, alternate_base_url, request_headers,
    is_deepseek_base_url, map_deepseek_effort, _parse_usage,
    _convert_messages_for_responses,
    StreamCancelToken, StreamCancelled, classify_ai_error, format_ai_error,
)


class TestUsageInfo:
    def test_defaults_to_zero(self):
        u = UsageInfo()
        assert u.prompt_tokens == 0
        assert u.completion_tokens == 0
        assert u.total_tokens == 0

    def test_can_set_values(self):
        u = UsageInfo(prompt_tokens=10, completion_tokens=20, total_tokens=30)
        assert u.prompt_tokens == 10
        assert u.completion_tokens == 20
        assert u.total_tokens == 30


class TestChatResponse:
    def test_defaults(self):
        r = ChatResponse(content="Hello")
        assert r.content == "Hello"
        assert r.reasoning_content == ""
        assert r.usage is None

    def test_with_reasoning(self):
        r = ChatResponse(content="Answer", reasoning_content="Thinking...")
        assert r.reasoning_content == "Thinking..."

    def test_with_usage(self):
        usage = UsageInfo(prompt_tokens=5, completion_tokens=10, total_tokens=15)
        r = ChatResponse(content="Hi", usage=usage)
        assert r.usage.total_tokens == 15


class TestAIClientInitialization:
    def test_available_false_when_no_api_key(self, monkeypatch):
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        with patch("core.ai_client.config_manager") as mock_cfg:
            mock_cfg.get.return_value = {"api_key": ""}
            client = AIClient()
            assert client.available is False


class TestFetchModels:
    def test_fetch_models_returns_list(self, monkeypatch):
        client = AIClient()
        with patch("httpx.Client") as mock_client:
            mock_instance = MagicMock()
            mock_instance.get.return_value.status_code = 200
            mock_instance.get.return_value.json.return_value = {
                "data": [{"id": "model-1"}, {"id": "model-2"}]
            }
            mock_client.return_value.__enter__.return_value = mock_instance
            models = client.fetch_models("https://api.example.com")
            assert models == ["model-1", "model-2"]

    def test_fetch_models_empty_on_error(self, monkeypatch):
        client = AIClient()
        with patch("httpx.Client") as mock_client:
            mock_instance = MagicMock()
            mock_instance.get.side_effect = Exception("Connection error")
            mock_client.return_value.__enter__.return_value = mock_instance
            models = client.fetch_models("https://api.example.com")
            assert models == []

    def test_fetch_models_empty_on_non_200(self, monkeypatch):
        client = AIClient()
        with patch("httpx.Client") as mock_client:
            mock_instance = MagicMock()
            mock_instance.get.return_value.status_code = 401
            mock_client.return_value.__enter__.return_value = mock_instance
            models = client.fetch_models("https://api.example.com")
            assert models == []

    def test_fetch_models_with_api_key(self, monkeypatch):
        client = AIClient()
        with patch("httpx.Client") as mock_client:
            mock_instance = MagicMock()
            mock_instance.get.return_value.status_code = 200
            mock_instance.get.return_value.json.return_value = {"data": [{"id": "m1"}]}
            mock_client.return_value.__enter__.return_value = mock_instance
            models = client.fetch_models("https://api.example.com", "my-key")
            assert models == ["m1"]
            call_kwargs = mock_instance.get.call_args[1]
            assert "Authorization" in call_kwargs.get("headers", {})

    def test_fetch_models_without_auth_for_ollama(self, monkeypatch):
        client = AIClient()
        with patch("httpx.Client") as mock_client:
            mock_instance = MagicMock()
            mock_instance.get.return_value.status_code = 200
            mock_instance.get.return_value.json.return_value = {"data": [{"id": "m1"}]}
            mock_client.return_value.__enter__.return_value = mock_instance
            models = client.fetch_models("http://localhost:11434", "ollama")
            assert models == ["m1"]

    def test_fetch_models_no_data_key(self, monkeypatch):
        client = AIClient()
        with patch("httpx.Client") as mock_client:
            mock_instance = MagicMock()
            mock_instance.get.return_value.status_code = 200
            mock_instance.get.return_value.json.return_value = {"models": []}
            mock_client.return_value.__enter__.return_value = mock_instance
            models = client.fetch_models("https://api.example.com")
            assert models == []


class TestRetryConstants:
    def test_retryable_status_codes(self):
        assert 429 in RETRYABLE_STATUS
        assert 500 in RETRYABLE_STATUS
        assert 502 in RETRYABLE_STATUS
        assert 503 in RETRYABLE_STATUS
        assert 504 in RETRYABLE_STATUS
        assert 404 not in RETRYABLE_STATUS
        assert 401 not in RETRYABLE_STATUS


class TestModelProperty:
    def test_model_property(self):
        client = AIClient()
        model = client.model
        assert isinstance(model, str)
        assert len(model) > 0

    def test_reasoning_effort_property(self):
        client = AIClient()
        effort = client.reasoning_effort
        assert isinstance(effort, str) and len(effort) > 0

    def test_thinking_enabled_property(self):
        client = AIClient()
        assert isinstance(client.thinking_enabled, bool)


class TestChatRaisesWithoutClient:
    def test_chat_raises_when_not_configured(self, monkeypatch):
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        # Override config to have no API key
        with patch("core.ai_client.config_manager") as mock_cfg:
            mock_cfg.get.return_value = {}
            client = AIClient()
            client._client = None
            with pytest.raises(RuntimeError, match="AI 客户端未配置"):
                client.chat(messages=[{"role": "user", "content": "hi"}])


class _FakeAPIError(Exception):
    def __init__(self, message, status_code=None):
        super().__init__(message)
        self.status_code = status_code


class _FakeStream:
    def __init__(self, chunks):
        self._chunks = list(chunks)
        self.closed = False

    def __iter__(self):
        return iter(self._chunks)

    def close(self):
        self.closed = True


def _chat_response(content="Hi", reasoning="", prompt=3, completion=4):
    msg = SimpleNamespace(content=content, reasoning_content=reasoning)
    return SimpleNamespace(
        choices=[SimpleNamespace(message=msg)],
        usage=SimpleNamespace(prompt_tokens=prompt, completion_tokens=completion,
                              total_tokens=prompt + completion),
    )


def _responses_response(text="Hi", reasoning="", prompt=3, completion=4):
    output = []
    if reasoning:
        output.append(SimpleNamespace(
            type="reasoning",
            summary=[SimpleNamespace(text=reasoning)],
            content=[],
        ))
    output.append(SimpleNamespace(
        type="message",
        content=[{"type": "output_text", "text": text}],
    ))
    return SimpleNamespace(
        output_text=text,
        output=output,
        usage=SimpleNamespace(input_tokens=prompt, output_tokens=completion,
                              total_tokens=prompt + completion),
    )


class TestChatCompletionsProtocol:
    def _client(self, mode="chat_completions"):
        c = AIClient()
        c._client = MagicMock()
        c._api_mode = mode
        c._auto_prefer_chat = False
        return c

    def test_non_stream_parses_content_reasoning_and_usage(self):
        c = self._client()
        c._client.chat.completions.create.return_value = _chat_response(
            "Hello", "deep thought", 5, 7)
        resp = c.chat([{"role": "user", "content": "hi"}])
        assert isinstance(resp, ChatResponse)
        assert resp.content == "Hello"
        assert resp.reasoning_content == "deep thought"
        assert resp.usage.prompt_tokens == 5 and resp.usage.completion_tokens == 7
        kwargs = c._client.chat.completions.create.call_args.kwargs
        assert kwargs["messages"] == [{"role": "user", "content": "hi"}]
        assert kwargs["stream"] is False
        assert kwargs["max_tokens"] == c._max_tokens

    def test_stream_yields_reasoning_content_and_usage(self):
        c = self._client()
        chunks = [
            SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(
                reasoning_content="思考", content=None))]),
            SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(
                reasoning_content=None, content="答"))]),
            SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(
                reasoning_content=None, content="案"))],
                usage=SimpleNamespace(prompt_tokens=2, completion_tokens=3,
                                      total_tokens=5)),
        ]
        stream = _FakeStream(chunks)
        c._client.chat.completions.create.return_value = stream
        items = list(c.chat([{"role": "user", "content": "hi"}], stream=True))
        assert {"delta_reasoning": "思考"} in items
        assert {"delta_content": "答"} in items
        assert {"delta_content": "案"} in items
        usage = [i["_usage"] for i in items if "_usage" in i]
        assert usage and usage[0].total_tokens == 5
        assert stream.closed is True

    def test_auto_falls_back_to_chat_completions_on_404(self):
        c = self._client(mode="auto")
        c._client.responses.create.side_effect = _FakeAPIError("Not Found", 404)
        c._client.chat.completions.create.return_value = _chat_response("fallback")
        resp = c.chat([{"role": "user", "content": "hi"}])
        assert resp.content == "fallback"
        assert c._auto_prefer_chat is True
        # 第二次调用直接走 chat completions，不再尝试 responses
        c._client.responses.create.side_effect = None
        c._client.responses.create.reset_mock()
        c.chat([{"role": "user", "content": "again"}])
        assert c._client.responses.create.call_count == 0

    def test_auto_does_not_fallback_on_auth_error(self):
        c = self._client(mode="auto")
        c._client.responses.create.side_effect = _FakeAPIError("Unauthorized", 401)
        with pytest.raises(_FakeAPIError):
            c.chat([{"role": "user", "content": "hi"}])
        assert c._client.chat.completions.create.call_count == 0
        assert c._auto_prefer_chat is False

    def test_fixed_responses_mode_raises_without_fallback(self):
        c = self._client(mode="responses")
        c._client.responses.create.side_effect = _FakeAPIError("Not Found", 404)
        with pytest.raises(_FakeAPIError):
            c.chat([{"role": "user", "content": "hi"}])
        assert c._client.chat.completions.create.call_count == 0


class TestRetryAndModelsFallback:
    def test_retries_transient_connection_errors(self, monkeypatch):
        monkeypatch.setattr("core.ai_client.time.sleep", lambda _s: None)
        c = AIClient()
        calls = {"n": 0}

        def fn(**kwargs):
            calls["n"] += 1
            if calls["n"] < 3:
                raise ConnectionError("temporary network failure")
            return "ok"

        assert c._call_with_retry_fn(fn, x=1) == "ok"
        assert calls["n"] == 3

    def test_fetch_models_falls_back_to_v1_path(self):
        c = AIClient()
        r404 = MagicMock(status_code=404)
        r200 = MagicMock(status_code=200)
        r200.json.return_value = {"data": [{"id": "m1"}]}
        with patch("httpx.Client") as mock_client:
            inst = MagicMock()
            inst.get.side_effect = [r404, r200]
            mock_client.return_value.__enter__.return_value = inst
            models = c.fetch_models("https://api.example.com")
            assert models == ["m1"]
            urls = [call.args[0] for call in inst.get.call_args_list]
            assert urls == ["https://api.example.com/models",
                            "https://api.example.com/v1/models"]

    def test_fetch_models_parses_name_field(self):
        c = AIClient()
        r200 = MagicMock(status_code=200)
        r200.json.return_value = {"models": [{"name": "qwen-plus"}, "local-llm"]}
        with patch("httpx.Client") as mock_client:
            inst = MagicMock()
            inst.get.return_value = r200
            mock_client.return_value.__enter__.return_value = inst
            assert c.fetch_models("http://localhost:11434") == ["qwen-plus", "local-llm"]


class TestOpenCodeGatewayCompatibility:
    def test_opencode_client_sets_session_and_user_agent_defaults(self):
        with patch("core.ai_client.OpenAI") as mock_openai:
            AIClient({"api_key": "sk-test",
                      "base_url": "https://opencode.ai/zen/go/v1/"})
            headers = mock_openai.call_args.kwargs["default_headers"]
            assert headers.get("x-opencode-session")
            assert "WeMark" in headers.get("User-Agent", "")

    def test_non_opencode_client_omits_session_header(self):
        with patch("core.ai_client.OpenAI") as mock_openai:
            AIClient({"api_key": "sk-test",
                      "base_url": "https://api.deepseek.com"})
            headers = mock_openai.call_args.kwargs["default_headers"]
            assert "x-opencode-session" not in headers
            assert "WeMark" in headers.get("User-Agent", "")

    def test_opencode_chat_uses_conversation_session_id(self):
        c = AIClient({
            "api_key": "sk-test",
            "base_url": "https://opencode.ai/zen/go/v1/",
            "api_mode": "chat_completions",
        })
        c._client = MagicMock()
        c._client.chat.completions.create.return_value = _chat_response("ok")
        c.chat([{"role": "user", "content": "hi"}], session_id="conv_abc")
        kwargs = c._client.chat.completions.create.call_args.kwargs
        assert kwargs["extra_headers"]["x-opencode-session"] == "conv_abc"
        assert "WeMark" in kwargs["extra_headers"]["User-Agent"]

    def test_opencode_responses_uses_session_header_and_auto_fallback(self):
        c = AIClient({
            "api_key": "sk-test",
            "base_url": "https://opencode.ai/zen/go/v1/",
            "api_mode": "auto",
        })
        c._client = MagicMock()
        c._client.responses.create.side_effect = _FakeAPIError(
            "400 - responses endpoint unsupported", 400)
        c._client.chat.completions.create.return_value = _chat_response("fallback")
        resp = c.chat([{"role": "user", "content": "hi"}], session_id="conv_1")
        assert resp.content == "fallback"
        first_kwargs = c._client.responses.create.call_args.kwargs
        assert first_kwargs["extra_headers"]["x-opencode-session"] == "conv_1"
        second_kwargs = c._client.chat.completions.create.call_args.kwargs
        assert second_kwargs["extra_headers"]["x-opencode-session"] == "conv_1"

    def test_fetch_models_sends_opencode_headers(self):
        c = AIClient({"api_key": "sk-test",
                      "base_url": "https://opencode.ai/zen/go/v1/"})
        r200 = MagicMock(status_code=200)
        r200.json.return_value = {"data": [{"id": "m1"}]}
        with patch("httpx.Client") as mock_client:
            inst = MagicMock()
            inst.get.return_value = r200
            mock_client.return_value.__enter__.return_value = inst
            assert c.fetch_models("https://opencode.ai/zen/go/v1/", "sk-test") == ["m1"]
            headers = inst.get.call_args.kwargs["headers"]
            assert "WeMark" in headers["User-Agent"]
            assert headers.get("x-opencode-session")
            assert headers["Authorization"] == "Bearer sk-test"


class TestOpenAICompatibleAdaptation:
    def _client(self, base_url="https://api.example.com/v1", mode="chat_completions"):
        return AIClient({"api_key": "sk-test", "base_url": base_url,
                         "api_mode": mode})

    def test_normalize_and_alternate_base_url(self):
        assert normalize_base_url("https://api.example.com/v1/chat/completions/") == \
            "https://api.example.com/v1"
        assert normalize_base_url("https://api.example.com/v1/responses") == \
            "https://api.example.com/v1"
        assert alternate_base_url("https://api.example.com") == \
            "https://api.example.com/v1"
        assert alternate_base_url("https://api.example.com/v1") is None
        assert alternate_base_url("http://localhost:8000/api") == \
            "http://localhost:8000/api/v1"

    def test_openrouter_and_custom_headers(self):
        headers = request_headers("https://openrouter.ai/api/v1", "sess",
                                  {"X-Custom": "value"})
        assert headers["X-Title"] == "WeMark"
        assert headers["HTTP-Referer"].startswith("https://github.com/")
        assert headers["X-Custom"] == "value"

    def test_chat_adapts_temperature_and_top_p(self):
        c = self._client()
        c._client = MagicMock()
        c._client.chat.completions.create.side_effect = [
            _FakeAPIError("Unsupported parameter: temperature", 400),
            _FakeAPIError("Unsupported parameter: top_p", 400),
            _chat_response("adapted"),
        ]
        resp = c.chat([{"role": "user", "content": "hi"}])
        assert resp.content == "adapted"
        final_kwargs = c._client.chat.completions.create.call_args_list[-1].kwargs
        assert "temperature" not in final_kwargs
        assert "top_p" not in final_kwargs
        assert c._quirks >= {"no_temperature", "no_top_p"}

    def test_chat_adapts_max_tokens_to_max_completion_tokens(self):
        c = self._client()
        c._client = MagicMock()
        c._client.chat.completions.create.side_effect = [
            _FakeAPIError("Unsupported parameter: 'max_tokens' is not supported "
                          "with this model. Use 'max_completion_tokens' instead.", 400),
            _chat_response("first"),
            _chat_response("second"),
        ]
        resp = c.chat([{"role": "user", "content": "hi"}])
        assert resp.content == "first"
        second_kwargs = c._client.chat.completions.create.call_args_list[1].kwargs
        assert "max_tokens" not in second_kwargs
        assert second_kwargs["max_completion_tokens"] == c._max_tokens
        resp2 = c.chat([{"role": "user", "content": "hi again"}])
        assert resp2.content == "second"
        third_kwargs = c._client.chat.completions.create.call_args_list[2].kwargs
        assert "max_tokens" not in third_kwargs
        assert third_kwargs["max_completion_tokens"] == c._max_tokens

    def test_chat_adapts_stream_options(self):
        c = self._client()
        c._client = MagicMock()
        stream = _FakeStream([
            SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(
                content="ok", reasoning_content=None))]),
        ])
        c._client.chat.completions.create.side_effect = [
            _FakeAPIError("stream_options is not supported", 400),
            stream,
        ]
        items = list(c.chat([{"role": "user", "content": "hi"}], stream=True))
        assert {"delta_content": "ok"} in items
        first_kwargs = c._client.chat.completions.create.call_args_list[0].kwargs
        second_kwargs = c._client.chat.completions.create.call_args_list[1].kwargs
        assert first_kwargs["stream_options"] == {"include_usage": True}
        assert "stream_options" not in second_kwargs
        assert "no_stream_options" in c._quirks

    def test_responses_adapts_unsupported_reasoning(self):
        c = self._client(base_url="https://api.openai.com/v1", mode="responses")
        c._client = MagicMock()
        c._client.responses.create.side_effect = [
            _FakeAPIError("Unsupported parameter: reasoning", 400),
            _responses_response("ok", "think"),
        ]
        resp = c.chat([{"role": "user", "content": "hi"}])
        assert resp.content == "ok" and resp.reasoning_content == "think"
        first_kwargs = c._client.responses.create.call_args_list[0].kwargs
        second_kwargs = c._client.responses.create.call_args_list[1].kwargs
        assert "reasoning" in first_kwargs and "reasoning" not in second_kwargs
        assert "no_reasoning" in c._quirks

    def test_base_url_without_v1_retries_with_v1(self):
        primary = MagicMock()
        alt = MagicMock()
        primary.chat.completions.create.side_effect = _FakeAPIError("Not Found", 404)
        alt.chat.completions.create.return_value = _chat_response("alt works")
        with patch("core.ai_client.create_openai_client",
                   side_effect=[primary, alt]) as mock_create:
            c = AIClient({"api_key": "sk-test",
                          "base_url": "https://api.example.com",
                          "api_mode": "chat_completions"})
            resp = c.chat([{"role": "user", "content": "hi"}])
            assert resp.content == "alt works"
            assert c._use_alt_base is True
            assert mock_create.call_args_list[1].args[1] == "https://api.example.com/v1"
            # 后续请求直接使用备用端点
            alt.chat.completions.create.return_value = _chat_response("again")
            assert c.chat([{"role": "user", "content": "hi"}]).content == "again"
            assert primary.chat.completions.create.call_count == 1

    def test_chat_response_parses_content_parts_and_reasoning_details(self):
        msg = SimpleNamespace(
            content=[{"type": "text", "text": "Hello "}, {"type": "text", "text": "world"}],
            reasoning_content=None,
            reasoning_details=[
                {"type": "reasoning.text", "text": "step1"},
                {"type": "reasoning.text", "text": "step2"},
            ],
        )
        resp = AIClient._parse_chat_response(SimpleNamespace(
            choices=[SimpleNamespace(message=msg)],
            usage=SimpleNamespace(input_tokens=2, output_tokens=3, total_tokens=5),
        ))
        assert resp.content == "Hello world"
        assert resp.reasoning_content == "step1step2"
        assert resp.usage.prompt_tokens == 2 and resp.usage.total_tokens == 5

    def test_stream_parses_reasoning_details_and_list_content(self):
        c = self._client()
        c._client = MagicMock()
        chunks = [
            SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(
                content=None, reasoning_content=None,
                reasoning_details=[{"text": "why"}]))]),
            SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(
                content=[{"type": "text", "text": "ans"}],
                reasoning_content=None))]),
        ]
        c._client.chat.completions.create.return_value = _FakeStream(chunks)
        items = list(c.chat([{"role": "user", "content": "hi"}], stream=True))
        assert {"delta_reasoning": "why"} in items
        assert {"delta_content": "ans"} in items

    def test_responses_parse_fallback_content_parts(self):
        resp_obj = _responses_response("", "because")
        resp_obj.output_text = ""
        resp_obj.output = [
            SimpleNamespace(type="message",
                            content=[{"type": "output_text", "text": "fallback text"}]),
            SimpleNamespace(type="reasoning",
                            summary=[SimpleNamespace(text="think")], content=[]),
        ]
        parsed = AIClient()._parse_response(resp_obj)
        assert parsed.content == "fallback text"
        assert parsed.reasoning_content == "think"

    def test_retry_delay_respects_retry_after_header(self):
        err = _FakeAPIError("rate limited", 429)
        err.response = SimpleNamespace(headers={"retry-after": "5"})
        assert AIClient._retry_delay(err, 0) == 5.0
        err2 = _FakeAPIError("rate limited", 429)
        assert AIClient._retry_delay(err2, 1) == 2.0

    def test_fetch_models_normalizes_endpoint_suffix(self):
        c = AIClient()
        r200 = MagicMock(status_code=200)
        r200.json.return_value = {"data": [{"id": "a"}, {"id": "a"}, {"id": "b"}]}
        with patch("httpx.Client") as mock_client:
            inst = MagicMock()
            inst.get.return_value = r200
            mock_client.return_value.__enter__.return_value = inst
            models = c.fetch_models("https://api.example.com/v1/chat/completions")
            assert models == ["a", "b"]
            assert inst.get.call_args.args[0] == "https://api.example.com/v1/models"

    def test_request_timeout_config_is_used(self):
        with patch("core.ai_client.create_openai_client") as mock_create:
            AIClient({"api_key": "sk-test", "base_url": "https://api.example.com",
                      "request_timeout": 240})
            assert mock_create.call_args.kwargs["timeout"] == 240.0


class TestDeepSeekNativeSupport:
    def _client(self, **overrides):
        cfg = {
            "api_key": "sk-test",
            "base_url": "https://api.deepseek.com",
            "model": "deepseek-flash",
            "api_mode": "chat_completions",
            "thinking_enabled": True,
            "reasoning_effort": "high",
            "max_tokens": 16384,
        }
        cfg.update(overrides)
        c = AIClient(cfg)
        c._client = MagicMock()
        return c

    def test_detects_deepseek_urls_and_maps_effort(self):
        assert is_deepseek_base_url("https://api.deepseek.com")
        assert is_deepseek_base_url("https://api.deepseek.com/v1/")
        assert not is_deepseek_base_url("https://api.openai.com/v1")
        assert map_deepseek_effort("minimal", True) == "low"
        assert map_deepseek_effort("medium", True) == "high"
        assert map_deepseek_effort("xhigh", True) == "high"
        assert map_deepseek_effort("ultra", True) == "max"
        assert map_deepseek_effort("max", False) == "none"

    def test_chat_thinking_enabled_uses_thinking_and_mapped_effort(self):
        c = self._client(reasoning_effort="medium")
        c._client.chat.completions.create.return_value = _chat_response("ok", "think")
        resp = c.chat([{"role": "user", "content": "hi"}])
        assert resp.content == "ok" and resp.reasoning_content == "think"
        kwargs = c._client.chat.completions.create.call_args.kwargs
        assert kwargs["extra_body"]["thinking"] == {"type": "enabled"}
        assert kwargs["reasoning_effort"] == "high"
        assert "temperature" not in kwargs
        assert kwargs["max_tokens"] == 16384
        assert "stream_options" not in kwargs

    def test_chat_thinking_disabled_sends_disabled_and_temperature(self):
        c = self._client(thinking_enabled=False)
        c._client.chat.completions.create.return_value = _chat_response("ok")
        c.chat([{"role": "user", "content": "hi"}])
        kwargs = c._client.chat.completions.create.call_args.kwargs
        assert kwargs["extra_body"]["thinking"] == {"type": "disabled"}
        assert "reasoning_effort" not in kwargs
        assert kwargs["temperature"] == c._temperature

    def test_responses_maps_deepseek_reasoning_effort(self):
        c = self._client(api_mode="responses", reasoning_effort="ultra")
        c._client.responses.create.return_value = _responses_response("ok", "think")
        resp = c.chat([{"role": "user", "content": "hi"}])
        assert resp.content == "ok"
        kwargs = c._client.responses.create.call_args.kwargs
        assert kwargs["reasoning"] == {"effort": "max"}
        assert "temperature" not in kwargs
        assert kwargs["max_output_tokens"] == c._max_tokens

    def test_web_search_uses_chat_completions_with_deepseek_tools(self):
        c = self._client(api_mode="auto")
        msg = SimpleNamespace(
            content="答案", reasoning_content="思考",
            server_tool_calls=[{"type": "deepseek_read_url", "kind": "read_link"}],
            annotations=[{"type": "url_citation"}],
        )
        c._client.chat.completions.create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(message=msg)],
            usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15),
        )
        resp = c.chat([{"role": "user", "content": "总结这个链接"}], web_search=True)
        assert c._client.responses.create.call_count == 0
        kwargs = c._client.chat.completions.create.call_args.kwargs
        types = [t["type"] for t in kwargs["tools"]]
        assert "deepseek_web_search" in types and "deepseek_read_url" in types
        assert resp.server_tool_calls == [{"type": "deepseek_read_url", "kind": "read_link"}]
        assert resp.annotations == [{"type": "url_citation"}]

    def test_stream_emits_title_tool_calls_annotations_and_reasoning_meta(self):
        c = self._client()
        chunks = [
            SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(
                reasoning_content="why", reasoning_details=None, content=None))]),
            SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(
                reasoning_content=None, content="答复"))]),
            SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(
                reasoning_content=None, content=None,
                server_tool_calls=[{"type": "deepseek_web_search", "kind": "search"}],
                annotations=[{"type": "url_citation"}],
                title="自动标题"))], usage=SimpleNamespace(
                    prompt_tokens=20, completion_tokens=10, total_tokens=30)),
        ]
        c._client.chat.completions.create.return_value = _FakeStream(chunks)
        items = list(c.chat([{"role": "user", "content": "hi"}],
                            stream=True, web_search=True))
        assert {"delta_reasoning": "why"} in items
        assert {"delta_content": "答复"} in items
        meta = next(i["_meta"] for i in items if "_meta" in i)
        assert meta["title"] == "自动标题"
        assert meta["server_tool_calls"][0]["type"] == "deepseek_web_search"
        assert meta["annotations"][0]["type"] == "url_citation"
        assert meta["reasoning_content"] == "why"

    def test_title_safety_json_and_user_id_options(self):
        c = self._client(deepseek_safety_check="high")
        c._client.chat.completions.create.return_value = _chat_response("{}")
        c.chat([{"role": "user", "content": "hi"}], enable_title=True,
               response_format="json_object", stop=["END"], user_id="user_1")
        kwargs = c._client.chat.completions.create.call_args.kwargs
        assert kwargs["title"] == {"enabled": True}
        assert kwargs["safety_check"] == {"level": "high"}
        assert kwargs["response_format"] == {"type": "json_object"}
        assert kwargs["stop"] == ["END"]
        assert kwargs["user_id"] == "user_1"

    def test_title_from_non_stream_response(self):
        c = self._client()
        response = _chat_response("ok")
        response.title = "会话标题"
        c._client.chat.completions.create.return_value = response
        resp = c.chat([{"role": "user", "content": "hi"}], enable_title=True)
        assert resp.title == "会话标题"

    def test_parse_deepseek_usage_details(self):
        u = SimpleNamespace(
            prompt_tokens=100, completion_tokens=50, total_tokens=150,
            prompt_cache_hit_tokens=60, prompt_cache_miss_tokens=40,
            completion_tokens_details=SimpleNamespace(reasoning_tokens=30),
            server_tool_use=SimpleNamespace(tool_search=2, tool_fetch=1),
        )
        parsed = _parse_usage(u)
        assert parsed.cached_tokens == 60
        assert parsed.cache_miss_tokens == 40
        assert parsed.reasoning_tokens == 30
        assert parsed.search_count == 2 and parsed.fetch_count == 1

    def test_fim_complete_uses_beta_endpoint(self):
        c = self._client()
        beta = MagicMock()
        beta.completions.create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(text="    return 1")])
        with patch("core.ai_client.create_openai_client", return_value=beta) as mock_create:
            text = c.fim_complete("def f():", suffix="\nprint(f())", max_tokens=64)
            assert text == "    return 1"
            assert mock_create.call_args.args[1] == "https://api.deepseek.com/beta"
            kwargs = beta.completions.create.call_args.kwargs
            assert kwargs["prompt"] == "def f():"
            assert kwargs["suffix"] == "\nprint(f())"
            assert kwargs["max_tokens"] == 64

    def test_stream_keeps_last_step_reasoning_for_tool_roundtrip(self):
        c = self._client()
        chunks = [
            SimpleNamespace(choices=[SimpleNamespace(
                server_tool_event=None,
                delta=SimpleNamespace(reasoning_content="step1", content=None))]),
            SimpleNamespace(choices=[SimpleNamespace(
                server_tool_event={"type": "step_reasoning_done"},
                delta=None)]),
            SimpleNamespace(choices=[SimpleNamespace(
                server_tool_event=None,
                delta=SimpleNamespace(reasoning_content="step2", content=None))]),
            SimpleNamespace(choices=[SimpleNamespace(
                server_tool_event=None,
                delta=SimpleNamespace(
                    reasoning_content=None, content="最终",
                    server_tool_calls=[{"type": "deepseek_web_search"}]))]),
        ]
        c._client.chat.completions.create.return_value = _FakeStream(chunks)
        items = list(c.chat([{"role": "user", "content": "hi"}],
                            stream=True, web_search=True))
        meta = next(i["_meta"] for i in items if "_meta" in i)
        assert meta["reasoning_content"] == "step2"

    def test_stream_without_tools_still_stores_reasoning_meta(self):
        c = self._client()
        chunks = [
            SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(
                reasoning_content="思考", content="答案"))]),
        ]
        c._client.chat.completions.create.return_value = _FakeStream(chunks)
        items = list(c.chat([{"role": "user", "content": "hi"}], stream=True))
        meta = next(i["_meta"] for i in items if "_meta" in i)
        assert meta["reasoning_content"] == "思考"

    def test_deepseek_tool_choice_normalization(self):
        assert AIClient._normalize_deepseek_tool_choice(
            True, "required") == "auto"
        assert AIClient._normalize_deepseek_tool_choice(
            False, "required") == "required"
        assert AIClient._normalize_deepseek_tool_choice(
            False, "none") == "none"
        assert AIClient._normalize_deepseek_tool_choice(
            False, {"type": "function", "function": {"name": "foo"}}) == \
            {"type": "function", "function": {"name": "foo"}}
        assert AIClient._normalize_deepseek_tool_choice(
            True, {"type": "function", "function": {"name": "foo"}}) == "auto"
        assert AIClient._normalize_deepseek_tool_choice(
            False, "deepseek_web_search") == "auto"

    def test_deepseek_max_tokens_clamped_to_upper_bound(self):
        c = self._client(max_tokens=500000)
        c._client.chat.completions.create.return_value = _chat_response("ok")
        c.chat([{"role": "user", "content": "hi"}])
        kwargs = c._client.chat.completions.create.call_args.kwargs
        assert kwargs["max_tokens"] == 393216

    def test_prefix_continue_uses_beta_and_prefix_flag(self):
        c = self._client(thinking_enabled=False, reasoning_effort="low")
        beta = MagicMock()
        msg = SimpleNamespace(content="    return 1", reasoning_content="")
        beta.chat.completions.create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(message=msg)])
        with patch("core.ai_client.create_openai_client", return_value=beta) as mock_create:
            resp = c.prefix_continue([
                {"role": "user", "content": "write f"},
                {"role": "assistant", "content": "def f():\n"},
            ], max_tokens=128, stop=["END"])
            assert resp.content == "    return 1"
            assert mock_create.call_args.args[1] == "https://api.deepseek.com/beta"
            kwargs = beta.chat.completions.create.call_args.kwargs
            assert kwargs["messages"][-1]["prefix"] is True
            assert kwargs["extra_body"]["thinking"] == {"type": "disabled"}
            assert kwargs["stop"] == ["END"]

    def test_prefix_continue_requires_assistant_last_message(self):
        c = self._client()
        with pytest.raises(ValueError, match="assistant"):
            c.prefix_continue([{"role": "user", "content": "hi"}])

    def test_deepseek_client_exposes_capabilities(self):
        c = self._client()
        assert c.is_deepseek is True
        assert c.supports_web_search is True


class TestErrorClassificationAndCancellation:
    def test_classify_common_errors(self):
        cases = [
            (_FakeAPIError("Invalid API key", 401), "auth"),
            (_FakeAPIError("Insufficient Balance", 402), "insufficient_balance"),
            (_FakeAPIError("Too Many Requests", 429), "rate_limit"),
            (_FakeAPIError("maximum context length exceeded", 400), "context_too_long"),
            (_FakeAPIError("Content Exists Risk", 400), "content_filter"),
            (_FakeAPIError("Model Not Found: foo", 404), "model_not_found"),
            (_FakeAPIError("Unsupported parameter: temperature", 400), "invalid_request"),
            (_FakeAPIError("Service Unavailable", 503), "network"),
        ]
        for exc, code in cases:
            info = classify_ai_error(exc)
            assert info.code == code, (exc, info)
            assert info.message
        msg = format_ai_error(_FakeAPIError("Invalid API key", 401))
        assert "API Key" in msg

    def test_stream_cancel_token_closes_response(self):
        closer_called = []
        token = StreamCancelToken()
        token.attach_closer(lambda: closer_called.append(True))
        token.cancel()
        assert token.is_cancelled() is True
        assert closer_called == [True]
        with pytest.raises(StreamCancelled):
            token.raise_if_cancelled()

    def test_cancelled_chat_stream_raises_and_closes(self):
        c = AIClient({
            "api_key": "sk-test",
            "base_url": "https://api.example.com/v1",
            "api_mode": "chat_completions",
        })
        c._client = MagicMock()
        stream = _FakeStream([
            SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(
                content="one", reasoning_content=None))]),
            SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(
                content="two", reasoning_content=None))]),
        ])
        c._client.chat.completions.create.return_value = stream
        token = StreamCancelToken()
        gen = c.chat([{"role": "user", "content": "hi"}],
                     stream=True, cancel_token=token)
        first = next(gen)
        assert first == {"delta_content": "one"}
        token.cancel()
        with pytest.raises(StreamCancelled):
            next(gen)
        assert stream.closed is True

    def test_pre_cancelled_chat_raises_before_request(self):
        c = AIClient({"api_key": "sk-test",
                      "base_url": "https://api.example.com/v1"})
        c._client = MagicMock()
        token = StreamCancelToken()
        token.cancel()
        with pytest.raises(StreamCancelled):
            c.chat([{"role": "user", "content": "hi"}], cancel_token=token)
        assert c._client.responses.create.call_count == 0

    def test_stream_yields_tool_event_info(self):
        c = AIClient({
            "api_key": "sk-test",
            "base_url": "https://api.deepseek.com",
            "api_mode": "chat_completions",
        })
        c._client = MagicMock()
        event = SimpleNamespace(type="call_started", call=SimpleNamespace(
            type="deepseek_web_search", kind="search",
            action={"type": "search", "queries": ["q"]}))
        chunks = [
            SimpleNamespace(choices=[SimpleNamespace(
                server_tool_event=event,
                delta=SimpleNamespace(content=None, reasoning_content=None))]),
            SimpleNamespace(choices=[SimpleNamespace(
                server_tool_event=None,
                delta=SimpleNamespace(content="答", reasoning_content=None))]),
        ]
        c._client.chat.completions.create.return_value = _FakeStream(chunks)
        items = list(c.chat([{"role": "user", "content": "hi"}],
                            stream=True, web_search=True))
        tool_events = [i["_tool_event"] for i in items if "_tool_event" in i]
        assert tool_events and tool_events[0]["type"] == "call_started"
        assert tool_events[0]["kind"] == "search"
        assert {"delta_content": "答"} in items


class TestMultimodalAndFilesAPI:
    def _client(self, mode="chat_completions"):
        c = AIClient({
            "api_key": "sk-test",
            "base_url": "https://api.deepseek.com",
            "model": "deepseek-flash",
            "api_mode": mode,
        })
        c._client = MagicMock()
        return c

    def test_responses_converts_image_and_file_blocks(self):
        msgs = [{
            "role": "user",
            "content": [
                {"type": "text", "text": "看这张图"},
                {"type": "image_url",
                 "image_url": {"url": "data:image/png;base64,AAA", "detail": "low"}},
                {"type": "file", "file_id": "file-api-1"},
            ],
        }]
        converted = _convert_messages_for_responses(msgs)
        blocks = converted[0]["content"]
        assert blocks[0] == {"type": "input_text", "text": "看这张图"}
        assert blocks[1] == {"type": "input_image",
                             "image_url": "data:image/png;base64,AAA",
                             "detail": "low"}
        assert blocks[2] == {"type": "input_file", "file_id": "file-api-1"}
        # 原始消息不被修改
        assert msgs[0]["content"][0]["type"] == "text"

    def test_responses_request_receives_converted_multimodal_input(self):
        c = self._client(mode="responses")
        c._client.responses.create.return_value = _responses_response("看到了")
        msgs = [{
            "role": "user",
            "content": [
                {"type": "text", "text": "描述图片"},
                {"type": "image_url", "image_url": {"url": "https://e.com/a.jpg"}},
            ],
        }]
        resp = c.chat(msgs)
        assert resp.content == "看到了"
        sent = c._client.responses.create.call_args.kwargs["input"]
        types = [b["type"] for b in sent[0]["content"]]
        assert types == ["input_text", "input_image"]

    def test_chat_completions_preserves_multimodal_blocks(self):
        c = self._client()
        c._client.chat.completions.create.return_value = _chat_response("ok")
        msgs = [{
            "role": "user",
            "content": [
                {"type": "text", "text": "描述"},
                {"type": "image_url",
                 "image_url": {"url": "data:image/png;base64,AAA", "detail": "high"}},
            ],
        }]
        c.chat(msgs)
        sent = c._client.chat.completions.create.call_args.kwargs["messages"]
        assert sent[0]["content"][1]["type"] == "image_url"
        assert sent[0]["content"][1]["image_url"]["detail"] == "high"

    def test_files_api_upload_list_retrieve_delete(self, tmp_path):
        c = self._client()
        img = tmp_path / "pic.png"
        img.write_bytes(b"png")
        c._client.files.create.return_value = SimpleNamespace(
            id="file-api-abc", filename="pic.png", purpose="user_data")
        file_id = c.upload_file(str(img), purpose="user_data")
        assert file_id == "file-api-abc"
        kwargs = c._client.files.create.call_args.kwargs
        assert kwargs["purpose"] == "user_data"
        assert kwargs["file"].name == str(img)

        block = c.upload_image(str(img), detail="low")
        assert block == {"type": "file", "file_id": "file-api-abc",
                         "detail": "low"}
        doc_block = c.upload_document(str(img), rich_layout=True)
        assert doc_block == {"type": "file", "file_id": "file-api-abc"}
        assert c._client.files.create.call_args.kwargs["purpose"] == \
            "rich_layout_recognition"

        c._client.files.list.return_value = SimpleNamespace(
            data=[SimpleNamespace(id="f1"), SimpleNamespace(id="f2")])
        files = c.list_files(purpose="user_data", limit=10, order="desc")
        assert files == [{"id": "f1"}, {"id": "f2"}]
        list_kwargs = c._client.files.list.call_args.kwargs
        assert list_kwargs["purpose"] == "user_data"
        assert list_kwargs["limit"] == 10 and list_kwargs["order"] == "desc"

        c._client.files.retrieve.return_value = SimpleNamespace(
            id="f1", filename="a.png")
        assert c.retrieve_file("f1") == {"id": "f1", "filename": "a.png"}
        c._client.files.delete.return_value = SimpleNamespace(
            id="f1", deleted=True)
        assert c.delete_file("f1") == {"id": "f1", "deleted": True}

    def test_ocr_file_and_text(self, tmp_path):
        c = self._client()
        doc = tmp_path / "scan.png"
        doc.write_bytes(b"fake-image")
        resp = MagicMock(status_code=200)
        resp.json.return_value = {
            "id": "ocr-1", "page_count": 2,
            "pages": [{"index": 0, "text": "第一页"},
                      {"index": 1, "text": "第二页"}],
        }
        with patch("core.ai_client.httpx.post", return_value=resp) as mock_post:
            data = c.ocr_file(str(doc), purpose="rich_layout_recognition")
            assert data["page_count"] == 2
            kwargs = mock_post.call_args.kwargs
            assert mock_post.call_args.args[0] == \
                "https://api.deepseek.com/v1/tools/ocr"
            assert kwargs["headers"]["Authorization"] == "Bearer sk-test"
            # purpose 必须排在 file 之前（DeepSeek 文档要求）
            assert kwargs["files"][0][0] == "purpose"
            assert kwargs["files"][1][0] == "file"
            assert kwargs["files"][0][1][1] == "rich_layout_recognition"
        with patch("core.ai_client.httpx.post", return_value=resp):
            assert c.ocr_text(str(doc)) == "第一页\n\n第二页"

    def test_ocr_error_response_raises(self, tmp_path):
        c = self._client()
        doc = tmp_path / "scan.png"
        doc.write_bytes(b"x")
        resp = MagicMock(status_code=400)
        resp.json.side_effect = ValueError("not json")
        resp.text = "bad request"
        with patch("core.ai_client.httpx.post", return_value=resp):
            with pytest.raises(RuntimeError, match="OCR failed"):
                c.ocr_file(str(doc))

    def test_tts_asr_search_and_fetch_tools(self, tmp_path):
        c = self._client()
        audio = tmp_path / "speech.wav"
        audio.write_bytes(b"RIFF....")
        ok_json = MagicMock(status_code=200)
        ok_json.json.return_value = {"request_id": "r1", "text": "你好"}
        ok_bytes = MagicMock(status_code=200, content=b"WAVDATA")
        with patch("core.ai_client.httpx.post", return_value=ok_bytes) as mock_post:
            data = c.tts("你好世界", voice_id="tide", fmt="pcm")
            assert data == b"WAVDATA"
            kwargs = mock_post.call_args.kwargs
            assert mock_post.call_args.args[0] == \
                "https://api.deepseek.com/v1/tools/tts"
            assert kwargs["json"]["voice_id"] == "tide"
            assert kwargs["json"]["format"] == "pcm"
            assert kwargs["headers"]["Authorization"] == "Bearer sk-test"
            out = c.tts_to_file(str(tmp_path / "out.wav"), "你好")
            assert Path(out).read_bytes() == b"WAVDATA"
        with patch("core.ai_client.httpx.post", return_value=ok_json) as mock_post:
            data = c.asr_transcribe(str(audio))
            assert data["text"] == "你好"
            kwargs = mock_post.call_args.kwargs
            assert mock_post.call_args.args[0] == \
                "https://api.deepseek.com/v1/tools/asr"
            assert kwargs["files"][0][0] == "file"
            assert c.asr_text(str(audio)) == "你好"
        search_resp = MagicMock(status_code=200)
        search_resp.json.return_value = {"results": [{"title": "T", "url": "https://e.com"}]}
        with patch("core.ai_client.httpx.post", return_value=search_resp) as mock_post:
            results = c.web_search("测试 查询", count=5, ori_question="问题",
                                   need_content=True)
            assert results[0]["title"] == "T"
            kwargs = mock_post.call_args.kwargs
            assert mock_post.call_args.args[0] == \
                "https://api.deepseek.com/v1/tools/search"
            assert kwargs["json"]["query"] == "测试 查询"
            assert kwargs["json"]["count"] == 5
            assert kwargs["json"]["ori_question"] == "问题"
        fetch_resp = MagicMock(status_code=200)
        fetch_resp.json.return_value = {"title": "示例", "content": "# 正文"}
        with patch("core.ai_client.httpx.post", return_value=fetch_resp) as mock_post:
            page = c.fetch_url("https://e.com/a")
            assert page["content"] == "# 正文"
            kwargs = mock_post.call_args.kwargs
            assert mock_post.call_args.args[0] == \
                "https://api.deepseek.com/v1/tools/fetch"
            assert kwargs["json"] == {"url": "https://e.com/a"}
