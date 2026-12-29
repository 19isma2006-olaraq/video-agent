"""One model call with our own retry policy (adapted from inbox-triage-agent).

- 429, 529, other 5xx, timeouts and connection errors are retried with exponential backoff
  and FULL jitter: sleep = uniform(0, min(cap, base * 2**n)).
- 400 / 401 / 402 / 403 / 404 / 413 / 422 are never retried: the request, the key or the
  balance is wrong, so retrying would only burn time. They raise FatalAPIError.
"""

from __future__ import annotations

import os
import random
import time
from dataclasses import dataclass
from typing import Any, Callable

import anthropic

from .config import Settings

FALLBACK_BETA = "server-side-fallback-2026-07-01"
RETRYABLE_STATUS = {408, 409, 429}


class FatalAPIError(RuntimeError):
    """The API call cannot succeed by retrying. The run must stop and report."""

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


@dataclass
class RetryPolicy:
    max_attempts: int = 5
    base_delay: float = 1.0
    max_delay: float = 30.0

    def delay(self, attempt: int, rng: Callable[[float, float], float] = random.uniform) -> float:
        return rng(0.0, min(self.max_delay, self.base_delay * (2**attempt)))


def is_retryable(exc: Exception) -> bool:
    if isinstance(exc, anthropic.APIConnectionError):  # includes APITimeoutError
        return True
    if isinstance(exc, anthropic.APIStatusError):
        return exc.status_code in RETRYABLE_STATUS or exc.status_code >= 500
    return False


def call_with_backoff(
    create: Callable[..., Any],
    params: dict[str, Any],
    policy: RetryPolicy,
    sleep: Callable[[float], None] = time.sleep,
    on_retry: Callable[[int, float, Exception], None] | None = None,
) -> Any:
    """Call `create(**params)`, retrying transient failures. Raises FatalAPIError otherwise."""
    for attempt in range(policy.max_attempts):
        try:
            return create(**params)
        except anthropic.APIError as exc:
            status = getattr(exc, "status_code", None)
            detail = getattr(exc, "message", str(exc))
            if not is_retryable(exc):
                raise FatalAPIError(f"API error {status}: {detail}", status) from exc
            if attempt == policy.max_attempts - 1:
                raise FatalAPIError(
                    f"API still failing after {policy.max_attempts} attempts ({status}): {detail}", status
                ) from exc
            wait = policy.delay(attempt)
            if on_retry:
                on_retry(attempt + 1, wait, exc)
            sleep(wait)
    raise AssertionError("unreachable")  # pragma: no cover


def build_params(
    settings: Settings, *, system: str, tools: list[dict], messages: list[dict]
) -> dict[str, Any]:
    """Request body for one agent turn. Provider-specific fields live only here."""
    params: dict[str, Any] = {
        "model": settings.model,
        "max_tokens": settings.max_tokens,
        "system": system,
        "messages": messages,
        "output_config": {"effort": settings.effort},
    }
    if settings.is_claude:
        params["tools"] = tools
        params["thinking"] = {"type": "adaptive", "display": "summarized"}
        params["cache_control"] = {"type": "ephemeral"}  # system prompt + tools + history prefix
        if settings.enable_fallback:
            params["betas"] = [FALLBACK_BETA]
            params["fallbacks"] = "default"
    else:
        # DeepSeek ignores or rejects these; its prefix cache is automatic.
        params["tools"] = [{k: v for k, v in t.items() if k != "strict"} for t in tools]
        params["thinking"] = {"type": "adaptive"}
    return params


class LLMClient:
    """Builds the request for one agent turn and applies the retry policy."""

    def __init__(
        self,
        settings: Settings,
        client: anthropic.Anthropic | None = None,
        on_retry: Callable[[int, float, Exception], None] | None = None,
    ) -> None:
        self.settings = settings
        if client is None:
            kwargs: dict[str, Any] = {"max_retries": 0, "timeout": 300.0}
            if not settings.is_claude:
                kwargs["base_url"] = settings.base_url
                kwargs["api_key"] = os.getenv(settings.api_key_env)
            client = anthropic.Anthropic(**kwargs)
        self.client = client
        self.policy = RetryPolicy(settings.api_max_attempts, settings.api_base_delay, settings.api_max_delay)
        self.on_retry = on_retry

    def create(self, *, system: str, tools: list[dict], messages: list[dict]) -> Any:
        params = build_params(self.settings, system=system, tools=tools, messages=messages)
        create = self.client.beta.messages.create if "betas" in params else self.client.messages.create
        return call_with_backoff(create, params, self.policy, on_retry=self.on_retry)
