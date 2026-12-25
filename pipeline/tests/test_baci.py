import hashlib

import httpx
import pytest
import respx
from axis_pipeline.ingest.baci import DownloadBlockedError, extract_baci, fetch_baci
from axis_pipeline.ingest.bronze import BronzeWriter, read_manifest
from axis_pipeline.ingest.samples import baci_zip_bytes
from axis_pipeline.ingest.validate import InvalidBody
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


@pytest.mark.parametrize(("payload", "message"), [
    (lambda z: b"", "downloaded file is empty"),
    (lambda z: z[: len(z) // 2], "not a valid ZIP archive"),
])
@respx.mock
def test_broken_zip_lands_nothing(tmp_path, lake, payload, message):
    respx.get(URL).mock(return_value=httpx.Response(200, content=payload(tiny_zip(tmp_path))))
    with httpx.Client() as client, pytest.raises(InvalidBody, match=message) as failure:
        fetch_baci(client, BronzeWriter(lake, run_id="r1"), "V202601", URL)
    assert "V202601" in str(failure.value)
    assert read_manifest(lake) == []
    assert not list(lake.glob("bronze/source=baci/*/*/*"))


def test_corrupted_member_fails_the_crc_check(tmp_path, lake):
    """A ZIP whose directory is intact but whose stored member bytes changed fails testzip()."""
    import io
    import zipfile

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as archive:
        archive.writestr("BACI_HS17_Y2024_V202601.csv", b"t,i,j,k,v,q\n2024,360,699,151110,1.0,1.0\n")
    data = bytearray(buffer.getvalue())
    at = data.index(b"2024,360")
    data[at] = ord("3")  # same length, wrong CRC
    from axis_pipeline.ingest import validate

    path = tmp_path / "bad.zip"
    path.write_bytes(bytes(data))
    with pytest.raises(InvalidBody, match="failed its integrity check"):
        validate.zip_file(path, what="BACI V202601")


# -- skip a release that has already landed (Phase 2 task 5.1) --------------------------


@respx.mock
def test_landed_release_is_skipped_without_a_request(tmp_path, lake):
    route = respx.get(URL).mock(return_value=httpx.Response(200, content=tiny_zip(tmp_path)))
    with httpx.Client() as client:
        first = fetch_baci(client, BronzeWriter(lake, run_id="r1"), "V202601", URL)
        again = fetch_baci(client, BronzeWriter(lake, run_id="r2"), "V202601", URL)
    assert first is not None and again is None
    assert route.call_count == 1
    assert len(read_manifest(lake)) == 1


@respx.mock
def test_force_downloads_a_landed_release_again(tmp_path, lake):
    route = respx.get(URL).mock(return_value=httpx.Response(200, content=tiny_zip(tmp_path)))
    with httpx.Client() as client:
        fetch_baci(client, BronzeWriter(lake, run_id="r1"), "V202601", URL)
        again = fetch_baci(client, BronzeWriter(lake, run_id="r2"), "V202601", URL, force=True)
    assert again is not None and again.entry["run_id"] == "r2"
    assert route.call_count == 2
    assert [e["run_id"] for e in read_manifest(lake)] == ["r1", "r2"]


@respx.mock
def test_another_release_is_not_skipped(tmp_path, lake):
    other = URL.replace("V202601", "V202501")
    respx.get(URL).mock(return_value=httpx.Response(200, content=tiny_zip(tmp_path)))
    route = respx.get(other).mock(return_value=httpx.Response(200, content=tiny_zip(tmp_path)))
    with httpx.Client() as client:
        fetch_baci(client, BronzeWriter(lake, run_id="r1"), "V202601", URL)
        landed = fetch_baci(client, BronzeWriter(lake, run_id="r2"), "V202501", other)
    assert landed is not None and route.call_count == 1


@respx.mock
def test_truncated_download_is_fetched_again_next_run(tmp_path, lake):
    payload = tiny_zip(tmp_path)
    route = respx.get(URL).mock(side_effect=[httpx.Response(200, content=payload[: len(payload) // 2]),
                                             httpx.Response(200, content=payload)])
    with httpx.Client() as client:
        with pytest.raises(InvalidBody):
            fetch_baci(client, BronzeWriter(lake, run_id="r1"), "V202601", URL)
        landed = fetch_baci(client, BronzeWriter(lake, run_id="r2"), "V202601", URL)
    assert landed is not None and landed.path.read_bytes() == payload
    assert route.call_count == 2


@respx.mock
def test_a_403_says_cepii_blocks_the_network_and_is_not_retried(lake):
    route = respx.get(URL).mock(return_value=httpx.Response(403))
    with httpx.Client() as client, pytest.raises(DownloadBlockedError, match="home connections"):
        fetch_baci(client, BronzeWriter(lake, run_id="r1"), "V202601", URL, sleep=lambda _: None)
    assert route.call_count == 1
    assert read_manifest(lake) == []
