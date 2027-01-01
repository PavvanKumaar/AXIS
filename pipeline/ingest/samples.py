"""Offline stand-ins for the live sources, built from data/samples/.

Sample mode runs the same fetchers as live mode through an httpx MockTransport that
serves the recorded files, so the code paths are the same and nothing touches the network.

The event samples (data/samples/events/) hold two fetches, `fetch1/` and `fetch2/`, so one
sample run can land an update: a cyclone's next episode and a quake whose preferred id
changes. Sample mode runs the event fetchers once per fetch, `SAMPLE_FETCH_GAP` apart
(ingest/run.py). A GDELT query with no file in a fetch gets `{}`, GDELT's empty answer.
"""

from __future__ import annotations

import io
import zipfile
from datetime import timedelta
from pathlib import Path

import httpx
from axis_pipeline.config import load_events
from axis_pipeline.paths import samples_dir

SAMPLE_RELEASE = "V202601"
SAMPLE_PERIODS = ["2023-05", "2023-06"]
SAMPLE_API_KEY = "sample-key"  # not a real key; the sample transport ignores it
FIXED_ZIP_TIME = (2025, 1, 15, 0, 0, 0)
SAMPLE_FETCHES = (1, 2)
SAMPLE_FETCH_GAP = timedelta(hours=6)  # one scheduled event run apart


def baci_zip_bytes(directory: Path | None = None) -> bytes:
    """Zip the sample BACI files the way a release is packed, with fixed timestamps."""
    directory = directory or samples_dir() / "baci"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(directory.glob("*.csv")):
            info = zipfile.ZipInfo(path.name, date_time=FIXED_ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, path.read_bytes())
    return buffer.getvalue()


def _event_response(request: httpx.Request, folder: Path, gdelt_names: dict[str, str]):
    """The recorded event body for a request, or None when it is not an event source."""
    host = request.url.host
    if host.endswith("gdacs.org"):
        if request.url.params.get("pagenumber", "1") != "1":
            return httpx.Response(204)  # GDACS answers the page after the last with 204
        return _file_or(folder / "gdacs.geojson", 204)
    if host == "earthquake.usgs.gov":
        return _file_or(folder / "usgs.geojson", None, b'{"type":"FeatureCollection","features":[]}')
    if host == "api.gdeltproject.org":
        name = gdelt_names.get(request.url.params.get("query", ""))
        if name is None:
            return httpx.Response(200, text="Your query was too short or too long.")
        return _file_or(folder / f"gdelt_{name}.json", None, b"{}")
    return None


def _file_or(file: Path, status: int | None, empty: bytes = b"") -> httpx.Response:
    if file.exists():
        return httpx.Response(200, content=file.read_bytes())
    return httpx.Response(status) if status else httpx.Response(200, content=empty)


def sample_transport(directory: Path | None = None, fetch: int = 1) -> httpx.MockTransport:
    """Serve data/samples/ (or `directory`). Event sources answer from `events/fetch<N>/`."""
    root = directory or samples_dir()
    events = root / "events" / f"fetch{fetch}"
    gdelt_names = {query: name for name, query in load_events().gdelt.queries.items()}

    def handler(request: httpx.Request) -> httpx.Response:
        answer = _event_response(request, events, gdelt_names)
        if answer is not None:
            return answer
        path = request.url.path
        if path.endswith(".zip"):
            return httpx.Response(200, content=baci_zip_bytes(root / "baci"))
        period = request.url.params.get("period", "")
        if "/getDa/" in path:
            name = f"availability_IND_M_{period}.json"
        elif "/get/" in path:
            name = f"IND_M_{period}.json"
        else:
            return httpx.Response(404)
        file = root / "comtrade" / name
        if not file.exists():
            return httpx.Response(200, json={"elements": 0, "count": 0, "data": [], "error": ""})
        return httpx.Response(200, content=file.read_bytes())

    return httpx.MockTransport(handler)
