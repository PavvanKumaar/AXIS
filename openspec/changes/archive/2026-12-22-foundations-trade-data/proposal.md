# Proposal

## Why

Everything AXIS shows, including import shares, HHI, event matches, scenarios and fallback countries, is calculated from one trusted table of India's imports by HS6 code and source country. Right now the repo has docs but no code. Phase 1 (PRD build plan, week 1) builds that table and the repo around it, so the later phases (exposure, events, API, web) have something tested to build on.

## What Changes

- **Monorepo scaffold**: `pipeline/`, `api/`, `web/`, `data/samples/` and `.github/workflows/ci.yml`, laid out as architecture.md §3 describes. `api/` and `web/` are placeholders only; their code comes in phases 4 and 5.
- **Python 3.12 pipeline project** with DuckDB for local dev, plus pytest and ruff that CI runs on every push and pull request.
- **Trade loaders** for CEPII BACI (annual, HS6, all exporters into India) and UN Comtrade (monthly India imports). They land raw files exactly as received and record the source, fetch time, run id and release version.
- **Reference tables**: `dim_country` (ISO3, name, region, lat/lon) and `dim_commodity` (HS6, description, group), the second seeded with a starter list of watched codes in three groups: edible oils, pharma ingredients and semiconductors.
- **Trade fact table**: `fact_trade`, cleaned and typed: exporter, importer, HS6, period, value in USD, quantity in tonnes, source, plus `published_at` and `ingested_at` on every row. As built, a revised row keeps its first-seen `ingested_at`, so as-of queries can return a later revision; phase 2 (`exposure-metrics-databricks`) fixes this with version-level history (`fact_trade_version`).
- **Small sample fixtures** in `data/samples/`, so every test and the whole local pipeline run offline with no API key.

Not in this change: exposure metrics and `gold_*` tables (phase 2), Databricks jobs and the scheduled GitHub Actions ingest (phase 2), event feeds (phase 3), the API and auth (phase 4), and the UI (phase 5).

## Capabilities

### New Capabilities

- `trade-data-ingestion`: fetches BACI and Comtrade trade data and lands it unchanged, with provenance (source, release, fetch time, run id), idempotently and without a key for sample runs.
- `reference-data`: the country and commodity dimensions every other table joins to, including the watched HS6 list and its three groups.
- `trade-facts`: India's imports by source country, HS6 and period as a cleaned, typed table with standard codes and units and point-in-time timestamps.

### Modified Capabilities

None (no specs exist yet).

## Impact

- **New code**: `pipeline/` (ingest, transforms, tests), `data/samples/`, `.github/workflows/ci.yml`, a root README section on local setup.
- **New dependencies**: Python 3.12, uv, DuckDB, pandas or pyarrow, httpx, pydantic, pytest and ruff.
- **External services**: CEPII BACI downloads (public, no key), and the UN Comtrade API, whose free subscription key the user registers and stores as a GitHub secret before live monthly pulls. Sample runs and CI need neither.
- **Later phases**: the HS revision and the units chosen here fix the shape of the phase-2 `gold_exposure` table and the phase-4 API responses.
