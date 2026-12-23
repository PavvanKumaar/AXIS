"""Exposure metrics over plain rows: import share, HHI and its band, major-source flag,
five-year trend and weight coverage.

This module is the reference definition of the numbers in `gold_exposure`
(transforms/sql/gold_exposure.sql computes the same values in SQL, and a test keeps the
two in step). It uses only the standard library, so the API can import it without Spark
or DuckDB.

Input rows are mappings with at least `hs6`, `exporter_iso3`, `year`, `value_usd` and,
for weight coverage, `quantity_t` (None when no weight was reported). They should be the
annual BACI rows of one release, importer India, every valid exporter: shares are taken
over all of them, before any watchlist filter, rounding or grouping.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

Row = Mapping[str, Any]
CodeYear = tuple[str, int]  # (hs6, year)

# Band and flag comparisons use values rounded to this many decimals, so float noise
# (0.15000000000000002 or 0.1499999999999999) cannot move a value across a threshold.
# gold_exposure.sql rounds the same way.
COMPARE_DECIMALS = 12
ShareKey = tuple[str, int, str]  # (hs6, year, exporter_iso3)


@dataclass(frozen=True)
class Thresholds:
    """AXIS's default thresholds (config/metrics.yaml). Scanning defaults, not calibrated cut-offs."""

    hhi_moderate: float = 0.15
    hhi_high: float = 0.25
    major_source_share: float = 0.05
    trend_window_years: int = 5
    min_quantity_coverage: float = 0.9


DEFAULTS = Thresholds()


@dataclass(frozen=True)
class Shares:
    shares: dict[ShareKey, float]
    """Import share per (hs6, year, exporter); only code-years with a positive total."""
    zero_totals: list[CodeYear]
    """Code-years that have rows but whose valid values are all 0: no shares, listed in the build report."""


@dataclass(frozen=True)
class Trend:
    share_start: float | None
    share_change_pp: float | None
    value_cagr: float | None
    years_available: int


def _totals(rows: Iterable[Row]) -> tuple[dict[CodeYear, float], dict[ShareKey, float]]:
    totals: dict[CodeYear, float] = defaultdict(float)
    values: dict[ShareKey, float] = defaultdict(float)
    for row in rows:
        hs6, year, exporter = str(row["hs6"]), int(row["year"]), str(row["exporter_iso3"])
        value = float(row["value_usd"])
        totals[(hs6, year)] += value
        values[(hs6, year, exporter)] += value
    return totals, values


def import_shares(rows: Iterable[Row]) -> Shares:
    """Each exporter's value ÷ India's total for that hs6 and year. No division by zero:
    a code-year with no rows has no shares, and one whose values are all 0 is reported."""
    totals, values = _totals(rows)
    shares = {key: value / totals[key[:2]] for key, value in values.items() if totals[key[:2]] > 0}
    zero = sorted(code_year for code_year, total in totals.items() if total <= 0)
    return Shares(shares=shares, zero_totals=zero)


def hhi(shares: Iterable[float]) -> float:
    """Herfindahl-Hirschman index on a 0-1 scale: the sum of squared shares."""
    return sum(s * s for s in shares)


def hhi_band(value: float, thresholds: Thresholds = DEFAULTS) -> str:
    """`low` < moderate threshold <= `moderate` < high threshold <= `high`."""
    value = round(value, COMPARE_DECIMALS)
    if value >= thresholds.hhi_high:
        return "high"
    if value >= thresholds.hhi_moderate:
        return "moderate"
    return "low"


def is_major_source(share: float, thresholds: Thresholds = DEFAULTS) -> bool:
    return round(share, COMPARE_DECIMALS) >= thresholds.major_source_share


def trend(
    history: Mapping[int, tuple[float, float]], year: int, thresholds: Thresholds = DEFAULTS
) -> Trend:
    """Trend for one hs6 and exporter ending at `year`.

    `history` maps year -> (value_usd, share) for the years that have a row (a missing
    year is no row, not 0). The endpoints are the exact years year-(N-1) and year.
    Share change and CAGR are null when the start year has no row; CAGR is also null
    when the start value is 0.
    """
    window = thresholds.trend_window_years
    start = year - (window - 1)
    years_available = sum(1 for y in history if start <= y <= year)
    if year not in history or start not in history:
        return Trend(None, None, None, years_available)
    value_end, share_end = history[year]
    value_start, share_start = history[start]
    cagr = (value_end / value_start) ** (1 / (window - 1)) - 1 if value_start > 0 else None
    return Trend(share_start, (share_end - share_start) * 100, cagr, years_available)


def quantity_coverage(rows: Iterable[Row]) -> dict[CodeYear, float]:
    """Share of each hs6-year's import value whose rows report a weight (code-years with a
    positive total only)."""
    totals: dict[CodeYear, float] = defaultdict(float)
    weighed: dict[CodeYear, float] = defaultdict(float)
    for row in rows:
        key = (str(row["hs6"]), int(row["year"]))
        value = float(row["value_usd"])
        totals[key] += value
        if row.get("quantity_t") is not None:
            weighed[key] += value
    return {key: weighed[key] / total for key, total in totals.items() if total > 0}


def tonnage_incomplete(coverage: float, thresholds: Thresholds = DEFAULTS) -> bool:
    return coverage < thresholds.min_quantity_coverage


def exposure_rows(rows: Iterable[Row], thresholds: Thresholds = DEFAULTS) -> list[dict[str, Any]]:
    """Every metric per (hs6, exporter, year), as `gold_exposure` holds them.

    Rows sharing a key are summed. Code-years with a zero total produce no rows.
    """
    rows = list(rows)
    result = import_shares(rows)
    coverage = quantity_coverage(rows)
    _, values = _totals(rows)
    quantities: dict[ShareKey, float | None] = {}
    for row in rows:
        key = (str(row["hs6"]), int(row["year"]), str(row["exporter_iso3"]))
        q = row.get("quantity_t")
        if q is not None:
            quantities[key] = (quantities.get(key) or 0.0) + float(q)
        else:
            quantities.setdefault(key, None)

    by_code_year: dict[CodeYear, list[float]] = defaultdict(list)
    history: dict[tuple[str, str], dict[int, tuple[float, float]]] = defaultdict(dict)
    for (hs6, year, exporter), share in result.shares.items():
        by_code_year[(hs6, year)].append(share)
        history[(hs6, exporter)][year] = (values[(hs6, year, exporter)], share)
    concentration = {key: hhi(shares) for key, shares in by_code_year.items()}

    out = []
    for (hs6, year, exporter), share in sorted(result.shares.items()):
        h = concentration[(hs6, year)]
        t = trend(history[(hs6, exporter)], year, thresholds)
        out.append({
            "hs6": hs6,
            "exporter_iso3": exporter,
            "year": year,
            "value_usd": values[(hs6, year, exporter)],
            "quantity_t": quantities[(hs6, year, exporter)],
            "quantity_coverage": coverage[(hs6, year)],
            "share": share,
            "share_start": t.share_start,
            "hhi": h,
            "hhi_band": hhi_band(h, thresholds),
            "is_major_source": is_major_source(share, thresholds),
            "share_change_pp": t.share_change_pp,
            "value_cagr": t.value_cagr,
            "years_available": t.years_available,
            "tonnage_incomplete": tonnage_incomplete(coverage[(hs6, year)], thresholds),
        })
    return out
