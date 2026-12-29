import json
from datetime import UTC, datetime

import httpx
import pytest
import respx
from axis_pipeline.config import load_events
from axis_pipeline.ingest.bronze import BronzeWriter, read_manifest
from axis_pipeline.ingest.http import FetchError
from axis_pipeline.ingest.usgs import fetch_usgs
from axis_pipeline.ingest.validate import InvalidBody
from axis_pipeline.ingest.window import last_fetched, window_start

EVENTS = load_events()
URL = EVENTS.usgs.url
T1 = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
T2 = datetime(2026, 12, 20, 18, 0, tzinfo=UTC)
T3 = datetime(2026, 12, 21, 0, 0, tzinfo=UTC)


def collection(*features) -> dict:
    return {"type": "FeatureCollection", "metadata": {"count": len(features)},
            "features": list(features)}


def quake(qid: str, mag: float, time_ms: int, updated_ms: int) -> dict:
    return {"type": "Feature", "id": qid,
            "properties": {"mag": mag, "time": time_ms, "updated": updated_ms,
                           "ids": f",{qid},", "place": "18 km SSW of Hualien City, Taiwan"},
            "geometry": {"type": "Point", "coordinates": [121.5, 23.8, 10.0]}}


def fetch(lake, now, run_id):
    with httpx.Client() as client:
        return fetch_usgs(client, BronzeWriter(lake, run_id=run_id, now=now),
                          usgs=EVENTS.usgs, window=EVENTS.window)


def params(route) -> dict:
    return dict(route.calls.last.request.url.params)


@respx.mock
def test_first_run_asks_for_7_days_and_m45(lake):
    route = respx.get(URL).mock(return_value=httpx.Response(200, json=collection()))
    fetch(lake, T1, "r1")
    sent = params(route)
    assert sent["updatedafter"] == "2026-12-13T12:00:00"  # T1 minus the 7-day first lookback
    assert sent["minmagnitude"] == "4.5"  # a 4.2 quake is never asked for
    assert sent["format"] == "geojson"
    assert sent["orderby"] == "time"


@respx.mock
def test_revised_older_quake_is_landed_unchanged(lake):
    # occurred 3 days before the run, revised (magnitude 6.1 -> 6.4) inside the window
    old_time = int(datetime(2026, 12, 17, 3, 0, tzinfo=UTC).timestamp() * 1000)
    updated = int(datetime(2026, 12, 20, 9, 0, tzinfo=UTC).timestamp() * 1000)
    body = json.dumps(collection(quake("us7000abcd", 6.4, old_time, updated))).encode()
    respx.get(URL).mock(return_value=httpx.Response(200, content=body))
    landed = fetch(lake, T1, "r1")
    assert landed.path.read_bytes() == body
    assert landed.entry["source"] == "usgs"
    assert landed.entry["events"] == 1
    assert landed.entry["fetched_at"] == "2026-12-20T12:00:00Z"
    assert landed.entry["run_id"] == "r1"
    assert landed.path.suffix == ".geojson"


@respx.mock
def test_next_window_is_last_fetch_minus_overlap(lake):
    route = respx.get(URL).mock(return_value=httpx.Response(200, json=collection()))
    fetch(lake, T1, "r1")
    fetch(lake, T2, "r2")
    assert params(route)["updatedafter"] == "2026-12-20T06:00:00"  # T1 minus 6 h


@respx.mock
def test_failed_run_does_not_move_the_window(lake):
    ok = httpx.Response(200, json=collection())
    route = respx.get(URL).mock(return_value=ok)
    fetch(lake, T1, "r1")
    route.mock(return_value=httpx.Response(503))
    with pytest.raises(FetchError, match="USGS"):
        fetch(lake, T2, "r2")
    assert [e["run_id"] for e in read_manifest(lake)] == ["r1"]
    assert last_fetched(lake, "usgs") == T1
    route.mock(return_value=ok)
    fetch(lake, T3, "r3")
    assert params(route)["updatedafter"] == "2026-12-20T06:00:00"  # still from T1, not T2


@respx.mock
def test_quiet_window_is_landed_and_succeeds(lake):
    respx.get(URL).mock(return_value=httpx.Response(200, json=collection()))
    landed = fetch(lake, T1, "r1")
    assert landed.entry["events"] == 0
    assert landed.path.exists()
    assert len(read_manifest(lake)) == 1


@pytest.mark.parametrize("body", [
    b"",
    b"<html><body>Service unavailable</body></html>",
    b'{"type": "Feature", "properties": {}}',
    b'{"type": "FeatureCollection"}',
    b"[]",
])
@respx.mock
def test_invalid_body_lands_nothing(lake, body):
    respx.get(URL).mock(return_value=httpx.Response(200, content=body))
    with pytest.raises(InvalidBody, match="USGS quakes updated after"):
        fetch(lake, T1, "r1")
    assert read_manifest(lake) == []
    assert not (lake / "bronze" / "source=usgs").exists()


@respx.mock
def test_retries_a_transient_error(lake):
    route = respx.get(URL).mock(side_effect=[
        httpx.Response(502), httpx.ConnectError("reset"), httpx.Response(200, json=collection())])
    fetch(lake, T1, "r1")
    assert route.call_count == 3


def test_window_ignores_other_sources(lake):
    BronzeWriter(lake, run_id="c1", now=T2).land("comtrade", "x.json", b"{}")
    assert window_start(lake, "usgs", EVENTS.window, T3) == datetime(2026, 12, 14, 0, tzinfo=UTC)
