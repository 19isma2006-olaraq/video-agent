"""Shared HTTP policy for the free services: short retries, errors that say what to do."""

from __future__ import annotations

import random
import time
from typing import Any, Callable

import requests

from .base import ProviderError


def call(
    send: Callable[[], requests.Response],
    service: str,
    attempts: int = 4,
    sleep: Callable[[float], None] = time.sleep,
) -> requests.Response:
    """Run `send` with exponential backoff on 429/5xx/network errors. Never retries other 4xx."""
    for attempt in range(attempts):
        last = attempt == attempts - 1
        try:
            response = send()
        except requests.RequestException as exc:
            if last:
                raise ProviderError(f"{service} is unreachable ({type(exc).__name__}).", retryable=True) from None
            sleep(random.uniform(0, min(20.0, 2.0**attempt)))
            continue
        if response.ok:
            return response
        status = response.status_code
        if status != 429 and status < 500:
            raise ProviderError(f"{service} rejected the request: HTTP {status} {error_text(response)}")
        if last:
            raise ProviderError(f"{service} keeps failing: HTTP {status} {error_text(response)}", retryable=True)
        wait = _retry_after(response)
        if wait is not None and wait > 60:  # a daily quota, not a short burst limit
            raise ProviderError(f"{service} quota is used up; it resets in about {wait / 60:.0f} minutes.")
        sleep(wait if wait is not None else random.uniform(0, min(20.0, 2.0**attempt)))
    raise AssertionError("unreachable")  # pragma: no cover


def _retry_after(response: requests.Response) -> float | None:
    try:
        return max(0.0, float(response.headers.get("retry-after", "")))
    except ValueError:
        return None


def error_text(response: requests.Response) -> str:
    """The service's own message, shortened. Never includes the URL or headers (they hold keys)."""
    try:
        body: Any = response.json()
    except ValueError:
        return response.text[:200]
    if isinstance(body, dict):
        errors = body.get("errors")
        if isinstance(errors, list) and errors:
            return "; ".join(str(e.get("message", e)) if isinstance(e, dict) else str(e) for e in errors)[:300]
        error = body.get("error")
        if isinstance(error, dict):
            return str(error.get("message", error))[:300]
        if error:
            return str(error)[:300]
    return str(body)[:200]
