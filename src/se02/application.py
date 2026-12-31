"""Shared entry-point policy. No terminal, HTTP server or filesystem dependencies."""

from se02 import providers
from se02.config import Settings
from se02.domain import ValidationError

DEMO_TASK = "Implement total(values) returning the sum of numbers; empty input must return 0."


def build_http_provider(settings: Settings, *, reasoning_effort: str | None = None) -> providers.HttpProvider:
    settings.require_http()
    return providers.HttpProvider(
        base_url=settings.base_url, model=settings.model, api_key=settings.api_key,
        timeout=settings.timeout, max_retries=settings.max_retries,
        retry_delay=settings.retry_delay, reasoning_effort=reasoning_effort,
    )


def check_input(value: str, credential: str | None, label: str) -> None:
    """Reject before a task or submission is sent or saved to a run directory."""
    if credential and credential in value:
        raise ValidationError(f"{label} must not contain the configured credential")
    if "\x00" in value or any(0xD800 <= ord(c) <= 0xDFFF for c in value):
        raise ValidationError(f"{label} must be UTF-8 text without null characters")
