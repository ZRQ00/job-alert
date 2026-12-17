"""Ashby public job posting API: https://developers.ashbyhq.com/docs/public-job-posting-api"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from ..models import Company, Job
from . import register
from .base import Source, SourceError, clean_locations, parse_iso, require_list


@register
class AshbySource(Source):
    name = "ashby"

    def url(self, company: Company) -> str:
        return f"https://api.ashbyhq.com/posting-api/job-board/{quote(company.board, safe='')}"

    def parse(self, payload: Any, company: Company) -> list[Job]:
        if not isinstance(payload, dict):
            raise SourceError("ashby: expected an object with 'jobs'")
        jobs = []
        for item in require_list(payload.get("jobs"), "ashby jobs"):
            if not isinstance(item, dict) or not item.get("id") or not item.get("title"):
                continue
            if item.get("isListed") is False:
                continue
            secondary = [s.get("location") for s in item.get("secondaryLocations") or [] if isinstance(s, dict)]
            jobs.append(Job(
                provider=self.name,
                board=company.board,
                company=company.name,
                job_id=str(item["id"]),
                title=item["title"].strip(),
                url=item.get("jobUrl") or item.get("applyUrl") or "",
                locations=clean_locations([item.get("location"), *secondary]),
                remote=bool(item.get("isRemote")) or str(item.get("workplaceType", "")).lower() == "remote",
                posted_at=parse_iso(item.get("publishedAt")),
            ))
        return jobs
