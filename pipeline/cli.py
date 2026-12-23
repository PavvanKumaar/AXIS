"""`axis-pipeline` command line."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from axis_pipeline.ingest.run import SOURCES, IngestResult, run_ingest
from axis_pipeline.paths import default_lake
from axis_pipeline.transforms.runner import build_silver


def _periods(text: str | None) -> list[str] | None:
    """'2024-01:2024-06' or '2024-01,2024-03' -> list of YYYY-MM."""
    if not text:
        return None
    if ":" in text:
        start, end = text.split(":")
        a = int(start[:4]) * 12 + int(start[5:7]) - 1
        b = int(end[:4]) * 12 + int(end[5:7]) - 1
        return [f"{i // 12:04d}-{i % 12 + 1:02d}" for i in range(a, b + 1)]
    return [p.strip() for p in text.split(",") if p.strip()]


def _print_ingest(result: IngestResult) -> None:
    print(f"run {result.run_id}")
    for source, files in result.landed.items():
        print(f"  {source}: landed {len(files)} file(s)")
        for f in files:
            print(f"    {f.entry['path']}  sha256={f.sha256[:12]}")
    for source, error in result.failures.items():
        print(f"  {source}: FAILED: {error}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="axis-pipeline")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (("ingest", "fetch sources into bronze"),
                            ("build", "ingest, then build the silver tables")):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--source", choices=[*SOURCES, "all"], default="all")
        p.add_argument("--sample", action="store_true",
                       help="use data/samples/ offline instead of the live sources")
        p.add_argument("--lake", type=Path, help="lake directory (default data/lake/live or /sample)")
        p.add_argument("--periods", help="Comtrade months, e.g. 2024-01:2024-06")
        p.add_argument("--release", help="BACI release id, e.g. V202601")
        if name == "build":
            p.add_argument("--no-ingest", action="store_true", help="rebuild silver from bronze only")
    args = parser.parse_args(argv)

    lake = args.lake or default_lake(args.sample)
    sources = list(SOURCES) if args.source == "all" else [args.source]
    started = time.perf_counter()
    status = 0
    if not getattr(args, "no_ingest", False):
        result = run_ingest(lake, sources, sample=args.sample,
                            periods=_periods(args.periods), release=args.release)
        _print_ingest(result)
        status = 0 if result.ok else 1
    if args.command == "build":
        print(build_silver(lake).report())
    print(f"done in {time.perf_counter() - started:.1f}s (lake: {lake})")
    return status


if __name__ == "__main__":
    raise SystemExit(main())
