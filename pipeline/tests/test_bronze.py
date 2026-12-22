import hashlib

import pytest
from axis_pipeline.ingest.bronze import BronzeWriter, read_manifest
from helpers import at


def test_landed_file_is_unchanged_and_checksummed(lake):
    payload = b"t,i,j,k,v,q\n2023,360,699,151110,1.0,2.0\n"
    writer = BronzeWriter(lake, run_id="r1", now=at("2025-02-01T06:00:00"))
    landed = writer.land("baci", "BACI_HS17_V202601.zip", payload, kind="release_zip",
                         release="V202601", url="https://example/x.zip")
    assert landed.path == lake / "bronze/source=baci/date=2025-02-01/run_id=r1/BACI_HS17_V202601.zip"
    assert landed.path.read_bytes() == payload
    assert landed.sha256 == hashlib.sha256(payload).hexdigest()


def test_streamed_chunks_land_as_one_file(lake):
    chunks = [b"abc", b"def", b"ghi"]
    landed = BronzeWriter(lake, run_id="r1").land("baci", "f.bin", iter(chunks))
    assert landed.path.read_bytes() == b"abcdefghi"
    assert landed.sha256 == hashlib.sha256(b"abcdefghi").hexdigest()


def test_second_run_lands_beside_the_first(lake):
    first = BronzeWriter(lake, run_id="r1", now=at("2025-02-01T06:00:00")).land("baci", "f.zip", b"one")
    second = BronzeWriter(lake, run_id="r2", now=at("2025-02-01T12:00:00")).land("baci", "f.zip", b"two")
    assert first.path != second.path
    assert first.path.read_bytes() == b"one"
    assert second.path.read_bytes() == b"two"


def test_never_overwrites(lake):
    writer = BronzeWriter(lake, run_id="r1")
    writer.land("baci", "f.zip", b"one")
    with pytest.raises(FileExistsError):
        writer.land("baci", "f.zip", b"two")
    assert len(read_manifest(lake)) == 1


def test_manifest_records_provenance(lake):
    writer = BronzeWriter(lake, run_id="r1", now=at("2024-08-20T01:02:03"))
    landed = writer.land("comtrade", "IND_M_202406.json", b"{}", kind="data", period="2024-06",
                         release="2024-08-14T00:00:00", url="https://x", query={"period": "202406"})
    [entry] = read_manifest(lake)
    assert entry == landed.entry
    assert entry["source"] == "comtrade"
    assert entry["period"] == "2024-06"
    assert entry["query"] == {"period": "202406"}
    assert entry["fetched_at"] == "2024-08-20T01:02:03Z"
    assert entry["run_id"] == "r1"
    assert entry["sha256"] == hashlib.sha256(b"{}").hexdigest()
