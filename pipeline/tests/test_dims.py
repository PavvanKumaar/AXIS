import re

import pytest
from axis_pipeline.transforms.runner import build_silver, read_table
from helpers import land_baci, write_baci_dir

COUNTRIES = [
    ("0", "World", "", "WLD"),
    ("360", "Indonesia", "ID", "IDN"),
    ("699", "India", "IN", "IND"),
    ("899", "Areas, nes", "", "R99"),
]


def build(tmp_path, lake, trade, countries=None):
    land_baci(lake, write_baci_dir(tmp_path / "baci", trade, countries=countries))
    return build_silver(lake)


def rows(lake, table):
    return read_table(lake, table).to_pylist()


def test_india_resolves_from_699(tmp_path, lake):
    build(tmp_path, lake, [(2023, 360, 699, 151110, "10.000", "1.000")], COUNTRIES)
    india = next(r for r in rows(lake, "dim_country") if r["source_code"] == "699")
    assert (india["iso3"], india["name"], india["region"]) == ("IND", "India", "South Asia")
    assert india["source"] == "baci" and india["release"] == "V202601"
    assert india["ingested_at"] is not None


def test_aggregates_are_rejected_not_countries(tmp_path, lake):
    result = build(tmp_path, lake, [(2023, 360, 699, 151110, "10.000", "1.000")], COUNTRIES)
    assert {r["iso3"] for r in rows(lake, "dim_country")} == {"IDN", "IND"}
    rejected = [r for r in rows(lake, "rejects") if r["target"] == "dim_country"]
    assert {(r["reason"], r["record"]) for r in rejected} == {
        ("aggregate_partner", "0|World"), ("aggregate_partner", "899|Areas, nes")}
    assert result.rejects[("dim_country", "aggregate_partner")] == 2


def test_unmapped_country_code_is_rejected(tmp_path, lake):
    build(tmp_path, lake, [
        (2023, 360, 699, 151110, "10.000", "1.000"),
        (2023, 555, 699, 151110, "20.000", "2.000"),
    ], COUNTRIES)
    [reject] = [r for r in rows(lake, "rejects") if r["target"] == "fact_trade"]
    assert reject["reason"] == "unknown_country_code"
    assert reject["record"].split("|")[1] == "555"
    assert len(rows(lake, "fact_trade")) == 1


def test_watched_code_has_group_and_product_file_description(sample_lake):
    by_code = {r["hs6"]: r for r in rows(sample_lake, "dim_commodity")}
    assert len(by_code) == 12
    palm = by_code["151110"]
    assert palm["commodity_group"] == "oils"
    assert palm["hs_revision"] == "HS17"
    assert palm["description"].startswith("Vegetable oils; palm oil and its fractions, crude")
    assert palm["release"] == "V202601"


def test_adding_a_code_adds_a_row(tmp_path, lake, config_copy):
    yaml_path = config_copy / "commodities.yaml"
    original = yaml_path.read_text()
    yaml_path.write_text(re.sub(r"\n  - \{hs6: \"151211\".*", "", original))
    trade = [(2023, 360, 699, 151110, "10.000", "1.000"), (2023, 804, 699, 151211, "30.000", "3.000")]
    build(tmp_path, lake, trade)
    assert "151211" not in {r["hs6"] for r in rows(lake, "dim_commodity")}
    assert "151211" not in {r["hs6"] for r in rows(lake, "fact_trade")}

    yaml_path.write_text(original)
    build_silver(lake)
    assert "151211" in {r["hs6"] for r in rows(lake, "dim_commodity")}
    assert "151211" in {r["hs6"] for r in rows(lake, "fact_trade")}


def test_watched_code_missing_from_product_file_fails(tmp_path, lake):
    products = [("151110", "Vegetable oils; palm oil, crude")]
    land_baci(lake, write_baci_dir(tmp_path / "baci", [(2023, 360, 699, 151110, "1.0", "1.0")],
                                   products=products))
    with pytest.raises(ValueError, match="151190"):
        build_silver(lake)
