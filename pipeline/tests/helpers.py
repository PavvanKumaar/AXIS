"""Shared test helpers (imported by conftest and the test modules)."""

from __future__ import annotations

import csv
import shutil
from datetime import UTC, datetime
from pathlib import Path

from axis_pipeline.ingest.baci import zip_name
from axis_pipeline.ingest.bronze import BronzeWriter, LandedFile
from axis_pipeline.ingest.samples import baci_zip_bytes
from axis_pipeline.paths import samples_dir

BACI_HEADER = ["t", "i", "j", "k", "v", "q"]
COUNTRY_HEADER = ["country_code", "country_name", "country_iso2", "country_iso3"]
PRODUCT_HEADER = ["code", "description"]


def at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


def no_sleep(_: float) -> None:
    return None


def _write_csv(path: Path, header: list[str], rows: list[tuple]) -> None:
    with open(path, "w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)


def write_baci_dir(directory: Path, trade: list[tuple], countries=None, products=None,
                   release: str = "V202601") -> Path:
    """A tiny BACI release laid out like the real one; code files default to the samples'."""
    directory.mkdir(parents=True, exist_ok=True)
    by_year: dict[str, list[tuple]] = {}
    for row in trade:
        by_year.setdefault(str(row[0]), []).append(row)
    for year, rows in by_year.items():
        _write_csv(directory / f"BACI_HS17_Y{year}_{release}.csv", BACI_HEADER, rows)
    sample = samples_dir() / "baci"
    for name, rows, header in (
        (f"country_codes_{release}.csv", countries, COUNTRY_HEADER),
        (f"product_codes_HS17_{release}.csv", products, PRODUCT_HEADER),
    ):
        if rows is None:
            shutil.copy(sample / name.replace(release, "V202601"), directory / name)
        else:
            _write_csv(directory / name, header, rows)
    return directory


def land_baci(lake: Path, directory: Path, release: str = "V202601",
              now: datetime | None = None) -> LandedFile:
    return BronzeWriter(lake, now=now).land(
        "baci", zip_name(release), baci_zip_bytes(directory),
        kind="release_zip", release=release, url="test://baci",
    )
