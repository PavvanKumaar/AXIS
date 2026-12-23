"""config/ is found in a checkout, from the wheel's packaged copy, or not at all with a clear error."""

from __future__ import annotations

import shutil

import pytest
from axis_pipeline import paths
from axis_pipeline.config import load_commodities
from axis_pipeline.paths import repo_root


def _no_checkout(monkeypatch):
    monkeypatch.delenv("AXIS_ROOT", raising=False)
    monkeypatch.delenv("AXIS_CONFIG_DIR", raising=False)

    def missing():
        raise RuntimeError("no checkout")

    monkeypatch.setattr(paths, "repo_root", missing)


def test_checkout_config_is_used_first():
    assert paths.config_dir() == repo_root() / "config"


def test_installed_wheel_uses_the_packaged_copy(tmp_path, monkeypatch):
    packaged = tmp_path / "_config"
    shutil.copytree(repo_root() / "config", packaged)
    _no_checkout(monkeypatch)
    monkeypatch.setattr(paths, "PACKAGED_CONFIG", packaged)
    assert paths.config_dir() == packaged
    assert len(load_commodities().codes) == 12


def test_missing_config_names_the_fix(tmp_path, monkeypatch):
    _no_checkout(monkeypatch)
    monkeypatch.setattr(paths, "PACKAGED_CONFIG", tmp_path / "absent")
    with pytest.raises(RuntimeError, match="uv build --wheel"):
        paths.config_dir()


def test_config_dir_override(tmp_path, monkeypatch):
    monkeypatch.setenv("AXIS_CONFIG_DIR", str(tmp_path))
    assert paths.config_dir() == tmp_path.resolve()
