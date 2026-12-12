"""Pluggable text generation.

The brief writer depends on one tiny interface, `LLMClient.complete(system, user)`.
Three implementations ship:

* no client at all: the default *mock* is a deterministic extractive writer
  (see brief.py), so everything runs offline with no keys, in CI included;
* `OpenAICompatibleClient`: any /chat/completions endpoint (OpenAI, Azure,
  vLLM, LM Studio, ...). Off unless OPENAI_API_KEY is set;
* `OllamaClient`: a local Ollama server. Off unless LLM_PROVIDER=ollama.

Selection is by the `LLM_PROVIDER` environment variable or the CLI `--llm` flag.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Protocol


class LLMError(RuntimeError):
    """Raised when a provider is selected but not usable (missing key, HTTP error, ...)."""


class LLMClient(Protocol):
    name: str

    def complete(self, system: str, user: str) -> str:  # pragma: no cover - interface
        ...


def _post_json(url: str, payload: dict[str, object], headers: dict[str, str], timeout: float) -> dict[str, object]:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        raise LLMError(f"LLM endpoint returned HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise LLMError(f"LLM endpoint unreachable or returned invalid JSON: {exc}") from exc


class OpenAICompatibleClient:
    """Chat-completions client for any OpenAI-compatible endpoint."""

    def __init__(self, api_key: str, model: str, base_url: str = "https://api.openai.com/v1", timeout: float = 60.0):
        self.api_key, self.model, self.timeout = api_key, model, timeout
        self.base_url = base_url.rstrip("/")
        self.name = f"openai-compatible:{model}"

    def complete(self, system: str, user: str) -> str:
        data = _post_json(
            f"{self.base_url}/chat/completions",
            {
                "model": self.model,
                "temperature": 0,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            },
            {"Authorization": f"Bearer {self.api_key}"},
            self.timeout,
        )
        try:
            return str(data["choices"][0]["message"]["content"])  # type: ignore[index]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError("unexpected response shape from chat/completions") from exc


class OllamaClient:
    """Client for a local Ollama server (`ollama serve`)."""

    def __init__(self, model: str, base_url: str = "http://localhost:11434", timeout: float = 120.0):
        self.model, self.timeout = model, timeout
        self.base_url = base_url.rstrip("/")
        self.name = f"ollama:{model}"

    def complete(self, system: str, user: str) -> str:
        data = _post_json(
            f"{self.base_url}/api/chat",
            {
                "model": self.model,
                "stream": False,
                "options": {"temperature": 0},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            },
            {},
            self.timeout,
        )
        try:
            return str(data["message"]["content"])  # type: ignore[index]
        except (KeyError, TypeError) as exc:
            raise LLMError("unexpected response shape from Ollama /api/chat") from exc


def make_client(provider: str | None = None, env: dict[str, str] | None = None) -> LLMClient | None:
    """Return a client for `provider` ("mock" -> None, meaning: use the extractive writer).

    Raises LLMError with a clear message when a real provider is requested but not configured,
    so a typo never silently falls back to the mock.
    """
    env = dict(os.environ) if env is None else env
    provider = (provider or env.get("LLM_PROVIDER") or "mock").lower()
    if provider == "mock":
        return None
    if provider == "openai":
        key = env.get("OPENAI_API_KEY", "").strip()
        if not key:
            raise LLMError("LLM_PROVIDER=openai needs OPENAI_API_KEY (see .env.example)")
        return OpenAICompatibleClient(
            key,
            env.get("OPENAI_MODEL", "gpt-4o-mini"),
            env.get("OPENAI_BASE_URL", "https://api.openai.com/v1"),
        )
    if provider == "ollama":
        return OllamaClient(env.get("OLLAMA_MODEL", "llama3.1"), env.get("OLLAMA_HOST", "http://localhost:11434"))
    raise LLMError(f"unknown LLM provider '{provider}' (use mock, openai or ollama)")
