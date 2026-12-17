"""Provider registry.

Adding a provider = one new module in this package that defines a `Source` subclass
decorated with `@register`, plus its import below. Nothing else changes.
"""

from __future__ import annotations

from .base import Source, SourceError

_REGISTRY: dict[str, Source] = {}


def register(cls: type[Source]) -> type[Source]:
    if not cls.name:
        raise ValueError(f"{cls.__name__} must set a provider name")
    if cls.name in _REGISTRY:
        raise ValueError(f"provider '{cls.name}' registered twice")
    _REGISTRY[cls.name] = cls()
    return cls


def get_source(provider: str) -> Source:
    try:
        return _REGISTRY[provider]
    except KeyError:
        raise KeyError(f"unknown provider '{provider}'") from None


def provider_names() -> set[str]:
    return set(_REGISTRY)


# Provider modules register themselves on import.
from . import ashby, greenhouse, lever  # noqa: E402,F401

__all__ = ["Source", "SourceError", "get_source", "provider_names", "register"]
