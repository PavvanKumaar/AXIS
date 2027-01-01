import json
from datetime import UTC, datetime

import httpx
import pytest
import respx
from axis_pipeline.config import load_commodities, load_event_countries, load_events
from axis_pipeline.ingest.bronze import BronzeWriter, read_manifest
from axis_pipeline.ingest.gdelt import fetch_gdelt
from axis_pipeline.ingest.prefilter import (
    Matcher,
    article_id,
    normalise_headline,
    normalise_url,
    prefilter,
    read_articles,
)

EVENTS = load_events()
URL = EVENTS.gdelt.url
T1 = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
T2 = datetime(2026, 12, 20, 18, 0, tzinfo=UTC)
QUERIES = list(EVENTS.gdelt.queries)


@pytest.fixture(scope="module")
def matcher():
    return Matcher(EVENTS.gdelt, load_event_countries(), load_commodities())


def art(title, url=None, domain="example.com", seendate="20261220T100000Z"):
    url = url or f"https://{domain}/news/{abs(hash((title, seendate))) % 10**8}"
    return {"url": url, "url_mobile": "", "title": title, "seendate": seendate,
            "socialimage": "", "domain": domain, "language": "English",
            "sourcecountry": "India"}


def body(*articles) -> httpx.Response:
    return httpx.Response(200, json={"articles": list(articles)} if articles else {})


class Pauses(list):
    def __call__(self, seconds):
        self.append(seconds)


def fetch(lake, now, run_id, sleep=None, clock=lambda: 0.0):
    with httpx.Client() as client:
        return fetch_gdelt(client, BronzeWriter(lake, run_id=run_id, now=now),
                           gdelt=EVENTS.gdelt, window=EVENTS.window,
                           sleep=Pauses() if sleep is None else sleep, clock=clock)


# --- fetcher ---------------------------------------------------------------------------------

@respx.mock
def test_one_call_per_query_spaced_and_landed(lake):
    route = respx.get(URL).mock(return_value=body(art("Indonesia palm oil export ban")))
    pauses = Pauses()
    run = fetch(lake, T1, "r1", sleep=pauses)
    assert run.ok and route.call_count == len(QUERIES)
    assert [c.request.url.params["query"] for c in route.calls] == list(EVENTS.gdelt.queries.values())
    # clock never advances, so every call after the first waits the full interval
    assert pauses == [EVENTS.gdelt.min_interval_seconds] * (len(QUERIES) - 1)
    sent = route.calls[0].request.url.params
    assert (sent["mode"], sent["format"], sent["maxrecords"], sent["sort"]) == (
        "artlist", "json", "250", "datedesc")
    assert sent["startdatetime"] == "20261213120000"  # first run: 7 days
    assert sent["enddatetime"] == "20261220120000"
    assert [e["query_name"] for e in read_manifest(lake)] == QUERIES
    assert all(e["articles"] == 1 and e["truncated"] is False for e in read_manifest(lake))


@respx.mock
def test_empty_object_is_valid_and_landed(lake):
    respx.get(URL).mock(return_value=body())
    run = fetch(lake, T1, "r1")
    assert run.ok and len(run.landed) == len(QUERIES)
    assert {e["articles"] for e in read_manifest(lake)} == {0}


@respx.mock
def test_html_error_page_lands_nothing_for_that_call(lake):
    bad = httpx.Response(200, text="<html><body>Query too complex</body></html>")
    respx.get(URL).mock(side_effect=[bad] + [body()] * (len(QUERIES) - 1))
    run = fetch(lake, T1, "r1")
    assert not run.ok
    assert list(run.failed) == [QUERIES[0]]
    assert "not valid JSON" in run.failed[QUERIES[0]]
    assert [e["query_name"] for e in read_manifest(lake)] == QUERIES[1:]


@respx.mock
def test_plain_text_error_fails_the_query(lake):
    text = httpx.Response(200, text="Your search contained a phrase that is too short.")
    respx.get(URL).mock(side_effect=[body()] + [text] + [body()] * (len(QUERIES) - 2))
    run = fetch(lake, T1, "r1")
    assert list(run.failed) == [QUERIES[1]] and "phrase that is too short" in run.failed[QUERIES[1]]


@respx.mock
def test_rate_limit_retried_with_backoff(lake):
    limited = httpx.Response(429, text="Please limit requests to one every 5 seconds")
    respx.get(URL).mock(side_effect=[limited, limited, body()] + [body()] * (len(QUERIES) - 1))
    pauses = Pauses()
    run = fetch(lake, T1, "r1", sleep=pauses, clock=iter(range(0, 10**6, 100)).__next__)
    assert run.ok
    b = EVENTS.gdelt.retry_backoff_seconds
    assert pauses[:2] == [b, 2 * b]


@respx.mock
def test_rate_limit_that_persists_fails_gdelt_only_for_that_query(lake):
    limited = httpx.Response(429, text="Please limit requests")
    respx.get(URL).mock(side_effect=[limited] * 4 + [body()] * (len(QUERIES) - 1))
    run = fetch(lake, T1, "r1")
    assert list(run.failed) == [QUERIES[0]] and "429" in run.failed[QUERIES[0]]
    assert len(run.landed) == len(QUERIES) - 1


@respx.mock
def test_query_at_the_limit_is_truncated(lake):
    full = body(*[art(f"Tariff on palm oil {i}") for i in range(250)])
    respx.get(URL).mock(side_effect=[full] + [body()] * (len(QUERIES) - 1))
    run = fetch(lake, T1, "r1")
    assert run.truncated == [QUERIES[0]]
    assert read_manifest(lake)[0]["truncated"] is True


@respx.mock
def test_each_query_keeps_its_own_window(lake):
    limited = httpx.Response(429)
    route = respx.get(URL).mock(side_effect=[limited] * 4 + [body()] * (len(QUERIES) - 1))
    fetch(lake, T1, "r1")  # the first query fails, the others land
    route.mock(return_value=body())
    fetch(lake, T2, "r2")
    starts = [c.request.url.params["startdatetime"] for c in route.calls[-len(QUERIES):]]
    assert starts[0] == "20261213180000"  # never landed: 7 days before T2
    assert set(starts[1:]) == {"20261220060000"}  # T1 minus 6 h


@respx.mock
def test_no_request_goes_to_an_article_url(lake, matcher):
    # respx fails any request to a URL that is not mocked
    respx.get(URL).mock(return_value=body(
        art("Indonesia palm oil export ban", url="https://news.example.org/a/1")))
    run = fetch(lake, T1, "r1")
    result = prefilter(read_articles(f.path for f in run.landed), matcher, EVENTS.gdelt)
    assert result.kept
    assert {c.request.url.host for c in respx.calls} == {"api.gdeltproject.org"}


# --- pre-filter ------------------------------------------------------------------------------

def run_filter(matcher, *articles, **overrides):
    gdelt = EVENTS.gdelt.model_copy(update=overrides) if overrides else EVENTS.gdelt
    return prefilter(articles, matcher, gdelt)


def test_kept_article_has_id_fields_and_matches(matcher):
    a = art("Indonesia announces export ban on crude palm oil",
            url="https://www.Example.com/news/1?utm=x#top")
    [kept] = run_filter(matcher, a).kept
    assert kept["article_id"] == article_id(a["url"]) == article_id("http://example.com/news/1/")
    assert len(kept["article_id"]) == 16
    assert set(kept) == {"article_id", "url", "title", "domain", "language", "sourcecountry",
                         "seendate", "matched"}
    assert kept["matched"] == {"disruption": ["export ban"],
                               "commodity": {"oils": ["crude palm oil"]}, "country": ["IDN"]}


def test_off_topic_tariff_headline_dropped(matcher):
    result = run_filter(matcher, art("New tariff schedule announced for luxury handbags"))
    assert result.kept == [] and result.dropped == {"no_commodity_or_country": 1}


def test_no_disruption_keyword_dropped(matcher):
    result = run_filter(matcher, art("Palm oil prices steady in Malaysia"))
    assert result.dropped == {"no_disruption_keyword": 1}


def test_country_alone_is_enough(matcher):
    [kept] = run_filter(matcher, art("Dockworkers strike at Chittagong, Bangladesh")).kept
    assert kept["matched"]["country"] == ["BGD"]


@pytest.mark.parametrize("title", [
    "Georgia strike enters second day",  # ambiguous country name
    "Tariff deal OK for exporters",  # "OK" is a state code, not a country
    "Strike in IN and OR plants",
])
def test_ambiguous_names_and_state_codes_are_not_countries(matcher, title):
    assert run_filter(matcher, art(title)).dropped == {"no_commodity_or_country": 1}


def test_whole_words_only(matcher):
    # "warehouse" contains "war", "chipped" contains "chip"
    assert run_filter(matcher, art("Warehouse chipped in for palm oil stock")).kept == []


def test_codes_match_only_as_written(matcher):
    assert run_filter(matcher, art("U.S. tariffs on goods from China rise")).kept[0][
        "matched"]["country"] == ["CHN", "USA"]
    assert run_filter(matcher, art("us tariffs talk")).kept == []


def test_syndicated_copy_dropped_keeping_first_seen(matcher):
    first = art("Indonesia halts palm oil exports amid shortage", domain="wire.example",
                seendate="20261220T080000Z")
    copy = art("Indonesia Halts Palm-Oil Exports, Amid Shortage!", domain="paper.example",
               seendate="20261220T090000Z")
    result = run_filter(matcher, copy, first)
    assert [k["domain"] for k in result.kept] == ["wire.example"]
    assert result.dropped == {"duplicate_headline": 1}


def test_same_url_twice_dropped(matcher):
    a = art("Chip export controls tightened by US", url="https://x.example/a?ref=1")
    b = art("Chip export controls tightened by US again", url="http://www.x.example/a/")
    assert run_filter(matcher, a, b).dropped == {"duplicate_url": 1}


def test_blocked_domain_dropped(matcher):
    result = run_filter(matcher, art("Palm oil export ban in Indonesia",
                                     domain="news.pr-wire.example"),
                        blocked_domains=["pr-wire.example"])
    assert result.dropped == {"blocked_domain": 1}


def test_over_the_cap_keeps_newest(matcher):
    articles = [art(f"Palm oil export ban update number {i}",
                    seendate=f"202612{10 + i // 24:02d}T{i % 24:02d}0000Z") for i in range(420)]
    result = run_filter(matcher, *articles)
    assert len(result.kept) == 300 and result.held_back == 120
    seen = [k["seendate"] for k in result.kept]
    assert seen == sorted(seen, reverse=True)
    assert seen[-1] > min(a["seendate"] for a in articles)


def test_normalisers():
    assert normalise_url("HTTPS://WWW.Example.com/a/b/?x=1#f") == "example.com/a/b"
    assert normalise_headline("  U.S. Bans   Chips—Again! ") == "u s bans chips again"


def test_read_articles_tolerates_empty_bodies(tmp_path):
    (tmp_path / "a.json").write_text("{}")
    (tmp_path / "b.json").write_text(json.dumps({"articles": [art("x")]}))
    assert len(read_articles([tmp_path / "a.json", tmp_path / "b.json"])) == 1
