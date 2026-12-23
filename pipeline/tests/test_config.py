import csv
import json

import pytest
from axis_pipeline.config import (
    load_commodities,
    load_countries,
    load_hs_map,
    load_sources,
)
from axis_pipeline.paths import samples_dir
from pydantic import ValidationError


def test_seed_watched_list_loads():
    cfg = load_commodities()
    assert len(cfg.codes) == 12
    groups = {c.group for c in cfg.codes}
    assert groups == {"oils", "pharma", "chips"}
    for group in groups:
        assert sum(c.group == group for c in cfg.codes) == 4
    assert next(c for c in cfg.codes if c.hs6 == "151110").group == "oils"


def test_five_digit_code_fails_naming_it(tmp_path):
    path = tmp_path / "commodities.yaml"
    path.write_text('hs_revision: HS17\ncodes:\n  - {hs6: "15111", group: oils, label: x}\n')
    with pytest.raises(ValidationError, match="15111"):
        load_commodities(path)


def test_duplicate_code_fails(tmp_path):
    path = tmp_path / "commodities.yaml"
    path.write_text(
        "hs_revision: HS17\ncodes:\n"
        '  - {hs6: "151110", group: oils, label: a}\n'
        '  - {hs6: "151110", group: oils, label: b}\n'
    )
    with pytest.raises(ValidationError, match="listed twice"):
        load_commodities(path)


def test_unknown_group_fails(tmp_path):
    path = tmp_path / "commodities.yaml"
    path.write_text('hs_revision: HS17\ncodes:\n  - {hs6: "151110", group: metals, label: x}\n')
    with pytest.raises(ValidationError):
        load_commodities(path)


def test_every_watched_code_has_a_concordance_entry():
    mapped = {row["hs17"] for row in load_hs_map()}
    assert set(load_commodities().hs6_codes) <= mapped


def test_every_sample_country_has_config_metadata():
    """Every country code used in the sample trade rows is in the country file and countries.csv."""
    baci = samples_dir() / "baci"
    with open(baci / "country_codes_V202601.csv", newline="") as handle:
        code_to_iso3 = {r["country_code"]: r["country_iso3"] for r in csv.DictReader(handle)}
    used: set[str] = set()
    for path in baci.glob("BACI_HS17_Y*.csv"):
        with open(path, newline="") as handle:
            for row in csv.DictReader(handle):
                used |= {row["i"], row["j"]}
    for path in (samples_dir() / "comtrade").glob("IND_M_*.json"):
        for row in json.loads(path.read_text())["data"]:
            used |= {str(row["reporterCode"]), str(row["partnerCode"])}
    used -= {"999", "0"}  # deliberate reject cases: unknown code, World aggregate
    configured = {row["iso3"] for row in load_countries()}
    assert used <= set(code_to_iso3), used - set(code_to_iso3)
    assert {code_to_iso3[c] for c in used} <= configured


def test_sources_config_has_publish_date_for_current_release():
    cfg = load_sources()
    assert cfg.india_code == "699"
    assert cfg.baci_release in cfg.baci_published
    assert cfg.baci_url(cfg.baci_release).endswith(f"BACI_HS17_{cfg.baci_release}.zip")


def test_metrics_config_loads_defaults():
    from axis_pipeline.config import load_metrics

    cfg = load_metrics()
    t = cfg.thresholds()
    assert (t.hhi_moderate, t.hhi_high) == (0.15, 0.25)
    assert t.major_source_share == 0.05
    assert t.trend_window_years == 5
    assert t.min_quantity_coverage == 0.9


METRICS_YAML = """hhi_bands: {{moderate: {moderate}, high: {high}}}
major_source_share: 0.05
trend_window_years: 5
min_quantity_coverage: 0.9
"""


@pytest.mark.parametrize(
    ("moderate", "high", "message"),
    [(0.25, 0.15, "out of order"), (0.15, 0.15, "out of order"), (-0.1, 0.25, "greater than"),
     (0.15, 1.5, "less than or equal")],
)
def test_metrics_config_rejects_bad_bands(tmp_path, moderate, high, message):
    from axis_pipeline.config import load_metrics

    path = tmp_path / "metrics.yaml"
    path.write_text(METRICS_YAML.format(moderate=moderate, high=high))
    with pytest.raises(ValidationError, match=message):
        load_metrics(path)
