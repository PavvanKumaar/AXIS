from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest
from axis_pipeline.ingest.run import run_ingest
from axis_pipeline.paths import repo_root, samples_dir
from axis_pipeline.transforms.runner import build_silver
from helpers import at, no_sleep
from spark_support import supported_java

LOCALHOST = ["127.0.0.1", "::1", "localhost"]


def pytest_collection_modifyitems(config, items):
    """`spark` tests skip without a supported Java and may only connect to localhost (the JVM)."""
    java_home, message = supported_java()
    for item in items:
        if item.get_closest_marker("spark"):
            item.add_marker(pytest.mark.allow_hosts(LOCALHOST))
            if java_home is None:
                item.add_marker(pytest.mark.skip(reason=message))


@pytest.fixture(scope="session")
def spark():
    java_home, message = supported_java()
    if java_home is None:
        pytest.skip(message)
    os.environ["JAVA_HOME"] = java_home
    from axis_pipeline.transforms.spark_runner import local_session

    session = local_session("axis-pipeline-tests")
    session.sparkContext.setLogLevel("ERROR")
    yield session
    session.stop()


@pytest.fixture(autouse=True)
def _fast_retries(monkeypatch):
    """Retries back off with time.sleep; tests never wait."""
    monkeypatch.setattr("axis_pipeline.ingest.http.time.sleep", no_sleep)


@pytest.fixture
def lake(tmp_path) -> Path:
    return tmp_path / "lake"


@pytest.fixture(scope="module")
def sample_lake(tmp_path_factory) -> Path:
    """One offline sample ingest + build, shared by read-only tests."""
    lake = tmp_path_factory.mktemp("sample") / "lake"
    result = run_ingest(lake, ["baci", "comtrade"], sample=True, now=at("2025-02-01T06:00:00"))
    assert result.ok, result.failures
    build_silver(lake)
    return lake


@pytest.fixture
def config_copy(tmp_path, monkeypatch) -> Path:
    """A private copy of config/ (samples linked) so a test can edit configuration."""
    root = tmp_path / "repo"
    shutil.copytree(repo_root() / "config", root / "config")
    (root / "data").mkdir(parents=True)
    (root / "data" / "samples").symlink_to(samples_dir())
    monkeypatch.setenv("AXIS_ROOT", str(root))
    return root / "config"
