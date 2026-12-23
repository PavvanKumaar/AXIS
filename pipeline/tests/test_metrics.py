"""Exposure metrics (spec: exposure-metrics). Plain-Python reference functions."""

import math
import random
import subprocess
import sys

import pytest
from axis_pipeline.metrics import (
    Thresholds,
    exposure_rows,
    hhi,
    hhi_band,
    import_shares,
    is_major_source,
    quantity_coverage,
    tonnage_incomplete,
    trend,
)
from exposure_fixtures import case_names, load_case


def row(exporter, value, year=2024, hs6="151110", quantity=1.0):
    return {"hs6": hs6, "exporter_iso3": exporter, "year": year, "value_usd": value, "quantity_t": quantity}


def by_exporter(rows, year=2024):
    return {r["exporter_iso3"]: r for r in rows if r["year"] == year}


# Import share

def test_shares_of_three_suppliers():
    result = import_shares([row("IDN", 50), row("MYS", 30), row("THA", 20)])
    assert result.shares == pytest.approx(
        {("151110", 2024, "IDN"): 0.5, ("151110", 2024, "MYS"): 0.3, ("151110", 2024, "THA"): 0.2})


def test_shares_sum_to_one():
    rng = random.Random(7)
    rows = [row(f"C{i}", rng.uniform(0, 1e9)) for i in range(25)]
    assert sum(import_shares(rows).shares.values()) == pytest.approx(1, abs=1e-9)


def test_shares_computed_before_the_watchlist():
    shares = import_shares([row("IDN", 40), row("MYS", 30), row("THA", 20), row("ARG", 10)]).shares
    shown = [shares[("151110", 2024, c)] for c in ("IDN", "MYS", "THA")]
    assert shown == pytest.approx([0.4, 0.3, 0.2])


def test_no_imports_gives_no_rows():
    result = import_shares([])
    assert result.shares == {} and result.zero_totals == []
    assert exposure_rows([]) == []


def test_all_zero_total_gives_no_rows_and_is_reported():
    rows = load_case("all_zero_total")
    result = import_shares(rows)
    assert ("151110", 2024) in result.zero_totals
    assert not any(k[0] == "151110" for k in result.shares)
    assert {r["hs6"] for r in exposure_rows(rows)} == {"294110"}


# HHI and band

def test_hhi_of_three_suppliers():
    assert hhi([0.5, 0.3, 0.2]) == pytest.approx(0.38)
    assert hhi_band(0.38) == "high"


def test_single_source():
    shares = import_shares([row("IDN", 10)]).shares
    assert hhi(shares.values()) == 1.0
    assert hhi_band(1.0) == "high"


@pytest.mark.parametrize(("case", "expected", "band"), [
    ("equal_10", 0.10, "low"), ("equal_5", 0.20, "moderate"), ("equal_4", 0.25, "high"),
    ("hhi_at_lower_threshold", 0.15, "moderate"),
])
def test_edge_case_bands(case, expected, band):
    rows = exposure_rows(load_case(case))
    assert rows and all(r["hhi"] == pytest.approx(expected, abs=1e-9) for r in rows)
    assert {r["hhi_band"] for r in rows} == {band}


def test_band_thresholds_come_from_configuration():
    assert hhi_band(0.38) == "high"
    assert hhi_band(0.38, Thresholds(hhi_high=0.40)) == "moderate"


def test_hhi_stays_within_bounds_on_random_shares():
    rng = random.Random(2024)
    for _ in range(500):
        n = rng.randint(1, 40)
        weights = [rng.random() ** rng.choice([1, 3, 8]) for _ in range(n)]
        total = sum(weights)
        if total == 0:
            continue
        value = hhi(w / total for w in weights)
        assert 1 / n - 1e-12 <= value <= 1 + 1e-12


# Major source

def test_major_source_boundary():
    assert is_major_source(0.05) and not is_major_source(0.0499)
    rows = by_exporter(exposure_rows(load_case("major_source_boundary")))
    assert rows["MYS"]["share"] == 0.05 and rows["MYS"]["is_major_source"] is True
    assert rows["THA"]["share"] == pytest.approx(0.0499) and rows["THA"]["is_major_source"] is False


# Trend

def test_share_change_over_the_window():
    t = trend({2020: (40, 0.40), 2024: (50, 0.50)}, 2024)
    assert t.share_change_pp == pytest.approx(10.0)
    assert t.share_start == 0.40


def test_value_growth():
    t = trend({2020: (100, 0.5), 2024: (146.41, 0.5)}, 2024)
    assert t.value_cagr == pytest.approx(0.10)


def test_short_history_is_null():
    t = trend({2023: (10, 0.1), 2024: (12, 0.1)}, 2024)
    assert (t.share_start, t.share_change_pp, t.value_cagr) == (None, None, None)
    assert t.years_available == 2
    mys = by_exporter(exposure_rows(load_case("new_supplier")))["MYS"]
    assert (mys["share_change_pp"], mys["value_cagr"], mys["years_available"]) == (None, None, 2)


def test_zero_start_value():
    t = trend({2020: (0, 0.0), 2024: (50, 0.25)}, 2024)
    assert t.value_cagr is None
    assert t.share_start == 0.0 and t.share_change_pp == pytest.approx(25.0)


def test_missing_middle_year():
    idn = by_exporter(exposure_rows(load_case("missing_middle_year")))["IDN"]
    assert idn["years_available"] == 4
    # IDN 100 of 200 in 2020 and 2024: no change, flat value.
    assert idn["share_change_pp"] == pytest.approx(0.0) and idn["value_cagr"] == pytest.approx(0.0)
    assert idn["share_start"] == pytest.approx(0.5)


def test_trend_window_from_configuration():
    t = trend({2022: (100, 0.2), 2024: (121, 0.3)}, 2024, Thresholds(trend_window_years=3))
    assert t.share_change_pp == pytest.approx(10.0) and t.value_cagr == pytest.approx(0.10)


# Weight coverage

def test_one_supplier_without_weight():
    rows = load_case("null_quantity")
    coverage = quantity_coverage(rows)[("151110", 2024)]
    assert coverage == pytest.approx(0.6) and tonnage_incomplete(coverage)
    out = by_exporter(exposure_rows(rows))
    assert out["MYS"]["quantity_t"] is None and out["IDN"]["quantity_t"] == 5.0


def test_full_coverage():
    coverage = quantity_coverage([row("IDN", 60), row("MYS", 40)])[("151110", 2024)]
    assert coverage == 1.0 and not tonnage_incomplete(coverage)


# Every edge case

@pytest.mark.parametrize("case", case_names())
def test_edge_cases_are_consistent(case):
    rows = exposure_rows(load_case(case))
    keys = [(r["hs6"], r["exporter_iso3"], r["year"]) for r in rows]
    assert len(keys) == len(set(keys))
    totals = {}
    for r in rows:
        totals[(r["hs6"], r["year"])] = totals.get((r["hs6"], r["year"]), 0) + r["share"]
        assert 0 <= r["quantity_coverage"] <= 1
        assert not math.isnan(r["hhi"])
    assert all(v == pytest.approx(1, abs=1e-9) for v in totals.values())


# Dependencies (task 1.4)

def test_metrics_import_without_spark_or_duckdb():
    code = ("import sys, axis_pipeline.metrics; "
            "print(sorted(m for m in ('pyspark', 'duckdb') if m in sys.modules))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"
