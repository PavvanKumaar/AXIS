"""Run ingestion for one or more sources; a failing source never stops the others."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import httpx
from axis_pipeline.config import load_commodities, load_hs_map, load_sources
from axis_pipeline.ingest.baci import fetch_baci, landed_release
from axis_pipeline.ingest.bronze import BronzeWriter, LandedFile
from axis_pipeline.ingest.comtrade import fetch_comtrade
from axis_pipeline.ingest.samples import (
    SAMPLE_API_KEY,
    SAMPLE_PERIODS,
    SAMPLE_RELEASE,
    sample_transport,
)

SOURCES = ("baci", "comtrade")


@dataclass
class IngestResult:
    run_id: str
    landed: dict[str, list[LandedFile]] = field(default_factory=dict)
    failures: dict[str, str] = field(default_factory=dict)
    skipped: dict[str, str] = field(default_factory=dict)  # source -> why nothing was fetched

    @property
    def ok(self) -> bool:
        return not self.failures


def default_periods(today: date | None = None, months: int = 12) -> list[str]:
    """The `months` months ending two months before today (India reports with a lag)."""
    today = today or date.today()
    index = today.year * 12 + today.month - 1 - 2
    return [f"{i // 12:04d}-{i % 12 + 1:02d}" for i in range(index - months + 1, index + 1)]


def run_ingest(
    lake: Path,
    sources: list[str],
    *,
    sample: bool = False,
    client: httpx.Client | None = None,
    now: datetime | None = None,
    api_key: str | None = None,
    periods: list[str] | None = None,
    release: str | None = None,
    force: bool = False,
    sleep=None,
) -> IngestResult:
    cfg = load_sources()
    watched = load_commodities().hs6_codes
    hs22 = sorted({row["hs22"] for row in load_hs_map() if row["hs17"] in watched})
    writer = BronzeWriter(lake, now=now)
    result = IngestResult(run_id=writer.run_id)
    if sample:
        client = client or httpx.Client(transport=sample_transport())
        api_key = api_key or SAMPLE_API_KEY
        periods = periods or SAMPLE_PERIODS
        release = release or SAMPLE_RELEASE
    else:
        client = client or httpx.Client(follow_redirects=True)
        api_key = api_key if api_key is not None else os.environ.get(cfg.comtrade_key_env)
        periods = periods or default_periods()
        release = release or cfg.baci_release

    for source in sources:
        try:
            if source == "baci":
                got = fetch_baci(client, writer, release, cfg.baci_url(release), force=force, sleep=sleep)
                landed = [got] if got else []
                if got is None:
                    entry = landed_release(writer, release)
                    result.skipped[source] = (
                        f"release {release} already landed ({entry['path']}); "
                        "use --force to download it again"
                    )
            elif source == "comtrade":
                landed = fetch_comtrade(
                    client, writer,
                    periods=periods, hs_codes=hs22, reporter_code=cfg.india_code,
                    api_key=api_key, data_url=cfg.comtrade_data_url,
                    availability_url=cfg.comtrade_availability_url,
                    key_env=cfg.comtrade_key_env, sleep=sleep,
                )
            else:
                raise ValueError(f"unknown source {source!r}")
            result.landed[source] = landed
        except Exception as exc:  # noqa: BLE001 - one failing source must not stop the others
            result.failures[source] = f"{type(exc).__name__}: {exc}"
    return result
