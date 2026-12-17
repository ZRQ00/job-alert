import pytest

from job_alert.config import DEFAULT_CONFIG_PATH, ConfigError, load_config, parse_config
from job_alert.sources import provider_names

VALID = {
    "companies": [{"provider": "greenhouse", "board": "stripe", "name": "Stripe"}],
    "filters": {"include_keywords": ["New Grad"], "locations": {"include": ["Remote"]}},
}


def test_shipped_config_is_valid():
    cfg = load_config(DEFAULT_CONFIG_PATH, known_providers=provider_names())
    assert cfg.companies
    assert cfg.filters.include_keywords


def test_keywords_lowercased_and_defaults():
    cfg = parse_config(VALID)
    assert cfg.filters.include_keywords == ("new grad",)
    assert cfg.filters.allow_remote is True
    assert cfg.seen_ttl_days == 60
    assert cfg.companies[0].name == "Stripe"


def test_name_defaults_to_board():
    raw = {**VALID, "companies": [{"provider": "lever", "board": "plaid"}]}
    assert parse_config(raw).companies[0].name == "plaid"


@pytest.mark.parametrize("raw, message", [
    ({}, "companies"),
    ({**VALID, "companies": [{"provider": "greenhouse"}]}, "board"),
    ({**VALID, "filters": {}}, "include_keywords"),
    ({**VALID, "filters": {"include_keywords": "new grad"}}, "list"),
    ({**VALID, "settings": {"seen_ttl_days": 0}}, "positive"),
    ({**VALID, "settings": {"max_concurrent_requests": 100}}, "1-32"),
    ({**VALID, "companies": VALID["companies"] * 2}, "duplicate"),
])
def test_invalid(raw, message):
    with pytest.raises(ConfigError, match=message):
        parse_config(raw)


def test_unknown_provider():
    raw = {**VALID, "companies": [{"provider": "workday", "board": "x"}]}
    with pytest.raises(ConfigError, match="unknown provider 'workday'"):
        parse_config(raw, known_providers={"greenhouse", "lever"})


def test_missing_file(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "nope.yaml")
