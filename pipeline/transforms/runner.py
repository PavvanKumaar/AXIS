"""Build the silver tables from the bronze layer with DuckDB.

The rules live in transforms/sql/*.sql. Each file is one SELECT, kept to SQL that DuckDB and
Spark SQL both accept. This runner only loads staging tables, wraps each file as a temp view,
and reads and writes Parquet. Phase 2 runs the same files with spark.sql.
"""

from __future__ import annotations

import json
import os
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

import duckdb
import pyarrow as pa
from axis_pipeline.config import (
    CommodityConfig,
    SourcesConfig,
    load_aggregates,
    load_commodities,
    load_countries,
    load_hs_map,
    load_sources,
)
from axis_pipeline.ingest.baci import extract_baci
from axis_pipeline.ingest.bronze import read_manifest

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
    rejects_by_run: Counter = field(default_factory=Counter)  # run_id -> count

    def report(self) -> str:
        lines = ["silver tables:"]
        lines += [f"  {table:<20} {count:>8} rows" for table, count in self.rows.items()]
        lines.append(f"rejects: {sum(self.rejects.values())}")
        lines += [f"  {t:<20} {r:<24} {n:>6}" for (t, r), n in sorted(self.rejects.items())]
        lines += [f"  run {run}: {n} rejected" for run, n in sorted(self.rejects_by_run.items())]
        return "\n".join(lines)


def sql(name: str) -> str:
    return (SQL_DIR / f"{name}.sql").read_text()


def _ts(iso: str) -> str:
    """An ISO time (Z, an offset, or naive meaning UTC) -> 'YYYY-MM-DD HH:MM:SS' UTC for both engines."""
    parsed = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")


def _strings(rows: list[dict], columns: list[str]) -> pa.Table:
    return pa.table(
        {c: pa.array([None if r.get(c) is None else str(r[c]) for r in rows], pa.string())
         for c in columns}
    )


def _with_run(table: pa.Table, **values: str) -> pa.Table:
    for name, value in values.items():
        table = table.append_column(name, pa.array([value] * table.num_rows, pa.string()))
    return table


def _load_references(con: duckdb.DuckDBPyConnection, watched: CommodityConfig) -> None:
    con.register("_watched", _strings(
        [{"hs6": c.hs6, "commodity_group": c.group, "label": c.label} for c in watched.codes],
        ["hs6", "commodity_group", "label"],
    ))
    con.execute("CREATE TEMP TABLE ref_watched AS SELECT * FROM _watched")
    con.register("_countries", _strings(load_countries(), ["iso3", "region", "lat", "lon"]))
    con.execute(
        "CREATE TEMP TABLE ref_countries AS SELECT iso3, region, "
        "CAST(lat AS DOUBLE) AS lat, CAST(lon AS DOUBLE) AS lon FROM _countries"
    )
    con.register("_aggregates", _strings(load_aggregates(), ["code", "name"]))
    con.execute("CREATE TEMP TABLE ref_aggregates AS SELECT trim(code) AS code FROM _aggregates")
    con.register("_hs", _strings(load_hs_map(), ["hs22", "hs17"]))
    con.execute("CREATE TEMP TABLE ref_hs_map AS SELECT * FROM _hs")


def _load_baci(con, lake: Path, entries: list[dict], sources: SourcesConfig, watched: list[str]):
    trades, latest = [], None
    for entry in sorted(entries, key=lambda e: e["run_id"]):
        extract = extract_baci(lake / entry["path"], watched)
        release = entry["release"]
        if release not in sources.baci_published:
            raise ValueError(f"BACI release {release} has no publish date in config/sources.yaml")
        published = f"{sources.baci_published[release]} 00:00:00"
        run = {"run_id": entry["run_id"], "release": release, "fetched_at": _ts(entry["fetched_at"])}
        trades.append(_with_run(extract.trade, **run, published_at=published))
        latest = (extract, run)
    extract, run = latest
    con.register("_baci", pa.concat_tables(trades))
    con.execute("CREATE TEMP TABLE stg_baci AS SELECT * FROM _baci")
    con.register("_cc", _with_run(extract.countries, **run))
    con.execute("CREATE TEMP TABLE stg_country_codes AS SELECT * FROM _cc")
    con.register("_pc", _with_run(extract.products, **run))
    con.execute("CREATE TEMP TABLE stg_product_codes AS SELECT * FROM _pc")


COMTRADE_COLUMNS = ["period", "reporter_code", "partner_code", "cmd_code", "flow_code",
                    "primary_value", "net_wgt", "run_id", "release", "fetched_at", "published_at"]


def _load_comtrade(con, lake: Path, entries: list[dict]) -> None:
    rows = []
    for entry in entries:
        for r in json.loads((lake / entry["path"]).read_text()).get("data") or []:
            rows.append({
                "period": r.get("period"), "reporter_code": r.get("reporterCode"),
                "partner_code": r.get("partnerCode"), "cmd_code": r.get("cmdCode"),
                "flow_code": r.get("flowCode"), "primary_value": r.get("primaryValue"),
                "net_wgt": r.get("netWgt"), "run_id": entry["run_id"], "release": entry["release"],
                "fetched_at": _ts(entry["fetched_at"]),
                "published_at": _ts(entry["release"]),
            })
    con.register("_ct", _strings(rows, COMTRADE_COLUMNS))
    con.execute("CREATE TEMP TABLE stg_comtrade AS SELECT * FROM _ct")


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
    manifest = read_manifest(lake)
    baci = [e for e in manifest if e["source"] == "baci" and e.get("kind") == "release_zip"]
    if not baci:
        raise RuntimeError(f"no BACI release landed in {lake}; run `axis-pipeline ingest` first")
    comtrade = [e for e in manifest if e["source"] == "comtrade" and e.get("kind") == "data"]
    watched = load_commodities()

    con = duckdb.connect()
    _load_references(con, watched)
    _load_baci(con, lake, baci, load_sources(), watched.hs6_codes)
    _load_comtrade(con, lake, comtrade)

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
        path = silver_path(lake, table)
        con.execute(f"CREATE OR REPLACE TEMP TABLE trade_existing ({TRADE_SCHEMA})")
        if path.exists():
            con.execute(f"INSERT INTO trade_existing SELECT * FROM read_parquet('{path}')")
        con.execute(
            f"CREATE OR REPLACE TEMP VIEW trade_new AS "
            f"SELECT * FROM trade_incoming WHERE target = '{table}'"
        )
        con.execute(f"CREATE OR REPLACE TEMP TABLE merged AS {sql('merge_trade')}")
        result.rows[table] = _write(
            con, "SELECT * FROM merged ORDER BY source, hs6, period, exporter_iso3, importer_iso3", path)
    result.rows["rejects"] = _write(con, "SELECT * FROM rejects", silver_path(lake, "rejects"))
    for target, reason, run_id, n in con.execute(
        "SELECT target, reason, run_id, count(*) FROM rejects GROUP BY 1, 2, 3"
    ).fetchall():
        result.rejects[(target, reason)] += n
        result.rejects_by_run[run_id] += n
    return result


def read_table(lake: Path, table: str) -> pa.Table:
    return duckdb.sql(f"SELECT * FROM read_parquet('{silver_path(lake, table)}')").to_arrow_table()


def fact_trade_as_of(lake: Path, as_of: date) -> pa.Table:
    """Trade facts as AXIS knew them at the end of `as_of` (point-in-time replay)."""
    return duckdb.sql(
        f"SELECT * FROM read_parquet('{silver_path(lake, 'fact_trade')}') "
        "WHERE CAST(ingested_at AS DATE) <= CAST($as_of AS DATE)",
        params={"as_of": as_of.isoformat()},
    ).to_arrow_table()
