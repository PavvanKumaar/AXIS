"""Offline stand-ins for the live sources, built from data/samples/.

Sample mode runs the same fetchers as live mode through an httpx MockTransport that
serves the recorded files, so the code paths are the same and nothing touches the network.
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import httpx
from axis_pipeline.paths import samples_dir

SAMPLE_RELEASE = "V202601"
SAMPLE_PERIODS = ["2023-05", "2023-06"]
SAMPLE_API_KEY = "sample-key"  # not a real key; the sample transport ignores it
FIXED_ZIP_TIME = (2025, 1, 15, 0, 0, 0)


def baci_zip_bytes(directory: Path | None = None) -> bytes:
    """Zip the sample BACI files the way a release is packed, with fixed timestamps."""
    directory = directory or samples_dir() / "baci"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(directory.glob("*.csv")):
            info = zipfile.ZipInfo(path.name, date_time=FIXED_ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, path.read_bytes())
    return buffer.getvalue()


def sample_transport(directory: Path | None = None) -> httpx.MockTransport:
    root = directory or samples_dir()

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith(".zip"):
            return httpx.Response(200, content=baci_zip_bytes(root / "baci"))
        period = request.url.params.get("period", "")
        if "/getDa/" in path:
            name = f"availability_IND_M_{period}.json"
        elif "/get/" in path:
            name = f"IND_M_{period}.json"
        else:
            return httpx.Response(404)
        file = root / "comtrade" / name
        if not file.exists():
            return httpx.Response(200, json={"elements": 0, "count": 0, "data": [], "error": ""})
        return httpx.Response(200, content=file.read_bytes())

    return httpx.MockTransport(handler)
