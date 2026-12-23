from datetime import date

import pytest
from axis_pipeline.ingest.bronze import read_manifest
from axis_pipeline.ingest.run import run_ingest
from axis_pipeline.transforms.runner import build_silver, fact_trade_as_of, read_table
from helpers import (
    at,
    comtrade_row,
    land_baci,
    land_comtrade,
    sample_baci_dir,
    sample_comtrade,
    write_baci_dir,
)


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


def test_world_partner_is_a_reported_total_not_a_reject(sample_lake):
    assert not [r for r in rows(sample_lake, "rejects") if r["source"] == "comtrade"]
    totals = [r for r in rows(sample_lake, "fact_trade_reported_total")
              if r["hs6"] == "151110" and r["period"] == "2023-05"]
    assert len(totals) == 1
    total = totals[0]
    assert total["importer_iso3"] == "IND" and total["source"] == "comtrade"
    assert total["value_usd"] == pytest.approx(690138425.86)
    assert total["release"] and total["published_at"] and total["ingested_at"] and total["run_id"]
    assert not [r for r in rows(sample_lake, "fact_trade") if r["exporter_iso3"] is None]


def test_other_aggregate_partners_are_still_rejected(tmp_path, lake):
    land_baci(lake, sample_baci_dir(tmp_path / "b"))
    land_comtrade(lake, "2023-05", [comtrade_row(97, "151110", 1500000.0),
                                    comtrade_row(97, "150710", 10.0)])
    result = build_silver(lake)
    assert result.rejects[("fact_trade", "aggregate_partner")] == 2
    assert result.rejects_value[("fact_trade", "aggregate_partner")] == pytest.approx(1500010.0)
    assert "aggregate_partner" in result.report() and "1,500,010.00 USD" in result.report()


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
    run_ingest(lake, ["baci", "comtrade"], sample=True, now=at("2026-02-01T06:00:00"))
    first = build_silver(lake).rows
    # force: land a second copy of the same BACI release (a re-run would otherwise skip it)
    run_ingest(lake, ["baci", "comtrade"], sample=True, now=at("2026-03-01T06:00:00"), force=True)
    second = build_silver(lake)
    # Identical data adds no versions, no facts and no rejects.
    assert first == second.rows
    assert sum(second.rejects.values()) == 2
    assert len([e for e in read_manifest(lake) if e["source"] == "baci"]) == 2  # landed twice
    ingested = {r["ingested_at"].isoformat() for r in rows(lake, "fact_trade")}
    assert ingested == {"2026-02-01T06:00:00"}


def test_as_of_query_excludes_later_ingests(lake):
    run_ingest(lake, ["baci", "comtrade"], sample=True, periods=["2023-05"],
               now=at("2026-02-01T00:00:00"))
    build_silver(lake)
    run_ingest(lake, ["comtrade"], sample=True, now=at("2026-03-01T00:00:00"))
    build_silver(lake)

    known = fact_trade_as_of(lake, date(2026, 2, 15)).to_pylist()
    assert known and all(r["ingested_at"].date() <= date(2026, 2, 15) for r in known)
    assert {r["period"] for r in known if r["source"] == "comtrade"} == {"2023-05"}
    everything = rows(lake, "fact_trade")
    assert {r["period"] for r in everything if r["source"] == "comtrade"} == {"2023-05", "2023-06"}


def _idn_palm_may(table):
    found = [r for r in table if r["source"] == "comtrade" and r["exporter_iso3"] == "IDN"
             and r["hs6"] == "151110" and r["period"] == "2023-05"]
    assert len(found) == 1, found
    return found[0]


def test_as_of_query_returns_the_value_known_at_the_cutoff(lake):
    """Original landed 1 Feb; a revision published 1 Mar is received 1 Apr."""
    run_ingest(lake, ["baci", "comtrade"], sample=True, periods=["2023-05"],
               now=at("2026-02-01T00:00:00"))
    build_silver(lake)
    revised = sample_comtrade("2023-05")
    for r in revised["data"]:
        if r["partnerCode"] == 360 and r["cmdCode"] == "151110":
            r["primaryValue"] = 12345.0
    land_comtrade(lake, "2023-05", revised["data"], release="2026-03-01T00:00:00",
                  now=at("2026-04-01T00:00:00"))
    build_silver(lake)

    value = lambda day: _idn_palm_may(fact_trade_as_of(lake, day).to_pylist())["value_usd"]  # noqa: E731
    assert value(date(2026, 2, 15)) == pytest.approx(459524577.59)
    assert value(date(2026, 3, 15)) == pytest.approx(459524577.59)
    assert value(date(2026, 4, 2)) == pytest.approx(12345)
    assert _idn_palm_may(rows(lake, "fact_trade"))["value_usd"] == pytest.approx(12345)
    versions = [r for r in rows(lake, "fact_trade_version") if r["exporter_iso3"] == "IDN"
                and r["hs6"] == "151110" and r["period"] == "2023-05"]
    assert sorted(r["value_usd"] for r in versions) == pytest.approx([12345, 459524577.59])
    assert {r["ingested_at"].date() for r in versions} == {date(2026, 2, 1), date(2026, 4, 1)}


def test_revision_adds_a_version_and_identical_rerun_adds_nothing(lake):
    run_ingest(lake, ["baci", "comtrade"], sample=True, periods=["2023-05"],
               now=at("2026-02-01T00:00:00"))
    base = build_silver(lake).rows["fact_trade_version"]
    again = build_silver(lake).rows["fact_trade_version"]
    assert again == base
    revised = sample_comtrade("2023-05")
    revised["data"][0]["primaryValue"] = 120.0
    land_comtrade(lake, "2023-05", revised["data"], release="2026-03-01T00:00:00",
                  now=at("2026-04-01T00:00:00"))
    # A new release is a new version of every named flow in the month (5 in the sample),
    # and the current view keeps only the newest.
    assert build_silver(lake).rows["fact_trade_version"] == base + 5
    assert _idn_palm_may(rows(lake, "fact_trade"))["value_usd"] == 120.0


def test_key_dropped_in_a_newer_copy_of_the_release(tmp_path, lake):
    full = sample_baci_dir(tmp_path / "full")
    land_baci(lake, full, now=at("2026-02-01T00:00:00"))
    build_silver(lake)
    tha = {"source": "baci", "exporter_iso3": "THA", "hs6": "151110", "period": "2024"}
    assert one(lake, **tha)

    trimmed = sample_baci_dir(tmp_path / "trimmed", drop=("2024", "764", "699", "151110"))
    land_baci(lake, trimmed, now=at("2026-03-01T00:00:00"))
    build_silver(lake)
    assert not [r for r in rows(lake, "fact_trade") if all(r[k] == v for k, v in tha.items())]
    history = [r for r in rows(lake, "fact_trade_version") if all(r[k] == v for k, v in tha.items())]
    assert len(history) == 1 and history[0]["ingested_at"].date() == date(2026, 2, 1)


def test_reject_is_held_once_when_its_file_lands_twice(tmp_path, lake):
    directory = write_baci_dir(tmp_path / "b", [(2023, 360, 699, 151110, "1.0", "1.0"),
                                                (2023, 999, 699, 151110, "2.0", "1.0")])
    land_baci(lake, directory, now=at("2026-02-01T00:00:00"))
    land_baci(lake, directory, now=at("2026-03-01T00:00:00"))
    result = build_silver(lake)
    unknown = [r for r in rows(lake, "rejects") if r["reason"] == "unknown_country_code"]
    assert len(unknown) == 1
    assert result.rejects[("fact_trade", "unknown_country_code")] == 1
    assert result.rejects_value[("fact_trade", "unknown_country_code")] == pytest.approx(2000)


@pytest.mark.parametrize("text", ["2023-08-14T00:00:00", "2023-08-14T00:00:00Z",
                                  "2023-08-14T05:30:00+05:30", "2023-08-14T00:00:00.000"])
def test_release_times_normalise_to_utc(text):
    from axis_pipeline.transforms.runner import _ts

    assert _ts(text) == "2023-08-14 00:00:00"
