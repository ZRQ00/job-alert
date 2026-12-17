"""Seen-jobs store in DynamoDB.

Each matching job is *claimed* with a conditional put before the email goes out:

    pk = provider#company#job_id, status = "pending"

and flipped to status = "sent" only after SES accepts the email. The put succeeds when

    the job was never seen, OR it is still "pending" from a run that died
    (email failed, Lambda timed out) more than STALE_AFTER ago.

So a retry or the next hourly run picks up anything that was never delivered, while a
job that was emailed is never claimed again until its TTL expires. That is
at-least-once delivery: in the worst case (SES accepted, then mark_sent failed) you get
one duplicate, but you never silently miss a posting.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Iterable

from botocore.exceptions import ClientError

from .models import Job

log = logging.getLogger(__name__)

PENDING = "pending"
SENT = "sent"
# Longer than the Lambda timeout, so a pending claim from a run that is still in
# progress is never stolen by an overlapping run.
STALE_AFTER = timedelta(minutes=15)


def _epoch(dt: datetime) -> int:
    return int(dt.timestamp())


class SeenStore:
    def __init__(self, table, ttl_days: int = 60):
        """`table` is a boto3 DynamoDB Table resource."""
        self.table = table
        self.ttl = timedelta(days=ttl_days)

    def claim(self, job: Job, now: datetime | None = None, *, take_over_pending: bool = False) -> bool:
        """Return True if this run now owns the job (it is new), False if already seen.

        take_over_pending=True also claims a recent "pending" job. Seeding uses it:
        a seed only marks jobs as seen, so it is safe to finish a crashed run's claims
        right away instead of waiting STALE_AFTER.
        """
        now = now or datetime.now(timezone.utc)
        item = {
            "pk": job.dedup_key,
            "status": PENDING,
            "claimed_at": _epoch(now),
            "expires_at": _epoch(now + self.ttl),  # DynamoDB TTL attribute
            "title": job.title[:300],
            "company": job.company,
            "url": job.url[:1000],
        }
        if take_over_pending:
            condition = "attribute_not_exists(pk) OR #s = :pending"
            values = {":pending": PENDING}
        else:
            condition = "attribute_not_exists(pk) OR (#s = :pending AND claimed_at < :stale)"
            values = {":pending": PENDING, ":stale": _epoch(now - STALE_AFTER)}
        try:
            self.table.put_item(
                Item=item,
                ConditionExpression=condition,
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues=values,
            )
            return True
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise

    def mark_sent(self, jobs: Iterable[Job], now: datetime | None = None) -> None:
        now = now or datetime.now(timezone.utc)
        for job in jobs:
            self.table.update_item(
                Key={"pk": job.dedup_key},
                UpdateExpression="SET #s = :sent, sent_at = :now",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={":sent": SENT, ":now": _epoch(now)},
            )
