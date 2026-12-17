"""Provider-independent data model."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True)
class Company:
    """A company board to poll, as listed in config.yaml."""

    provider: str  # "greenhouse" | "lever" | "ashby" | any registered provider
    board: str  # board token / company slug used in the provider's URL
    name: str  # display name for the email


@dataclass(frozen=True)
class Job:
    """One posting, normalized so filters, dedup and email never see provider quirks."""

    provider: str
    board: str
    company: str
    job_id: str
    title: str
    url: str
    locations: tuple[str, ...] = field(default_factory=tuple)
    remote: bool = False
    posted_at: datetime | None = None

    @property
    def dedup_key(self) -> str:
        """Primary key in the seen-jobs table: provider#company#job_id."""
        return f"{self.provider}#{self.board}#{self.job_id}"

    @property
    def location_display(self) -> str:
        text = " / ".join(self.locations) if self.locations else ""
        if self.remote and "remote" not in text.lower():
            text = f"{text} (Remote)" if text else "Remote"
        return text or "Not listed"
