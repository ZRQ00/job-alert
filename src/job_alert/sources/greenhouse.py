"""Greenhouse job board API: https://developers.greenhouse.io/job-board.html"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from ..models import Company, Job
from . import register
from .base import Source, SourceError, clean_locations, parse_iso, require_list


@register
class GreenhouseSource(Source):
    name = "greenhouse"

    def url(self, company: Company) -> str:
        return f"https://boards-api.greenhouse.io/v1/boards/{quote(company.board, safe='')}/jobs"

    def parse(self, payload: Any, company: Company) -> list[Job]:
        if not isinstance(payload, dict):
            raise SourceError("greenhouse: expected an object with 'jobs'")
        jobs = []
        for item in require_list(payload.get("jobs"), "greenhouse jobs"):
            if not isinstance(item, dict) or item.get("id") is None or not item.get("title"):
                continue
            location = (item.get("location") or {}).get("name") or ""
            jobs.append(Job(
                provider=self.name,
                board=company.board,
                company=company.name,
                job_id=str(item["id"]),
                title=item["title"].strip(),
                url=item.get("absolute_url") or "",
                locations=clean_locations([location]),
                remote="remote" in location.lower(),
                # first_published is when the post went live; updated_at is a fallback.
                posted_at=parse_iso(item.get("first_published")) or parse_iso(item.get("updated_at")),
            ))
        return jobs
