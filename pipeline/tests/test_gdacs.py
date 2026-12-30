import json
from datetime import UTC, datetime

import httpx
import pytest
import respx
from axis_pipeline.config import load_events
from axis_pipeline.ingest.bronze import BronzeWriter, read_manifest
from axis_pipeline.ingest.gdacs import PAGE_SIZE, fetch_gdacs
from axis_pipeline.ingest.http import FetchError
from axis_pipeline.ingest.validate import InvalidBody

EVENTS = load_events()
URL = EVENTS.gdacs.url
T1 = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
T2 = datetime(2026, 12, 20, 18, 0, tzinfo=UTC)


def event(etype: str, eid: int, episode: int, level: str, fromdate: str, todate: str) -> dict:
    return {"type": "Feature",
            "properties": {"eventtype": etype, "eventid": eid, "episodeid": episode,
                           "alertlevel": level, "fromdate": fromdate, "todate": todate,
                           "iso3": "PHL", "country": "Philippines"},
            "geometry": {"type": "Point", "coordinates": [125.0, 12.0]}}


def page(*features) -> httpx.Response:
    return httpx.Response(200, json={"type": "FeatureCollection", "features": list(features),
                                     "bbox": None})


def fill(n: int, start: int = 0) -> list[dict]:
    return [event("WF", 1_000_000 + start + i, 1, "Green", "2026-12-19T00:00:00",
                  "2026-12-20T00:00:00") for i in range(n)]


def fetch(lake, now, run_id):
    with httpx.Client() as client:
        return fetch_gdacs(client, BronzeWriter(lake, run_id=run_id, now=now),
                           gdacs=EVENTS.gdacs, window=EVENTS.window)


def landed_events(files) -> list[tuple]:
    return [(f["properties"]["eventtype"], f["properties"]["eventid"],
             f["properties"]["episodeid"], f["properties"]["alertlevel"])
            for lf in files for f in json.loads(lf.path.read_bytes())["features"]]


@respx.mock
def test_green_and_red_landed_with_all_levels_requested(lake):
    flood = event("FL", 1102, 1, "Green", "2026-12-18T00:00:00", "2026-12-20T00:00:00")
    cyclone = event("TC", 1001, 3, "Red", "2026-12-17T00:00:00", "2026-12-20T06:00:00")
    route = respx.get(URL).mock(return_value=page(flood, cyclone))
    files = fetch(lake, T1, "r1")
    assert landed_events(files) == [("FL", 1102, 1, "Green"), ("TC", 1001, 3, "Red")]
    sent = route.calls.last.request.url.params
    assert sent["alertlevel"] == "green;orange;red"
    assert sent["eventlist"] == "EQ;TC;FL;VO;DR;WF"
    assert sent["fromdate"] == "2026-11-20T12:00:00"  # first run: 30-day lookback
    assert sent["todate"] == "2026-12-20T12:00:00"
    assert route.call_count == 1  # a short page is the last one
    assert files[0].entry["events"] == 2 and files[0].entry["page"] == 1


@respx.mock
def test_new_episode_of_old_cyclone_lands_as_new_file(lake):
    # a cyclone that began 10 days before the second run; GDACS returns it because its
    # todate moved into the window with the new episode
    ep3 = event("TC", 1001, 3, "Orange", "2026-12-10T18:00:00", "2026-12-20T09:00:00")
    ep4 = event("TC", 1001, 4, "Red", "2026-12-10T18:00:00", "2026-12-20T15:00:00")
    route = respx.get(URL).mock(return_value=page(ep3))
    first = fetch(lake, T1, "r1")
    before = first[0].path.read_bytes()
    route.mock(return_value=page(ep4))
    second = fetch(lake, T2, "r2")
    assert route.calls.last.request.url.params["fromdate"] == "2026-12-20T06:00:00"  # T1 - 6 h
    assert landed_events(second) == [("TC", 1001, 4, "Red")]
    assert second[0].path != first[0].path
    assert first[0].path.read_bytes() == before
    assert [e["run_id"] for e in read_manifest(lake)] == ["r1", "r2"]


@respx.mock
def test_every_page_is_landed(lake):
    route = respx.get(URL).mock(side_effect=[
        page(*fill(PAGE_SIZE)), page(*fill(PAGE_SIZE, 100)), page(*fill(20, 200))])
    files = fetch(lake, T1, "r1")
    assert [f.entry["page"] for f in files] == [1, 2, 3]
    assert [f.entry["events"] for f in files] == [100, 100, 20]
    assert [c.request.url.params["pagenumber"] for c in route.calls] == ["1", "2", "3"]
    assert len({f.path for f in files}) == 3


@respx.mock
def test_paging_stops_at_204(lake):
    route = respx.get(URL).mock(side_effect=[
        page(*fill(PAGE_SIZE)), httpx.Response(204)])
    files = fetch(lake, T1, "r1")
    assert route.call_count == 2
    assert [f.entry["events"] for f in files] == [100]


@respx.mock
def test_bad_later_page_lands_nothing(lake):
    respx.get(URL).mock(side_effect=[
        page(*fill(PAGE_SIZE)), httpx.Response(200, text="<html>error</html>")])
    with pytest.raises(InvalidBody, match=r"GDACS events .* page 2"):
        fetch(lake, T1, "r1")
    assert read_manifest(lake) == []
    assert not (lake / "bronze" / "source=gdacs").exists()


@respx.mock
def test_html_body_lands_nothing_and_fails(lake):
    respx.get(URL).mock(return_value=httpx.Response(
        200, text="<!DOCTYPE html><html><body>Maintenance</body></html>"))
    with pytest.raises(InvalidBody, match=r"GDACS events .* page 1: response is not valid JSON"):
        fetch(lake, T1, "r1")
    assert read_manifest(lake) == []


@respx.mock
def test_failed_run_does_not_move_the_window(lake):
    route = respx.get(URL).mock(return_value=page(*fill(3)))
    fetch(lake, T1, "r1")
    route.mock(return_value=httpx.Response(503))
    with pytest.raises(FetchError, match="GDACS"):
        fetch(lake, T2, "r2")
    route.mock(return_value=page(*fill(3)))
    fetch(lake, datetime(2026, 12, 21, tzinfo=UTC), "r3")
    assert route.calls.last.request.url.params["fromdate"] == "2026-12-20T06:00:00"


@respx.mock
def test_nothing_running_lands_nothing_and_succeeds(lake):
    respx.get(URL).mock(return_value=httpx.Response(204))
    assert fetch(lake, T1, "r1") == []
    assert read_manifest(lake) == []


@respx.mock
def test_empty_collection_is_landed(lake):
    respx.get(URL).mock(return_value=page())
    files = fetch(lake, T1, "r1")
    assert [f.entry["events"] for f in files] == [0]


@respx.mock
def test_endless_pages_fail_and_land_nothing(lake):
    respx.get(URL).mock(side_effect=lambda request: page(*fill(PAGE_SIZE)))
    with pytest.raises(FetchError, match="more than 50 full pages"):
        fetch(lake, T1, "r1")
    assert read_manifest(lake) == []
