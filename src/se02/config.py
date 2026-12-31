"""One settings contract for CLI, Web and the HTTP adapter."""

from dataclasses import dataclass, field, fields
import math
import os
from pathlib import Path
import tomllib
from urllib.parse import urlsplit

from se02.domain import ValidationError


def endpoint(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or any(c.isspace() or ord(c) < 32 for c in value):
        raise ValidationError("base_url: expected an absolute HTTP(S) URL")
    try:
        url = urlsplit(value)
        loopback = url.hostname in ("127.0.0.1", "localhost", "::1")
        if not url.hostname or url.port == 0:
            raise ValueError
        if url.scheme != "https" and not (loopback and url.scheme == "http"):
            raise ValueError
        if url.username is not None or url.password is not None or url.query or url.fragment:
            raise ValueError
    except ValueError:
        raise ValidationError("base_url: use HTTPS (loopback HTTP allowed), without credentials, query or fragment") from None
    return value.rstrip("/")


def _number(value, name: str, upper: int, *, zero_ok: bool) -> None:
    if (type(value) not in (int, float) or not 0 <= value <= upper
            or not math.isfinite(value) or (not zero_ok and value == 0)):
        raise ValidationError(f"invalid {name}")


@dataclass(frozen=True)
class Settings:
    provider: str = "http"
    base_url: str | None = None
    model: str | None = None
    timeout: float = 60
    max_retries: int = 1
    retry_delay: float = .5
    max_repairs: int = 2
    output_dir: str = "runs"
    api_key: str | None = field(default=None, repr=False)

    def __post_init__(self):
        if self.provider not in ("http", "mock"):
            raise ValidationError("provider must be http or mock")
        _number(self.timeout, "timeout", 600, zero_ok=False)
        _number(self.retry_delay, "retry_delay", 30, zero_ok=True)
        for name, upper in (("max_retries", 3), ("max_repairs", 2)):
            value = getattr(self, name)
            if type(value) is not int or not 0 <= value <= upper:
                raise ValidationError(f"invalid {name}")
        if self.base_url is not None:
            object.__setattr__(self, "base_url", endpoint(self.base_url))
        if self.model is not None and (not isinstance(self.model, str) or not self.model.strip()
                                       or any(ord(c) < 32 for c in self.model)):
            raise ValidationError("invalid model")
        if not isinstance(self.output_dir, str) or not self.output_dir.strip():
            raise ValidationError("invalid output_dir")

    @property
    def has_http_settings(self) -> bool:
        return bool(self.base_url and self.model and self.api_key)

    def require_http(self) -> None:
        if not self.has_http_settings:
            raise ValidationError("http requires base_url, model and SE02_API_KEY")
        if not isinstance(self.api_key, str) or any(ord(c) < 33 or ord(c) > 126 for c in self.api_key):
            raise ValidationError("api_key: expected an ASCII credential without whitespace")


_OPTIONS = {field.name for field in fields(Settings)} - {"api_key"}
_NUMERIC = {"max_retries": int, "max_repairs": int, "timeout": float, "retry_delay": float}


def load_config(overrides=None, *, environ=None, config_path=None) -> Settings:
    """CLI > environment > TOML > defaults. Read the API key only from the environment."""
    env = os.environ if environ is None else environ
    supplied = overrides or {}
    if set(supplied) - _OPTIONS:
        raise ValidationError("unknown CLI configuration field")
    data = {}
    if config_path is not None:
        try:
            with Path(config_path).open("rb") as stream:
                data = tomllib.load(stream)
        except (OSError, ValueError):
            raise ValidationError("cannot read valid TOML configuration") from None
        if set(data) - _OPTIONS:
            raise ValidationError("configuration contains unknown or forbidden fields")

    for name in sorted(_OPTIONS):
        if supplied.get(name) is not None:
            data[name] = supplied[name]
            continue
        raw = env.get("SE02_" + name.upper())
        if raw is not None:
            try:
                data[name] = _NUMERIC[name](raw) if name in _NUMERIC else raw
            except (TypeError, ValueError, OverflowError):
                raise ValidationError(f"invalid environment setting: {name}") from None
    return Settings(**data, api_key=env.get("SE02_API_KEY"))
