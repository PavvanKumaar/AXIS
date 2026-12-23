"""Loads the synthetic fact_trade inputs in fixtures/exposure_edge_cases."""

from __future__ import annotations

import csv
from pathlib import Path

EDGE_CASES = Path(__file__).parent / "fixtures" / "exposure_edge_cases"


def load_case(name: str) -> list[dict]:
    with open(EDGE_CASES / f"{name}.csv", newline="") as handle:
        lines = [line for line in handle if not line.startswith("#")]
    rows = []
    for row in csv.DictReader(lines):
        rows.append({
            "hs6": row["hs6"],
            "exporter_iso3": row["exporter_iso3"],
            "year": int(row["year"]),
            "value_usd": float(row["value_usd"]),
            "quantity_t": float(row["quantity_t"]) if row["quantity_t"] else None,
        })
    return rows


def case_names() -> list[str]:
    return sorted(p.stem for p in EDGE_CASES.glob("*.csv"))
