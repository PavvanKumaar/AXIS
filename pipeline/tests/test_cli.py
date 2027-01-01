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
    entries = read_manifest(lake)
    kinds = sorted((e["source"], e["kind"]) for e in entries if e["source"] in ("baci", "comtrade"))
    assert kinds == [("baci", "release_zip"), ("comtrade", "availability"),
                     ("comtrade", "availability"), ("comtrade", "data"), ("comtrade", "data")]
    # `all` includes the event sources (tests/test_event_samples.py covers them).
    assert {e["source"] for e in entries} == {"baci", "comtrade", "gdacs", "usgs", "gdelt"}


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


def test_sync_ingests_trade_sources_only(tmp_path, monkeypatch):
    """The trade workflow's sync is unchanged by the event sources (design §8)."""
    from types import SimpleNamespace

    from axis_pipeline.ingest.run import IngestResult

    seen = {}

    def fake_ingest(lake, sources, **_):
        seen["sources"] = sources
        return IngestResult(run_id="r")

    def fake_sync(lake, ingest):
        ingest(lake)
        return SimpleNamespace(ok=True, report=lambda: "ok")

    monkeypatch.setattr("axis_pipeline.cli.run_ingest", fake_ingest)
    monkeypatch.setattr("axis_pipeline.sync.databricks_upload.sync", fake_sync)
    assert main(["sync", "--lake", str(tmp_path / "run")]) == 0
    assert seen["sources"] == ["baci", "comtrade"]
