"""The event samples (data/samples/events/) and sample-mode event ingest (task 1.5)."""

import json
import socket
from collections import Counter
from datetime import datetime, timedelta

import httpx
import pytest
from axis_pipeline.cli import main
from axis_pipeline.config import load_event_countries, load_events
from axis_pipeline.ingest.bronze import read_manifest
from axis_pipeline.ingest.prefilter import Matcher, prefilter, read_articles
from axis_pipeline.ingest.run import EVENT_SOURCES, SOURCES, expand_sources, run_ingest
from axis_pipeline.ingest.samples import SAMPLE_FETCH_GAP
from axis_pipeline.paths import samples_dir
from helpers import at
from pytest_socket import SocketBlockedError

EVENTS = load_events()
SAMPLES = samples_dir() / "events"
NOW = at("2026-12-31T00:00:00")


def body(fetch: int, name: str) -> dict:
    return json.loads((SAMPLES / f"fetch{fetch}" / name).read_text())


def props(fetch: int, name: str) -> list[dict]:
    return [f["properties"] for f in body(fetch, name)["features"]]


def test_sample_events_ingest_offline(lake, capsys):
    with pytest.raises(SocketBlockedError):  # networking really is blocked in this test
        socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    assert main(["ingest", "--source", "events", "--sample", "--lake", str(lake)]) == 0
    counts = Counter(e["source"] for e in read_manifest(lake))
    # Two recorded fetches: GDACS one page each, USGS one body each, GDELT one per query each.
    assert counts == {"gdacs": 2, "usgs": 2, "gdelt": 2 * len(EVENTS.gdelt.queries)}
    out = capsys.readouterr().out
    assert "FAILED" not in out and "baci" not in out and "comtrade" not in out


def test_second_fetch_window_starts_from_the_first(lake):
    result = run_ingest(lake, ["events"], sample=True, now=NOW)
    assert result.ok, result.failures
    overlap = timedelta(hours=EVENTS.window.overlap_hours)
    first = NOW - SAMPLE_FETCH_GAP
    for source in EVENT_SOURCES:
        entries = [e for e in read_manifest(lake) if e["source"] == source]
        fetched = sorted({e["fetched_at"] for e in entries})
        assert fetched == [f"{first:%Y-%m-%dT%H:%M:%SZ}", f"{NOW:%Y-%m-%dT%H:%M:%SZ}"]
        second = {e["window_start"] for e in entries if e["fetched_at"] == fetched[1]}
        assert second == {f"{first - overlap:%Y-%m-%dT%H:%M:%SZ}"}, source
        assert len({e["run_id"] for e in entries}) == 1  # one sample run


def test_gdacs_samples():
    one, two = props(1, "gdacs.geojson"), props(2, "gdacs.geojson")
    levels = {p["alertlevel"] for p in one + two}
    assert levels == {"Green", "Orange", "Red"}
    cyclone = [p for p in one + two if p["eventtype"] == "TC"]
    assert {p["eventid"] for p in cyclone} == {cyclone[0]["eventid"]}
    assert [(p["episodeid"], p["alertlevel"]) for p in cyclone] == [(2, "Orange"), (3, "Red")]
    assert {p["eventtype"] for p in one} == {"TC", "EQ", "FL"}


def test_usgs_samples():
    one, two = props(1, "usgs.geojson"), props(2, "usgs.geojson")
    assert all(p["mag"] >= EVENTS.usgs.min_magnitude for p in one + two)
    # The Alaska quake: its preferred id changes, and the second fetch still lists the old one.
    (revised,) = two
    old = next(p for p in one if "Alaska" in p["place"])
    assert old["ids"].strip(",") in revised["ids"].split(",")
    assert revised["updated"] > old["updated"]
    # The open-ocean quake has no comma, so no country after it.
    assert any("," not in p["place"] for p in one)
    # The Taiwan mainshock matches the GDACS earthquake within the dedup limits.
    eq = next(f for f in body(1, "gdacs.geojson")["features"] if f["properties"]["eventtype"] == "EQ")
    main_quake = next(f for f in body(1, "usgs.geojson")["features"] if f["id"] == "us7000s001")
    gap = abs(main_quake["properties"]["time"] / 1000 - datetime.fromisoformat(
        eq["properties"]["fromdate"] + "+00:00").timestamp())
    assert gap < EVENTS.dedup.window_hours * 3600


def test_gdelt_samples_through_the_prefilter():
    articles = read_articles(sorted((SAMPLES / "fetch1").glob("gdelt_*.json")))
    result = prefilter(articles, Matcher(EVENTS.gdelt, load_event_countries()), EVENTS.gdelt)
    assert result.dropped == {"blocked_domain": 1, "no_commodity_or_country": 1,
                              "duplicate_headline": 1, "duplicate_url": 1}
    assert len(result.kept) == 7
    titles = {a["title"] for a in result.kept}
    assert "Indonesia lifts palm oil export ban" in titles
    assert "Tariff talks stall over car parts" not in titles


def test_groups_expand():
    assert expand_sources(["events"]) == list(EVENT_SOURCES)
    assert expand_sources(["all"]) == list(SOURCES)
    assert expand_sources(["usgs", "events"]) == ["usgs", "gdacs", "gdelt"]


def gdelt_transport(answers: dict[str, httpx.Response]) -> httpx.MockTransport:
    names = {query: name for name, query in EVENTS.gdelt.queries.items()}
    return httpx.MockTransport(lambda request: answers.get(
        names[request.url.params["query"]], httpx.Response(200, content=b"{}")))


def test_gdelt_failure_and_truncation_reported(lake):
    full = {"articles": [{"url": f"https://example.com/{i}", "title": "t"} for i in range(250)]}
    client = httpx.Client(transport=gdelt_transport({
        "oils": httpx.Response(200, json=full),
        "pharma": httpx.Response(200, text="Your query was too short or too long."),
    }))
    result = run_ingest(lake, ["gdelt"], sample=True, client=client, now=NOW)
    assert "query pharma" in result.failures["gdelt"]
    assert any("query oils" in note and "truncated" in note for note in result.notes["gdelt"])
    # The other queries still landed; the failed one stops the second fetch.
    landed = {e["query_name"] for e in read_manifest(lake)}
    assert landed == set(EVENTS.gdelt.queries) - {"pharma"}
