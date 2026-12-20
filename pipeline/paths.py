"""Where the repo, its config, the samples and the local lake live."""

from __future__ import annotations

import os
from pathlib import Path


def repo_root() -> Path:
    """The monorepo root: AXIS_ROOT if set, else the first parent holding config/commodities.yaml."""
    env = os.environ.get("AXIS_ROOT")
    if env:
        return Path(env).resolve()
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "config" / "commodities.yaml").is_file():
            return parent
    raise RuntimeError("cannot find the repo root (no config/commodities.yaml above the package)")


def config_dir() -> Path:
    return repo_root() / "config"


def samples_dir() -> Path:
    return repo_root() / "data" / "samples"


def default_lake(sample: bool) -> Path:
    """AXIS_LAKE_DIR if set, else data/lake/sample or data/lake/live, so samples never mix with live data."""
    env = os.environ.get("AXIS_LAKE_DIR")
    if env:
        return Path(env).resolve()
    return repo_root() / "data" / "lake" / ("sample" if sample else "live")
