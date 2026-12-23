"""The Spark runner gives the same tables as the DuckDB runner (spec: databricks-processing)."""

from __future__ import annotations

import datetime as dt
import math
import shutil
from pathlib import Path

import pyarrow.parquet as pq
import pytest
from axis_pipeline.ingest.run import run_ingest
from axis_pipeline.transforms import spark_runner
from axis_pipeline.transforms.runner import SQL_DIR, build_silver, gold_path, silver_path
from helpers import at, land_comtrade, sample_comtrade

pytestmark = pytest.mark.spark

SILVER = ("dim_country", "dim_commodity", "fact_trade_version", "fact_trade",
          "fact_export_supply_version", "fact_export_supply", "fact_trade_reported_total", "rejects")
GOLD = ("gold_exposure",)
TOLERANCE = 1e-9


def duckdb_rows(lake: Path, layer: str, table: str) -> list[dict]:
    path = silver_path(lake, table) if layer == "silver" else gold_path(lake, table)
    return pq.read_table(path).to_pylist()


def spark_rows(spark, output: Path, layer: str, table: str) -> list[dict]:
    return spark.read.parquet(str(output / layer / table)).toArrow().to_pylist()


def _sort_key(row: dict):
    key = []
    for name in sorted(row):
        value = row[name]
        if isinstance(value, float):
            value = round(value, 6)
        key.append((value is None, "" if value is None else str(value)))
    return key


def _same(a, b) -> bool:
    if isinstance(a, float) or isinstance(b, float):
        if a is None or b is None:
            return a is b
        return math.isclose(a, b, rel_tol=TOLERANCE, abs_tol=TOLERANCE)
    if isinstance(a, dt.datetime) and isinstance(b, dt.datetime):
        return a.replace(tzinfo=None) == b.replace(tzinfo=None)
    return a == b


def assert_tables_match(duck: list[dict], spark: list[dict], table: str) -> None:
    assert len(duck) == len(spark), f"{table}: {len(duck)} rows in DuckDB, {len(spark)} in Spark"
    if not duck:
        return
    assert list(duck[0]) == list(spark[0]), f"{table}: columns differ: {list(duck[0])} vs {list(spark[0])}"
    for i, (a, b) in enumerate(zip(sorted(duck, key=_sort_key), sorted(spark, key=_sort_key), strict=True)):
        differing = [c for c in a if not _same(a[c], b[c])]
        assert not differing, f"{table}: first differing row {i} in {differing}: duckdb={a} spark={b}"


def compare_all(spark, duck_lake: Path, output: Path) -> None:
    for layer, tables in (("silver", SILVER), ("gold", GOLD)):
        for table in tables:
            assert_tables_match(duckdb_rows(duck_lake, layer, table),
                                spark_rows(spark, output, layer, table), table)


@pytest.fixture(scope="module")
def both_builds(tmp_path_factory, spark):
    """One sample ingest, built by both runners."""
    lake = tmp_path_factory.mktemp("parity") / "lake"
    assert run_ingest(lake, ["baci", "comtrade"], sample=True, now=at("2026-02-01T06:00:00")).ok
    duck = build_silver(lake)
    output = lake.parent / "spark"
    sparked = spark_runner.build(lake, spark, output=output)
    return lake, output, duck, sparked


def test_every_table_matches(spark, both_builds):
    lake, output, _, _ = both_builds
    compare_all(spark, lake, output)


def test_build_reports_match(both_builds):
    _, _, duck, sparked = both_builds
    assert duck.rows == sparked.rows
    assert duck.gold_rows == sparked.gold_rows
    assert duck.rejects == sparked.rejects
    assert duck.zero_totals == sparked.zero_totals
    assert dict(duck.rejects_value) == pytest.approx(dict(sparked.rejects_value))


def test_a_broken_sql_file_is_caught(spark, both_builds, tmp_path):
    lake, _, _, _ = both_builds
    broken = tmp_path / "sql"
    shutil.copytree(SQL_DIR, broken)
    gold = broken / "gold_exposure.sql"
    text = gold.read_text()
    assert "* 100 END AS share_change_pp" in text
    gold.write_text(text.replace("* 100 END AS share_change_pp", "* 10 END AS share_change_pp"))
    output = tmp_path / "spark"
    spark_runner.build(lake, spark, output=output, sql_dir=broken)
    with pytest.raises(AssertionError, match=r"gold_exposure: first differing row .*share_change_pp"):
        compare_all(spark, lake, output)


def test_spark_runner_is_idempotent_and_appends_revisions(spark, tmp_path):
    lake = tmp_path / "lake"
    output = tmp_path / "spark"
    assert run_ingest(lake, ["baci", "comtrade"], sample=True, periods=["2023-05"],
                      now=at("2026-02-01T00:00:00")).ok
    first = spark_runner.build(lake, spark, output=output)
    before = spark_rows(spark, output, "silver", "fact_trade_version")

    second = spark_runner.build(lake, spark, output=output)
    assert second.rows == first.rows and second.gold_rows == first.gold_rows
    after = spark_rows(spark, output, "silver", "fact_trade_version")
    assert sorted(after, key=_sort_key) == sorted(before, key=_sort_key)  # same rows, same ingested_at

    revised = sample_comtrade("2023-05")
    for r in revised["data"]:
        if r["partnerCode"] == 360 and r["cmdCode"] == "151110":
            r["primaryValue"] = 12345.0
    land_comtrade(lake, "2023-05", revised["data"], release="2026-03-01T00:00:00",
                  now=at("2026-04-01T00:00:00"))
    third = spark_runner.build(lake, spark, output=output)
    named = len([r for r in revised["data"] if r["partnerCode"] != 0])
    assert third.rows["fact_trade_version"] == first.rows["fact_trade_version"] + named
    versions = spark_rows(spark, output, "silver", "fact_trade_version")
    kept = [r for r in versions if r["ingested_at"] == dt.datetime(2026, 2, 1)]
    assert sorted(kept, key=_sort_key) == sorted(before, key=_sort_key)  # earlier versions untouched
    idn = [r for r in spark_rows(spark, output, "silver", "fact_trade")
           if r["source"] == "comtrade" and r["exporter_iso3"] == "IDN" and r["hs6"] == "151110"]
    assert [r["value_usd"] for r in idn] == [12345.0]


def test_spark_command_builds_parquet(spark, tmp_path, capsys):
    from axis_pipeline.cli import spark_main

    lake = tmp_path / "lake"
    assert run_ingest(lake, ["baci", "comtrade"], sample=True, now=at("2026-02-01T06:00:00")).ok
    assert spark_main(["build", "--lake", str(lake), "--output", str(tmp_path / "out")]) == 0
    out = capsys.readouterr().out
    assert "gold_exposure                   180 rows" in out
    assert len(spark_rows(spark, tmp_path / "out", "gold", "gold_exposure")) == 180


def test_spark_command_rejects_catalog_and_output_together(tmp_path):
    from axis_pipeline.cli import spark_main

    with pytest.raises(SystemExit):
        spark_main(["build", "--lake", str(tmp_path), "--catalog", "axis", "--output", str(tmp_path)])
