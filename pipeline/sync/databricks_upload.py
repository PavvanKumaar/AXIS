"""Upload newly landed bronze files to the Databricks volume and run the build job.

The monthly trade-ingest workflow (design §10) runs `axis-pipeline sync` on a fresh runner:

1. check that DATABRICKS_HOST, DATABRICKS_TOKEN and COMTRADE_API_KEY are set;
2. download the volume's `_manifest.jsonl` into a fresh local lake, so the ingest's
   manifest-based skipping (BACI release, Comtrade month + code set) sees what has landed;
3. run the ingest;
4. upload the bronze files whose paths the remote manifest does not list, then the merged
   manifest last, so a half-finished upload never advertises files that are missing;
5. if anything was uploaded, run the `axis-trade-build` job and wait for it.

It talks to the Files API and Jobs API over plain HTTPS with httpx (the same endpoints
databricks-sdk wraps), so the tests can mock every call with respx. The token is sent only
in the Authorization header and is never printed.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

import httpx
from axis_pipeline.ingest.bronze import MANIFEST, read_manifest
from axis_pipeline.ingest.http import check, with_retry

VOLUME = "/Volumes/axis/bronze/raw"  # the job runs with --lake on this path
JOB_NAME = "axis-trade-build"
SECRETS = ("DATABRICKS_HOST", "DATABRICKS_TOKEN", "COMTRADE_API_KEY")
TERMINAL = frozenset({"TERMINATED", "SKIPPED", "INTERNAL_ERROR"})
CHUNK = 8 << 20


class MissingSecretError(RuntimeError):
    """A required secret is not set. Raised before anything is fetched."""


class DatabricksError(RuntimeError):
    """A Files or Jobs API call failed."""


class JobFailed(RuntimeError):
    """The build job's run ended without success. The message carries the run URL."""

    def __init__(self, message: str, run_url: str | None):
        super().__init__(message)
        self.run_url = run_url


def require_secrets(env: Mapping[str, str] | None = None, names=SECRETS) -> dict[str, str]:
    """Return the named settings, or fail naming every one that is missing or empty."""
    env = os.environ if env is None else env
    missing = [n for n in names if not (env.get(n) or "").strip()]
    if missing:
        how = ("is not set: add it as a GitHub repository secret" if len(missing) == 1
               else "are not set: add them as GitHub repository secrets")
        raise MissingSecretError(
            f"{', '.join(missing)} {how} "
            "(README, Databricks setup). Nothing was fetched or uploaded."
        )
    return {n: env[n].strip() for n in names}


def workspace_client(host: str, token: str, *, transport=None) -> httpx.Client:
    """An httpx client for the workspace REST API. `host` is the workspace origin."""
    base = host.rstrip("/")
    if not base.startswith("https://"):
        base = "https://" + base.removeprefix("http://")
    return httpx.Client(
        base_url=base,
        headers={"Authorization": f"Bearer {token}", "User-Agent": "axis-pipeline"},
        timeout=httpx.Timeout(60.0, read=600.0, write=600.0),
        transport=transport,
    )


def _files_url(path: str) -> str:
    return "/api/2.0/fs/files" + quote(path, safe="/=-_.")


def _fail(response: httpx.Response, what: str) -> None:
    if response.is_success:
        return
    try:
        body = response.json()
        detail = f"{body.get('error_code', '')}: {body.get('message', '')}".strip(": ")
    except ValueError:
        detail = response.text[:200]
    raise DatabricksError(f"{what} failed: HTTP {response.status_code} {detail}".rstrip())


def _call(client: httpx.Client, method: str, url: str, *, what: str, sleep=None, ok404=False,
          **kwargs) -> httpx.Response:
    def attempt() -> httpx.Response:
        response = client.request(method, url, **kwargs)
        if ok404 and response.status_code == 404:
            return response
        if response.status_code >= 500 or response.status_code == 429:
            check(response)  # raises RetryableStatus
        _fail(response, what)
        return response

    return with_retry(attempt, what=what, sleep=sleep)


# -- 1. remote manifest -----------------------------------------------------------------


def download_manifest(client: httpx.Client, lake: Path, *, volume: str = VOLUME,
                      sleep=None) -> set[str]:
    """Copy the volume's manifest into a fresh `lake`; return the paths it lists.

    The lake must have no bronze manifest yet: merging into an existing local lake could
    upload files the volume never needed. A volume with no manifest yet gives an empty set.
    """
    local = Path(lake) / "bronze" / MANIFEST
    if local.exists():
        raise RuntimeError(f"{local} already exists: sync needs a fresh lake directory")
    response = _call(client, "GET", _files_url(f"{volume}/bronze/{MANIFEST}"),
                     what="download the volume manifest", sleep=sleep, ok404=True)
    local.parent.mkdir(parents=True, exist_ok=True)
    if response.status_code == 404:
        return set()
    local.write_bytes(response.content)
    return {entry["path"] for entry in read_manifest(lake)}


# -- 4. upload ----------------------------------------------------------------------------


class FileChunks:
    """A file's bytes in chunks, readable again from the start on every iteration.

    A plain generator would be used up by the first attempt, so a retried PUT would upload
    an empty file over the real one.
    """

    def __init__(self, path: Path):
        self.path = path

    def __iter__(self) -> Iterator[bytes]:
        with self.path.open("rb") as handle:
            while chunk := handle.read(CHUNK):
                yield chunk


def upload_file(client: httpx.Client, local: Path, remote: str, *, sleep=None) -> None:
    _call(client, "PUT", _files_url(remote), what=f"upload {remote}", sleep=sleep,
          params={"overwrite": "true"}, content=FileChunks(local),
          headers={"Content-Type": "application/octet-stream",
                   "Content-Length": str(local.stat().st_size)})


def upload_new(client: httpx.Client, lake: Path, remote_paths: set[str], *,
               volume: str = VOLUME, sleep=None) -> list[str]:
    """Upload bronze files the remote manifest lacks, then the merged manifest last.

    Only files in the local manifest are candidates, and a file enters the manifest only
    after it passed validation, so a broken download is never uploaded. Returns the
    uploaded bronze paths (without the manifest); uploads nothing when there is nothing new.
    """
    lake = Path(lake)
    new = [e["path"] for e in read_manifest(lake) if e["path"] not in remote_paths]
    for rel in new:
        upload_file(client, lake / rel, f"{volume}/{rel}", sleep=sleep)
    if new:
        upload_file(client, lake / "bronze" / MANIFEST, f"{volume}/bronze/{MANIFEST}", sleep=sleep)
    return new


# -- 5. job -------------------------------------------------------------------------------


@dataclass(frozen=True)
class JobRun:
    run_id: int
    url: str | None
    result: str | None
    seconds: float


def find_job(client: httpx.Client, name: str = JOB_NAME, *, sleep=None) -> int:
    body = _call(client, "GET", "/api/2.2/jobs/list", what=f"find job {name}", sleep=sleep,
                 params={"name": name}).json()
    jobs = [j for j in body.get("jobs", []) if j.get("settings", {}).get("name", name) == name]
    if not jobs:
        raise DatabricksError(f"job {name} not found: deploy it with `databricks bundle deploy`")
    if len(jobs) > 1:
        raise DatabricksError(f"{len(jobs)} jobs are named {name}; keep one")
    return int(jobs[0]["job_id"])


def run_job(client: httpx.Client, name: str = JOB_NAME, *, poll: float = 15.0,
            timeout: float = 3600.0, sleep: Callable[[float], None] | None = None,
            clock: Callable[[], float] = time.monotonic) -> JobRun:
    """Start the job, wait for it to finish, and raise JobFailed (with the run URL) unless it
    succeeded."""
    sleep = sleep or time.sleep
    job_id = find_job(client, name, sleep=sleep)
    run_id = int(_call(client, "POST", "/api/2.2/jobs/run-now", what=f"start {name}",
                       sleep=sleep, json={"job_id": job_id}).json()["run_id"])
    started = clock()
    while True:
        run = _call(client, "GET", "/api/2.2/jobs/runs/get", what=f"check {name} run {run_id}",
                    sleep=sleep, params={"run_id": run_id}).json()
        state = run.get("state", {})
        url = run.get("run_page_url")
        if state.get("life_cycle_state") in TERMINAL:
            result = state.get("result_state")
            if result != "SUCCESS":
                message = state.get("state_message") or state.get("life_cycle_state")
                raise JobFailed(f"{name} run {run_id} ended {result or state.get('life_cycle_state')}: "
                                f"{message} ({url})", url)
            return JobRun(run_id, url, result, clock() - started)
        if clock() - started > timeout:
            raise JobFailed(f"{name} run {run_id} still running after {timeout:.0f}s ({url})", url)
        sleep(poll)


def has_baci(lake: Path) -> bool:
    """Whether the merged manifest (the volume's plus this run's) lists a BACI release zip."""
    return any(e["source"] == "baci" and e.get("kind") == "release_zip" for e in read_manifest(lake))


# -- whole run ------------------------------------------------------------------------------


@dataclass
class SyncResult:
    uploaded: list[str] = field(default_factory=list)
    job: JobRun | None = None
    ingest_failures: dict[str, str] = field(default_factory=dict)
    error: str | None = None  # an upload or job failure

    @property
    def ok(self) -> bool:
        return not self.ingest_failures and self.error is None

    def report(self) -> str:
        lines = [f"uploaded {len(self.uploaded)} file(s) to {VOLUME}"]
        lines += [f"  {p}" for p in self.uploaded]
        if self.job:
            lines.append(f"{JOB_NAME}: {self.job.result} in {self.job.seconds:.0f}s ({self.job.url})")
        elif not self.uploaded and self.error is None:
            lines.append(f"nothing new: {JOB_NAME} not started")
        lines += [f"ingest FAILED for {s}: {e}" for s, e in self.ingest_failures.items()]
        if self.error:
            lines.append(f"FAILED: {self.error}")
        return "\n".join(lines)


def sync(lake: Path, ingest: Callable[[Path], Mapping[str, str]], *,
         env: Mapping[str, str] | None = None, transport=None, sleep=None, poll: float = 15.0,
         timeout: float = 3600.0) -> SyncResult:
    """The workflow's steps 1-5. `ingest(lake)` runs the ingest and returns its failures
    ({source: error}); whatever the other sources landed is still uploaded and built."""
    secrets = require_secrets(env)
    result = SyncResult()
    with workspace_client(secrets["DATABRICKS_HOST"], secrets["DATABRICKS_TOKEN"],
                          transport=transport) as client:
        remote = download_manifest(client, lake, sleep=sleep)
        result.ingest_failures = dict(ingest(lake))
        try:
            result.uploaded = upload_new(client, lake, remote, sleep=sleep)
            if result.uploaded and not has_baci(lake):
                result.error = (f"no BACI release is on the volume yet, so {JOB_NAME} was not started "
                                "(it builds from a BACI release); seed one from a home machine with "
                                "`axis-pipeline sync` (README, Databricks setup)")
            elif result.uploaded:
                result.job = run_job(client, sleep=sleep, poll=poll, timeout=timeout)
        except RuntimeError as exc:  # DatabricksError, JobFailed, FetchError after retries
            result.error = str(exc)
    return result

