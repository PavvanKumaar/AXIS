"""Regression tests.

1. A golden snapshot of the whole offline sample build: every silver and gold table's row
   count, columns and a digest of its rows, plus a readable headline per watched code
   (latest-year HHI, band and top supplier). Any change to the SQL, the metrics, the
   config or the samples that moves a single value fails here, so it is deliberate.
   After an intended change, regenerate and review the diff:

       AXIS_UPDATE_GOLDEN=1 uv run pytest tests/test_regressions.py

2. One test per bug found and fixed, so it cannot come back.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from datetime import date, datetime
from pathlib import Path

import duckdb
import httpx
import pytest
import respx
from axis_pipeline.sync import databricks_upload as dbx
from helpers import no_sleep

GOLDEN = Path(__file__).parent / "fixtures" / "golden" / "sample_build.json"
TABLES = [("silver", t) for t in ("dim_country", "dim_commodity", "fact_trade_version", "fact_trade",
                                  "fact_export_supply_version", "fact_export_supply",
                                  "fact_trade_reported_total", "rejects")] + [("gold", "gold_exposure")]
VOLATILE = {"run_id"}  # a fresh random suffix every run


def _canon(value):
    if value is None:
        return None
    if isinstance(value, float):
        return None if math.isnan(value) else float(f"{value:.12g}")  # survives summation order
    if isinstance(value, datetime | date):
        return value.isoformat()
    return value


def snapshot(lake: Path) -> dict:
    con = duckdb.connect()
    tables = {}
    for layer, name in TABLES:
        rel = con.sql(f"SELECT * FROM '{lake}/{layer}/{name}/data.parquet'")
        cols = [(c, str(t)) for c, t in zip(rel.columns, rel.types, strict=True) if c not in VOLATILE]
        keep = [i for i, c in enumerate(rel.columns) if c not in VOLATILE]
        rows = sorted(json.dumps([_canon(r[i]) for i in keep], default=str) for r in rel.fetchall())
        tables[f"{layer}.{name}"] = {
            "rows": len(rows),
            "columns": [f"{c} {t}" for c, t in cols],
            "sha256": hashlib.sha256("\n".join(rows).encode()).hexdigest(),
        }
    headline = con.sql(f"""
        WITH latest AS (
            SELECT hs6, max(year) AS year FROM '{lake}/gold/gold_exposure/data.parquet' GROUP BY hs6)
        SELECT g.hs6, g.year, round(any_value(g.hhi), 6) AS hhi, any_value(g.hhi_band) AS band,
               arg_max(g.exporter_iso3, g.share) AS top_supplier, round(max(g.share), 6) AS top_share
        FROM '{lake}/gold/gold_exposure/data.parquet' g JOIN latest USING (hs6, year)
        GROUP BY g.hs6, g.year ORDER BY g.hs6""").fetchall()
    return {
        "tables": tables,
        "headline": {r[0]: {"year": r[1], "hhi": r[2], "band": r[3], "top_supplier": r[4],
                            "top_share": r[5]} for r in headline},
    }


def test_sample_build_matches_the_golden_snapshot(sample_lake):
    got = snapshot(sample_lake)
    if os.environ.get("AXIS_UPDATE_GOLDEN"):
        GOLDEN.write_text(json.dumps(got, indent=2, sort_keys=True) + "\n")
        pytest.skip(f"golden snapshot rewritten: {GOLDEN}")
    want = json.loads(GOLDEN.read_text())
    assert got["headline"] == want["headline"]  # readable first: which code moved, and how
    for table, expected in want["tables"].items():
        assert got["tables"][table] == expected, f"{table} changed"
    assert set(got["tables"]) == set(want["tables"])


# -- fixed bugs ----------------------------------------------------------------------------


@respx.mock
def test_upload_retry_resends_the_whole_file(tmp_path, monkeypatch):
    """A retried PUT used to send an empty body: the chunk generator was used up by the first
    attempt, and with overwrite=true the volume would have kept a 0-byte file."""
    monkeypatch.setattr(dbx, "CHUNK", 4)  # several chunks per attempt
    local = tmp_path / "big.bin"
    local.write_bytes(bytes(range(256)) * 3)
    host = "https://dbc-test.cloud.databricks.com"
    route = respx.put(url__startswith=f"{host}/api/2.0/fs/files").mock(
        side_effect=[httpx.Response(502), httpx.ConnectError("reset"), httpx.Response(204)])
    with dbx.workspace_client(host, "t") as client:
        dbx.upload_file(client, local, "/Volumes/axis/bronze/raw/big.bin", sleep=no_sleep)
    bodies = [call.request.content for call in route.calls]
    assert len(bodies) == 3 and all(body == local.read_bytes() for body in bodies)
    assert route.calls[-1].request.headers["Content-Length"] == str(len(local.read_bytes()))


def test_reversed_period_range_is_refused_not_widened():
    """'2024-06:2024-01' used to give no months, which the ingest then replaced with the
    default last 12 months without a word."""
    import argparse

    from axis_pipeline.cli import _periods

    with pytest.raises(argparse.ArgumentTypeError):
        _periods("2024-06:2024-01")
