import json
from pathlib import Path

import pytest

from job_alert.config import Filters

FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


@pytest.fixture
def filters() -> Filters:
    return Filters(
        include_keywords=("new grad", "junior", "software engineer", "entry level"),
        exclude_keywords=("senior", "sr", "staff", "principal", "manager"),
        locations_include=("united states", "new york"),
        locations_exclude=("canada", "uk", "london"),
        allow_remote=True,
        match_us_states=True,
    )
