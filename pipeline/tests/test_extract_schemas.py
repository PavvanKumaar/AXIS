"""The extractor's models, strict JSON schema and prompt (event-extraction spec, task 2.1)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from axis_pipeline.config import load_event_countries, load_events
from axis_pipeline.extract.schemas import (
    EVENT_TYPES,
    SCHEMA_KEYWORDS,
    STATUSES,
    ArticleIn,
    ArticleResult,
    check_batch,
    check_result,
    load_prompt,
    response_format,
    strict_schema,
)
from pydantic import ValidationError

KNOWN = load_event_countries().iso3_codes


def _result(**overrides) -> dict:
    base = {
        "article_id": "a1", "relevant": True, "event_type": "export_ban", "countries": ["IDN"],
        "affected_countries": [], "commodity_groups": ["oils"], "status": "announced",
        "status_date": "2026-12-29",
        "severity": "high", "confidence": 0.9, "reason": "Indonesia announced a ban.",
    }
    return {**base, **overrides}


def _not_relevant(article_id: str = "a2") -> dict:
    return {"article_id": article_id, "relevant": False, "event_type": None, "countries": [],
            "affected_countries": [], "commodity_groups": [], "status": None, "status_date": None,
            "severity": None,
            "confidence": 0.95, "reason": "Natural hazard."}


def _objects(node):
    if isinstance(node, dict):
        if node.get("type") == "object":
            yield node
        for value in node.values():
            yield from _objects(value)
    elif isinstance(node, list):
        for value in node:
            yield from _objects(value)


def _keys(node, names: bool = False):
    """Every schema keyword used, skipping the field names under `properties`."""
    if isinstance(node, dict):
        for key, value in node.items():
            if not names:
                yield key
            yield from _keys(value, names=not names and key == "properties")
    elif isinstance(node, list):
        for value in node:
            yield from _keys(value)


# --- The strict schema ---------------------------------------------------------------------

def test_every_object_is_closed_and_requires_every_field():
    schema = strict_schema()
    objects = list(_objects(schema))
    assert len(objects) == 2  # the batch and the result
    for obj in objects:
        assert obj["additionalProperties"] is False
        assert obj["required"] == list(obj["properties"])


def test_schema_fields_match_the_result_model():
    result = strict_schema()["properties"]["results"]["items"]
    assert list(result["properties"]) == list(ArticleResult.model_fields)
    assert set(result["required"]) == set(ArticleResult.model_fields)


def test_schema_uses_only_plain_keywords_and_no_refs():
    schema = strict_schema()
    assert set(_keys(schema)) <= SCHEMA_KEYWORDS
    assert "$ref" not in json.dumps(schema)


def test_optional_fields_are_nullable_not_omitted():
    props = strict_schema()["properties"]["results"]["items"]["properties"]
    for name in ("event_type", "status", "status_date", "severity", "reason"):
        assert {"type": "null"} in props[name]["anyOf"], name
    for name in ("article_id", "relevant", "countries", "affected_countries", "commodity_groups",
                 "confidence"):
        assert "anyOf" not in props[name], name


def test_schema_enums_are_the_fixed_lists():
    props = strict_schema()["properties"]["results"]["items"]["properties"]
    assert props["event_type"]["anyOf"][0]["enum"] == list(EVENT_TYPES)
    assert props["status"]["anyOf"][0]["enum"] == list(STATUSES)
    assert props["commodity_groups"]["items"]["enum"] == ["oils", "pharma", "chips"]
    assert EVENT_TYPES == ("export_ban", "import_restriction", "tariff", "strike",
                           "port_closure", "conflict", "shortage")
    assert STATUSES == ("announced", "narrowed", "widened", "effective", "lifted")


def test_response_format_is_strict_json_schema():
    fmt = response_format()
    assert fmt["type"] == "json_schema"
    assert fmt["json_schema"]["strict"] is True
    assert fmt["json_schema"]["schema"] == strict_schema()


# --- Validating one result -----------------------------------------------------------------

def test_valid_result_passes():
    checked = check_result(_result(), KNOWN)
    assert checked.result.countries == ["IDN"]
    assert checked.dropped_countries == ()


def test_unknown_country_code_is_dropped_and_flagged():
    checked = check_result(_result(countries=["IDN", "XXX"]), KNOWN)
    assert checked.result.countries == ["IDN"]
    assert checked.dropped_countries == ("XXX",)


def test_origin_and_affected_countries_are_kept_apart():
    data = _result(event_type="tariff", countries=["USA"], affected_countries=["CHN"],
                   commodity_groups=["chips"], status="widened", status_date=None)
    checked = check_result(data, KNOWN)
    assert checked.result.countries == ["USA"]
    assert checked.result.affected_countries == ["CHN"]


def test_unknown_affected_country_is_dropped_and_flagged():
    checked = check_result(_result(countries=["IDN", "XXX"], affected_countries=["IND", "YYY",
                                                                                 "XXX"]), KNOWN)
    assert checked.result.countries == ["IDN"]
    assert checked.result.affected_countries == ["IND"]
    assert checked.dropped_countries == ("XXX", "YYY")


def test_affected_country_that_is_also_the_origin_is_kept_as_origin_only():
    checked = check_result(_result(countries=["IDN"], affected_countries=["IDN", "IND"]), KNOWN)
    assert checked.result.countries == ["IDN"]
    assert checked.result.affected_countries == ["IND"]
    assert checked.dropped_countries == ()


def test_affected_countries_must_be_iso3_codes():
    with pytest.raises(ValidationError, match="ISO3"):
        check_result(_result(affected_countries=["China"]), KNOWN)


def test_country_codes_are_upper_cased_and_deduplicated():
    checked = check_result(_result(countries=["idn", "IDN", " mys "]), KNOWN)
    assert checked.result.countries == ["IDN", "MYS"]


@pytest.mark.parametrize("countries", [["Indonesia"], ["ID"], [""]])
def test_country_must_be_an_iso3_code(countries):
    with pytest.raises(ValidationError, match="ISO3"):
        check_result(_result(countries=countries), KNOWN)


@pytest.mark.parametrize(("field", "value"), [
    ("event_type", "earthquake"),
    ("status", "proposed"),
    ("severity", "extreme"),
    ("commodity_groups", ["steel"]),
])
def test_bad_enum_is_rejected(field, value):
    with pytest.raises(ValidationError):
        check_result(_result(**{field: value}), KNOWN)


@pytest.mark.parametrize("confidence", [-0.01, 1.01, 2])
def test_confidence_outside_0_to_1_is_rejected(confidence):
    with pytest.raises(ValidationError, match="confidence"):
        check_result(_result(confidence=confidence), KNOWN)


@pytest.mark.parametrize("confidence", [0, 0.5, 1])
def test_confidence_bounds_are_inclusive(confidence):
    assert check_result(_result(confidence=confidence), KNOWN).result.confidence == confidence


@pytest.mark.parametrize("value", ["29 December 2026", "2026-12-29T00:00:00Z", "2026-02-30"])
def test_status_date_must_be_an_iso_date(value):
    with pytest.raises(ValidationError, match="status_date"):
        check_result(_result(status_date=value), KNOWN)


def test_missing_field_is_rejected():
    data = _result()
    del data["reason"]
    with pytest.raises(ValidationError, match="reason"):
        check_result(data, KNOWN)


def test_extra_field_is_rejected():
    with pytest.raises(ValidationError, match="extra"):
        check_result(_result(article_text="..."), KNOWN)


def test_not_relevant_needs_no_event_fields():
    checked = check_result(_not_relevant(), KNOWN)
    assert checked.result.relevant is False
    assert checked.result.event_type is None


@pytest.mark.parametrize(("overrides", "message"), [
    ({"event_type": None}, "event_type"),
    ({"severity": None}, "severity"),
    ({"status": None}, "needs a status"),
    ({"event_type": "strike", "status": "announced"}, "no status"),
    ({"event_type": "shortage", "status": None, "status_date": "2026-12-29"}, "no status"),
])
def test_relevant_result_fields_must_agree(overrides, message):
    with pytest.raises(ValidationError, match=message):
        check_result(_result(**overrides), KNOWN)


def test_non_policy_result_has_no_status():
    data = _result(event_type="strike", status=None, status_date=None, severity="medium")
    assert check_result(data, KNOWN).result.status is None


# --- Validating a batch answer -------------------------------------------------------------

def test_batch_keeps_valid_results_and_leaves_missing_pending():
    answer = json.dumps({"results": [_result(), _not_relevant("a2")]})
    check = check_batch(answer, ["a1", "a2", "a3"], KNOWN)
    assert [c.result.article_id for c in check.results] == ["a1", "a2"]
    assert check.missing == ["a3"]


def test_batch_discards_results_for_ids_not_sent():
    check = check_batch({"results": [_result(), _result(article_id="zz")]}, ["a1"], KNOWN)
    assert [c.result.article_id for c in check.results] == ["a1"]
    assert check.unexpected == ["zz"]


def test_invalid_result_stays_pending_without_rejecting_the_batch():
    answer = {"results": [_result(confidence=3), _not_relevant("a2")]}
    check = check_batch(answer, ["a1", "a2"], KNOWN)
    assert [c.result.article_id for c in check.results] == ["a2"]
    assert check.missing == ["a1"]
    assert len(check.invalid) == 1 and check.invalid[0].startswith("a1: confidence")


def test_duplicate_result_keeps_the_first():
    answer = {"results": [_result(), _result(severity="low")]}
    check = check_batch(answer, ["a1"], KNOWN)
    assert [c.result.severity for c in check.results] == ["high"]
    assert check.invalid == ["a1: more than one result"]


@pytest.mark.parametrize("answer", ["not json", '{"answer": []}', '{"results": "x"}', "[]"])
def test_answer_that_is_not_a_batch_raises(answer):
    with pytest.raises(ValidationError):
        check_batch(answer, ["a1"], KNOWN)


# --- The request article model -------------------------------------------------------------

def test_article_in_holds_only_public_headline_fields():
    assert list(ArticleIn.model_fields) == ["article_id", "title", "domain", "language", "seendate"]
    with pytest.raises(ValidationError):
        ArticleIn(article_id="a1", title="t", domain="d", language="English",
                  seendate="20261229T000000Z", url="https://x")


# --- The prompt ----------------------------------------------------------------------------

def test_configured_prompt_loads_and_its_file_name_is_the_version():
    name = load_events().extract.prompt
    prompt = load_prompt(name)
    assert prompt.version == name == "events_v1"
    assert prompt.text


def test_prompt_version_comes_from_the_file_name(tmp_path: Path):
    (tmp_path / "events_v7.md").write_text("Classify headlines.\n")
    prompt = load_prompt("events_v7", tmp_path)
    assert prompt.version == "events_v7"
    assert prompt.text == "Classify headlines."


def test_empty_prompt_is_refused(tmp_path: Path):
    (tmp_path / "events_v2.md").write_text("  \n")
    with pytest.raises(ValueError, match="empty"):
        load_prompt("events_v2", tmp_path)


def test_prompt_covers_the_rules():
    text = load_prompt("events_v1").text
    for word in (*EVENT_TYPES, *STATUSES, "oils", "pharma", "chips", "ISO 3166-1 alpha-3",
                 "affected_countries", "every buyer",
                 "YYYY-MM-DD", "earthquake", "mulls", "considers", "not relevant"):
        assert word in text, word
