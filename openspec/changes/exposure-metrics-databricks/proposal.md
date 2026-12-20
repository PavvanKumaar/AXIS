# Proposal

## Why

Phase 1 gives AXIS a tested table of India's imports, but no exposure numbers yet and nothing running on a schedule. The exposure dashboard (F3), event matching and the demo all depend on three figures per commodity: who India buys from (import share), how concentrated that is (HHI), and how it has moved over five years. The PRD build plan puts these in `gold_exposure` in week 2, computed in Databricks and fed by a scheduled GitHub Actions upload-and-trigger flow.

## What Changes

- **Exposure metrics in plain Python** (`pipeline/metrics/`): import share by source country, HHI per commodity and year, a 5-year trend (share change in percentage points and value CAGR), and a "major source" flag at a configurable share threshold. They have no Spark or DuckDB dependency, so the API (phase 4) and the tests use the same functions.
- **`config/metrics.yaml`** holds every threshold (HHI bands, major-source share, trend window), so the evidence panel can later show its assumptions.
- **`gold_exposure` table** built by shared SQL from `fact_trade`, one row per HS6, source country and year. It holds share, HHI, HHI band, trend and point-in-time columns, and is checked against the Python metrics and a hand check for three sample codes.
- **Databricks processing**: a Databricks Free Edition job defined as a Databricks Asset Bundle in the repo. It reads landed files from a Unity Catalog volume, runs the same silver and gold SQL through `spark.sql`, and writes Delta tables under `axis.silver` and `axis.gold`.
- **DuckDB/Spark parity test**: the sample pipeline runs on both engines and must give identical silver and gold tables. It runs in CI on local PySpark, not against the workspace.
- **Scheduled trade workflow** (`.github/workflows/trade-ingest.yml`): monthly plus manual dispatch. It fetches BACI and Comtrade in Actions, uploads only new raw files and the manifest to the volume, then triggers the job and waits for it. Already-landed BACI releases and Comtrade months are skipped, using the manifest kept in the volume.

Not in this change: the scenario simulator (F6) and fallback ranking with `gold_alternatives` (F7), both week 6; event feeds and `ingest.yml` (phase 3); the Supabase sync (phase 4).

## Capabilities

### New Capabilities

- `exposure-metrics`: the definitions of import share, HHI, HHI band, major-source flag and 5-year trend, and the `gold_exposure` table that holds them per HS6, source country and year.
- `databricks-processing`: running the silver and gold transforms as a scheduled Databricks job on Delta tables, with results identical to the local DuckDB run.
- `scheduled-trade-ingest`: the GitHub Actions flow that fetches trade data, uploads new raw files to the Databricks volume and triggers processing, without re-downloading what has already landed.

### Modified Capabilities

None. The Phase 1 capabilities (`trade-data-ingestion`, `reference-data`, `trade-facts`) keep their requirements. This change only reads their tables and reuses the fetchers.

## Impact

- **New code**: `pipeline/metrics/exposure.py`, `pipeline/transforms/sql/gold_exposure.sql`, a Spark runner beside the DuckDB runner, `databricks.yml` plus a job entry point, `.github/workflows/trade-ingest.yml`, tests, and a parity job in `ci.yml`.
- **New dependencies**: `pyspark` (dev and test only, needs Java 17 in CI) and `databricks-sdk` (upload and trigger). The Databricks CLI deploys the bundle.
- **External services**: a Databricks Free Edition workspace, which the user creates, with the catalog `axis`, a volume for raw files, and a personal access token. GitHub secrets `DATABRICKS_HOST`, `DATABRICKS_TOKEN` and `COMTRADE_API_KEY`.
- **Phase 1 dependency**: task 5.3 (first live run) should land before the scheduled workflow is switched on, so the formats are confirmed.
- **Later phases**: phase 4 syncs `gold_exposure` to Supabase and serves it. Phase 6 builds scenario and fallback on the same metrics module.
