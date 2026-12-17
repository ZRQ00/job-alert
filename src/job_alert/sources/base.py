"""Source interface and helpers shared by every provider."""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Any

import requests

from ..models import Company, Job

USER_AGENT = "job-alert/0.1 (+https://github.com/ZRQ00/job-alert)"


class SourceError(RuntimeError):
    """The provider answered, but not in the shape we expect."""


class Source(ABC):
    """One ATS provider. Subclasses set `name`, build the URL and parse the JSON.

    Fetching is shared; parsing is a pure function of (payload, company), which keeps
    every provider testable from a saved JSON fixture.
    """

    name: str = ""

    @abstractmethod
    def url(self, company: Company) -> str: ...

    @abstractmethod
    def parse(self, payload: Any, company: Company) -> list[Job]: ...

    def fetch(self, company: Company, session: requests.Session, timeout: float) -> list[Job]:
        resp = session.get(
            self.url(company),
            timeout=timeout,
            headers={"Accept": "application/json", "User-Agent": USER_AGENT},
        )
        resp.raise_for_status()
        try:
            # Parse the raw bytes: skips building a decoded str copy, which matters
            # for Ashby/Lever boards that embed every job description (OpenAI ~15 MB).
            payload = json.loads(resp.content)
        except ValueError as exc:
            raise SourceError(f"{self.name}/{company.board}: response is not JSON") from exc
        finally:
            resp.close()
        return self.parse(payload, company)


def parse_iso(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def parse_epoch_ms(value: Any) -> datetime | None:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    return datetime.fromtimestamp(value / 1000, tz=timezone.utc)


def clean_locations(values) -> tuple[str, ...]:
    """Strip, drop empties and duplicates, keep order."""
    out: list[str] = []
    for v in values:
        if isinstance(v, str):
            v = v.strip()
            if v and v not in out:
                out.append(v)
    return tuple(out)


def require_list(value: Any, what: str) -> list:
    if not isinstance(value, list):
        raise SourceError(f"expected a list for {what}, got {type(value).__name__}")
    return value
