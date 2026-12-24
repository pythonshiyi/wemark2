from types import SimpleNamespace
from unittest.mock import MagicMock, patch, PropertyMock

import pytest

from core.ai_client import AIClient, UsageInfo, ChatResponse, RETRYABLE_STATUS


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
