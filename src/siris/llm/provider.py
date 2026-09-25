"""LLM providers behind one small interface.

`generate(system, parts, schema)` sends text and images and returns a
validated instance of `schema` (a pydantic model), using the provider's
native structured-output support.

Providers:
  anthropic - Claude via the official SDK (default)
  ollama    - a local model served by Ollama (for fully on-prem use)
  none      - AI review disabled; deterministic checks only
"""

from __future__ import annotations

import base64
import copy
import json
import logging
from dataclasses import dataclass
from typing import Any, TypeVar

from pydantic import BaseModel

from ..config import Settings, get_settings

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)

# Models that accept the server-side refusal fallback (`fallbacks: "default"`).
FALLBACK_MODELS = {"claude-opus-5", "claude-fable-5-1"}


class LLMError(RuntimeError):
    pass


@dataclass
class Part:
    """A piece of user content: text, or a PNG image."""

    text: str | None = None
    png: bytes | None = None
    cache_after: bool = False  # put a prompt-cache breakpoint after this part


def strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Pydantic JSON schema -> the strict subset structured outputs accept:
    $refs inlined, every property required, no additional properties, no defaults."""
    raw = model.model_json_schema()
    defs = raw.pop("$defs", {})

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                return walk(copy.deepcopy(defs[node["$ref"].split("/")[-1]]))
            node = {k: walk(v) for k, v in node.items() if k not in ("default", "title")}
            if node.get("type") == "object" and "properties" in node:
                node["required"] = list(node["properties"].keys())
                node["additionalProperties"] = False
            return node
        if isinstance(node, list):
            return [walk(x) for x in node]
        return node

    return walk(raw)


class Provider:
    name = "none"

    def available(self) -> bool:
        return False

    def generate(self, system: str, parts: list[Part], schema: type[T]) -> T:  # pragma: no cover
        raise LLMError("AI review is disabled (SIRIS_LLM_PROVIDER=none)")


class AnthropicProvider(Provider):
    name = "anthropic"

    def __init__(self, settings: Settings):
        import anthropic

        self._anthropic = anthropic
        self.settings = settings
        self.model = settings.anthropic_model
        self.client = anthropic.Anthropic(timeout=settings.llm_timeout_s)

    def available(self) -> bool:
        import os

        return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))

    def generate(self, system: str, parts: list[Part], schema: type[T]) -> T:
        content: list[dict[str, Any]] = []
        for p in parts:
            if p.png is not None:
                block: dict[str, Any] = {
                    "type": "image",
                    "source": {"type": "base64", "media_type": "image/png", "data": base64.standard_b64encode(p.png).decode()},
                }
            else:
                block = {"type": "text", "text": p.text or ""}
            if p.cache_after:
                block["cache_control"] = {"type": "ephemeral"}
            content.append(block)
        kwargs: dict[str, Any] = dict(
            model=self.model,
            max_tokens=32000,
            system=system,
            messages=[{"role": "user", "content": content}],
            thinking={"type": "adaptive"},
            output_config={"effort": self.settings.anthropic_effort, "format": {"type": "json_schema", "schema": strict_schema(schema)}},
        )
        a = self._anthropic
        try:
            if self.model in FALLBACK_MODELS:
                # If a safety classifier declines the request, the API re-runs it on
                # Anthropic's recommended fallback model instead of returning a refusal.
                with self.client.beta.messages.stream(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs) as stream:
                    msg = stream.get_final_message()
            else:
                with self.client.messages.stream(**kwargs) as stream:
                    msg = stream.get_final_message()
        except a.AuthenticationError as e:
            raise LLMError("Anthropic API key rejected - check ANTHROPIC_API_KEY") from e
        except a.RateLimitError as e:
            raise LLMError("Anthropic rate limit reached - try again shortly") from e
        except a.BadRequestError as e:
            raise LLMError(f"Anthropic rejected the request: {e.message}") from e
        except a.APIStatusError as e:
            raise LLMError(f"Anthropic API error {e.status_code}: {e.message}") from e
        except a.APIConnectionError as e:
            raise LLMError("Could not reach the Anthropic API") from e

        if msg.stop_reason == "refusal":
            raise LLMError("The model declined this request")
        if msg.stop_reason == "max_tokens":
            raise LLMError("AI response was cut off (max_tokens)")
        text = "".join(b.text for b in msg.content if b.type == "text")
        log.info("anthropic %s usage: %s", self.model, msg.usage)
        return _parse(text, schema)


class OllamaProvider(Provider):
    name = "ollama"

    def __init__(self, settings: Settings):
        self.settings = settings

    def available(self) -> bool:
        import httpx

        try:
            return httpx.get(f"{self.settings.ollama_url}/api/tags", timeout=3).status_code == 200
        except httpx.HTTPError:
            return False

    def generate(self, system: str, parts: list[Part], schema: type[T]) -> T:
        import httpx

        text = "\n\n".join(p.text for p in parts if p.text)
        images = [base64.standard_b64encode(p.png).decode() for p in parts if p.png is not None]
        body = {
            "model": self.settings.ollama_model,
            "stream": False,
            "format": strict_schema(schema),
            "options": {"num_ctx": 32768},
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": text, **({"images": images} if images else {})},
            ],
        }
        try:
            r = httpx.post(f"{self.settings.ollama_url}/api/chat", json=body, timeout=self.settings.llm_timeout_s)
            r.raise_for_status()
        except httpx.HTTPError as e:
            raise LLMError(f"Ollama request failed: {e}") from e
        return _parse(r.json()["message"]["content"], schema)


def _parse(text: str, schema: type[T]) -> T:
    try:
        return schema.model_validate(json.loads(text))
    except (json.JSONDecodeError, ValueError) as e:
        raise LLMError(f"AI returned output that does not match the expected schema: {e}") from e


def get_provider(settings: Settings | None = None) -> Provider:
    s = settings or get_settings()
    if s.llm_provider == "anthropic":
        return AnthropicProvider(s)
    if s.llm_provider == "ollama":
        return OllamaProvider(s)
    return Provider()
