import json

import httpx
import pytest
import respx
from axis_pipeline.ingest.bronze import BronzeWriter, read_manifest
from axis_pipeline.ingest.comtrade import MissingSettingError, fetch_comtrade
from axis_pipeline.ingest.http import FetchError

DATA = "https://comtradeapi.un.org/data/v1/get/C/M/HS"
AVAIL = "https://comtradeapi.un.org/data/v1/getDa/C/M/HS"


def availability(request: httpx.Request) -> httpx.Response:
    period = request.url.params["period"]
    return httpx.Response(200, json={"data": [
        {"period": period, "reporterCode": 699, "lastReleased": "2024-08-14T00:00:00"}]})


def data(request: httpx.Request) -> httpx.Response:
    period = request.url.params["period"]
    return httpx.Response(200, json={"data": [{"period": period, "partnerCode": 360}]})


def fetch(lake, periods, api_key="test-key", run_id="r2"):
    with httpx.Client() as client:
        return fetch_comtrade(
            client, BronzeWriter(lake, run_id=run_id), periods=periods,
            hs_codes=["151110", "854231"], reporter_code="699", api_key=api_key,
            data_url=DATA, availability_url=AVAIL,
        )


@respx.mock
def test_already_landed_period_is_skipped(lake):
    BronzeWriter(lake, run_id="r1").land(
        "comtrade", "IND_M_202405.json", b"{}", kind="data", period="2024-05")
    respx.get(AVAIL).mock(side_effect=availability)
    data_route = respx.get(DATA).mock(side_effect=data)
    fetch(lake, ["2024-05", "2024-06"])
    assert data_route.call_count == 1
    assert data_route.calls.last.request.url.params["period"] == "202406"
    entries = [e for e in read_manifest(lake) if e["run_id"] == "r2"]
    assert {e["period"] for e in entries} == {"2024-06"}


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
    respx.get(AVAIL).mock(return_value=httpx.Response(200, json={"data": []}))
    data_route = respx.get(DATA).mock(side_effect=data)
    fetch(lake, ["2024-11"])
    assert data_route.call_count == 0
    assert [e["kind"] for e in read_manifest(lake)] == ["availability"]
