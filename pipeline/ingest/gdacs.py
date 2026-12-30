"""GDACS hazard alerts (`geteventlist/SEARCH`), every result page, at all alert levels.

The window is the shared manifest window (see ingest/window.py), with a longer first lookback.
GDACS returns every event still running inside the range, so new episodes of long cyclones,
floods and droughts are fetched again (docs/events-sources.md). GDACS returns only orange and
red unless asked, so every configured level is requested.

Results come 100 to a page. Pages are requested until one is short or answers 204. Every page
is checked to be a feature collection before any is landed, so a bad page lands nothing and
the window does not move. Each page is landed unchanged as its own file. If the first page
answers 204 (no event running at all), nothing is landed and the fetch succeeds with 0 events.
"""

from __future__ import annotations

import httpx
from axis_pipeline.config import GdacsConfig, WindowConfig
from axis_pipeline.ingest import validate
from axis_pipeline.ingest.bronze import BronzeWriter, LandedFile
from axis_pipeline.ingest.http import FetchError, check, with_retry
from axis_pipeline.ingest.window import window_start

SOURCE = "gdacs"
PAGE_SIZE = 100  # fixed by GDACS
MAX_PAGES = 50  # 5,000 events; a 30-day first run is about 13 pages
QUERY_TIME = "%Y-%m-%dT%H:%M:%S"


def fetch_gdacs(
    client: httpx.Client,
    writer: BronzeWriter,
    *,
    gdacs: GdacsConfig,
    window: WindowConfig,
    sleep=None,
) -> list[LandedFile]:
    """Land every page of GDACS events running since the window start. Returns the files."""
    start = window_start(writer.lake, SOURCE, window, writer.now, gdacs.first_lookback_days)
    base = {
        "eventlist": ";".join(gdacs.event_types),
        "alertlevel": ";".join(gdacs.alert_levels),
        "fromdate": start.strftime(QUERY_TIME),
        "todate": writer.now.strftime(QUERY_TIME),
    }
    pages: list[tuple[dict, bytes, int]] = []
    for number in range(1, MAX_PAGES + 1):
        query = {**base, "pagenumber": str(number)}
        what = f"GDACS events {base['fromdate']}Z to {base['todate']}Z, page {number}"
        response = with_retry(lambda q=query: check(client.get(gdacs.url, params=q)),
                              what=what, sleep=sleep)
        if response.status_code == 204 or (number > 1 and not response.content):
            break  # past the last page
        parsed = validate.feature_collection(response.content, what=what)
        count = len(parsed["features"])
        pages.append((query, response.content, count))
        if count < PAGE_SIZE:
            break
    else:
        raise FetchError(f"GDACS returned more than {MAX_PAGES} full pages; nothing was landed")
    return [
        writer.land(
            SOURCE, f"events_{writer.now:%Y%m%dT%H%M%SZ}_p{int(q['pagenumber']):02d}.geojson", body,
            kind="events", url=gdacs.url, query=q, page=int(q["pagenumber"]),
            window_start=start.strftime("%Y-%m-%dT%H:%M:%SZ"), events=count,
        )
        for q, body, count in pages
    ]
