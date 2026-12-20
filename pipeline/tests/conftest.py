from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from axis_pipeline.ingest.run import run_ingest
from axis_pipeline.paths import repo_root, samples_dir
from axis_pipeline.transforms.runner import build_silver
from helpers import at, no_sleep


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
