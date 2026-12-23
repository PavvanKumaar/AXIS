"""gold_exposure (spec: exposure-metrics): the SQL, its agreement with the Python metrics,
point-in-time columns and the documented hand check."""

from datetime import UTC, date, datetime

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from axis_pipeline.metrics import Thresholds, exposure_rows
from axis_pipeline.transforms.runner import (
    build_silver,
    gold_exposure,
    gold_exposure_as_of,
    gold_path,
    read_table,
)
from exposure_fixtures import case_names, load_case
from helpers import at, land_baci, sample_baci_dir, write_baci_dir

METRICS = ("value_usd", "quantity_coverage", "share", "share_start", "hhi", "share_change_pp",
           "value_cagr")
FLAGS = ("hhi_band", "is_major_source", "years_available", "tonnage_incomplete", "quantity_t")
FIXED = datetime(2026, 2, 1, tzinfo=UTC).replace(tzinfo=None)


def gold(lake):
    return pq.read_table(gold_path(lake, "gold_exposure")).to_pylist()


def facts_table(rows):
    """Edge-case rows as trade facts (BACI, importer India, one release)."""
    n = len(rows)
    return pa.table({
        "source": ["baci"] * n,
        "exporter_iso3": [r["exporter_iso3"] for r in rows],
        "importer_iso3": ["IND"] * n,
        "hs6": [r["hs6"] for r in rows],
        "period": [str(r["year"]) for r in rows],
        "value_usd": pa.array([r["value_usd"] for r in rows], pa.float64()),
        "quantity_t": pa.array([r["quantity_t"] for r in rows], pa.float64()),
        "release": ["V202601"] * n,
        "published_at": pa.array([FIXED] * n, pa.timestamp("us")),
        "ingested_at": pa.array([FIXED] * n, pa.timestamp("us")),
    })


def keyed(rows):
    return {(r["hs6"], r["exporter_iso3"], r["year"]): r for r in rows}


def assert_same(python_rows, sql_rows):
    py, sq = keyed(python_rows), keyed(sql_rows)
    assert py.keys() == sq.keys()
    for key in py:
        for column in METRICS:
            a, b = py[key][column], sq[key][column]
            assert (a is None) == (b is None), (key, column, a, b)
            if a is not None:
                assert a == pytest.approx(b, abs=1e-9), (key, column)
        for column in FLAGS:
            assert py[key][column] == sq[key][column], (key, column)


# -- table shape --------------------------------------------------------------------------


def test_one_row_per_key(sample_lake):
    rows = gold(sample_lake)
    keys = [(r["hs6"], r["exporter_iso3"], r["year"]) for r in rows]
    assert rows and len(keys) == len(set(keys))
    assert {r["commodity_group"] for r in rows} == {"oils", "pharma", "chips"}
    assert {r["release"] for r in rows} == {"V202601"}


def test_shares_sum_to_one(sample_lake):
    totals = {}
    for r in gold(sample_lake):
        totals[(r["hs6"], r["year"])] = totals.get((r["hs6"], r["year"]), 0) + r["share"]
    assert totals and all(v == pytest.approx(1, abs=1e-9) for v in totals.values())


def test_point_in_time_columns_are_the_latest_of_the_inputs(sample_lake):
    facts = [r for r in read_table(sample_lake, "fact_trade").to_pylist()
             if r["source"] == "baci" and r["importer_iso3"] == "IND"]
    for row in gold(sample_lake):
        used = [f for f in facts if f["hs6"] == row["hs6"]
                and row["year"] - 4 <= int(f["period"]) <= row["year"]]
        assert row["ingested_at"] == max(f["ingested_at"] for f in used)
        assert row["published_at"] == max(f["published_at"] for f in used)


def test_gold_as_of_uses_the_value_known_then(tmp_path, lake):
    land_baci(lake, sample_baci_dir(tmp_path / "feb"), now=at("2026-02-01T00:00:00"))
    build_silver(lake)
    revised = sample_baci_dir(tmp_path / "apr")
    year_file = revised / "BACI_HS17_Y2024_V202601.csv"
    year_file.write_text(year_file.read_text().replace(
        "2024,360,699,151110,4601554.080", "2024,360,699,151110,9999999.000"))
    land_baci(lake, revised, now=at("2026-04-01T00:00:00"))
    build_silver(lake)

    def idn_palm(rows):
        return keyed(rows)[("151110", "IDN", 2024)]

    march = idn_palm(gold_exposure_as_of(lake, date(2026, 3, 15)).to_pylist())
    assert march["value_usd"] == pytest.approx(4601554080)
    assert march["ingested_at"] <= datetime(2026, 3, 15)
    assert march["ingested_at"].date() == date(2026, 2, 1)
    current = idn_palm(gold(lake))
    assert current["value_usd"] == pytest.approx(9999999000)
    assert current["ingested_at"].date() == date(2026, 4, 1)


def test_band_changes_with_the_threshold():
    facts = facts_table([{"hs6": "151110", "exporter_iso3": c, "year": 2024, "value_usd": v,
                          "quantity_t": 1.0} for c, v in (("IDN", 50), ("MYS", 30), ("THA", 20))])
    assert {r["hhi_band"] for r in gold_exposure(facts).to_pylist()} == {"high"}
    raised = gold_exposure(facts, Thresholds(hhi_high=0.40)).to_pylist()
    assert {r["hhi_band"] for r in raised} == {"moderate"}
    assert raised[0]["hhi"] == pytest.approx(0.38)


def test_zero_total_code_year_is_listed_in_the_build_report(tmp_path, lake):
    land_baci(lake, write_baci_dir(tmp_path / "b", [
        (2024, 360, 699, 151110, "0.000", "0.000"),
        (2024, 458, 699, 151110, "0.000", "NA"),
        (2024, 156, 699, 294110, "5.000", "1.000"),
    ]))
    result = build_silver(lake)
    assert result.zero_totals == [("151110", 2024)]
    assert "zero_total: HS 151110 2024" in result.report()
    assert {r["hs6"] for r in gold(lake)} == {"294110"}


# -- SQL and Python agree (task 2.9) ------------------------------------------------------


def test_sql_matches_python_on_the_samples(sample_lake):
    facts = [r for r in read_table(sample_lake, "fact_trade").to_pylist()
             if r["source"] == "baci" and r["importer_iso3"] == "IND"]
    python = exposure_rows([{**r, "year": int(r["period"])} for r in facts])
    assert_same(python, gold(sample_lake))


@pytest.mark.parametrize("case", case_names())
def test_sql_matches_python_on_edge_cases(case):
    rows = load_case(case)
    assert_same(exposure_rows(rows), gold_exposure(facts_table(rows)).to_pylist())


# -- hand check (task 2.10, data/samples/README.md) ---------------------------------------

HAND_CHECK = {
    "151110": ({"IDN": 4601554.080, "MYS": 3223401.157, "THA": 5929620.546}, 0.352691),
    "294110": ({"CHN": 206235.947, "DEU": 230194.739, "ITA": 222149.711}, 0.334019),
    "854231": ({"CHN": 1332684.022, "TWN": 1416030.612, "KOR": 1174945.186}, 0.335281),
}


@pytest.mark.parametrize("hs6", sorted(HAND_CHECK))
def test_gold_matches_the_documented_hand_check(sample_lake, hs6):
    values, documented_hhi = HAND_CHECK[hs6]
    total = sum(values.values())
    rows = {r["exporter_iso3"]: r for r in gold(sample_lake) if r["hs6"] == hs6 and r["year"] == 2024}
    assert rows.keys() == values.keys()
    for country, value in values.items():
        assert rows[country]["share"] == pytest.approx(value / total, abs=1e-9)
        assert rows[country]["value_usd"] == pytest.approx(value * 1000)
    exact = sum((v / total) ** 2 for v in values.values())
    assert all(r["hhi"] == pytest.approx(exact, abs=1e-9) for r in rows.values())
    assert round(exact, 6) == documented_hhi
    assert {r["hhi_band"] for r in rows.values()} == {"high"}
