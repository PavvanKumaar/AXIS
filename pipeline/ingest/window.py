"""Fetch windows for the incremental event sources (USGS, GDELT), read from the manifest.

The window starts at the newest `fetched_at` of a landed file for the source, minus the
configured overlap. A source that has never landed looks back `first_lookback_days`.
A failed fetch lands nothing, so it never moves the window forward.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from axis_pipeline.config import WindowConfig
from axis_pipeline.ingest.bronze import read_manifest

FETCHED_AT = "%Y-%m-%dT%H:%M:%SZ"


def last_fetched(lake: Path, source: str) -> datetime | None:
    """The newest `fetched_at` of a landed file for `source`, or None."""
    times = [
        datetime.strptime(e["fetched_at"], FETCHED_AT).replace(tzinfo=UTC)
        for e in read_manifest(lake)
        if e.get("source") == source and e.get("fetched_at")
    ]
    return max(times) if times else None


def window_start(lake: Path, source: str, window: WindowConfig, now: datetime) -> datetime:
    """Where this run's window for `source` starts (UTC)."""
    last = last_fetched(lake, source)
    if last is None:
        return now.astimezone(UTC) - timedelta(days=window.first_lookback_days)
    return last - timedelta(hours=window.overlap_hours)
