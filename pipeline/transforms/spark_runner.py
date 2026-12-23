"""Build the silver and gold tables with Spark, running the same SQL files as the DuckDB runner.

Staging is shared (transforms/staging.py returns Arrow tables); this module only registers
those tables in Spark, runs each SQL file through spark.sql, and writes the results:
Parquet directories under an output folder locally, or Delta tables in Unity Catalog
(`catalog`, schemas `silver` and `gold`) on Databricks.

Version tables are append-only: the stored versions are read as trade_existing, the SQL
selects only the new versions, and those are appended. Every other table is derived and is
overwritten with its recomputed result. History lives in the version tables, not in Delta
history.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from axis_pipeline.transforms.runner import (
    GOLD_ORDER,
    SQL_DIR,
    TRADE_TABLES,
    BuildResult,
)
from axis_pipeline.transforms.staging import stage

# Spark settings both engines' SQL depends on: timestamps without time zone in UTC (DuckDB
# TIMESTAMP semantics) and the ANSI behaviour Spark 4 uses by default.
SPARK_CONF = {
    "spark.sql.session.timeZone": "UTC",
    "spark.sql.timestampType": "TIMESTAMP_NTZ",
    "spark.sql.ansi.enabled": "true",
}

TRADE_DDL = (
    "source STRING, exporter_iso3 STRING, importer_iso3 STRING, hs6 STRING, period STRING, "
    "granularity STRING, period_start DATE, value_usd DOUBLE, quantity_t DOUBLE, "
    "release STRING, published_at TIMESTAMP_NTZ, ingested_at TIMESTAMP_NTZ, run_id STRING"
)
TRADE_ORDER = ["source", "hs6", "period", "exporter_iso3", "importer_iso3"]
SILVER_VIEWS = ("dim_country", "dim_country_rejects", "dim_commodity", "trade_typed",
                "trade_incoming", "rejects")


def local_session(app: str = "axis-pipeline"):
    """A small local Spark session for tests and local builds."""
    import os
    import sys

    from axis_pipeline.transforms.java import use_supported_java
    from pyspark.sql import SparkSession

    # Workers must run the driver's Python, not whatever `python3` is first on PATH.
    os.environ.setdefault("PYSPARK_PYTHON", sys.executable)
    # And the JVM must be Java 17 or 21, not the newest Java on the machine.
    use_supported_java()

    builder = (SparkSession.builder.master("local[2]").appName(app)
               .config("spark.ui.enabled", "false")
               .config("spark.driver.host", "127.0.0.1")
               .config("spark.driver.bindAddress", "127.0.0.1")
               .config("spark.sql.shuffle.partitions", "4"))
    for key, value in SPARK_CONF.items():
        builder = builder.config(key, value)
    return builder.getOrCreate()


@dataclass
class Target:
    """Where tables go: Parquet directories under `root`, or Delta tables in `catalog`."""

    root: Path | None = None
    catalog: str | None = None

    def name(self, layer: str, table: str) -> str:
        if self.catalog:
            short = table.removeprefix("gold_") if layer == "gold" else table
            return f"{self.catalog}.{layer}.{short}"
        return str(Path(self.root) / layer / table)

    def exists(self, spark, layer: str, table: str) -> bool:
        if self.catalog:
            return spark.catalog.tableExists(self.name(layer, table))
        return Path(self.name(layer, table)).exists()

    def read(self, spark, layer: str, table: str):
        if self.catalog:
            return spark.table(self.name(layer, table))
        return spark.read.parquet(self.name(layer, table))

    def write(self, df, layer: str, table: str, mode: str) -> None:
        if self.catalog:
            df.write.format("delta").mode(mode).saveAsTable(self.name(layer, table))
        else:
            df.write.mode(mode).parquet(self.name(layer, table))


def _current_conf(spark, key: str) -> str:
    """The session's value for `key`, or "its default" when it cannot be read.

    Spark Connect validates a get-with-default value against the key's allowed values, so
    a placeholder such as "default" can itself raise; read the plain value instead.
    """
    try:
        return str(spark.conf.get(key))
    except Exception:  # noqa: BLE001 - only used for a log line
        return "its default"


class SparkBuild:
    def __init__(self, spark, target: Target, sql_dir: Path = SQL_DIR):
        self.spark, self.target, self.sql_dir = spark, target, sql_dir
        for key, value in SPARK_CONF.items():
            try:
                if spark.conf.get(key, None) != value:
                    spark.conf.set(key, value)
            except Exception as exc:  # noqa: BLE001 - some serverless runtimes refuse session configs
                print(f"note: could not set {key}={value} ({type(exc).__name__}: "
                      f"{str(exc).splitlines()[0][:200] if str(exc) else ''}); "
                      f"using {_current_conf(spark, key)}")

    def sql(self, name: str) -> str:
        return (self.sql_dir / f"{name}.sql").read_text()

    def view(self, name: str, query: str | None = None):
        df = self.spark.sql(query if query is not None else self.sql(name))
        df.createOrReplaceTempView(name)
        return df

    def write(self, df, layer: str, table: str, mode: str = "overwrite") -> int:
        df = df.localCheckpoint()  # materialise before writing (inputs may be the same table)
        self.target.write(df, layer, table, mode)
        return df.count()

    def build(self, lake: Path) -> BuildResult:
        staging = stage(lake)
        for name, table in staging.tables.items():
            self.spark.createDataFrame(table).createOrReplaceTempView(name)
        for name in SILVER_VIEWS:
            self.view(name)

        missing = [r.hs6 for r in self.spark.sql(
            "SELECT hs6 FROM dim_commodity WHERE description IS NULL ORDER BY hs6").collect()]
        if missing:
            raise ValueError(f"watched codes missing from the BACI product file: {', '.join(missing)}")

        result = BuildResult()
        for table in ("dim_country", "dim_commodity"):
            result.rows[table] = self.write(self.spark.table(table), "silver", table)
        for table in TRADE_TABLES:
            result.rows[f"{table}_version"], result.rows[table] = self._trade(table)
        result.rows["fact_trade_reported_total"] = self.write(
            self.spark.sql(self.sql("reported_total")), "silver", "fact_trade_reported_total")
        result.rows["rejects"] = self.write(self.spark.table("rejects"), "silver", "rejects")
        for r in self.spark.sql(
            "SELECT target, reason, run_id, count(*) AS n, coalesce(sum(abs(value_usd)), 0) AS v "
            "FROM rejects GROUP BY target, reason, run_id"
        ).collect():
            result.rejects[(r.target, r.reason)] += r.n
            result.rejects_value[(r.target, r.reason)] += r.v
            result.rejects_by_run[r.run_id] += r.n

        self.target.read(self.spark, "silver", "fact_trade").createOrReplaceTempView("gold_input")
        result.gold_rows["gold_exposure"] = self.write(
            self.spark.sql(self.sql("gold_exposure")), "gold", "gold_exposure")
        result.zero_totals = sorted(
            (r.hs6, r.year) for r in self.spark.sql(self.sql("gold_zero_totals")).collect())
        return result

    def _trade(self, table: str) -> tuple[int, int]:
        spark, version = self.spark, f"{table}_version"
        if self.target.exists(spark, "silver", version):
            existing = self.target.read(spark, "silver", version).localCheckpoint()
        else:
            existing = spark.createDataFrame([], TRADE_DDL)
        existing.createOrReplaceTempView("trade_existing")
        self.view("trade_new", f"SELECT * FROM trade_incoming WHERE target = '{table}'")
        new = spark.sql(self.sql("trade_version_new")).localCheckpoint()
        new.createOrReplaceTempView("trade_version_new")
        spark.sql("SELECT * FROM trade_existing UNION ALL SELECT * FROM trade_version_new") \
            .localCheckpoint().createOrReplaceTempView("trade_versions")
        if self.target.exists(spark, "silver", version):
            self.target.write(new, "silver", version, "append")
        else:
            self.target.write(spark.table("trade_versions"), "silver", version, "overwrite")
        n_versions = spark.table("trade_versions").count()
        n_current = self.write(spark.sql(self.sql("trade_current")), "silver", table)
        return n_versions, n_current


def build(lake: Path, spark=None, *, output: Path | None = None, catalog: str | None = None,
          sql_dir: Path = SQL_DIR) -> BuildResult:
    """Build every table from the bronze layer in `lake`.

    Locally the tables go to Parquet under `output` (default `<lake>/spark`); with `catalog`
    they are Delta tables `<catalog>.silver.*` and `<catalog>.gold.exposure`.
    """
    lake = Path(lake)
    target = Target(catalog=catalog) if catalog else Target(root=output or lake / "spark")
    return SparkBuild(spark or local_session(), target, sql_dir).build(lake)


__all__ = ["GOLD_ORDER", "TRADE_ORDER", "SparkBuild", "Target", "build", "local_session"]
