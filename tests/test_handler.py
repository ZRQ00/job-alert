"""End-to-end runs with HTTP mocked by `responses` and AWS mocked by moto."""

import json

import pytest
import requests
import responses
from moto import mock_aws
from moto.core import DEFAULT_ACCOUNT_ID
from moto.sesv2.models import sesv2_backends

from job_alert import handler
from job_alert.config import parse_config
from job_alert.dedup import SeenStore
from job_alert.notifier import SesNotifier

from aws_helpers import REGION, SENDER, TABLE, create_table, set_fake_aws_env, verify_sender
from conftest import load_fixture

GH_URL = "https://boards-api.greenhouse.io/v1/boards/stripe/jobs"
LV_URL = "https://api.lever.co/v0/postings/palantir"
AB_URL = "https://api.ashbyhq.com/posting-api/job-board/ramp"

RAW_CONFIG = {
    "companies": [
        {"provider": "greenhouse", "board": "stripe", "name": "Stripe"},
        {"provider": "lever", "board": "palantir", "name": "Palantir"},
        {"provider": "ashby", "board": "ramp", "name": "Ramp"},
    ],
    "filters": {
        "include_keywords": ["new grad", "junior", "software engineer"],
        "exclude_keywords": ["senior", "manager"],
        "locations": {"allow_remote": True, "match_us_states": True,
                      "include": ["united states"], "exclude": ["canada"]},
    },
}
# Expected matches across the three fixtures:
#   greenhouse 1001 "Software Engineer, New Grad" (NY)        -> yes
#   greenhouse 1002 "Senior Software Engineer"                -> excluded keyword
#   greenhouse 1003 "Junior Software Engineer", no location   -> no location, filtered
#   lever      6ed7 "Software Engineer - New Grad (US)" (NY)  -> yes
#   lever      ...2 "Forward Deployed Engineer"               -> no include keyword
#   ashby      3441 "Software Engineer, Security, Cloud"      -> yes (NY / Remote US)
#   ashby  remote-2 "Junior Data Engineer", remote            -> yes
EXPECTED_NEW = 4


def sent_messages():
    return sesv2_backends[DEFAULT_ACCOUNT_ID][REGION].core_backend.sent_messages


@pytest.fixture
def aws(monkeypatch):
    set_fake_aws_env(monkeypatch)
    with mock_aws():
        table = create_table()
        ses = verify_sender()
        yield table, ses


@pytest.fixture
def boards():
    with responses.RequestsMock() as rsps:
        rsps.get(GH_URL, json=load_fixture("greenhouse_jobs.json"))
        rsps.get(LV_URL, json=load_fixture("lever_postings.json"))
        rsps.get(AB_URL, json=load_fixture("ashby_job_board.json"))
        yield rsps


def make(aws_pair):
    table, ses = aws_pair
    cfg = parse_config(RAW_CONFIG)
    return cfg, SeenStore(table, cfg.seen_ttl_days), SesNotifier(ses, SENDER, SENDER, max_jobs=50)


def test_first_run_emails_new_matches(aws, boards):
    cfg, store, notifier = make(aws)
    result = handler.run(cfg, requests.Session(), store, notifier)

    assert result.fetched == 3 + 3 + 2
    assert len(result.new) == EXPECTED_NEW
    assert result.emailed and result.failed_sources == []
    assert len(sent_messages()) == 1

    statuses = {i["pk"]: i["status"] for i in aws[0].scan()["Items"]}
    assert len(statuses) == EXPECTED_NEW and set(statuses.values()) == {"sent"}
    assert "greenhouse#stripe#1001" in statuses


def test_second_run_sends_nothing(aws, boards):
    cfg, store, notifier = make(aws)
    handler.run(cfg, requests.Session(), store, notifier)
    result = handler.run(cfg, requests.Session(), store, notifier)

    assert result.new == [] and not result.emailed
    assert len(sent_messages()) == 1  # still just the first email


def test_one_board_failing_does_not_stop_others(aws):
    cfg, store, notifier = make(aws)
    with responses.RequestsMock() as rsps:
        rsps.get(GH_URL, status=503)
        rsps.get(LV_URL, body=requests.ConnectionError("boom"))
        rsps.get(AB_URL, json=load_fixture("ashby_job_board.json"))
        result = handler.run(cfg, requests.Session(), store, notifier)

    assert result.failed_sources == ["greenhouse/stripe", "lever/palantir"]
    assert len(result.new) == 2 and result.emailed
    body = sent_messages()[0]
    assert "greenhouse/stripe" in json.dumps(body.__dict__, default=str)


def test_all_boards_failing_raises(aws):
    cfg, store, notifier = make(aws)
    with responses.RequestsMock() as rsps:
        for url in (GH_URL, LV_URL, AB_URL):
            rsps.get(url, status=500)
        with pytest.raises(handler.AllSourcesFailed):
            handler.run(cfg, requests.Session(), store, notifier)


def test_email_failure_leaves_jobs_pending_for_retry(aws, boards, monkeypatch):
    cfg, store, notifier = make(aws)

    def broken_send(*a, **kw):
        raise RuntimeError("SES throttled")

    monkeypatch.setattr(notifier, "send_digest", broken_send)
    with pytest.raises(RuntimeError, match="SES throttled"):
        handler.run(cfg, requests.Session(), store, notifier)

    statuses = {i["status"] for i in aws[0].scan()["Items"]}
    assert statuses == {"pending"}  # nothing marked sent, so a later run will retry


def test_seed_marks_sent_without_email(aws, boards):
    cfg, store, notifier = make(aws)
    result = handler.run(cfg, requests.Session(), store, notifier, seed=True)
    assert len(result.new) == EXPECTED_NEW and not result.emailed
    assert sent_messages() == []
    assert {i["status"] for i in aws[0].scan()["Items"]} == {"sent"}


def test_duplicate_listing_in_one_run_is_claimed_once(aws):
    cfg, store, notifier = make(aws)
    payload = load_fixture("greenhouse_jobs.json")
    payload["jobs"].append(payload["jobs"][0])
    with responses.RequestsMock() as rsps:
        rsps.get(GH_URL, json=payload)
        rsps.get(LV_URL, json=[])
        rsps.get(AB_URL, json={"jobs": []})
        result = handler.run(cfg, requests.Session(), store, notifier)
    assert [j.job_id for j in result.new] == ["1001"]


def test_dry_run_touches_no_aws(boards):
    cfg = parse_config(RAW_CONFIG)
    result = handler.run(cfg, requests.Session(), None, None, dry_run=True)
    assert len(result.new) == EXPECTED_NEW and not result.emailed


class TestLambdaHandler:
    def test_env_wiring_and_summary(self, aws, boards, monkeypatch, tmp_path):
        cfg_file = tmp_path / "config.yaml"
        cfg_file.write_text(json.dumps(RAW_CONFIG))  # JSON is valid YAML
        monkeypatch.setenv("CONFIG_PATH", str(cfg_file))
        monkeypatch.setenv("TABLE_NAME", TABLE)
        monkeypatch.setenv("SENDER_EMAIL", SENDER)
        monkeypatch.delenv("DRY_RUN", raising=False)
        monkeypatch.setattr(handler, "_session", None)

        out = handler.lambda_handler({"source": "scheduler"}, None)
        assert out["new"] == EXPECTED_NEW and out["emailed"] is True
        assert out["dry_run"] is False and out["seed"] is False

    def test_dry_run_env_needs_no_aws_vars(self, boards, monkeypatch, tmp_path):
        cfg_file = tmp_path / "config.yaml"
        cfg_file.write_text(json.dumps(RAW_CONFIG))
        monkeypatch.setenv("CONFIG_PATH", str(cfg_file))
        monkeypatch.setenv("DRY_RUN", "true")
        for var in ("TABLE_NAME", "SENDER_EMAIL"):
            monkeypatch.delenv(var, raising=False)
        monkeypatch.setattr(handler, "_session", None)

        out = handler.lambda_handler({}, None)
        assert out["dry_run"] is True and out["new"] == EXPECTED_NEW

    def test_sample_event_file_is_valid(self):
        from pathlib import Path
        event = json.loads((Path(__file__).parent.parent / "events" / "scheduled.json").read_text())
        assert isinstance(event, dict)


def test_metrics_line_is_emf(capsys, boards):
    handler.run(parse_config(RAW_CONFIG), requests.Session(), None, None, dry_run=True)
    line = [l for l in capsys.readouterr().out.splitlines() if l.startswith("{")][-1]
    emf = json.loads(line)
    assert emf["_aws"]["CloudWatchMetrics"][0]["Namespace"] == "JobAlert"
    assert emf["NewJobs"] == EXPECTED_NEW and emf["FailedSources"] == 0


def test_boards_are_fetched_in_parallel(monkeypatch):
    """Each board sleeps 0.3 s; 3 boards in parallel must finish well under 0.9 s."""
    import threading
    import time as _time

    active, peak = 0, 0
    lock = threading.Lock()

    def slow_fetch(company, session, timeout):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        _time.sleep(0.3)
        with lock:
            active -= 1
        return []

    monkeypatch.setattr(handler, "_fetch_one", slow_fetch)
    start = _time.monotonic()
    handler.collect_jobs(parse_config(RAW_CONFIG), requests.Session(), handler.RunResult())
    assert _time.monotonic() - start < 0.8
    assert peak == 3


def test_seed_after_crash_marks_pending_jobs_sent(aws, boards, monkeypatch):
    """A run claims jobs then dies before emailing; an immediate seed must still
    mark them sent, or the next scheduled run would email the whole backlog."""
    cfg, store, notifier = make(aws)
    monkeypatch.setattr(notifier, "send_digest", lambda *a, **k: (_ for _ in ()).throw(MemoryError()))
    with pytest.raises(MemoryError):
        handler.run(cfg, requests.Session(), store, notifier)
    monkeypatch.undo()

    result = handler.run(cfg, requests.Session(), store, notifier, seed=True)
    assert len(result.new) == EXPECTED_NEW and not result.emailed
    assert {i["status"] for i in aws[0].scan()["Items"]} == {"sent"}


def test_test_email_sends_sample_and_leaves_table_alone(aws, boards):
    cfg, store, notifier = make(aws)
    result = handler.run(cfg, requests.Session(), None, notifier, test_email=True)
    assert result.emailed and len(sent_messages()) == 1
    assert aws[0].scan()["Items"] == []          # nothing claimed or marked sent
    # A normal run afterwards still sees every job as new.
    assert len(handler.run(cfg, requests.Session(), store, notifier).new) == EXPECTED_NEW
