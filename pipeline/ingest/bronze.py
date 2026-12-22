"""The bronze (raw) layer: files landed byte-for-byte, with a provenance manifest.

Layout: <lake>/bronze/source=<s>/date=<YYYY-MM-DD>/run_id=<id>/<file>
Manifest: <lake>/bronze/_manifest.jsonl, one JSON line per landed file.
Landed files are never overwritten or edited.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from axis_pipeline.ingest.runid import new_run_id, utcnow

MANIFEST = "_manifest.jsonl"


@dataclass(frozen=True)
class LandedFile:
    path: Path
    sha256: str
    entry: dict[str, Any]


class BronzeWriter:
    """Lands files for one run. `now` is injectable so tests can control fetch times."""

    def __init__(self, lake: Path, run_id: str | None = None, now: datetime | None = None):
        self.lake = Path(lake)
        self.now = (now or utcnow()).astimezone(UTC)
        self.run_id = run_id or new_run_id(self.now)

    @property
    def bronze(self) -> Path:
        return self.lake / "bronze"

    def land(
        self,
        source: str,
        filename: str,
        content: bytes | Iterable[bytes],
        *,
        validate: Callable[[Path], None] | None = None,
        **meta: Any,
    ) -> LandedFile:
        """Write `content` unchanged and append its manifest entry. Fails if the file exists.

        `validate` is called on the fully written temporary file; if it raises, nothing is
        landed (no file, no manifest entry) and the error propagates.
        """
        directory = (
            self.bronze / f"source={source}" / f"date={self.now:%Y-%m-%d}" / f"run_id={self.run_id}"
        )
        target = directory / filename
        if target.exists():
            raise FileExistsError(f"refusing to overwrite landed file {target}")
        created = not directory.exists()
        directory.mkdir(parents=True, exist_ok=True)
        chunks = [content] if isinstance(content, bytes) else content
        digest = hashlib.sha256()
        size = 0
        partial = target.with_name(target.name + ".partial")
        try:
            with open(partial, "wb") as handle:
                for chunk in chunks:
                    digest.update(chunk)
                    size += len(chunk)
                    handle.write(chunk)
            if validate is not None:
                validate(partial)
            os.replace(partial, target)
        except BaseException:
            partial.unlink(missing_ok=True)
            if created and not any(directory.iterdir()):
                directory.rmdir()
            raise
        entry = {
            "source": source,
            "run_id": self.run_id,
            "fetched_at": self.now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "path": target.relative_to(self.lake).as_posix(),
            "filename": filename,
            "bytes": size,
            "sha256": digest.hexdigest(),
            **meta,
        }
        with open(self.bronze / MANIFEST, "a") as handle:
            handle.write(json.dumps(entry, sort_keys=True) + "\n")
        return LandedFile(path=target, sha256=entry["sha256"], entry=entry)


def read_manifest(lake: Path) -> list[dict[str, Any]]:
    path = Path(lake) / "bronze" / MANIFEST
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
