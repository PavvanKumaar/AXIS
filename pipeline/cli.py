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
        if source in result.skipped:
            print(f"    skipped: {result.skipped[source]}")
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
        p.add_argument("--force", action="store_true",
                       help="download the BACI release again even if it has already landed")
        if name == "build":
            p.add_argument("--no-ingest", action="store_true", help="rebuild silver from bronze only")
    p = sub.add_parser("sync", help="scheduled run: fetch what is new, upload it to the "
                       "Databricks volume and run axis-trade-build (needs a fresh --lake)")
    p.add_argument("--lake", type=Path, required=True, help="an empty directory for this run")
    p.add_argument("--periods", help="Comtrade months, e.g. 2024-01:2024-06 (default: last 12)")
    p.add_argument("--release", help="BACI release id (default: config/sources.yaml)")
    args = parser.parse_args(argv)
    if args.command == "sync":
        return _sync(args)

    lake = args.lake or default_lake(args.sample)
    sources = list(SOURCES) if args.source == "all" else [args.source]
    started = time.perf_counter()
    status = 0
    if not getattr(args, "no_ingest", False):
        result = run_ingest(lake, sources, sample=args.sample,
                            periods=_periods(args.periods), release=args.release,
                            force=args.force)
        _print_ingest(result)
        status = 0 if result.ok else 1
    if args.command == "build":
        print(build_silver(lake).report())
    print(f"done in {time.perf_counter() - started:.1f}s (lake: {lake})")
    return status


def _sync(args) -> int:
    from axis_pipeline.sync.databricks_upload import MissingSecretError, sync

    started = time.perf_counter()

    def ingest(lake: Path) -> dict[str, str]:
        result = run_ingest(lake, list(SOURCES), periods=_periods(args.periods), release=args.release)
        _print_ingest(result)
        return result.failures

    try:
        result = sync(args.lake, ingest)
    except MissingSecretError as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    print(result.report(), file=sys.stdout if result.ok else sys.stderr)
    print(f"done in {time.perf_counter() - started:.1f}s (lake: {args.lake})")
    return 0 if result.ok else 1


def spark_main(argv: list[str] | None = None) -> int:
    """`axis-pipeline-spark build`: the same build on Spark, as the Databricks job runs it."""
    parser = argparse.ArgumentParser(prog="axis-pipeline-spark")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("build", help="build silver and gold from the bronze files in --lake with Spark")
    p.add_argument("--lake", type=Path, required=True,
                   help="bronze lake folder, e.g. /Volumes/axis/bronze/raw on Databricks")
    target = p.add_mutually_exclusive_group()
    target.add_argument("--catalog", help="write Delta tables <catalog>.silver.* and <catalog>.gold.exposure")
    target.add_argument("--output", type=Path, help="write Parquet here instead (default <lake>/spark)")
    args = parser.parse_args(argv)

    from axis_pipeline.transforms import spark_runner

    started = time.perf_counter()
    if args.catalog:
        from pyspark.sql import SparkSession

        spark = SparkSession.builder.getOrCreate()  # the job's own session on Databricks
    else:
        from axis_pipeline.transforms.java import UnsupportedJavaError

        try:
            spark = spark_runner.local_session()
        except UnsupportedJavaError as exc:
            print(f"FAILED: {exc}", file=sys.stderr)
            return 1
    result = spark_runner.build(args.lake, spark, output=args.output, catalog=args.catalog)
    print(result.report())
    where = f"catalog {args.catalog}" if args.catalog else f"{args.output or args.lake / 'spark'}"
    print(f"done in {time.perf_counter() - started:.1f}s (lake: {args.lake}, tables: {where})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
