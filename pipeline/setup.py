"""Copy the repo's config/ into the wheel as axis_pipeline/_config.

config/ sits next to pipeline/ (it is shared with the API), so package-data cannot reach it.
Build the wheel from a checkout with `uv build --wheel`; an sdist cannot carry config/.
"""

import shutil
from pathlib import Path

from setuptools import setup
from setuptools.command.build_py import build_py

CONFIG = Path(__file__).resolve().parent.parent / "config"
SUFFIXES = {".yaml", ".csv"}


class BuildWithConfig(build_py):
    def run(self):
        super().run()
        files = sorted(f for f in CONFIG.glob("*") if f.suffix in SUFFIXES) if CONFIG.is_dir() else []
        if not any(f.name == "commodities.yaml" for f in files):
            raise SystemExit(f"config/ not found at {CONFIG}: build the wheel from a repo checkout "
                             "with `uv build --wheel`")
        dest = Path(self.build_lib) / "axis_pipeline" / "_config"
        dest.mkdir(parents=True, exist_ok=True)
        for f in files:
            shutil.copy2(f, dest / f.name)


setup(cmdclass={"build_py": BuildWithConfig})
