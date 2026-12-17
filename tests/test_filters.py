import pytest

from job_alert.config import Filters
from job_alert.filters import (
    contains_phrase,
    job_matches,
    location_matches,
    looks_like_us_state,
    title_matches,
)
from job_alert.models import Job


def make_job(title="Software Engineer", locations=("New York, NY",), remote=False):
    return Job(
        provider="greenhouse", board="acme", company="Acme", job_id="1",
        title=title, url="https://example.com/1", locations=tuple(locations), remote=remote,
    )


class TestPhraseMatching:
    def test_whole_words_only(self):
        assert contains_phrase("Software Engineer", "engineer")
        assert not contains_phrase("Software Engineer", "eng")

    def test_punctuation_and_case_ignored(self):
        assert contains_phrase("Sr. Software Engineer", "sr")
        assert contains_phrase("Software Engineer - New-Grad", "new grad")
        assert contains_phrase("SOFTWARE ENGINEER", "software engineer")

    def test_trailing_plus_is_dropped_except_one_letter_words(self):
        assert contains_phrase("Software Engineer, Staff+", "staff")
        assert contains_phrase("Senior++ Engineer", "senior")
        assert contains_phrase("C++ Developer", "c++")
        assert not contains_phrase("C++ Developer", "c")

    def test_empty_phrase_never_matches(self):
        assert not contains_phrase("anything", "  ")


class TestTitle:
    @pytest.mark.parametrize("title", [
        "Software Engineer, New Grad",
        "Junior Backend Developer",
        "Software Engineer I",
        "Entry-Level Software Engineer",
    ])
    def test_included(self, title, filters):
        assert title_matches(title, filters)

    @pytest.mark.parametrize("title", [
        "Senior Software Engineer",
        "Sr. Software Engineer",
        "Staff Software Engineer, Infra",
        "Engineering Manager",
        "Principal Engineer",
    ])
    def test_excluded_wins_over_included(self, title, filters):
        assert not title_matches(title, filters)

    def test_no_include_keyword(self, filters):
        assert not title_matches("Account Executive", filters)

    def test_exclude_is_whole_word(self, filters):
        # "staff" must not knock out "Staffing Software Engineer"
        assert title_matches("Staffing Platform Software Engineer", filters)


class TestLocation:
    def test_include_list(self, filters):
        assert location_matches(make_job(locations=["New York City"]), filters)

    def test_us_state_code(self, filters):
        assert location_matches(make_job(locations=["Austin, TX"]), filters)

    def test_us_state_name(self, filters):
        assert location_matches(make_job(locations=["Remote - California"]), filters)

    def test_lowercase_words_are_not_state_codes(self):
        assert not looks_like_us_state("Remote in Canada, or Mexico")
        assert looks_like_us_state("Seattle, WA")

    def test_remote_text(self, filters):
        assert location_matches(make_job(locations=["Remote"]), filters)

    def test_remote_in_excluded_country(self, filters):
        assert not location_matches(make_job(locations=["Remote (Canada)"]), filters)

    def test_any_location_can_pass(self, filters):
        job = make_job(locations=["London, UK", "Remote (US)"])
        assert location_matches(job, filters)

    def test_foreign_only(self, filters):
        assert not location_matches(make_job(locations=["London, UK"]), filters)
        assert not location_matches(make_job(locations=["Berlin, Germany"]), filters)

    def test_remote_flag_without_location(self, filters):
        assert location_matches(make_job(locations=[], remote=True), filters)

    def test_remote_flag_with_only_excluded_locations(self, filters):
        assert not location_matches(make_job(locations=["London"], remote=True), filters)

    def test_remote_flag_ignored_when_remote_disallowed(self, filters):
        f = Filters(**{**filters.__dict__, "allow_remote": False})
        assert not location_matches(make_job(locations=["Berlin"], remote=True), f)
        assert not location_matches(make_job(locations=["Remote"]), f)

    def test_no_location_filter_accepts_all(self):
        f = Filters(include_keywords=("engineer",))
        assert location_matches(make_job(locations=["Tokyo, Japan"]), f)
        assert location_matches(make_job(locations=[]), f)

    def test_no_locations_listed_with_restriction(self, filters):
        assert not location_matches(make_job(locations=[]), filters)


def test_job_matches_needs_both(filters):
    assert job_matches(make_job("Software Engineer, New Grad", ["Remote (US)"]), filters)
    assert not job_matches(make_job("Software Engineer, New Grad", ["London"]), filters)
    assert not job_matches(make_job("Senior Software Engineer", ["New York"]), filters)


@pytest.mark.parametrize("title", [
    "Software Engineer, Staff+",
    "Software Engineer II",
    "Software Engineer Intern",
    "Software Engineering Internship, Summer 2027",
    "Software Engineer Co-op",
])
def test_shipped_config_excludes(title):
    from job_alert.config import load_config
    cfg = load_config()
    assert not title_matches(title, cfg.filters)


@pytest.mark.parametrize("title", [
    "Software Engineer, New Grad",
    "Software Engineer I",
    "Junior Backend Engineer",
    "Software Engineer, Internal Tools",   # "internal" is not "intern"
])
def test_shipped_config_includes(title):
    from job_alert.config import load_config
    assert title_matches(title, load_config().filters)
