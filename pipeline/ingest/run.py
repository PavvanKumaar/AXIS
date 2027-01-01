"""Run ingestion for one or more sources; a failing source never stops the others.

In sample mode the event sources run once per recorded fetch (ingest/samples.py), the first
`SAMPLE_FETCH_GAP` before `now`, so the second fetch's windows start from the first one's
manifest entries, as a scheduled run's would. Sample mode never waits between calls.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import httpx
from axis_pipeline.config import EventsConfig, load_commodities, load_events, load_hs_map, load_sources
from axis_pipeline.ingest.baci import fetch_baci, landed_release
from axis_pipeline.ingest.bronze import BronzeWriter, LandedFile
from axis_pipeline.ingest.comtrade import fetch_comtrade
from axis_pipeline.ingest.gdacs import fetch_gdacs
from axis_pipeline.ingest.gdelt import fetch_gdelt
from axis_pipeline.ingest.samples import (
    SAMPLE_API_KEY,
    SAMPLE_FETCH_GAP,
    SAMPLE_FETCHES,
    SAMPLE_PERIODS,
    SAMPLE_RELEASE,
    sample_transport,
)
from axis_pipeline.ingest.usgs import fetch_usgs

TRADE_SOURCES = ("baci", "comtrade")
EVENT_SOURCES = ("gdacs", "usgs", "gdelt")
SOURCES = (*TRADE_SOURCES, *EVENT_SOURCES)
GROUPS = {"events": EVENT_SOURCES, "all": SOURCES}


@dataclass
class IngestResult:
    run_id: str
    landed: dict[str, list[LandedFile]] = field(default_factory=dict)
    failures: dict[str, str] = field(default_factory=dict)
    skipped: dict[str, str] = field(default_factory=dict)  # source -> why nothing was fetched
    notes: dict[str, list[str]] = field(default_factory=dict)  # source -> warnings, e.g. truncation

    @property
    def ok(self) -> bool:
        return not self.failures


def default_periods(today: date | None = None, months: int = 12) -> list[str]:
    """The `months` months ending two months before today (India reports with a lag)."""
    today = today or date.today()
    index = today.year * 12 + today.month - 1 - 2
    return [f"{i // 12:04d}-{i % 12 + 1:02d}" for i in range(index - months + 1, index + 1)]


def expand_sources(names: list[str]) -> list[str]:
    """Replace the groups `events` and `all` by their sources, keeping order, without repeats."""
    out: list[str] = []
    for name in names:
        for source in GROUPS.get(name, (name,)):
            if source not in out:
                out.append(source)
    return out


def _no_wait(_seconds: float) -> None:
    """Sample mode's sleep: recorded answers need no pacing or backoff."""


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
    sources = expand_sources(sources)
    cfg = load_sources()
    watched = load_commodities().hs6_codes
    hs22 = sorted({row["hs22"] for row in load_hs_map() if row["hs17"] in watched})
    writer = BronzeWriter(lake, now=now)
    result = IngestResult(run_id=writer.run_id)
    given_client = client
    if sample:
        sleep = _no_wait if sleep is None else sleep
        client = client or httpx.Client(transport=sample_transport())
        api_key = api_key or SAMPLE_API_KEY
        periods = periods or SAMPLE_PERIODS
        release = release or SAMPLE_RELEASE
    else:
        client = client or httpx.Client(follow_redirects=True)
        api_key = api_key if api_key is not None else os.environ.get(cfg.comtrade_key_env)
        periods = periods or default_periods()
        release = release or cfg.baci_release

    events = load_events() if any(s in EVENT_SOURCES for s in sources) else None
    for source in sources:
        if source in EVENT_SOURCES:
            if sample:
                rounds = [
                    (given_client or httpx.Client(transport=sample_transport(fetch=n)),
                     BronzeWriter(lake, run_id=writer.run_id,
                                  now=writer.now - SAMPLE_FETCH_GAP * (len(SAMPLE_FETCHES) - i)))
                    for i, n in enumerate(SAMPLE_FETCHES, start=1)
                ]
            else:
                rounds = [(client, writer)]
            _ingest_event(source, rounds, events, result, sleep)
            continue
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


def _ingest_event(source: str, rounds, events: EventsConfig, result: IngestResult, sleep) -> None:
    """Fetch one event source for each (client, writer) round; stop at the first failure."""
    landed: list[LandedFile] = []
    for client, writer in rounds:
        try:
            if source == "gdacs":
                landed += fetch_gdacs(client, writer, gdacs=events.gdacs, window=events.window,
                                      sleep=sleep)
            elif source == "usgs":
                landed.append(fetch_usgs(client, writer, usgs=events.usgs, window=events.window,
                                         sleep=sleep))
            else:
                run = fetch_gdelt(client, writer, gdelt=events.gdelt, window=events.window,
                                  sleep=sleep)
                landed += run.landed
                result.notes.setdefault(source, []).extend(
                    f"query {name} returned {events.gdelt.max_records} articles (truncated); "
                    "narrow the query or the window" for name in run.truncated)
                if not run.ok:
                    result.failures[source] = "; ".join(
                        f"query {name}: {reason}" for name, reason in run.failed.items())
                    break
        except Exception as exc:  # noqa: BLE001 - one failing source must not stop the others
            result.failures[source] = f"{type(exc).__name__}: {exc}"
            break
    result.landed[source] = landed
    if not result.notes.get(source):
        result.notes.pop(source, None)
