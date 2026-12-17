"""Title and location filtering.

Matching works on normalized text: lowercase, with punctuation turned into spaces,
then compared as whole words. "Sr. Software Engineer" becomes "sr software engineer",
so the keyword "sr" matches it but "eng" does not match "engineer".
"""

from __future__ import annotations

import re

from .config import Filters
from .models import Job

_NON_WORD = re.compile(r"[^a-z0-9+#]+")
# "Staff+" / "Senior++" mean "staff" / "senior"; only one-letter words keep their
# plus signs, so "C++" still matches the keyword "c++".
_TRAILING_PLUS = re.compile(r"(?<![a-z0-9])([a-z0-9]{2,})\++(?![a-z0-9])")

US_STATE_NAMES = (
    "alabama", "alaska", "arizona", "arkansas", "california", "colorado", "connecticut",
    "delaware", "florida", "georgia", "hawaii", "idaho", "illinois", "indiana", "iowa",
    "kansas", "kentucky", "louisiana", "maine", "maryland", "massachusetts", "michigan",
    "minnesota", "mississippi", "missouri", "montana", "nebraska", "nevada",
    "new hampshire", "new jersey", "new mexico", "new york", "north carolina",
    "north dakota", "ohio", "oklahoma", "oregon", "pennsylvania", "rhode island",
    "south carolina", "south dakota", "tennessee", "texas", "utah", "vermont", "virginia",
    "washington", "west virginia", "wisconsin", "wyoming", "district of columbia",
)
US_STATE_CODES = frozenset(
    "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV "
    "NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC".split()
)
# "City, ST" with an uppercase two-letter code; case-sensitive on purpose so that
# words like "in" or "or" never count as Indiana or Oregon.
_STATE_CODE = re.compile(r",\s*([A-Z]{2})\b")


def normalize(text: str) -> str:
    text = _NON_WORD.sub(" ", text.lower())
    return " ".join(_TRAILING_PLUS.sub(r"\1", text).split())


def contains_phrase(text: str, phrase: str) -> bool:
    """Whole-word phrase match on normalized text."""
    phrase = normalize(phrase)
    return bool(phrase) and f" {phrase} " in f" {normalize(text)} "


def title_matches(title: str, filters: Filters) -> bool:
    if any(contains_phrase(title, kw) for kw in filters.exclude_keywords):
        return False
    return any(contains_phrase(title, kw) for kw in filters.include_keywords)


def looks_like_us_state(location: str) -> bool:
    if any(code in US_STATE_CODES for code in _STATE_CODE.findall(location)):
        return True
    return any(contains_phrase(location, name) for name in US_STATE_NAMES)


def _location_ok(location: str, filters: Filters) -> bool:
    if any(contains_phrase(location, ex) for ex in filters.locations_exclude):
        return False
    if any(contains_phrase(location, inc) for inc in filters.locations_include):
        return True
    if filters.allow_remote and contains_phrase(location, "remote"):
        return True
    return filters.match_us_states and looks_like_us_state(location)


def location_matches(job: Job, filters: Filters) -> bool:
    restricting = bool(filters.locations_include) or filters.match_us_states
    if not restricting and not filters.locations_exclude:
        return True

    if any(_location_ok(loc, filters) for loc in job.locations):
        return True

    # A board-level "remote" flag counts unless every listed location is excluded
    # (e.g. isRemote=true with only "London, UK" listed and "uk" excluded).
    if job.remote and filters.allow_remote:
        return not job.locations or any(
            not any(contains_phrase(loc, ex) for ex in filters.locations_exclude)
            for loc in job.locations
        )

    # No locations listed at all: only pass when nothing restricts location.
    return not restricting and not job.locations


def job_matches(job: Job, filters: Filters) -> bool:
    return title_matches(job.title, filters) and location_matches(job, filters)
