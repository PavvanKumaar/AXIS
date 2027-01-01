"""config/events.yaml and config/event_countries.csv (event-ingestion task 1.1)."""

from __future__ import annotations

import csv
import importlib.util

import pytest
import yaml
from axis_pipeline.config import (
    load_commodities,
    load_countries,
    load_event_countries,
    load_events,
)
from axis_pipeline.paths import config_dir, repo_root, samples_dir
from pydantic import ValidationError


def _raw() -> dict:
    return yaml.safe_load((config_dir() / "events.yaml").read_text())


def _write(tmp_path, raw: dict):
    path = tmp_path / "events.yaml"
    path.write_text(yaml.safe_dump(raw))
    return path


def _script():
    path = repo_root() / "scripts" / "event_countries.py"
    spec = importlib.util.spec_from_file_location("event_countries", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- events.yaml -----------------------------------------------------------------------------


def test_checked_in_config_loads_with_the_design_defaults():
    cfg = load_events()
    assert cfg.gdacs.event_types == ["EQ", "TC", "FL", "VO", "DR", "WF"]
    assert cfg.gdacs.alert_levels == ["green", "orange", "red"]
    assert cfg.gdacs.first_lookback_days == 30
    assert cfg.usgs.min_magnitude == 4.5
    assert (cfg.window.overlap_hours, cfg.window.first_lookback_days) == (6, 7)
    assert cfg.gdelt.max_records == 250
    assert cfg.gdelt.min_interval_seconds == 60
    assert cfg.extract.model == "openai/gpt-oss-120b"
    assert cfg.extract.key_env == "GROQ_API_KEY"
    assert cfg.extract.prompt == "events_v1"
    extract = cfg.extract
    assert (extract.batch_size, extract.max_articles_per_run, extract.max_age_hours) == (10, 300, 72)
    assert cfg.extract.requests_per_minute < 30
    assert (cfg.dedup.distance_km, cfg.dedup.window_hours, cfg.dedup.policy_window_days) == (100, 72, 180)
    assert cfg.severity.gdacs == {"green": "low", "orange": "medium", "red": "high"}
    assert cfg.severity.pager["yellow"] == "medium"
    assert (cfg.severity.magnitude_bands.medium, cfg.severity.magnitude_bands.high) == (6.0, 7.0)


def test_commodity_keywords_cover_exactly_the_watched_groups():
    groups = {c.group for c in load_commodities().codes}
    assert set(load_events().gdelt.commodity_keywords) == groups


def test_every_setting_is_commented_as_an_axis_default():
    text = (config_dir() / "events.yaml").read_text()
    assert text.count("AXIS default") >= 10


def test_unknown_top_level_key_is_rejected(tmp_path):
    raw = _raw()
    raw["gemini"] = {"model": "x"}
    with pytest.raises(ValidationError, match="gemini"):
        load_events(_write(tmp_path, raw))


def test_unknown_nested_key_is_rejected(tmp_path):
    raw = _raw()
    raw["extract"]["temprature"] = 0
    with pytest.raises(ValidationError, match="temprature"):
        load_events(_write(tmp_path, raw))


@pytest.mark.parametrize(("section", "key"), [
    ("extract", "max_articles_per_run"),
    ("extract", "batch_size"),
    ("extract", "requests_per_day"),
    ("gdelt", "max_kept_per_run"),
    ("gdacs", "first_lookback_days"),
])
@pytest.mark.parametrize("value", [0, -5])
def test_non_positive_cap_is_rejected(tmp_path, section, key, value):
    raw = _raw()
    raw[section][key] = value
    with pytest.raises(ValidationError, match=key):
        load_events(_write(tmp_path, raw))


def test_out_of_order_magnitude_bands_are_rejected(tmp_path):
    raw = _raw()
    raw["severity"]["magnitude_bands"] = {"medium": 7.0, "high": 6.0}
    with pytest.raises(ValidationError, match="out of order"):
        load_events(_write(tmp_path, raw))


def test_missing_severity_mapping_is_rejected(tmp_path):
    raw = _raw()
    del raw["severity"]["pager"]["yellow"]
    with pytest.raises(ValidationError, match="yellow"):
        load_events(_write(tmp_path, raw))


def test_bad_gdacs_type_and_prompt_name_are_rejected(tmp_path):
    raw = _raw()
    raw["gdacs"]["event_types"] = ["EQ", "XX"]
    with pytest.raises(ValidationError):
        load_events(_write(tmp_path, raw))
    raw = _raw()
    raw["extract"]["prompt"] = "events-latest"
    with pytest.raises(ValidationError, match="events_v1"):
        load_events(_write(tmp_path, raw))


def test_gdelt_page_size_cannot_exceed_the_api_limit(tmp_path):
    raw = _raw()
    raw["gdelt"]["max_records"] = 500
    with pytest.raises(ValidationError, match="max_records"):
        load_events(_write(tmp_path, raw))


# --- event_countries.csv ---------------------------------------------------------------------


def test_every_trade_country_is_in_the_event_reference():
    event = load_event_countries().iso3_codes
    missing = {row["iso3"] for row in load_countries()} - event
    assert not missing


@pytest.mark.parametrize(("text", "iso3"), [
    ("Alaska", "USA"),
    ("CA", "USA"),
    ("South Korea", "KOR"),
    ("Taiwan", "TWN"),
    ("Ivory Coast", "CIV"),
    ("Côte d'Ivoire", "CIV"),
    ("UK", "GBR"),
    ("Russian Federation", "RUS"),
    ("  united   states ", "USA"),
    ("Solomon Islands", "SLB"),
    ("Georgia", "GEO"),
])
def test_names_and_aliases_resolve(text, iso3):
    assert load_event_countries().lookup(text) == iso3


@pytest.mark.parametrize("text", ["ca", "Mid-Atlantic Ridge", "Other Asia, nes", ""])
def test_codes_are_case_sensitive_and_unknown_text_is_none(text):
    assert load_event_countries().lookup(text) is None


def test_no_aggregates_or_former_states_and_taiwan_is_twn():
    countries = load_event_countries()
    assert countries.names["TWN"] == "Taiwan"
    assert not {"S19", "R20", "ZA1", "SUN", "CSK", "DDR", "ANT", "SCG"} & countries.iso3_codes
    assert all(len(code) == 3 and code.isalpha() and code.isupper() for code in countries.iso3_codes)
    assert not any(name.endswith(", nes") or "(..." in name for name in countries.names.values())


def test_names_are_repaired_utf8():
    text = (config_dir() / "event_countries.csv").read_text(encoding="utf-8")
    assert "Ã" not in text
    assert "Côte d'Ivoire" in text


def test_ambiguous_country_names_are_real_names():
    countries = load_event_countries()
    for name in load_events().gdelt.ambiguous_country_names:
        assert countries.lookup(name), name


def test_duplicate_alias_across_countries_is_rejected(tmp_path):
    (tmp_path / "event_countries.csv").write_text(
        "iso3,name,aliases\nAAA,Alpha,Shared\nBBB,Beta,shared\n")
    with pytest.raises(ValueError, match="names both AAA and BBB"):
        load_event_countries(tmp_path)


def test_script_reproduces_the_checked_in_rows_from_baci():
    """The generator, run on the sample BACI country file, gives the same rows as the CSV."""
    script = _script()
    rows = script.build(script.read_rows(samples_dir() / "baci" / "country_codes_V202601.csv"))
    with open(config_dir() / "event_countries.csv", newline="", encoding="utf-8") as handle:
        checked_in = {row["iso3"]: row for row in csv.DictReader(handle)}
    assert rows
    for row in rows:
        assert checked_in[row["iso3"]] == row


def _baci(code: str, name: str, iso3: str) -> dict[str, str]:
    return {"country_code": code, "country_name": name, "country_iso2": "", "country_iso3": iso3}


def test_script_drops_aggregates_and_keeps_taiwan(tmp_path):
    script = _script()
    rows = script.build([
        _baci("490", "Other Asia, nes", "S19"),
        _baci("697", "Europe EFTA, nes", "R20"),
        _baci("280", "Fed. Rep. of Germany (...1990)", "DEU"),
        _baci("384", "Côte d'Ivoire".encode().decode("latin-1"), "CIV"),  # double-encoded, as in BACI
    ])
    assert [(r["iso3"], r["name"]) for r in rows] == [("CIV", "Côte d'Ivoire"), ("TWN", "Taiwan")]
    script.write(rows, tmp_path / "event_countries.csv")
    assert load_event_countries(tmp_path).lookup("Ivory Coast") == "CIV"
