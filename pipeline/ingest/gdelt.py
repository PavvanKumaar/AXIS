"""GDELT DOC 2.0 article lists, one call per configured query.

Each query keeps its own window from the manifest (see ingest/window.py), so a query that
fails in one run is asked again from its own last landed file. Calls are spaced by
`min_interval_seconds`, and a rate limit (a plain-text 429) is retried with a long backoff.

Only GDELT is called: the artlist holds each article's URL, headline, domain, language,
source country and seen date, and no article page is ever requested. A body that is not JSON
(GDELT reports errors as plain text) is not landed; `{}` means no results and is landed.
A query that returns `max_records` articles is marked truncated, so it can be narrowed.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

import httpx
from axis_pipeline.config import GdeltConfig, WindowConfig
from axis_pipeline.ingest import validate
from axis_pipeline.ingest.bronze import BronzeWriter, LandedFile
from axis_pipeline.ingest.http import FetchError, check, with_retry
from axis_pipeline.ingest.window import window_start

SOURCE = "gdelt"
QUERY_TIME = "%Y%m%d%H%M%S"


@dataclass
class GdeltRun:
    landed: list[LandedFile] = field(default_factory=list)
    truncated: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.failed


def fetch_gdelt(
    client: httpx.Client,
    writer: BronzeWriter,
    *,
    gdelt: GdeltConfig,
    window: WindowConfig,
    sleep: Callable[[float], None] | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> GdeltRun:
    """Land one artlist body per query. Failed queries are reported, not raised, so the
    others still land; the caller reports GDELT as failed when `run.failed` is not empty."""
    pause = time.sleep if sleep is None else sleep
    run = GdeltRun()
    last_call: float | None = None
    for name, query in gdelt.queries.items():
        start = window_start(writer.lake, SOURCE, window, writer.now, query_name=name)
        params = {
            "query": query,
            "mode": "artlist",
            "format": "json",
            "maxrecords": str(gdelt.max_records),
            "sort": "datedesc",
            "startdatetime": start.strftime(QUERY_TIME),
            "enddatetime": writer.now.strftime(QUERY_TIME),
        }
        what = f"GDELT query {name}"
        if last_call is not None:
            wait = gdelt.min_interval_seconds - (clock() - last_call)
            if wait > 0:
                pause(wait)
        try:
            body = with_retry(lambda p=params: check(client.get(gdelt.url, params=p)).content,
                              what=what, backoff=gdelt.retry_backoff_seconds, sleep=sleep)
            parsed = validate.gdelt_body(body, what=what)
        except (FetchError, validate.InvalidBody, httpx.HTTPStatusError) as exc:
            run.failed[name] = str(exc)
            continue
        finally:
            last_call = clock()
        count = len(parsed.get("articles", []))
        truncated = count >= gdelt.max_records
        if truncated:
            run.truncated.append(name)
        run.landed.append(writer.land(
            SOURCE, f"{name}_{writer.now:%Y%m%dT%H%M%SZ}.json", body,
            kind="artlist", url=gdelt.url, query=params, query_name=name,
            window_start=start.strftime("%Y-%m-%dT%H:%M:%SZ"), articles=count,
            truncated=truncated,
        ))
    return run
