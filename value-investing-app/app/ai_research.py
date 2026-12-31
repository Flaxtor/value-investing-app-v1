from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

import requests


def complete_research_chat(
    provider: str,
    api_key: str,
    endpoint: str,
    model: str,
    messages: list[dict[str, str]],
) -> str:
    provider_key = provider.casefold()
    if provider_key not in {"gemini", "ollama", "openai-compatible"}:
        raise ValueError("Choose Gemini, Ollama, or an OpenAI-compatible provider.")
    if not endpoint.startswith(("https://", "http://")):
        raise ValueError("AI endpoint must be an HTTP or HTTPS URL.")
    if not model.strip():
        raise ValueError("An AI model name is required.")
    parsed_endpoint = urlsplit(endpoint)
    if provider_key == "gemini" and not api_key.strip():
        raise ValueError("A Gemini API key is required.")
    if provider_key == "openai-compatible" and not api_key.strip():
        raise ValueError("An AI provider API key is required.")
    if provider_key in {"gemini", "openai-compatible"} and parsed_endpoint.scheme != "https":
        raise ValueError("Remote AI providers must use HTTPS.")
    if provider_key == "ollama" and not (
        parsed_endpoint.scheme == "http"
        and parsed_endpoint.hostname in {"localhost", "127.0.0.1", "::1"}
    ):
        raise ValueError("Ollama must use a local localhost or 127.0.0.1 endpoint.")

    headers = {"Content-Type": "application/json"}
    if provider_key == "gemini":
        headers["x-goog-api-key"] = api_key.strip()
        payload: dict[str, Any] = {
            "system_instruction": {"parts": [{"text": messages[0]["content"]}]},
            "contents": [
                {
                    "role": "model" if message["role"] == "assistant" else "user",
                    "parts": [{"text": message["content"]}],
                }
                for message in messages[1:]
            ],
        }
        response = requests.post(
            f"{endpoint.rstrip('/')}/models/{model.strip()}:generateContent",
            headers=headers,
            json=payload,
            timeout=(10, 90),
        )
    elif provider_key == "ollama":
        payload = {"model": model.strip(), "messages": messages, "stream": False}
        response = requests.post(
            endpoint,
            headers=headers,
            json=payload,
            timeout=(10, 180),
        )
    else:
        headers["Authorization"] = f"Bearer {api_key.strip()}"
        payload = {"model": model.strip(), "messages": messages}
        response = requests.post(
            endpoint,
            headers=headers,
            json=payload,
            timeout=(10, 90),
        )

    try:
        response.raise_for_status()
    except requests.HTTPError as error:
        status = getattr(response, "status_code", None)
        if provider_key == "gemini" and status == 403:
            google_status = ""
            google_message = ""
            try:
                provider_error = response.json().get("error", {})
                if isinstance(provider_error, dict):
                    google_status = str(provider_error.get("status", "")).strip()
                    google_message = str(provider_error.get("message", "")).strip()
            except (ValueError, AttributeError):
                pass
            if api_key:
                google_message = google_message.replace(api_key, "[redacted]")
            google_message = re.sub(r"AIza[0-9A-Za-z_-]{20,}", "[redacted API key]", google_message)
            google_message = re.sub(r"[\r\n\t]+", " ", google_message)[:500]
            detail = "; ".join(part for part in (google_status, google_message) if part)
            suffix = f" Google says: {detail}" if detail else ""
            raise RuntimeError(
                "Gemini denied this request (HTTP 403). Check the API key, Gemini API enablement, "
                f"and key restrictions.{suffix}"
            ) from None
        if provider_key == "gemini":
            raise RuntimeError(
                f"Gemini request failed (HTTP {status}). Check the API key, model name, project access, and quota."
            ) from None
        if provider_key == "ollama":
            ollama_message = ""
            try:
                provider_error = response.json().get("error", "")
                if isinstance(provider_error, str):
                    ollama_message = provider_error.strip()
            except (ValueError, AttributeError):
                pass
            ollama_message = re.sub(r"[\r\n\t]+", " ", ollama_message)[:300]
            if status == 404:
                if "model" in ollama_message.casefold():
                    raise RuntimeError(
                        f"Ollama could not find model '{model}'. In PowerShell, run `ollama pull {model}`, "
                        "then retry with the exact installed model name shown by `ollama list`. "
                        f"Ollama detail: {ollama_message}"
                    ) from None
                raise RuntimeError(
                    "Ollama returned HTTP 404. Check that Ollama is running and the endpoint is "
                    "http://localhost:11434/api/chat (not just the server root). If the endpoint is correct, "
                    f"install the configured model with `ollama pull {model}`. {ollama_message}"
                ) from None
            raise RuntimeError(
                f"Ollama request failed (HTTP {status}). Check the service, endpoint, and installed model. "
                f"{ollama_message}"
            ) from None
        raise error
    result: Any = response.json()
    try:
        if provider_key == "gemini":
            content = "".join(
                part["text"]
                for part in result["candidates"][0]["content"]["parts"]
                if isinstance(part.get("text"), str)
            )
        elif provider_key == "ollama":
            content = result["message"]["content"]
        else:
            content = result["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as error:
        raise ValueError("The AI provider returned an unsupported chat response.") from error
    if not isinstance(content, str) or not content.strip():
        raise ValueError("The AI provider returned an empty chat response.")
    return content.strip()
