"""Load and validate config.yaml."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

from .models import Company

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.yaml"


class ConfigError(ValueError):
    """config.yaml is missing a field or has a bad value."""


@dataclass(frozen=True)
class Filters:
    include_keywords: tuple[str, ...]
    exclude_keywords: tuple[str, ...] = ()
    locations_include: tuple[str, ...] = ()
    locations_exclude: tuple[str, ...] = ()
    allow_remote: bool = True
    match_us_states: bool = False


@dataclass(frozen=True)
class Config:
    companies: tuple[Company, ...]
    filters: Filters
    max_jobs_per_email: int = 50
    request_timeout_seconds: float = 10.0
    max_concurrent_requests: int = 8
    seen_ttl_days: int = 60


def _str_list(value, name: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise ConfigError(f"'{name}' must be a list of non-empty strings")
    return tuple(v.strip().lower() for v in value)


def parse_config(raw: dict, known_providers: set[str] | None = None) -> Config:
    if not isinstance(raw, dict):
        raise ConfigError("config root must be a mapping")

    companies_raw = raw.get("companies")
    if not isinstance(companies_raw, list) or not companies_raw:
        raise ConfigError("'companies' must be a non-empty list")

    companies = []
    seen = set()
    for i, entry in enumerate(companies_raw):
        if not isinstance(entry, dict):
            raise ConfigError(f"companies[{i}] must be a mapping")
        provider = str(entry.get("provider", "")).strip().lower()
        board = str(entry.get("board", "")).strip()
        if not provider or not board:
            raise ConfigError(f"companies[{i}] needs 'provider' and 'board'")
        if known_providers is not None and provider not in known_providers:
            raise ConfigError(
                f"companies[{i}]: unknown provider '{provider}' "
                f"(known: {', '.join(sorted(known_providers))})"
            )
        if (provider, board) in seen:
            raise ConfigError(f"companies[{i}]: duplicate {provider}/{board}")
        seen.add((provider, board))
        companies.append(Company(provider=provider, board=board, name=str(entry.get("name") or board)))

    f = raw.get("filters") or {}
    if not isinstance(f, dict):
        raise ConfigError("'filters' must be a mapping")
    include = _str_list(f.get("include_keywords"), "filters.include_keywords")
    if not include:
        raise ConfigError("'filters.include_keywords' must list at least one keyword")
    loc = f.get("locations") or {}
    if not isinstance(loc, dict):
        raise ConfigError("'filters.locations' must be a mapping")

    filters = Filters(
        include_keywords=include,
        exclude_keywords=_str_list(f.get("exclude_keywords"), "filters.exclude_keywords"),
        locations_include=_str_list(loc.get("include"), "filters.locations.include"),
        locations_exclude=_str_list(loc.get("exclude"), "filters.locations.exclude"),
        allow_remote=bool(loc.get("allow_remote", True)),
        match_us_states=bool(loc.get("match_us_states", False)),
    )

    settings = raw.get("settings") or {}
    try:
        max_jobs = int(settings.get("max_jobs_per_email", 50))
        timeout = float(settings.get("request_timeout_seconds", 10))
        workers = int(settings.get("max_concurrent_requests", 8))
        ttl_days = int(settings.get("seen_ttl_days", 60))
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"bad value in 'settings': {exc}") from exc
    if max_jobs < 1 or timeout <= 0 or ttl_days < 1 or not 1 <= workers <= 32:
        raise ConfigError("'settings' values must be positive (max_concurrent_requests 1-32)")

    return Config(
        companies=tuple(companies),
        filters=filters,
        max_jobs_per_email=max_jobs,
        request_timeout_seconds=timeout,
        max_concurrent_requests=workers,
        seen_ttl_days=ttl_days,
    )


def load_config(path: str | Path | None = None, known_providers: set[str] | None = None) -> Config:
    path = Path(path) if path else DEFAULT_CONFIG_PATH
    try:
        with open(path, encoding="utf-8") as fh:
            raw = yaml.safe_load(fh)
    except FileNotFoundError as exc:
        raise ConfigError(f"config file not found: {path}") from exc
    return parse_config(raw, known_providers)
