import json

import httpx
import pytest
import respx
from axis_pipeline.ingest.bronze import BronzeWriter, read_manifest
from axis_pipeline.ingest.comtrade import MissingSettingError, code_set_hash, fetch_comtrade
from axis_pipeline.ingest.http import FetchError
from axis_pipeline.ingest.validate import InvalidBody

DATA = "https://comtradeapi.un.org/data/v1/get/C/M/HS"
AVAIL = "https://comtradeapi.un.org/data/v1/getDa/C/M/HS"


CODES = ["151110", "854231"]
RELEASED = "2024-08-14T00:00:00"


def availability_at(released: str):
    def handler(request: httpx.Request) -> httpx.Response:
        period = request.url.params["period"]
        return httpx.Response(200, json={"data": [
            {"period": period, "reporterCode": 699, "lastReleased": released}], "error": ""})
    return handler


availability = availability_at(RELEASED)


def data(request: httpx.Request) -> httpx.Response:
    period = request.url.params["period"]
    return httpx.Response(200, json={"data": [{"period": period, "partnerCode": 360}]})


def fetch(lake, periods, api_key="test-key", run_id="r2", codes=CODES):
    with httpx.Client() as client:
        return fetch_comtrade(
            client, BronzeWriter(lake, run_id=run_id), periods=periods,
            hs_codes=codes, reporter_code="699", api_key=api_key,
            data_url=DATA, availability_url=AVAIL,
        )


def land_data(lake, period="2024-05", release=RELEASED, codes=CODES, run_id="r1"):
    BronzeWriter(lake, run_id=run_id).land(
        "comtrade", f"IND_M_{period.replace('-', '')}.json", b'{"data": [], "error": ""}',
        kind="data", period=period, release=release,
        query={"cmdCode": ",".join(codes)}, code_set_hash=code_set_hash(codes))


@respx.mock
def test_already_landed_period_is_skipped(lake):
    land_data(lake)
    avail_route = respx.get(AVAIL).mock(side_effect=availability)
    data_route = respx.get(DATA).mock(side_effect=data)
    fetch(lake, ["2024-05", "2024-06"])
    assert avail_route.call_count == 2  # availability is checked for every period
    assert data_route.call_count == 1
    assert data_route.calls.last.request.url.params["period"] == "202406"
    entries = [e for e in read_manifest(lake) if e["run_id"] == "r2"]
    assert {e["period"] for e in entries} == {"2024-06"}


@respx.mock
def test_unchanged_period_makes_one_availability_call_and_no_data_call(lake):
    land_data(lake)
    avail_route = respx.get(AVAIL).mock(side_effect=availability)
    data_route = respx.get(DATA).mock(side_effect=data)
    assert fetch(lake, ["2024-05"]) == []
    assert (avail_route.call_count, data_route.call_count) == (1, 0)


@respx.mock
def test_revised_period_is_fetched_again_under_a_new_run(lake):
    land_data(lake, release="2024-07-01T00:00:00")
    [old] = read_manifest(lake)
    old_bytes = (lake / old["path"]).read_bytes()
    respx.get(AVAIL).mock(side_effect=availability_at("2024-09-30T00:00:00"))
    data_route = respx.get(DATA).mock(side_effect=data)
    fetch(lake, ["2024-05"], run_id="r2")
    assert data_route.call_count == 1
    new = [e for e in read_manifest(lake) if e["kind"] == "data" and e["run_id"] == "r2"]
    assert len(new) == 1 and new[0]["release"] == "2024-09-30T00:00:00"
    assert (lake / old["path"]).read_bytes() == old_bytes  # the earlier file is untouched


@respx.mock
def test_changed_code_set_is_fetched_again(lake):
    land_data(lake, codes=CODES)
    respx.get(AVAIL).mock(side_effect=availability)
    data_route = respx.get(DATA).mock(side_effect=data)
    fetch(lake, ["2024-05"], codes=[*CODES, "854232"])
    assert data_route.call_count == 1
    assert data_route.calls.last.request.url.params["cmdCode"] == "151110,854231,854232"


@pytest.mark.parametrize(("body", "message"), [
    (b"", "empty response body"),
    (b'{"data": [], "error": "Rate limit exceeded"}', "Rate limit exceeded"),
    (b'{"data": [], "error": ""}', "data list is empty"),
    (b'{"error": ""}', "no data list"),
    (b"<html>", "not valid JSON"),
    (json.dumps({"data": [{"period": "202406", "classificationCode": "H5"}], "error": ""}).encode(),
     "requested HS classification H6 but the response reports H5"),
])
@respx.mock
def test_bad_data_body_lands_nothing_and_is_retried(lake, body, message):
    respx.get(AVAIL).mock(side_effect=availability)
    data_route = respx.get(DATA).mock(return_value=httpx.Response(200, content=body))
    with pytest.raises(InvalidBody, match=message) as failure:
        fetch(lake, ["2024-06"])
    assert "2024-06" in str(failure.value)
    assert not [e for e in read_manifest(lake) if e["kind"] == "data"]
    assert not list(lake.glob("bronze/source=comtrade/*/*/IND_M_*"))
    # The next run asks for the period again.
    data_route.mock(side_effect=data)
    fetch(lake, ["2024-06"], run_id="r3")
    assert [e["period"] for e in read_manifest(lake) if e["kind"] == "data"] == ["2024-06"]


@respx.mock
def test_bad_availability_body_lands_nothing(lake):
    respx.get(AVAIL).mock(return_value=httpx.Response(200, content=b'{"error": "Bad key"}'))
    data_route = respx.get(DATA).mock(side_effect=data)
    with pytest.raises(InvalidBody, match="availability 2024-06: Comtrade returned an error: Bad key"):
        fetch(lake, ["2024-06"])
    assert data_route.call_count == 0
    assert read_manifest(lake) == []


@respx.mock
def test_provenance_for_a_monthly_pull(lake):
    respx.get(AVAIL).mock(side_effect=availability)
    route = respx.get(DATA).mock(side_effect=data)
    fetch(lake, ["2024-06"])
    [entry] = [e for e in read_manifest(lake) if e["kind"] == "data"]
    assert entry["source"] == "comtrade"
    assert entry["period"] == "2024-06"
    assert entry["release"] == "2024-08-14T00:00:00"
    assert entry["query"]["reporterCode"] == "699"
    assert entry["query"]["cmdCode"] == "151110,854231"
    assert entry["run_id"] == "r2"
    assert entry["fetched_at"].endswith("Z")
    assert len(entry["sha256"]) == 64
    request = route.calls.last.request
    assert request.headers["Ocp-Apim-Subscription-Key"] == "test-key"
    assert "test-key" not in json.dumps(entry)  # the key never reaches the manifest


@respx.mock
def test_missing_key_fails_and_lands_nothing(lake):
    route = respx.route(host="comtradeapi.un.org")
    with pytest.raises(MissingSettingError, match="COMTRADE_API_KEY"):
        fetch(lake, ["2024-06"], api_key=None)
    assert route.call_count == 0
    assert read_manifest(lake) == []
    assert not (lake / "bronze").exists()


@respx.mock
def test_503_on_every_retry_fails(lake):
    route = respx.get(AVAIL).mock(return_value=httpx.Response(503))
    with pytest.raises(FetchError, match="503"):
        fetch(lake, ["2024-06"])
    assert route.call_count == 4
    assert read_manifest(lake) == []


@respx.mock
def test_unreleased_month_lands_availability_only(lake):
    respx.get(AVAIL).mock(return_value=httpx.Response(200, json={"data": [], "error": ""}))
    data_route = respx.get(DATA).mock(side_effect=data)
    fetch(lake, ["2024-11"])
    assert data_route.call_count == 0
    assert [e["kind"] for e in read_manifest(lake)] == ["availability"]
