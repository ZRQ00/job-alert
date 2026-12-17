from datetime import datetime, timedelta, timezone

import pytest
from moto import mock_aws

from job_alert.dedup import PENDING, SENT, STALE_AFTER, SeenStore
from job_alert.models import Job

from aws_helpers import create_table, set_fake_aws_env

NOW = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)


def job(job_id="1"):
    return Job("greenhouse", "stripe", "Stripe", job_id, "Software Engineer", "https://x/1")


@pytest.fixture
def table(monkeypatch):
    set_fake_aws_env(monkeypatch)
    with mock_aws():
        yield create_table()


def test_first_claim_wins_second_loses(table):
    store = SeenStore(table, ttl_days=60)
    assert store.claim(job(), NOW) is True
    assert store.claim(job(), NOW) is False


def test_item_shape_and_ttl(table):
    SeenStore(table, ttl_days=60).claim(job(), NOW)
    item = table.get_item(Key={"pk": "greenhouse#stripe#1"})["Item"]
    assert item["status"] == PENDING
    assert int(item["expires_at"]) == int((NOW + timedelta(days=60)).timestamp())
    assert item["title"] == "Software Engineer"


def test_sent_job_is_never_reclaimed(table):
    store = SeenStore(table)
    store.claim(job(), NOW)
    store.mark_sent([job()], NOW)
    assert table.get_item(Key={"pk": "greenhouse#stripe#1"})["Item"]["status"] == SENT
    # Even much later (but before TTL deletion) it stays claimed.
    assert store.claim(job(), NOW + timedelta(days=30)) is False


def test_recent_pending_is_not_stolen(table):
    """An overlapping run must not grab a job another run is about to email."""
    store = SeenStore(table)
    store.claim(job(), NOW)
    assert store.claim(job(), NOW + STALE_AFTER - timedelta(seconds=1)) is False


def test_stale_pending_is_retried(table):
    """Email failed or Lambda timed out after claiming: a later run takes it over."""
    store = SeenStore(table)
    store.claim(job(), NOW)
    assert store.claim(job(), NOW + STALE_AFTER + timedelta(seconds=1)) is True


def test_distinct_jobs_are_independent(table):
    store = SeenStore(table)
    assert store.claim(job("1"), NOW)
    assert store.claim(job("2"), NOW)


def test_other_errors_propagate(monkeypatch):
    set_fake_aws_env(monkeypatch)
    with mock_aws():
        import boto3
        from botocore.exceptions import ClientError

        missing = boto3.resource("dynamodb", region_name="us-east-1").Table("does-not-exist")
        with pytest.raises(ClientError):
            SeenStore(missing).claim(job(), NOW)


def test_seed_takes_over_recent_pending_but_not_sent(table):
    store = SeenStore(table)
    store.claim(job("1"), NOW)                      # crashed run left this pending
    store.claim(job("2"), NOW)
    store.mark_sent([job("2")], NOW)                # this one was really emailed
    later = NOW + timedelta(minutes=1)
    assert store.claim(job("1"), later, take_over_pending=True) is True
    assert store.claim(job("2"), later, take_over_pending=True) is False
