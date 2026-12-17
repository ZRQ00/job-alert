"""Lambda entry point: fetch -> filter -> dedup -> email.

Environment variables (set by template.yaml, or env.json for `sam local invoke`):
    TABLE_NAME        DynamoDB table of seen jobs        (not needed when DRY_RUN=true)
    SENDER_EMAIL      verified SES identity               (not needed when DRY_RUN=true)
    RECIPIENT_EMAIL   where the digest goes; defaults to SENDER_EMAIL
    CONFIG_PATH       optional path to config.yaml; defaults to the bundled one
    DRY_RUN           "true" = no DynamoDB, no email; log the digest instead

Event fields (all optional): {"dry_run": true}, {"seed": true} or {"test_email": true}.
`seed` records every current match as already sent without emailing, which is handy
on the first deploy so you don't get a 50-job digest of postings you've already seen.
`test_email` sends a real digest of the newest current matches through SES without
reading or writing the seen-jobs table, to prove email delivery works end to end.
"""

from __future__ import annotations

import json
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import requests

from .config import Config, load_config
from .dedup import SeenStore
from .filters import job_matches
from .models import Company, Job
from .notifier import SesNotifier, build_bodies, build_subject, sort_jobs
from .sources import get_source, provider_names

log = logging.getLogger("job_alert")
TEST_EMAIL_JOBS = 10
log.setLevel(os.environ.get("LOG_LEVEL", "INFO"))


@dataclass
class RunResult:
    fetched: int = 0
    matched: int = 0
    new: list[Job] = field(default_factory=list)
    failed_sources: list[str] = field(default_factory=list)
    emailed: bool = False
    message_id: str = ""

    def summary(self) -> dict:
        return {
            "fetched": self.fetched,
            "matched": self.matched,
            "new": len(self.new),
            "failed_sources": self.failed_sources,
            "emailed": self.emailed,
            "message_id": self.message_id,
        }


class AllSourcesFailed(RuntimeError):
    """Every board failed: likely a network or code problem, so fail the invocation."""


def _emit_metrics(result: RunResult) -> None:
    """CloudWatch Embedded Metric Format: a structured log line that CloudWatch turns
    into metrics, so no PutMetricData permission is needed."""
    print(json.dumps({
        "_aws": {
            "Timestamp": int(time.time() * 1000),
            "CloudWatchMetrics": [{
                "Namespace": "JobAlert",
                "Dimensions": [[]],
                "Metrics": [{"Name": "FailedSources", "Unit": "Count"},
                            {"Name": "NewJobs", "Unit": "Count"}],
            }],
        },
        "FailedSources": len(result.failed_sources),
        "NewJobs": len(result.new),
    }))


def _fetch_one(company: Company, session: requests.Session, timeout: float) -> list[Job]:
    return get_source(company.provider).fetch(company, session, timeout)


def collect_jobs(config: Config, session: requests.Session, result: RunResult) -> list[Job]:
    """Fetch every board in parallel. One board failing is logged and skipped
    (failure isolation). Results are gathered in config order, so logs and the
    failed-sources list are deterministic."""
    with ThreadPoolExecutor(max_workers=config.max_concurrent_requests) as pool:
        futures = [
            (company, pool.submit(_fetch_one, company, session, config.request_timeout_seconds))
            for company in config.companies
        ]
        jobs: list[Job] = []
        for company, future in futures:
            label = f"{company.provider}/{company.board}"
            try:
                found = future.result()
            except Exception:  # noqa: BLE001 - any failure in one board must not stop the others
                log.exception("source failed: %s", label)
                result.failed_sources.append(label)
                continue
            log.info("fetched %d jobs from %s", len(found), label)
            jobs.extend(found)
    return jobs


def run(
    config: Config,
    session: requests.Session,
    store: SeenStore | None,
    notifier: SesNotifier | None,
    *,
    dry_run: bool = False,
    seed: bool = False,
    test_email: bool = False,
) -> RunResult:
    result = RunResult()
    jobs = collect_jobs(config, session, result)
    result.fetched = len(jobs)

    if config.companies and len(result.failed_sources) == len(config.companies):
        _emit_metrics(result)
        raise AllSourcesFailed(f"all {len(config.companies)} sources failed")

    # Filter, and drop duplicates within this run (same key listed twice by a board).
    matches: dict[str, Job] = {}
    for job in jobs:
        if job.dedup_key not in matches and job_matches(job, config.filters):
            matches[job.dedup_key] = job
    result.matched = len(matches)

    if dry_run:
        result.new = list(matches.values())
        if result.new:
            text, _ = build_bodies(result.new, config.max_jobs_per_email, result.failed_sources)
            log.info("DRY RUN - would email:\nSubject: %s\n\n%s", build_subject(result.new), text)
        _emit_metrics(result)
        return result

    if test_email:
        assert notifier is not None
        sample = sort_jobs(list(matches.values()))[:TEST_EMAIL_JOBS]
        if sample:
            result.message_id = notifier.send_digest(sample, result.failed_sources)
            result.emailed = True
        log.info("test email: sent %d current matches, seen-jobs table untouched", len(sample))
        _emit_metrics(result)
        return result

    assert store is not None and notifier is not None
    result.new = [job for job in matches.values() if store.claim(job, take_over_pending=seed)]

    if result.new and seed:
        store.mark_sent(result.new)
        log.info("seeded %d jobs without emailing", len(result.new))
    elif result.new:
        # If this raises, the claims stay "pending" and the next run retries them.
        result.message_id = notifier.send_digest(result.new, result.failed_sources)
        result.emailed = True
        store.mark_sent(result.new)

    _emit_metrics(result)
    return result


# --- Lambda wiring -----------------------------------------------------------

_session: requests.Session | None = None


def _truthy(value) -> bool:
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def lambda_handler(event, context):
    global _session
    event = event if isinstance(event, dict) else {}
    dry_run = _truthy(os.environ.get("DRY_RUN", "false")) or _truthy(event.get("dry_run", False))
    seed = _truthy(event.get("seed", False))
    test_email = _truthy(event.get("test_email", False))

    config = load_config(os.environ.get("CONFIG_PATH") or None, known_providers=provider_names())
    if _session is None:
        _session = requests.Session()
        adapter = requests.adapters.HTTPAdapter(pool_maxsize=config.max_concurrent_requests)
        _session.mount("https://", adapter)

    store = notifier = None
    if not dry_run:
        import boto3  # imported here so dry runs and unit tests need no AWS setup

        sender = os.environ["SENDER_EMAIL"]
        store = SeenStore(boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"]), config.seen_ttl_days)
        notifier = SesNotifier(
            boto3.client("sesv2"),
            sender=sender,
            recipient=os.environ.get("RECIPIENT_EMAIL") or sender,
            max_jobs=config.max_jobs_per_email,
        )

    result = run(config, _session, store, notifier, dry_run=dry_run, seed=seed, test_email=test_email)
    summary = {**result.summary(), "dry_run": dry_run, "seed": seed, "test_email": test_email}
    log.info("run summary: %s", json.dumps(summary))
    return summary
