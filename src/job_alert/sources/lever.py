"""Lever postings API: https://github.com/lever/postings-api"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from ..models import Company, Job
from . import register
from .base import Source, clean_locations, parse_epoch_ms, require_list


@register
class LeverSource(Source):
    name = "lever"

    def url(self, company: Company) -> str:
        return f"https://api.lever.co/v0/postings/{quote(company.board, safe='')}?mode=json"

    def parse(self, payload: Any, company: Company) -> list[Job]:
        jobs = []
        for item in require_list(payload, "lever postings"):
            if not isinstance(item, dict) or not item.get("id") or not item.get("text"):
                continue
            cats = item.get("categories") or {}
            locations = cats.get("allLocations") or [cats.get("location")]
            jobs.append(Job(
                provider=self.name,
                board=company.board,
                company=company.name,
                job_id=str(item["id"]),
                title=item["text"].strip(),
                url=item.get("hostedUrl") or "",
                locations=clean_locations(locations),
                remote=str(item.get("workplaceType", "")).lower() == "remote",
                posted_at=parse_epoch_ms(item.get("createdAt")),
            ))
        return jobs
