from datetime import datetime, timezone

import pytest
import requests
import responses

from job_alert.models import Company
from job_alert.sources import Source, SourceError, get_source, provider_names, register

from conftest import load_fixture

GH = Company("greenhouse", "stripe", "Stripe")
LV = Company("lever", "palantir", "Palantir")
AB = Company("ashby", "ramp", "Ramp")


def test_registry_has_all_providers():
    assert {"greenhouse", "lever", "ashby"} <= provider_names()
    with pytest.raises(KeyError, match="unknown provider"):
        get_source("workday")


def test_register_rejects_duplicates_and_nameless():
    class Dup(Source):
        name = "greenhouse"
        def url(self, c): return ""
        def parse(self, p, c): return []

    class Nameless(Dup):
        name = ""

    with pytest.raises(ValueError, match="twice"):
        register(Dup)
    with pytest.raises(ValueError, match="must set"):
        register(Nameless)


class TestGreenhouse:
    def test_parse(self):
        jobs = get_source("greenhouse").parse(load_fixture("greenhouse_jobs.json"), GH)
        assert [j.job_id for j in jobs] == ["1001", "1002", "1003"]  # bad rows skipped

        first = jobs[0]
        assert first.title == "Software Engineer, New Grad"
        assert first.company == "Stripe"
        assert first.url == "https://stripe.com/jobs/search?gh_jid=1001"
        assert first.locations == ("New York, NY",)
        assert first.dedup_key == "greenhouse#stripe#1001"
        assert first.posted_at == datetime(2026, 12, 1, 15, 0, tzinfo=timezone.utc)

    def test_fallbacks(self):
        jobs = get_source("greenhouse").parse(load_fixture("greenhouse_jobs.json"), GH)
        remote, odd = jobs[1], jobs[2]
        assert remote.remote is True
        assert remote.posted_at == datetime(2026, 12, 11, 9, 0, tzinfo=timezone.utc)  # updated_at
        assert odd.title == "Junior Software Engineer"
        assert odd.locations == () and odd.posted_at is None

    def test_bad_shape(self):
        with pytest.raises(SourceError):
            get_source("greenhouse").parse({"jobs": "nope"}, GH)
        with pytest.raises(SourceError):
            get_source("greenhouse").parse([], GH)


class TestLever:
    def test_parse(self):
        jobs = get_source("lever").parse(load_fixture("lever_postings.json"), LV)
        assert len(jobs) == 3  # the non-object row is skipped
        assert jobs[2].url == "" and jobs[2].locations == ()
        first = jobs[0]
        assert first.title == "Software Engineer - New Grad (US)"
        assert first.locations == ("New York, NY", "Palo Alto, CA")  # de-duplicated
        assert first.remote is False
        assert first.posted_at == datetime(2025, 12, 13, tzinfo=timezone.utc)
        assert first.url.startswith("https://jobs.lever.co/palantir/")

    def test_remote_and_single_location(self):
        jobs = get_source("lever").parse(load_fixture("lever_postings.json"), LV)
        assert jobs[1].remote is True
        assert jobs[1].locations == ("Remote",)

    def test_bad_shape(self):
        with pytest.raises(SourceError):
            get_source("lever").parse({"ok": False}, LV)


class TestAshby:
    def test_parse(self):
        jobs = get_source("ashby").parse(load_fixture("ashby_job_board.json"), AB)
        assert [j.job_id for j in jobs] == ["34413f8d-26bf-4bbc-8ade-eb309a0e2245", "remote-2"]
        first = jobs[0]
        assert first.title == "Software Engineer, Security, Cloud"
        assert first.locations == ("New York, NY (HQ)", "Remote (Canada)", "Remote (US)")
        assert first.remote is True
        assert first.posted_at.year == 2026

    def test_workplace_type_remote_and_apply_url_fallback(self):
        jobs = get_source("ashby").parse(load_fixture("ashby_job_board.json"), AB)
        assert jobs[1].remote is True
        assert jobs[1].url.endswith("/application")


class TestFetch:
    @responses.activate
    def test_fetch_uses_url_and_parses(self):
        responses.get(
            "https://api.ashbyhq.com/posting-api/job-board/ramp",
            json=load_fixture("ashby_job_board.json"),
        )
        jobs = get_source("ashby").fetch(AB, requests.Session(), timeout=5)
        assert len(jobs) == 2
        assert responses.calls[0].request.headers["User-Agent"].startswith("job-alert/")

    @responses.activate
    def test_lever_url_has_mode_json(self):
        responses.get(
            "https://api.lever.co/v0/postings/palantir",
            match=[responses.matchers.query_param_matcher({"mode": "json"})],
            json=[],
        )
        assert get_source("lever").fetch(LV, requests.Session(), timeout=5) == []

    @responses.activate
    def test_http_error_raises(self):
        responses.get("https://boards-api.greenhouse.io/v1/boards/stripe/jobs", status=404)
        with pytest.raises(requests.HTTPError):
            get_source("greenhouse").fetch(GH, requests.Session(), timeout=5)

    @responses.activate
    def test_non_json_raises_source_error(self):
        responses.get("https://boards-api.greenhouse.io/v1/boards/stripe/jobs", body="<html>")
        with pytest.raises(SourceError, match="not JSON"):
            get_source("greenhouse").fetch(GH, requests.Session(), timeout=5)

    def test_board_is_url_encoded(self):
        url = get_source("greenhouse").url(Company("greenhouse", "a/b?c", "X"))
        assert url == "https://boards-api.greenhouse.io/v1/boards/a%2Fb%3Fc/jobs"
