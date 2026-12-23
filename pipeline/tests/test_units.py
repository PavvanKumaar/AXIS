"""Unit tests for small branches the scenario tests do not reach: argument parsing, the
Databricks client's error paths, the Spark target naming and the input checks."""

from __future__ import annotations

import argparse
from pathlib import Path

import httpx
import pytest
import respx
from axis_pipeline import cli, paths
from axis_pipeline.ingest import validate
from axis_pipeline.ingest.baci import extract_baci
from axis_pipeline.ingest.comtrade import _entry_code_hash, code_set_hash
from axis_pipeline.ingest.run import run_ingest
from axis_pipeline.ingest.samples import baci_zip_bytes
from axis_pipeline.sync import databricks_upload as dbx
from axis_pipeline.transforms.spark_runner import Target
from axis_pipeline.transforms.staging import stage
from helpers import land_baci, no_sleep, write_baci_dir

HOST = "https://dbc-test.cloud.databricks.com"


# -- --periods ----------------------------------------------------------------------------


@pytest.mark.parametrize(("text", "months"), [
    ("2024-05", ["2024-05"]),
    ("2024-01:2024-03", ["2024-01", "2024-02", "2024-03"]),
    ("2023-11:2024-02", ["2023-11", "2023-12", "2024-01", "2024-02"]),  # across a year
    ("2024-06:2024-06", ["2024-06"]),
    ("2024-03, 2024-01,2024-03", ["2024-01", "2024-03"]),  # list: trimmed, sorted, deduped
])
def test_periods_parses_months_ranges_and_lists(text, months):
    assert cli._periods(text) == months


@pytest.mark.parametrize(("text", "message"), [
    ("2024-06:2024-01", "ends before it starts"),  # used to fall back to the last 12 months
    ("2024-13", "not a month"),
    ("2024-1", "not a month"),
    ("24-01:24-06", "not a month"),
    ("2024-01:2024-02:2024-03", "START:END"),
    (" , ", "at least one month"),
])
def test_periods_refuses_bad_input(text, message):
    with pytest.raises(argparse.ArgumentTypeError, match=message):
        cli._periods(text)


def test_bad_periods_stop_the_command_before_fetching(lake, capsys):
    with pytest.raises(SystemExit) as exit_:
        cli.main(["ingest", "--lake", str(lake), "--periods", "2024-06:2024-01"])
    assert exit_.value.code == 2
    assert "ends before it starts" in capsys.readouterr().err
    assert not lake.exists()


# -- Databricks client ----------------------------------------------------------------------


@pytest.mark.parametrize("host", [HOST, HOST + "/", "dbc-test.cloud.databricks.com",
                                  "http://dbc-test.cloud.databricks.com"])
def test_workspace_client_always_uses_https_origin(host):
    with dbx.workspace_client(host, "t") as client:
        assert str(client.base_url) == HOST
        assert client.headers["Authorization"] == "Bearer t"


def test_files_url_keeps_partition_separators():
    url = dbx._files_url("/Volumes/axis/bronze/raw/bronze/source=baci/date=2026-12-01/a b.zip")
    assert url == "/api/2.0/fs/files/Volumes/axis/bronze/raw/bronze/source=baci/date=2026-12-01/a%20b.zip"


@respx.mock
def test_api_errors_carry_the_databricks_code_and_message():
    respx.get(f"{HOST}/api/2.2/jobs/list").mock(return_value=httpx.Response(
        403, json={"error_code": "PERMISSION_DENIED", "message": "token lacks the jobs scope"}))
    with dbx.workspace_client(HOST, "t") as client, \
            pytest.raises(dbx.DatabricksError, match="HTTP 403 PERMISSION_DENIED: token lacks"):
        dbx.find_job(client)


@respx.mock
def test_api_errors_without_json_show_the_body():
    respx.get(f"{HOST}/api/2.2/jobs/list").mock(return_value=httpx.Response(401, text="Unauthorized"))
    with dbx.workspace_client(HOST, "t") as client, \
            pytest.raises(dbx.DatabricksError, match="HTTP 401 Unauthorized"):
        dbx.find_job(client)


@respx.mock
def test_uploads_retry_server_errors(tmp_path):
    local = tmp_path / "f.json"
    local.write_bytes(b"{}")
    route = respx.put(url__startswith=f"{HOST}/api/2.0/fs/files").mock(
        side_effect=[httpx.Response(503), httpx.Response(429), httpx.Response(204)])
    with dbx.workspace_client(HOST, "t") as client:
        dbx.upload_file(client, local, "/Volumes/axis/bronze/raw/f.json", sleep=no_sleep)
    assert route.call_count == 3
    assert route.calls[-1].request.content == b"{}"


@respx.mock
def test_uploads_give_up_after_the_retries(tmp_path):
    local = tmp_path / "f.json"
    local.write_bytes(b"{}")
    respx.put(url__startswith=f"{HOST}/api/2.0/fs/files").mock(return_value=httpx.Response(500))
    with dbx.workspace_client(HOST, "t") as client, \
            pytest.raises(RuntimeError, match=r"upload /Volumes/axis/bronze/raw/f\.json failed after 4"):
        dbx.upload_file(client, local, "/Volumes/axis/bronze/raw/f.json", sleep=no_sleep)


@pytest.mark.parametrize(("jobs", "message"), [
    ([], "not found: deploy it"),
    ([{"job_id": 1, "settings": {"name": dbx.JOB_NAME}},
      {"job_id": 2, "settings": {"name": dbx.JOB_NAME}}], "2 jobs are named"),
])
@respx.mock
def test_find_job_needs_exactly_one(jobs, message):
    respx.get(f"{HOST}/api/2.2/jobs/list").mock(return_value=httpx.Response(200, json={"jobs": jobs}))
    with dbx.workspace_client(HOST, "t") as client, pytest.raises(dbx.DatabricksError, match=message):
        dbx.find_job(client)


@respx.mock
def test_a_run_that_never_finishes_times_out_with_its_url():
    respx.get(f"{HOST}/api/2.2/jobs/list").mock(return_value=httpx.Response(
        200, json={"jobs": [{"job_id": 7, "settings": {"name": dbx.JOB_NAME}}]}))
    respx.post(f"{HOST}/api/2.2/jobs/run-now").mock(return_value=httpx.Response(200, json={"run_id": 9}))
    respx.get(f"{HOST}/api/2.2/jobs/runs/get").mock(return_value=httpx.Response(
        200, json={"run_page_url": "u://9", "state": {"life_cycle_state": "RUNNING"}}))
    ticks = iter(range(0, 10_000, 100))
    with dbx.workspace_client(HOST, "t") as client, pytest.raises(dbx.JobFailed) as failed:
        dbx.run_job(client, poll=0, timeout=250, sleep=no_sleep, clock=lambda: next(ticks))
    assert "still running after 250s" in str(failed.value) and failed.value.run_url == "u://9"


@respx.mock
def test_a_skipped_run_counts_as_failed():
    respx.get(f"{HOST}/api/2.2/jobs/list").mock(return_value=httpx.Response(
        200, json={"jobs": [{"job_id": 7, "settings": {"name": dbx.JOB_NAME}}]}))
    respx.post(f"{HOST}/api/2.2/jobs/run-now").mock(return_value=httpx.Response(200, json={"run_id": 9}))
    respx.get(f"{HOST}/api/2.2/jobs/runs/get").mock(return_value=httpx.Response(
        200, json={"state": {"life_cycle_state": "SKIPPED", "state_message": "max concurrent runs"}}))
    with dbx.workspace_client(HOST, "t") as client, pytest.raises(dbx.JobFailed, match="SKIPPED"):
        dbx.run_job(client, poll=0, sleep=no_sleep)


def test_blank_secrets_count_as_missing():
    with pytest.raises(dbx.MissingSecretError, match="DATABRICKS_TOKEN is not set"):
        dbx.require_secrets({"DATABRICKS_HOST": HOST, "DATABRICKS_TOKEN": "  ", "COMTRADE_API_KEY": "k"})


def test_secrets_are_trimmed():
    got = dbx.require_secrets({"DATABRICKS_HOST": f" {HOST}\n", "DATABRICKS_TOKEN": "t\n",
                               "COMTRADE_API_KEY": "k"})
    assert got["DATABRICKS_HOST"] == HOST and got["DATABRICKS_TOKEN"] == "t"


def test_sync_command_succeeds_end_to_end(tmp_path, monkeypatch, capsys):
    """`axis-pipeline sync` against a mocked workspace, with the sample sources."""
    import axis_pipeline.ingest.run as run_module
    from axis_pipeline.ingest.samples import sample_transport

    for name, value in {"DATABRICKS_HOST": HOST, "DATABRICKS_TOKEN": "t", "COMTRADE_API_KEY": "k"}.items():
        monkeypatch.setenv(name, value)
    real = run_module.run_ingest
    monkeypatch.setattr(cli, "run_ingest", lambda lake, sources, **kw: real(
        lake, sources, client=httpx.Client(transport=sample_transport()),
        **{**kw, "periods": ["2023-05", "2023-06"], "release": "V202601"}))
    with respx.mock(assert_all_called=False) as mock:
        mock.get(url__startswith=f"{HOST}/api/2.0/fs/files").mock(return_value=httpx.Response(404))
        puts = mock.put(url__startswith=f"{HOST}/api/2.0/fs/files").mock(return_value=httpx.Response(204))
        mock.get(f"{HOST}/api/2.2/jobs/list").mock(return_value=httpx.Response(
            200, json={"jobs": [{"job_id": 7, "settings": {"name": dbx.JOB_NAME}}]}))
        mock.post(f"{HOST}/api/2.2/jobs/run-now").mock(return_value=httpx.Response(200, json={"run_id": 9}))
        mock.get(f"{HOST}/api/2.2/jobs/runs/get").mock(return_value=httpx.Response(200, json={
            "run_page_url": "u://9", "state": {"life_cycle_state": "TERMINATED", "result_state": "SUCCESS"}}))
        assert cli.main(["sync", "--lake", str(tmp_path / "run")]) == 0
    out = capsys.readouterr().out
    assert "uploaded 5 file(s)" in out and "axis-trade-build: SUCCESS" in out
    assert puts.call_count == 6  # 5 files + the manifest


# -- Spark target ---------------------------------------------------------------------------


class FakeWriter:
    def __init__(self, log):
        self.log = log

    def format(self, fmt):
        self.log.append(("format", fmt))
        return self

    def mode(self, mode):
        self.log.append(("mode", mode))
        return self

    def saveAsTable(self, name):
        self.log.append(("saveAsTable", name))

    def parquet(self, path):
        self.log.append(("parquet", path))


class FakeSpark:
    def __init__(self):
        self.log = []
        self.catalog = self
        self.read = self

    def tableExists(self, name):
        self.log.append(("tableExists", name))
        return True

    def table(self, name):
        self.log.append(("table", name))

    def parquet(self, path):
        self.log.append(("read.parquet", path))


class FakeFrame:
    def __init__(self, log):
        self.write = FakeWriter(log)


def test_catalog_target_names_tables_and_writes_delta():
    target, spark = Target(catalog="axis"), FakeSpark()
    assert target.name("gold", "gold_exposure") == "axis.gold.exposure"  # prefix dropped in gold
    assert target.name("silver", "fact_trade") == "axis.silver.fact_trade"
    assert target.exists(spark, "silver", "fact_trade") is True
    target.read(spark, "silver", "fact_trade_version")
    target.write(FakeFrame(spark.log), "silver", "fact_trade_version", "append")
    assert spark.log == [("tableExists", "axis.silver.fact_trade"),
                         ("table", "axis.silver.fact_trade_version"),
                         ("format", "delta"), ("mode", "append"),
                         ("saveAsTable", "axis.silver.fact_trade_version")]


def test_path_target_writes_parquet_under_root(tmp_path):
    target, spark = Target(root=tmp_path), FakeSpark()
    assert target.name("gold", "gold_exposure") == str(tmp_path / "gold" / "gold_exposure")
    assert target.exists(spark, "gold", "gold_exposure") is False
    target.read(spark, "gold", "gold_exposure")
    target.write(FakeFrame(spark.log), "gold", "gold_exposure", "overwrite")
    assert spark.log[-1] == ("parquet", str(tmp_path / "gold" / "gold_exposure"))


# -- input checks ---------------------------------------------------------------------------


def test_baci_zip_without_code_files_is_refused(tmp_path):
    directory = write_baci_dir(tmp_path / "b", [(2023, 360, 699, 151110, "1.0", "1.0")])
    (directory / "country_codes_V202601.csv").unlink()
    zip_path = tmp_path / "x.zip"
    zip_path.write_bytes(baci_zip_bytes(directory))
    with pytest.raises(ValueError, match="missing its country or product code file"):
        extract_baci(zip_path, ["151110"])


def test_baci_zip_without_year_files_is_refused(tmp_path):
    directory = write_baci_dir(tmp_path / "b", [(2023, 360, 699, 151110, "1.0", "1.0")])
    (directory / "BACI_HS17_Y2023_V202601.csv").unlink()
    zip_path = tmp_path / "x.zip"
    zip_path.write_bytes(baci_zip_bytes(directory))
    with pytest.raises(ValueError, match="no BACI_HS17_Y<year> files"):
        extract_baci(zip_path, ["151110"])


def test_a_release_without_a_publish_date_is_refused(tmp_path, lake):
    directory = write_baci_dir(tmp_path / "b", [(2023, 360, 699, 151110, "1.0", "1.0")],
                               release="V209901")
    land_baci(lake, directory, release="V209901")
    with pytest.raises(ValueError, match="V209901 has no publish date"):
        stage(lake)


def test_staging_needs_a_landed_baci_release(lake):
    (lake / "bronze").mkdir(parents=True)
    (lake / "bronze" / "_manifest.jsonl").write_text("")
    with pytest.raises(RuntimeError, match="no BACI release landed"):
        stage(lake)


def test_comtrade_code_hash_falls_back_to_the_logged_query():
    """Manifests written before code_set_hash existed still compare equal."""
    assert _entry_code_hash({"query": {"cmdCode": "151110,854231"}}) == code_set_hash(["151110", "854231"])
    assert _entry_code_hash({"code_set_hash": "abc"}) == "abc"
    assert _entry_code_hash({}) is None


def test_comtrade_body_must_be_a_json_object():
    with pytest.raises(validate.InvalidBody, match="not a JSON object"):
        validate.comtrade_body(b"[1, 2]", what="Comtrade 2024-05")


def test_an_unknown_source_is_reported_not_raised(lake):
    result = run_ingest(lake, ["baci", "nope"], sample=True)
    assert "nope" in result.failures and "unknown source" in result.failures["nope"]
    assert result.landed["baci"]


def test_lake_dir_override(monkeypatch, tmp_path):
    monkeypatch.setenv("AXIS_LAKE_DIR", str(tmp_path / "elsewhere"))
    assert paths.default_lake(sample=True) == (tmp_path / "elsewhere").resolve()
    monkeypatch.delenv("AXIS_LAKE_DIR")
    assert paths.default_lake(sample=False) == paths.repo_root() / "data" / "lake" / "live"
    assert Path(paths.default_lake(sample=True)).name == "sample"
