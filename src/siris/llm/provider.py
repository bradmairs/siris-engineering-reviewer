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
import time
from dataclasses import dataclass, field
from typing import Any, TypeVar, get_args

from pydantic import BaseModel, ValidationError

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
            # Drop pydantic's own cosmetic "title" metadata (e.g. {"title": "Subject", "type":
            # "string"} - always a string value) - but NOT a "title" key inside a `properties`
            # mapping, which is a field literally named "title" and maps to that field's own
            # schema (a dict), not a string. Blindly stripping every "title" key here used to
            # delete `AIFinding.title` from the schema entirely, so the model was never told
            # that field existed and could never fill it in.
            node = {k: walk(v) for k, v in node.items() if k != "default" and not (k == "title" and isinstance(v, str))}
            if node.get("type") == "object" and "properties" in node:
                node["required"] = list(node["properties"].keys())
                node["additionalProperties"] = False
            return node
        if isinstance(node, list):
            return [walk(x) for x in node]
        return node

    return walk(raw)


@dataclass
class CallStat:
    """Timing of one model call, shown in the review status so slow runs are easy to diagnose."""

    label: str
    seconds: float
    input_tokens: int | None = None
    output_tokens: int | None = None
    ok: bool = True

    def describe(self) -> str:
        toks = ""
        if self.input_tokens is not None or self.output_tokens is not None:
            toks = f", {self.input_tokens or 0:,} in / {self.output_tokens or 0:,} out tokens"
        return f"{self.label} {self.seconds:.0f}s{toks}{'' if self.ok else ' (failed)'}"


class Provider:
    name = "none"
    model = ""
    parallel_ok = False  # whether several calls may run at once (not on a single local GPU)

    def __init__(self) -> None:
        self.stats: list[CallStat] = []

    def available(self) -> bool:
        return False

    def generate(self, system: str, parts: list[Part], schema: type[T], label: str = "AI call") -> T:  # pragma: no cover
        raise LLMError("AI review is disabled (SIRIS_LLM_PROVIDER=none)")

    def _record(self, label: str, started: float, input_tokens=None, output_tokens=None, ok=True) -> None:
        st = CallStat(label, time.monotonic() - started, input_tokens, output_tokens, ok)
        self.stats.append(st)
        log.info("%s %s: %s", self.name, self.model, st.describe())


class AnthropicProvider(Provider):
    name = "anthropic"

    parallel_ok = True

    def __init__(self, settings: Settings):
        import anthropic

        super().__init__()
        self._anthropic = anthropic
        self.settings = settings
        self.model = settings.anthropic_model
        self.client = anthropic.Anthropic(timeout=settings.llm_timeout_s)

    def available(self) -> bool:
        import os

        return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))

    def generate(self, system: str, parts: list[Part], schema: type[T], label: str = "AI call") -> T:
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
        started = time.monotonic()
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
            self._record(label, started, ok=False)
            raise LLMError("Anthropic API key rejected - check ANTHROPIC_API_KEY") from e
        except a.RateLimitError as e:
            self._record(label, started, ok=False)
            raise LLMError("Anthropic rate limit reached - try again shortly") from e
        except a.BadRequestError as e:
            self._record(label, started, ok=False)
            raise LLMError(f"Anthropic rejected the request: {e.message}") from e
        except a.APIStatusError as e:
            self._record(label, started, ok=False)
            raise LLMError(f"Anthropic API error {e.status_code}: {e.message}") from e
        except a.APIConnectionError as e:
            self._record(label, started, ok=False)
            raise LLMError("Could not reach the Anthropic API") from e

        u = msg.usage
        self._record(label, started, (u.input_tokens or 0) + (u.cache_read_input_tokens or 0) + (u.cache_creation_input_tokens or 0), u.output_tokens)
        if msg.stop_reason == "refusal":
            raise LLMError("The model declined this request")
        if msg.stop_reason == "max_tokens":
            raise LLMError("AI response was cut off (max_tokens)")
        text = "".join(b.text for b in msg.content if b.type == "text")
        return _parse(text, schema)


_ollama_transport: Any = None  # tests swap in an httpx.MockTransport


class OllamaProvider(Provider):
    name = "ollama"

    def __init__(self, settings: Settings):
        super().__init__()
        self.settings = settings
        self.model = settings.ollama_model

    def _client(self, timeout: float):
        import httpx

        return httpx.Client(base_url=self.settings.ollama_url, timeout=timeout, transport=_ollama_transport)

    def available(self) -> bool:
        import httpx

        try:
            with self._client(3) as c:
                return c.get("/api/tags").status_code == 200
        except httpx.HTTPError:
            return False

    def generate(self, system: str, parts: list[Part], schema: type[T], label: str = "AI call") -> T:
        import httpx

        text = "\n\n".join(p.text for p in parts if p.text)
        images = [base64.standard_b64encode(p.png).decode() for p in parts if p.png is not None]
        s = self.settings
        body = {
            "model": s.ollama_model,
            "stream": False,
            "format": strict_schema(schema),
            # Thinking models (Qwen3 family) otherwise write long reasoning before every answer.
            "think": s.ollama_think,
            "keep_alive": s.ollama_keep_alive,
            "options": {"num_ctx": s.ollama_num_ctx},
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": text, **({"images": images} if images else {})},
            ],
        }
        started = time.monotonic()
        try:
            with self._client(s.llm_timeout_s) as c:
                r = c.post("/api/chat", json=body)
                r.raise_for_status()
        except httpx.HTTPStatusError as e:
            self._record(label, started, ok=False)
            detail = e.response.text[:300]
            raise LLMError(f"Ollama returned HTTP {e.response.status_code}: {detail}") from e
        except httpx.HTTPError as e:
            self._record(label, started, ok=False)
            raise LLMError(f"Ollama request failed: {e}") from e
        data = r.json()
        self._record(label, started, data.get("prompt_eval_count"), data.get("eval_count"))
        return _parse(data["message"]["content"], schema)


def _salvage_findings(raw: Any, schema: type[T]) -> T | None:
    """A small local model asked for many structured findings at once
    occasionally gets one wrong (e.g. omits a required field), or - worse -
    gets stuck in a repetition loop past the schema's `max_length` cap.
    Either way, one bad batch shouldn't cost every finding the model got
    right: drop items that fail their own validation, then truncate to the
    cap if it's still too long. If nothing is left, or the failure wasn't
    actually about `findings`, return None so the caller raises the
    original error instead."""
    if not isinstance(raw, dict) or not isinstance(raw.get("findings"), list):
        return None
    field = schema.model_fields.get("findings")
    if field is None:
        return None
    args = [a for a in get_args(field.annotation) if isinstance(a, type) and issubclass(a, BaseModel)]
    if not args:
        return None
    item_type = args[0]
    kept, dropped = [], 0
    for item in raw["findings"]:
        try:
            item_type.model_validate(item)
        except ValidationError:
            dropped += 1
        else:
            kept.append(item)
    if not kept:
        return None
    if dropped:
        log.warning("dropped %d malformed finding(s) that failed schema validation; kept %d", dropped, len(kept))
    try:
        return schema.model_validate({**raw, "findings": kept})
    except ValidationError as e:
        for err in e.errors():
            if err["type"] == "too_long" and err["loc"] == ("findings",):
                cap = err["ctx"]["max_length"]
                log.warning("model produced %d findings, over the cap of %d - truncating", len(kept), cap)
                try:
                    return schema.model_validate({**raw, "findings": kept[:cap]})
                except ValidationError:
                    return None
        return None


def _parse(text: str, schema: type[T]) -> T:
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as e:
        raise LLMError(f"AI returned output that does not match the expected schema: {e}") from e
    try:
        return schema.model_validate(raw)
    except ValidationError as e:
        salvaged = _salvage_findings(raw, schema)
        if salvaged is not None:
            return salvaged
        raise LLMError(f"AI returned output that does not match the expected schema: {e}") from e


def get_provider(settings: Settings | None = None) -> Provider:
    s = settings or get_settings()
    if s.llm_provider == "anthropic":
        return AnthropicProvider(s)
    if s.llm_provider == "ollama":
        return OllamaProvider(s)
    return Provider()
