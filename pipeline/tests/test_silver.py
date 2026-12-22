from datetime import date

import pytest
from axis_pipeline.ingest.bronze import read_manifest
from axis_pipeline.ingest.run import run_ingest
from axis_pipeline.transforms.runner import build_silver, fact_trade_as_of, read_table
from helpers import at, land_baci, write_baci_dir


def rows(lake, table):
    return read_table(lake, table).to_pylist()


def one(lake, **match):
    found = [r for r in rows(lake, "fact_trade") if all(r[k] == v for k, v in match.items())]
    assert len(found) == 1, found
    return found[0]


# -- units -------------------------------------------------------------------------------


def test_baci_value_from_thousands_and_tonnes(tmp_path, lake):
    land_baci(lake, write_baci_dir(tmp_path / "b", [(2023, 360, 699, 151110, "4820.4", "5100.2")]))
    build_silver(lake)
    row = one(lake, hs6="151110", period="2023")
    assert row["value_usd"] == pytest.approx(4820400)
    assert row["quantity_t"] == pytest.approx(5100.2)
    assert row["granularity"] == "year"
    assert row["period_start"] == date(2023, 1, 1)


def test_comtrade_weight_from_kilograms(sample_lake):
    row = one(sample_lake, source="comtrade", hs6="151110", period="2023-06", exporter_iso3="IDN")
    assert row["quantity_t"] == pytest.approx(12500)
    assert row["granularity"] == "month"
    assert row["period_start"] == date(2023, 6, 1)


def test_missing_quantity_is_null_and_row_kept(sample_lake):
    baci = one(sample_lake, source="baci", hs6="854231", period="2021", exporter_iso3="TWN")
    assert baci["quantity_t"] is None and baci["value_usd"] > 0
    comtrade = one(sample_lake, source="comtrade", hs6="854231", period="2023-06")
    assert comtrade["quantity_t"] is None


# -- rejects ------------------------------------------------------------------------------


def test_negative_value_is_rejected(sample_lake):
    rejects = [r for r in rows(sample_lake, "rejects") if r["reason"] == "negative_value"]
    assert [r["record"] for r in rejects] == ["2023|170|699|151110|-10.000|12.000"]
    assert not [r for r in rows(sample_lake, "fact_trade") if r["exporter_iso3"] == "COL"]


def test_world_partner_is_rejected_as_aggregate(sample_lake):
    reasons = [r["reason"] for r in rows(sample_lake, "rejects") if r["source"] == "comtrade"]
    assert reasons == ["aggregate_partner", "aggregate_partner"]


def test_bad_period_is_rejected(tmp_path, lake):
    directory = write_baci_dir(tmp_path / "b", [(2023, 360, 699, 151110, "1.0", "1.0")])
    with open(directory / "BACI_HS17_Y2023_V202601.csv", "a") as handle:
        handle.write("20x3,458,699,151110,1.0,1.0\r\n")
    land_baci(lake, directory)
    result = build_silver(lake)
    assert result.rejects[("fact_trade", "bad_period")] == 1


# -- scope and shape ----------------------------------------------------------------------


def test_both_sources_side_by_side(sample_lake):
    baci = one(sample_lake, source="baci", hs6="151110", period="2023", exporter_iso3="IDN")
    comtrade = one(sample_lake, source="comtrade", hs6="151110", period="2023-06",
                   exporter_iso3="IDN")
    assert (baci["granularity"], comtrade["granularity"]) == ("year", "month")


def test_fact_trade_is_india_imports_of_watched_codes_only(sample_lake):
    facts = rows(sample_lake, "fact_trade")
    assert {r["importer_iso3"] for r in facts} == {"IND"}
    assert {r["hs6"] for r in facts} <= {r["hs6"] for r in rows(sample_lake, "dim_commodity")}
    assert not [r for r in facts if r["hs6"] in ("120190", "100590", "270112")]


def test_world_exports_of_watched_codes_kept_for_supply(sample_lake):
    supply = rows(sample_lake, "fact_export_supply")
    assert any(r["exporter_iso3"] == "MYS" and r["importer_iso3"] == "PAK" and r["hs6"] == "151110"
               for r in supply)
    assert all(r["hs6"] == "151110" and r["importer_iso3"] != "IND" for r in supply)
    assert not [r for r in supply if r["importer_iso3"] == "CHN" and r["exporter_iso3"] == "BRA"]


def test_rows_trace_to_one_landed_file(sample_lake):
    manifest = [e for e in read_manifest(sample_lake) if e.get("kind") in ("release_zip", "data")]
    for row in rows(sample_lake, "fact_trade"):
        matches = [
            e for e in manifest
            if e["source"] == row["source"] and e["run_id"] == row["run_id"]
            and e["release"] == row["release"]
            and (row["source"] == "baci" or e["period"] == row["period"])
        ]
        assert len(matches) == 1, row
        assert row["published_at"] is not None and row["ingested_at"] is not None


# -- idempotency and point in time --------------------------------------------------------


def test_rerun_keeps_row_count_and_earliest_ingested_at(lake):
    run_ingest(lake, ["baci", "comtrade"], sample=True, now=at("2025-02-01T06:00:00"))
    first = build_silver(lake).rows
    run_ingest(lake, ["baci", "comtrade"], sample=True, now=at("2025-03-01T06:00:00"))
    second = build_silver(lake).rows
    # The rejects table is a per-run log (a re-landed file is checked again); facts must not grow.
    first.pop("rejects"), second.pop("rejects")
    assert first == second
    assert len([e for e in read_manifest(lake) if e["source"] == "baci"]) == 2  # landed twice
    ingested = {r["ingested_at"].isoformat() for r in rows(lake, "fact_trade")}
    assert ingested == {"2025-02-01T06:00:00"}


def test_as_of_query_excludes_later_ingests(lake):
    # Fetch times are set by the test clock; only their order matters here.
    run_ingest(lake, ["baci", "comtrade"], sample=True, periods=["2023-05"],
               now=at("2022-03-01T00:00:00"))
    build_silver(lake)
    run_ingest(lake, ["comtrade"], sample=True, now=at("2023-09-01T00:00:00"))
    build_silver(lake)

    known = fact_trade_as_of(lake, date(2022, 4, 28)).to_pylist()
    assert known and all(r["ingested_at"].date() <= date(2022, 4, 28) for r in known)
    assert {r["period"] for r in known if r["source"] == "comtrade"} == {"2023-05"}
    everything = rows(lake, "fact_trade")
    assert {r["period"] for r in everything if r["source"] == "comtrade"} == {"2023-05", "2023-06"}


@pytest.mark.parametrize("text", ["2023-08-14T00:00:00", "2023-08-14T00:00:00Z",
                                  "2023-08-14T05:30:00+05:30", "2023-08-14T00:00:00.000"])
def test_release_times_normalise_to_utc(text):
    from axis_pipeline.transforms.runner import _ts

    assert _ts(text) == "2023-08-14 00:00:00"
