import httpx
import respx
from axis_pipeline.cli import main
from axis_pipeline.config import load_sources
from axis_pipeline.ingest.bronze import read_manifest
from axis_pipeline.ingest.samples import baci_zip_bytes

# The default ingest fetches whichever release config/sources.yaml names.
BACI_URL = load_sources().baci_url(load_sources().baci_release)


@respx.mock
def test_comtrade_fails_baci_lands_exit_1(lake, monkeypatch, capsys):
    monkeypatch.setenv("COMTRADE_API_KEY", "test-key")
    respx.get(BACI_URL).mock(return_value=httpx.Response(200, content=baci_zip_bytes()))
    respx.route(host="comtradeapi.un.org").mock(return_value=httpx.Response(503))
    code = main(["ingest", "--source", "all", "--lake", str(lake), "--periods", "2024-06"])
    assert code == 1
    sources = {e["source"] for e in read_manifest(lake)}
    assert sources == {"baci"}
    err = capsys.readouterr().err
    assert "comtrade: FAILED" in err and "503" in err


@respx.mock
def test_comtrade_missing_key_named_and_exit_1(lake, monkeypatch, capsys):
    monkeypatch.delenv("COMTRADE_API_KEY", raising=False)
    code = main(["ingest", "--source", "comtrade", "--lake", str(lake), "--periods", "2024-06"])
    assert code == 1
    assert "COMTRADE_API_KEY" in capsys.readouterr().err
    assert read_manifest(lake) == []


def test_sample_ingest_succeeds(lake):
    assert main(["ingest", "--sample", "--lake", str(lake)]) == 0
    kinds = sorted((e["source"], e["kind"]) for e in read_manifest(lake))
    assert kinds == [("baci", "release_zip"), ("comtrade", "availability"),
                     ("comtrade", "availability"), ("comtrade", "data"), ("comtrade", "data")]


@respx.mock
def test_rerun_skips_landed_baci_and_force_downloads_it(lake, capsys):
    route = respx.get(BACI_URL).mock(return_value=httpx.Response(200, content=baci_zip_bytes()))
    release = load_sources().baci_release
    assert main(["ingest", "--source", "baci", "--lake", str(lake)]) == 0
    capsys.readouterr()

    assert main(["ingest", "--source", "baci", "--lake", str(lake)]) == 0
    out = capsys.readouterr().out
    assert "baci: landed 0 file(s)" in out
    assert f"skipped: release {release} already landed" in out and "--force" in out
    assert route.call_count == 1

    assert main(["ingest", "--source", "baci", "--lake", str(lake), "--force"]) == 0
    assert "baci: landed 1 file(s)" in capsys.readouterr().out
    assert route.call_count == 2
    assert len([e for e in read_manifest(lake) if e["source"] == "baci"]) == 2
