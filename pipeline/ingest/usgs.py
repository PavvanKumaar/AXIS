"""USGS earthquakes (FDSN event service, GeoJSON), fetched by update time.

One call per run asks for quakes of at least `min_magnitude` whose `updated` time is after
the window start (see ingest/window.py), so a revised older quake is fetched again. The FDSN
limit is 20,000 events; a 6-hour window holds a few dozen. The service only searches events
from the last 30 days by default (its `starttime` default), which covers every revision
this pipeline acts on.

The body is checked to be a GeoJSON feature collection before it is landed unchanged. An
empty collection is a quiet window: it is landed and the fetch succeeds.
"""

from __future__ import annotations

import httpx
from axis_pipeline.config import UsgsConfig, WindowConfig
from axis_pipeline.ingest import validate
from axis_pipeline.ingest.bronze import BronzeWriter, LandedFile
from axis_pipeline.ingest.http import get_json
from axis_pipeline.ingest.window import window_start

SOURCE = "usgs"
QUERY_TIME = "%Y-%m-%dT%H:%M:%S"


def fetch_usgs(
    client: httpx.Client,
    writer: BronzeWriter,
    *,
    usgs: UsgsConfig,
    window: WindowConfig,
    sleep=None,
) -> LandedFile:
    """Land one GeoJSON body of quakes updated since the window start."""
    start = window_start(writer.lake, SOURCE, window, writer.now)
    query = {
        "format": "geojson",
        "minmagnitude": f"{usgs.min_magnitude:g}",
        "updatedafter": start.strftime(QUERY_TIME),
        "orderby": "time",
    }
    what = f"USGS quakes updated after {query['updatedafter']}Z"
    body = get_json(client, usgs.url, params=query, what=what, sleep=sleep)
    parsed = validate.feature_collection(body, what=what)
    return writer.land(
        SOURCE, f"quakes_{writer.now:%Y%m%dT%H%M%SZ}.geojson", body,
        kind="quakes", url=usgs.url, query=query,
        window_start=start.strftime("%Y-%m-%dT%H:%M:%SZ"), events=len(parsed["features"]),
    )
