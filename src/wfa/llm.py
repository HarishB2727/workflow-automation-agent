"""Shared Claude client."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any

import anthropic
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from .config import settings


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    calls: int = 0

    def add(self, usage: Any) -> None:
        self.input_tokens += getattr(usage, "input_tokens", 0) or 0
        self.output_tokens += getattr(usage, "output_tokens", 0) or 0
        self.calls += 1


@dataclass
class LLM:
    model: str = field(default_factory=lambda: settings.model)
    usage: Usage = field(default_factory=Usage)
    _client: anthropic.Anthropic | None = None

    def __post_init__(self) -> None:
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise RuntimeError(
                "ANTHROPIC_API_KEY is not set. Copy .env.example to .env."
            )
        self._client = anthropic.Anthropic()

    @retry(
        retry=retry_if_exception_type(
            (anthropic.RateLimitError, anthropic.InternalServerError)
        ),
        wait=wait_exponential(multiplier=1, min=2, max=30),
        stop=stop_after_attempt(4),
        reraise=True,
    )
    def structured(
        self,
        *,
        system: str,
        prompt: str,
        schema: dict[str, Any],
        effort: str = "high",
        max_tokens: int = 8000,
    ) -> dict[str, Any]:
        response = self._client.messages.create(
            model=self.model,
            max_tokens=max_tokens,
            system=[
                {"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}
            ],
            messages=[{"role": "user", "content": prompt}],
            thinking={"type": "adaptive"},
            output_config={
                "effort": effort,
                "format": {"type": "json_schema", "schema": schema},
            },
        )
        self.usage.add(response.usage)

        if response.stop_reason == "refusal":
            raise RuntimeError("The model declined this request.")

        text = next((b.text for b in response.content if b.type == "text"), "")
        return json.loads(text)
