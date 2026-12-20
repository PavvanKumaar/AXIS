import re

import pytest
from axis_pipeline.paths import samples_dir
from axis_pipeline.transforms.runner import read_table


def documented_total() -> float:
    text = (samples_dir() / "README.md").read_text()
    return float(re.search(r"Hand-check total \(value_usd\): (\d+)", text).group(1))


def test_palm_oil_2023_matches_hand_check(sample_lake):
    total = sum(
        r["value_usd"] for r in read_table(sample_lake, "fact_trade").to_pylist()
        if r["source"] == "baci" and r["hs6"] == "151110" and r["period"] == "2023"
        and r["importer_iso3"] == "IND"
    )
    assert total == pytest.approx(documented_total(), abs=0.5)
