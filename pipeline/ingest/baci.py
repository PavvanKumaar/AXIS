"""CEPII BACI (annual HS6 trade): fetch a release zip and extract the rows AXIS needs.

The full HS17 release is about 2 GB. The fetcher streams it straight into bronze, unchanged.
Extraction reads each year file inside the zip and keeps only rows for watched HS6 codes:
that covers India's imports of those codes and every other country's exports of them,
which phase 2 needs for fallback ranking. Everything else is dropped before silver.
"""

from __future__ import annotations

import re
import shutil
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

import duckdb
import httpx
import pyarrow as pa
from axis_pipeline.ingest import validate
from axis_pipeline.ingest.bronze import BronzeWriter, LandedFile, read_manifest
from axis_pipeline.ingest.http import check, with_retry

YEAR_FILE = re.compile(r"^BACI_HS17_Y(\d{4})_(V\d+)\.csv$")
COUNTRY_FILE = re.compile(r"^country_codes_(V\d+)\.csv$")
PRODUCT_FILE = re.compile(r"^product_codes_HS17_(V\d+)\.csv$")


class DownloadBlockedError(RuntimeError):
    """CEPII refused the download (HTTP 403). It blocks cloud networks such as GitHub's runners."""


def zip_name(release: str) -> str:
    return f"BACI_HS17_{release}.zip"


def landed_release(writer: BronzeWriter, release: str) -> dict | None:
    """The newest manifest entry for this release's zip, or None if it has not landed.

    Only zips that passed the archive check are in the manifest, so a truncated download
    never counts as landed.
    """
    entries = [
        e for e in read_manifest(writer.lake)
        if e["source"] == "baci" and e.get("kind") == "release_zip" and e.get("release") == release
    ]
    return max(entries, key=lambda e: e["fetched_at"]) if entries else None


def fetch_baci(
    client: httpx.Client,
    writer: BronzeWriter,
    release: str,
    url: str,
    *,
    force: bool = False,
    sleep=None,
) -> LandedFile | None:
    """Stream the release zip into bronze as received, retrying the whole download on failure.

    A release already in the manifest is skipped (returns None, makes no request) unless
    `force` is set: the zip is about 800 MB and a release never changes once published.
    """
    if not force and landed_release(writer, release):
        return None

    def download() -> LandedFile:
        with client.stream("GET", url, timeout=httpx.Timeout(60.0, read=300.0)) as response:
            if response.status_code == 403:
                raise DownloadBlockedError(
                    f"CEPII refused BACI {release} (HTTP 403). It blocks cloud networks such as "
                    "GitHub's runners but allows home connections: seed the release from your own "
                    "machine with `axis-pipeline sync --lake <empty dir>` (README, Databricks setup)."
                )
            check(response)
            return writer.land(
                "baci",
                zip_name(release),
                response.iter_bytes(1 << 20),
                validate=lambda path: validate.zip_file(path, what=f"BACI {release}"),
                kind="release_zip",
                release=release,
                url=url,
            )

    return with_retry(download, what=f"BACI {release} download", sleep=sleep)


@dataclass(frozen=True)
class BaciExtract:
    trade: pa.Table  # t, i, j, k, v, q as text, watched codes only
    countries: pa.Table  # country_code, country_name, country_iso2, country_iso3
    products: pa.Table  # code, description


def _copy_member(archive: zipfile.ZipFile, member: str, directory: Path) -> Path:
    target = directory / Path(member).name  # never trust paths inside the archive
    with archive.open(member) as source, open(target, "wb") as sink:
        shutil.copyfileobj(source, sink, 1 << 20)
    return target


def extract_baci(zip_path: Path, watched: list[str]) -> BaciExtract:
    """Read a landed BACI zip; keep trade rows whose HS6 code is watched."""
    con = duckdb.connect()
    con.register("watched", pa.table({"hs6": pa.array(watched, pa.string())}))
    trade: list[pa.Table] = []
    countries = products = None
    with zipfile.ZipFile(zip_path) as archive, tempfile.TemporaryDirectory() as tmp:
        for member in archive.namelist():
            base = Path(member).name
            if YEAR_FILE.match(base):
                path = _copy_member(archive, member, Path(tmp))
                trade.append(
                    con.sql(
                        "SELECT t, i, j, k, v, q FROM read_csv($path, header = true, delim = ',', "
                        "auto_detect = false, columns = {'t': 'VARCHAR', 'i': 'VARCHAR', 'j': 'VARCHAR', "
                        "'k': 'VARCHAR', 'v': 'VARCHAR', 'q': 'VARCHAR'}) "
                        "WHERE lpad(trim(k), 6, '0') IN (SELECT hs6 FROM watched)",
                        params={"path": str(path)},
                    ).to_arrow_table()
                )
                path.unlink()
            elif COUNTRY_FILE.match(base) or PRODUCT_FILE.match(base):
                path = _copy_member(archive, member, Path(tmp))
                table = con.sql(
                    "SELECT * FROM read_csv($path, all_varchar = true, header = true)",
                    params={"path": str(path)},
                ).to_arrow_table()
                if COUNTRY_FILE.match(base):
                    countries = table
                else:
                    products = table
    if countries is None or products is None:
        raise ValueError(f"{zip_path.name} is missing its country or product code file")
    if not trade:
        raise ValueError(f"{zip_path.name} contains no BACI_HS17_Y<year> files")
    return BaciExtract(trade=pa.concat_tables(trade), countries=countries, products=products)
