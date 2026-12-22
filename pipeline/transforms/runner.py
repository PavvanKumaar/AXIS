"""Build the silver tables from the bronze layer with DuckDB.

The rules live in transforms/sql/*.sql. Each file is one SELECT, kept to SQL that DuckDB and
Spark SQL both accept. This runner only loads staging tables, wraps each file as a temp view,
and reads and writes Parquet. Phase 2 runs the same files with spark.sql.
"""

from __future__ import annotations

import os
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import duckdb
import pyarrow as pa
from axis_pipeline.config import CommodityConfig, load_commodities, load_metrics
from axis_pipeline.metrics.exposure import Thresholds
from axis_pipeline.transforms.staging import Staging, metrics_table, references, stage, ts

_ts = ts  # kept for callers of the Phase 1 name

SQL_DIR = Path(__file__).parent / "sql"
TRADE_TABLES = ("fact_trade", "fact_export_supply")
TRADE_SCHEMA = """
    source VARCHAR, exporter_iso3 VARCHAR, importer_iso3 VARCHAR, hs6 VARCHAR, period VARCHAR,
    granularity VARCHAR, period_start DATE, value_usd DOUBLE, quantity_t DOUBLE,
    release VARCHAR, published_at TIMESTAMP, ingested_at TIMESTAMP, run_id VARCHAR
"""


@dataclass
class BuildResult:
    rows: dict[str, int] = field(default_factory=dict)
    rejects: Counter = field(default_factory=Counter)  # (target, reason) -> count
    rejects_value: Counter = field(default_factory=Counter)  # (target, reason) -> USD
    rejects_by_run: Counter = field(default_factory=Counter)  # run_id -> count
    gold_rows: dict[str, int] = field(default_factory=dict)
    zero_totals: list[tuple[str, int]] = field(default_factory=list)  # (hs6, year) with a zero total

    def report(self) -> str:
        lines = ["silver tables:"]
        lines += [f"  {table:<26} {count:>8} rows" for table, count in self.rows.items()]
        if self.gold_rows:
            lines.append("gold tables:")
            lines += [f"  {table:<26} {count:>8} rows" for table, count in self.gold_rows.items()]
            lines += [f"  zero_total: HS {hs6} {year} has rows but no value; no shares published"
                      for hs6, year in self.zero_totals]
        lines.append(f"rejects: {sum(self.rejects.values())} "
                     f"(value {sum(self.rejects_value.values()):,.2f} USD)")
        lines += [f"  {t:<20} {r:<24} {n:>6}  {self.rejects_value[(t, r)]:>18,.2f} USD"
                  for (t, r), n in sorted(self.rejects.items())]
        lines += [f"  run {run}: {n} rejected" for run, n in sorted(self.rejects_by_run.items())]
        return "\n".join(lines)


def sql(name: str) -> str:
    return (SQL_DIR / f"{name}.sql").read_text()


def _register(con: duckdb.DuckDBPyConnection, staging: Staging) -> None:
    for name, table in staging.tables.items():
        con.register(f"_{name}", table)
        con.execute(f"CREATE TEMP TABLE {name} AS SELECT * FROM _{name}")
        con.unregister(f"_{name}")


def _view(con, name: str) -> None:
    con.execute(f"CREATE OR REPLACE TEMP VIEW {name} AS {sql(name)}")


def _write(con, query: str, path: Path) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".parquet.tmp")
    con.execute(f"COPY ({query}) TO '{tmp}' (FORMAT PARQUET)")
    os.replace(tmp, path)
    return con.execute(f"SELECT count(*) FROM read_parquet('{path}')").fetchone()[0]


def silver_path(lake: Path, table: str) -> Path:
    return Path(lake) / "silver" / table / "data.parquet"


def build_silver(lake: Path) -> BuildResult:
    lake = Path(lake)
    staging = stage(lake)
    con = duckdb.connect()
    _register(con, staging)

    for name in ("dim_country", "dim_country_rejects", "dim_commodity", "trade_typed",
                 "trade_incoming", "rejects"):
        _view(con, name)

    missing = [r[0] for r in con.execute(
        "SELECT hs6 FROM dim_commodity WHERE description IS NULL ORDER BY hs6").fetchall()]
    if missing:
        raise ValueError(f"watched codes missing from the BACI product file: {', '.join(missing)}")

    result = BuildResult()
    result.rows["dim_country"] = _write(con, "SELECT * FROM dim_country", silver_path(lake, "dim_country"))
    result.rows["dim_commodity"] = _write(
        con, "SELECT * FROM dim_commodity", silver_path(lake, "dim_commodity"))
    for table in TRADE_TABLES:
        result.rows[f"{table}_version"], result.rows[table] = _build_trade(con, lake, table)
    result.rows["fact_trade_reported_total"] = _write(
        con, f"SELECT * FROM ({sql('reported_total')}) t ORDER BY hs6, period",
        silver_path(lake, "fact_trade_reported_total"))
    result.rows["rejects"] = _write(
        con, "SELECT * FROM rejects ORDER BY source, target, reason, record", silver_path(lake, "rejects"))
    for target, reason, run_id, n, value in con.execute(
        "SELECT target, reason, run_id, count(*), coalesce(sum(abs(value_usd)), 0) "
        "FROM rejects GROUP BY 1, 2, 3"
    ).fetchall():
        result.rejects[(target, reason)] += n
        result.rejects_value[(target, reason)] += value
        result.rejects_by_run[run_id] += n

    con.execute(f"CREATE OR REPLACE TEMP VIEW gold_input AS SELECT * FROM read_parquet("
                f"'{silver_path(lake, 'fact_trade')}')")
    result.gold_rows["gold_exposure"] = _write(
        con, f"SELECT * FROM ({sql('gold_exposure')}) g {GOLD_ORDER}", gold_path(lake, "gold_exposure"))
    result.zero_totals = [tuple(r) for r in con.execute(
        f"SELECT * FROM ({sql('gold_zero_totals')}) z ORDER BY hs6, year").fetchall()]
    return result


GOLD_ORDER = "ORDER BY hs6, year, exporter_iso3"


def gold_path(lake: Path, table: str) -> Path:
    return Path(lake) / "gold" / table / "data.parquet"


def gold_exposure(facts: pa.Table, thresholds: Thresholds | None = None,
                  watched: CommodityConfig | None = None) -> pa.Table:
    """Run gold_exposure.sql over any trade-fact table (current facts, as-of versions or test
    fixtures). Thresholds and the watchlist default to config/."""
    staging = references(watched or load_commodities(), load_metrics())
    if thresholds is not None:
        staging["ref_metrics"] = metrics_table(thresholds)
    con = duckdb.connect()
    _register(con, Staging(tables=staging))
    con.register("gold_input", facts)
    return con.sql(f"SELECT * FROM ({sql('gold_exposure')}) g {GOLD_ORDER}").to_arrow_table()


def gold_exposure_as_of(lake: Path, as_of: date) -> pa.Table:
    """gold_exposure as AXIS could have built it at the end of `as_of`."""
    return gold_exposure(fact_trade_as_of(lake, as_of))


TRADE_ORDER = "ORDER BY source, hs6, period, exporter_iso3, importer_iso3"


def _build_trade(con, lake: Path, table: str) -> tuple[int, int]:
    """Append new versions to <table>_version, then rebuild <table> as the current view."""
    versions = silver_path(lake, f"{table}_version")
    con.execute(f"CREATE OR REPLACE TEMP TABLE trade_existing ({TRADE_SCHEMA})")
    if versions.exists():
        con.execute(f"INSERT INTO trade_existing SELECT * FROM read_parquet('{versions}')")
    con.execute(
        f"CREATE OR REPLACE TEMP TABLE trade_new AS SELECT * FROM trade_incoming WHERE target = '{table}'")
    con.execute(f"CREATE OR REPLACE TEMP TABLE trade_versions AS "
                f"SELECT * FROM trade_existing UNION ALL SELECT * FROM ({sql('trade_version_new')}) n")
    n_versions = _write(con, f"SELECT * FROM trade_versions {TRADE_ORDER}, ingested_at, run_id", versions)
    n_current = _write(con, f"SELECT * FROM ({sql('trade_current')}) c {TRADE_ORDER}",
                       silver_path(lake, table))
    return n_versions, n_current


def read_table(lake: Path, table: str) -> pa.Table:
    return duckdb.sql(f"SELECT * FROM read_parquet('{silver_path(lake, table)}')").to_arrow_table()


AS_OF_COLUMNS = ("source, exporter_iso3, importer_iso3, hs6, period, granularity, period_start, "
                 "value_usd, quantity_t, release, published_at, ingested_at, run_id")


def fact_trade_as_of(lake: Path, as_of: date) -> pa.Table:
    """Trade facts as AXIS knew them at the end of `as_of` (point-in-time replay).

    Versions received or published after the cutoff are dropped first, then the latest
    remaining version per flow is taken, so a later revision never replaces the value
    AXIS actually had at the cutoff.
    """
    path = silver_path(lake, "fact_trade_version")
    return duckdb.sql(
        f"SELECT {AS_OF_COLUMNS} FROM ("
        f"  SELECT v.*, ROW_NUMBER() OVER ("
        "    PARTITION BY source, exporter_iso3, importer_iso3, hs6, period"
        "    ORDER BY published_at DESC, run_id DESC) AS rn"
        f"  FROM read_parquet('{path}') v"
        "  WHERE CAST(ingested_at AS DATE) <= CAST($as_of AS DATE)"
        "    AND CAST(published_at AS DATE) <= CAST($as_of AS DATE)"
        ") WHERE rn = 1 ORDER BY source, hs6, period, exporter_iso3, importer_iso3",
        params={"as_of": as_of.isoformat()},
    ).to_arrow_table()
