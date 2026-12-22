import hashlib

import httpx
import respx
from axis_pipeline.ingest.baci import extract_baci, fetch_baci
from axis_pipeline.ingest.bronze import BronzeWriter, read_manifest
from axis_pipeline.ingest.samples import baci_zip_bytes
from helpers import write_baci_dir

URL = "https://www.cepii.fr/DATA_DOWNLOAD/baci/data/BACI_HS17_V202601.zip"
WATCHED = ["151110", "854231"]


def tiny_zip(tmp_path) -> bytes:
    directory = write_baci_dir(tmp_path / "baci", [
        (2023, 360, 699, 151110, "3652814.374", "4623164.861"),  # India import, watched
        (2023, 458, 586, 151110, "100.000", "120.000"),          # Malaysia -> Pakistan, watched
        (2023, 76, 156, 120190, "35000000.000", "70000000.000"),  # Brazil -> China, not watched
        (2023, 360, 699, 270112, "9000000.000", "1.000"),         # India import, not watched
        (2022, 490, 699, 854231, "5.000", "NA"),                  # India import, watched
    ])
    return baci_zip_bytes(directory)


@respx.mock
def test_fetch_lands_the_zip_as_received(tmp_path, lake):
    payload = tiny_zip(tmp_path)
    respx.get(URL).mock(return_value=httpx.Response(200, content=payload))
    with httpx.Client() as client:
        landed = fetch_baci(client, BronzeWriter(lake, run_id="r1"), "V202601", URL)
    assert landed.path.read_bytes() == payload
    assert landed.sha256 == hashlib.sha256(payload).hexdigest()
    [entry] = read_manifest(lake)
    assert entry["kind"] == "release_zip"
    assert entry["release"] == "V202601"
    assert entry["url"] == URL


@respx.mock
def test_extract_keeps_only_watched_codes(tmp_path, lake):
    respx.get(URL).mock(return_value=httpx.Response(200, content=tiny_zip(tmp_path)))
    with httpx.Client() as client:
        landed = fetch_baci(client, BronzeWriter(lake, run_id="r1"), "V202601", URL)
    extract = extract_baci(landed.path, WATCHED)
    rows = {(r["i"], r["j"], r["k"]) for r in extract.trade.to_pylist()}
    assert rows == {("360", "699", "151110"), ("458", "586", "151110"), ("490", "699", "854231")}
    assert extract.countries.num_rows > 0
    assert extract.products.num_rows > 0


@respx.mock
def test_fetch_retries_then_succeeds(tmp_path, lake):
    payload = tiny_zip(tmp_path)
    route = respx.get(URL).mock(side_effect=[httpx.Response(503), httpx.Response(200, content=payload)])
    with httpx.Client() as client:
        landed = fetch_baci(client, BronzeWriter(lake, run_id="r1"), "V202601", URL)
    assert route.call_count == 2
    assert landed.path.read_bytes() == payload
    assert not list(landed.path.parent.glob("*.partial"))
