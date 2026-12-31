from __future__ import annotations

import pytest
import requests

from app.ai_research import complete_research_chat


class FakeResponse:
    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return {"choices": [{"message": {"content": "  Research summary  "}}]}


def test_complete_research_chat_sends_messages_and_returns_answer(monkeypatch) -> None:
    calls: list[dict] = []

    def fake_post(url: str, **kwargs):
        calls.append({"url": url, **kwargs})
        return FakeResponse()

    monkeypatch.setattr(requests, "post", fake_post)
    messages = [{"role": "user", "content": "Explain this ratio."}]

    answer = complete_research_chat(
        "openai-compatible",
        "secret", "https://provider.example/v1/chat/completions", "test-model", messages
    )

    assert answer == "Research summary"
    assert calls[0]["headers"]["Authorization"] == "Bearer secret"
    assert calls[0]["json"] == {"model": "test-model", "messages": messages}
    assert calls[0]["timeout"] == (10, 90)


def test_complete_research_chat_requires_gemini_api_key() -> None:
    with pytest.raises(ValueError, match="Gemini API key"):
        complete_research_chat("gemini", " ", "https://provider.example/v1beta", "model", [])


def test_complete_research_chat_rejects_non_http_endpoint() -> None:
    with pytest.raises(ValueError, match="HTTP or HTTPS"):
        complete_research_chat("gemini", "secret", "file:///tmp/chat", "model", [])


def test_gemini_request_uses_generate_content_api(monkeypatch) -> None:
    class GeminiResponse(FakeResponse):
        def json(self) -> dict:
            return {"candidates": [{"content": {"parts": [{"text": "Gemini answer"}]}}]}

    calls: list[dict] = []
    def fake_post(url: str, **kwargs):
        calls.append({"url": url, **kwargs})
        return GeminiResponse()

    monkeypatch.setattr(requests, "post", fake_post)
    answer = complete_research_chat(
        "gemini", "key", "https://provider.example/v1beta", "gemini-flash",
        [{"role": "system", "content": "Context"}, {"role": "user", "content": "Question"}],
    )
    assert answer == "Gemini answer"
    assert calls[0]["url"].endswith("/models/gemini-flash:generateContent")
    assert "key" not in calls[0]["url"]
    assert calls[0]["headers"]["x-goog-api-key"] == "key"
    assert calls[0]["json"]["system_instruction"]["parts"][0]["text"] == "Context"


def test_gemini_403_error_does_not_expose_request_url_or_api_key(monkeypatch) -> None:
    class ForbiddenResponse(FakeResponse):
        status_code = 403

        def raise_for_status(self) -> None:
            raise requests.HTTPError("403 Forbidden for https://example.test?key=secret")

        def json(self) -> dict:
            return {"error": {"status": "PERMISSION_DENIED", "message": "Gemini API is disabled for this project; key secret"}}

    monkeypatch.setattr(requests, "post", lambda *_args, **_kwargs: ForbiddenResponse())

    with pytest.raises(RuntimeError, match="Gemini denied this request") as error:
        complete_research_chat(
            "gemini", "secret", "https://provider.example/v1beta", "model",
            [{"role": "system", "content": "Context"}, {"role": "user", "content": "Question"}],
        )

    assert "secret" not in str(error.value)
    assert "?key=" not in str(error.value)
    assert "PERMISSION_DENIED" in str(error.value)
    assert "Gemini API is disabled for this project" in str(error.value)


def test_ollama_requires_a_local_endpoint() -> None:
    with pytest.raises(ValueError, match="local localhost"):
        complete_research_chat("ollama", "", "https://remote.example/api/chat", "model", [])


def test_ollama_missing_model_404_has_install_instructions(monkeypatch) -> None:
    class MissingModelResponse(FakeResponse):
        status_code = 404

        def raise_for_status(self) -> None:
            raise requests.HTTPError("404 Not Found")

        def json(self) -> dict:
            return {"error": "model 'llama3.2' not found, try pulling it first"}

    monkeypatch.setattr(requests, "post", lambda *_args, **_kwargs: MissingModelResponse())

    with pytest.raises(RuntimeError, match="ollama pull llama3.2"):
        complete_research_chat(
            "ollama", "", "http://localhost:11434/api/chat", "llama3.2",
            [{"role": "user", "content": "Question"}],
        )


def test_ollama_chat_uses_local_chat_api(monkeypatch) -> None:
    class OllamaResponse(FakeResponse):
        def json(self) -> dict:
            return {"message": {"content": "Local answer"}}

    calls: list[dict] = []
    def fake_post(url: str, **kwargs):
        calls.append({"url": url, **kwargs})
        return OllamaResponse()

    monkeypatch.setattr(requests, "post", fake_post)
    answer = complete_research_chat(
        "ollama", "", "http://localhost:11434/api/chat", "llama3.2",
        [{"role": "user", "content": "Question"}],
    )
    assert answer == "Local answer"
    assert calls[0]["json"]["stream"] is False


def test_complete_research_chat_rejects_invalid_provider_response(monkeypatch) -> None:
    class InvalidResponse(FakeResponse):
        def json(self) -> dict:
            return {"choices": []}

    monkeypatch.setattr(requests, "post", lambda *_args, **_kwargs: InvalidResponse())

    with pytest.raises(ValueError, match="unsupported chat response"):
        complete_research_chat(
            "openai-compatible", "secret", "https://provider.example/chat", "model", []
        )
