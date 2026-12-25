"""axis-pipeline sync: upload new bronze files to the volume and run the job (task 5.2).

Every Files and Jobs API call is mocked with respx; the ingest uses the offline samples.
"""

import json

import httpx
import pytest
import respx
from axis_pipeline.cli import main
from axis_pipeline.ingest.bronze import MANIFEST, read_manifest
from axis_pipeline.ingest.run import run_ingest
from axis_pipeline.ingest.samples import sample_transport
from axis_pipeline.sync.databricks_upload import (
    JOB_NAME,
    VOLUME,
    MissingSecretError,
    download_manifest,
    sync,
    workspace_client,
)
from helpers import at, no_sleep

HOST = "https://dbc-test.cloud.databricks.com"
ENV = {"DATABRICKS_HOST": HOST, "DATABRICKS_TOKEN": "dapi-test-token", "COMTRADE_API_KEY": "k"}
FILES = f"{HOST}/api/2.0/fs/files{VOLUME}"
REMOTE_MANIFEST = f"{FILES}/bronze/{MANIFEST}"
RUN_URL = f"{HOST}/jobs/7/runs/99"


def sample_ingest(now="2026-12-01T03:00:00", transport=None):
    def ingest(lake):
        client = httpx.Client(transport=transport or sample_transport())
        return run_ingest(lake, ["baci", "comtrade"], sample=True, client=client,
                          now=at(now)).failures
    return ingest


def remote_manifest_from(tmp_path, edit=None) -> bytes:
    """The manifest a volume would hold after an earlier sample run."""
    earlier = tmp_path / "earlier"
    sample_ingest("2026-11-01T03:00:00")(earlier)
    entries = read_manifest(earlier)
    if edit:
        entries = [edit(dict(e)) for e in entries]
    return "".join(json.dumps(e, sort_keys=True) + "\n" for e in entries).encode()


class Workspace:
    """respx routes for one workspace: the volume manifest, uploads and the job."""

    def __init__(self, mock, manifest: bytes | None, result="SUCCESS"):
        self.manifest = mock.get(REMOTE_MANIFEST).mock(
            return_value=httpx.Response(200, content=manifest) if manifest is not None
            else httpx.Response(404, json={"error_code": "NOT_FOUND", "message": "no file"}))
        self.puts = mock.put(url__startswith=FILES).mock(return_value=httpx.Response(204))
        self.jobs = mock.get(f"{HOST}/api/2.2/jobs/list").mock(return_value=httpx.Response(
            200, json={"jobs": [{"job_id": 7, "settings": {"name": JOB_NAME}}]}))
        self.run_now = mock.post(f"{HOST}/api/2.2/jobs/run-now").mock(
            return_value=httpx.Response(200, json={"run_id": 99, "number_in_job": 99}))
        self.runs_get = mock.get(f"{HOST}/api/2.2/jobs/runs/get").mock(side_effect=[
            httpx.Response(200, json={"run_page_url": RUN_URL, "state": {"life_cycle_state": "RUNNING"}}),
            httpx.Response(200, json={"run_page_url": RUN_URL, "state": {
                "life_cycle_state": "TERMINATED", "result_state": result,
                "state_message": "" if result == "SUCCESS" else "Workload failed"}}),
        ])

    def uploaded(self) -> list[str]:
        return [str(c.request.url.path).removeprefix(f"/api/2.0/fs/files{VOLUME}/") for c in self.puts.calls]


def test_new_files_are_uploaded_manifest_last_and_the_job_runs(tmp_path):
    lake = tmp_path / "run"
    with respx.mock(assert_all_called=False) as mock:
        ws = Workspace(mock, manifest=None)  # first ever run: the volume has no manifest
        result = sync(lake, sample_ingest(), env=ENV, sleep=no_sleep, poll=0)
    landed = [e["path"] for e in read_manifest(lake)]
    assert result.ok, result.report()
    assert ws.uploaded() == [*landed, f"bronze/{MANIFEST}"]  # every landed file, manifest last
    assert result.uploaded == landed
    put = ws.puts.calls[0].request
    assert put.url.params["overwrite"] == "true"
    assert put.headers["Authorization"] == "Bearer dapi-test-token"
    assert ws.run_now.calls[0].request.content == b'{"job_id":7}'
    assert result.job.result == "SUCCESS" and result.job.url == RUN_URL
    assert "dapi-test-token" not in result.report()


def test_nothing_new_uploads_nothing_and_does_not_start_the_job(tmp_path):
    with respx.mock(assert_all_called=False) as mock:
        ws = Workspace(mock, manifest=remote_manifest_from(tmp_path))
        result = sync(tmp_path / "run", sample_ingest(), env=ENV, sleep=no_sleep, poll=0)
    assert result.ok
    assert result.uploaded == [] and result.job is None
    assert ws.puts.call_count == 0 and ws.run_now.call_count == 0
    assert "nothing new" in result.report()


def test_a_revised_comtrade_month_is_uploaded_and_the_job_runs(tmp_path):
    def older_may(entry):
        if entry["source"] == "comtrade" and entry.get("kind") == "data" and entry["period"] == "2023-05":
            entry["release"] = "2023-07-01T00:00:00"  # the volume holds an earlier release
        return entry

    lake = tmp_path / "run"
    with respx.mock(assert_all_called=False) as mock:
        ws = Workspace(mock, manifest=remote_manifest_from(tmp_path, older_may))
        result = sync(lake, sample_ingest(), env=ENV, sleep=no_sleep, poll=0)
    assert result.ok, result.report()
    names = [p.rsplit("/", 1)[-1] for p in ws.uploaded()]
    assert names == ["availability_IND_M_202305.json", "IND_M_202305.json", MANIFEST]
    assert all("run_id=" in p and "2026-12-01" in p for p in ws.uploaded()[:-1])  # its own run id
    assert ws.run_now.call_count == 1


def test_a_failed_validation_is_not_uploaded_and_the_others_are(tmp_path):
    inner = sample_transport()

    def handler(request):
        if "/get/" in request.url.path and request.url.params.get("period") == "202306":
            return httpx.Response(200, content=b"")  # empty body for the June data call
        return inner.handle_request(request)

    lake = tmp_path / "run"
    with respx.mock(assert_all_called=False) as mock:
        ws = Workspace(mock, manifest=None)
        result = sync(lake, sample_ingest(transport=httpx.MockTransport(handler)),
                      env=ENV, sleep=no_sleep, poll=0)
    assert not result.ok
    assert "comtrade" in result.ingest_failures and "2023-06" in result.ingest_failures["comtrade"]
    uploaded = ws.uploaded()
    assert not any(p.endswith("IND_M_202306.json") and "availability" not in p for p in uploaded)
    assert any(p.endswith("BACI_HS17_V202601.zip") for p in uploaded)  # BACI still goes up
    sent = ws.puts.calls[-1].request
    assert sent.url.path.endswith(MANIFEST)
    listed = [json.loads(line)["filename"] for line in b"".join(sent.stream).decode().splitlines()]
    assert "IND_M_202306.json" not in listed and "IND_M_202305.json" in listed
    assert ws.run_now.call_count == 1  # the other files are still built


def test_a_failed_job_fails_the_run_with_its_url(tmp_path, capsys):
    with respx.mock(assert_all_called=False) as mock:
        Workspace(mock, manifest=None, result="FAILED")
        result = sync(tmp_path / "run", sample_ingest(), env=ENV, sleep=no_sleep, poll=0)
    assert not result.ok
    assert "ended FAILED" in result.error and RUN_URL in result.error
    assert RUN_URL in result.report()


@pytest.mark.parametrize("missing", ["DATABRICKS_HOST", "DATABRICKS_TOKEN", "COMTRADE_API_KEY"])
def test_missing_secret_is_named_before_anything_is_fetched(tmp_path, missing):
    env = {k: v for k, v in ENV.items() if k != missing}
    calls = []
    with respx.mock(assert_all_called=False) as mock:
        mock.route().mock(side_effect=lambda r: calls.append(r) or httpx.Response(500))
        with pytest.raises(MissingSecretError, match=missing):
            sync(tmp_path / "run", lambda lake: calls.append("ingest") or {}, env=env)
    assert calls == []
    assert not (tmp_path / "run").exists()


def test_sync_command_fails_naming_the_secret(tmp_path, monkeypatch, capsys):
    for name in ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DATABRICKS_HOST", HOST)
    assert main(["sync", "--lake", str(tmp_path / "run")]) == 1
    err = capsys.readouterr().err
    assert "DATABRICKS_TOKEN" in err and "COMTRADE_API_KEY" in err


def test_sync_needs_a_fresh_lake(tmp_path):
    lake = tmp_path / "run"
    (lake / "bronze").mkdir(parents=True)
    (lake / "bronze" / MANIFEST).write_text("")
    with respx.mock(assert_all_called=False), workspace_client(HOST, "t") as client, \
            pytest.raises(RuntimeError, match="fresh lake"):
        download_manifest(client, lake)


def blocked_baci_transport():
    """The offline samples, except CEPII answers 403 as it does to GitHub's runners."""
    samples = sample_transport()

    def handler(request):
        if "cepii.fr" in request.url.host:
            return httpx.Response(403)
        return samples.handle_request(request)
    return httpx.MockTransport(handler)


@respx.mock
def test_no_baci_on_the_volume_uploads_comtrade_but_does_not_start_the_job(tmp_path, capsys):
    ws = Workspace(respx, manifest=None)
    result = sync(tmp_path / "lake", sample_ingest(transport=blocked_baci_transport()), env=ENV,
                  sleep=no_sleep)
    assert not result.ok
    assert ws.uploaded() and not any("source=baci" in p for p in ws.uploaded())
    assert ws.uploaded()[-1] == f"bronze/{MANIFEST}"
    assert ws.run_now.call_count == 0
    report = result.report()
    assert "home connections" in report and "was not started" in report


def test_baci_already_on_the_volume_lets_the_job_run_when_cepii_blocks(tmp_path):
    def older_may(e):
        if e["source"] == "comtrade" and e.get("kind") == "data" and e["period"] == "2023-05":
            e["release"] = "2023-07-01T00:00:00"  # the volume holds an earlier release
        return e
    with respx.mock(assert_all_called=False) as mock:
        ws = Workspace(mock, manifest=remote_manifest_from(tmp_path, older_may))
        result = sync(tmp_path / "lake", sample_ingest(transport=blocked_baci_transport()),
                      env=ENV, sleep=no_sleep, poll=0)
    assert ws.run_now.call_count == 1
    assert result.ok, result.report()  # the landed release is skipped, so CEPII is never asked
