"""Staging shared by the DuckDB and Spark runners.

Reads the bronze manifest, the landed files and the checked-in configuration and returns
plain Arrow tables. Each runner only registers them under these names and runs the same
SQL files, so the two engines see identical inputs.

Tables:
  ref_watched, ref_countries, ref_aggregates, ref_hs_map  reference data from config/
  ref_metrics                                             one row of thresholds (config/metrics.yaml)
  stg_baci, stg_country_codes, stg_product_codes          the landed BACI releases (strings)
  stg_comtrade                                            the landed Comtrade data files (strings)
  stg_copies                                              one row per landed copy (manifest)
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import pyarrow as pa
from axis_pipeline.config import (
    CommodityConfig,
    MetricsConfig,
    SourcesConfig,
    load_aggregates,
    load_commodities,
    load_countries,
    load_hs_map,
    load_metrics,
    load_sources,
)
from axis_pipeline.ingest.baci import extract_baci
from axis_pipeline.ingest.bronze import read_manifest
from axis_pipeline.metrics.exposure import Thresholds

COMTRADE_COLUMNS = ["period", "reporter_code", "partner_code", "cmd_code", "flow_code",
                    "primary_value", "net_wgt", "run_id", "release", "fetched_at", "published_at"]


@dataclass
class Staging:
    tables: dict[str, pa.Table] = field(default_factory=dict)
    watched: CommodityConfig | None = None


def ts(iso: str) -> str:
    """An ISO time (Z, an offset, or naive meaning UTC) -> 'YYYY-MM-DD HH:MM:SS' UTC for both engines."""
    parsed = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")


def strings(rows: list[dict], columns: list[str]) -> pa.Table:
    return pa.table(
        {c: pa.array([None if r.get(c) is None else str(r[c]) for r in rows], pa.string())
         for c in columns}
    )


def _with_run(table: pa.Table, **values: str) -> pa.Table:
    for name, value in values.items():
        table = table.append_column(name, pa.array([value] * table.num_rows, pa.string()))
    return table


def metrics_table(t: Thresholds) -> pa.Table:
    return pa.table({
        "hhi_moderate": pa.array([t.hhi_moderate], pa.float64()),
        "hhi_high": pa.array([t.hhi_high], pa.float64()),
        "major_source_share": pa.array([t.major_source_share], pa.float64()),
        "trend_window_years": pa.array([t.trend_window_years], pa.int32()),
        "min_quantity_coverage": pa.array([t.min_quantity_coverage], pa.float64()),
    })


def references(watched: CommodityConfig, metrics: MetricsConfig) -> dict[str, pa.Table]:
    countries = load_countries()
    return {
        "ref_watched": strings(
            [{"hs6": c.hs6, "commodity_group": c.group, "label": c.label} for c in watched.codes],
            ["hs6", "commodity_group", "label"]),
        "ref_countries": pa.table({
            "iso3": pa.array([r["iso3"] for r in countries], pa.string()),
            "region": pa.array([r["region"] or None for r in countries], pa.string()),
            "lat": pa.array([float(r["lat"]) if r["lat"] else None for r in countries], pa.float64()),
            "lon": pa.array([float(r["lon"]) if r["lon"] else None for r in countries], pa.float64()),
        }),
        "ref_aggregates": pa.table({
            "code": pa.array([r["code"].strip() for r in load_aggregates()], pa.string())}),
        "ref_hs_map": strings(load_hs_map(), ["hs22", "hs17"]),
        "ref_metrics": metrics_table(metrics.thresholds()),
    }


def baci_tables(lake: Path, entries: list[dict], sources: SourcesConfig,
                watched: list[str]) -> dict[str, pa.Table]:
    trades, latest = [], None
    for entry in sorted(entries, key=lambda e: e["run_id"]):
        extract = extract_baci(lake / entry["path"], watched)
        release = entry["release"]
        if release not in sources.baci_published:
            raise ValueError(f"BACI release {release} has no publish date in config/sources.yaml")
        published = f"{sources.baci_published[release]} 00:00:00"
        run = {"run_id": entry["run_id"], "release": release, "fetched_at": ts(entry["fetched_at"])}
        trades.append(_with_run(extract.trade, **run, published_at=published))
        latest = (extract, run)
    extract, run = latest
    return {
        "stg_baci": pa.concat_tables(trades),
        "stg_country_codes": _with_run(extract.countries, **run),
        "stg_product_codes": _with_run(extract.products, **run),
    }


def comtrade_table(lake: Path, entries: list[dict]) -> pa.Table:
    rows = []
    for entry in entries:
        for r in json.loads((lake / entry["path"]).read_text()).get("data") or []:
            rows.append({
                "period": r.get("period"), "reporter_code": r.get("reporterCode"),
                "partner_code": r.get("partnerCode"), "cmd_code": r.get("cmdCode"),
                "flow_code": r.get("flowCode"), "primary_value": r.get("primaryValue"),
                "net_wgt": r.get("netWgt"), "run_id": entry["run_id"], "release": entry["release"],
                "fetched_at": ts(entry["fetched_at"]),
                "published_at": ts(entry["release"]),
            })
    return strings(rows, COMTRADE_COLUMNS)


def copies_table(baci: list[dict], comtrade: list[dict]) -> pa.Table:
    """One row per landed copy. A copy of a BACI release covers every year (scope ''); a Comtrade
    data file covers one period. Within a (source, release, scope) the newest copy is authoritative."""
    rows = [{"source": "baci", "release": e["release"], "scope": "", "run_id": e["run_id"],
             "fetched_at": ts(e["fetched_at"])} for e in baci]
    rows += [{"source": "comtrade", "release": e["release"], "scope": e["period"], "run_id": e["run_id"],
              "fetched_at": ts(e["fetched_at"])} for e in comtrade]
    return strings(rows, ["source", "release", "scope", "run_id", "fetched_at"])


def stage(lake: Path) -> Staging:
    lake = Path(lake)
    manifest = read_manifest(lake)
    baci = [e for e in manifest if e["source"] == "baci" and e.get("kind") == "release_zip"]
    if not baci:
        raise RuntimeError(f"no BACI release landed in {lake}; run `axis-pipeline ingest` first")
    comtrade = [e for e in manifest if e["source"] == "comtrade" and e.get("kind") == "data"]
    watched = load_commodities()
    staging = Staging(watched=watched)
    staging.tables.update(references(watched, load_metrics()))
    staging.tables.update(baci_tables(lake, baci, load_sources(), watched.hs6_codes))
    staging.tables["stg_comtrade"] = comtrade_table(lake, comtrade)
    staging.tables["stg_copies"] = copies_table(baci, comtrade)
    return staging
