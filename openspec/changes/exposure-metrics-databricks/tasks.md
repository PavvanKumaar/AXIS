# Tasks

## 1. Metric definitions

- [ ] 1.1 Add `config/metrics.yaml` (HHI bands 0.15/0.25, major-source share 0.05, trend window 5) with a pydantic loader that rejects bands out of order or outside 0–1; verify with tests for a valid file and a bad file
- [ ] 1.2 Implement `pipeline/metrics/exposure.py` (`import_shares`, `hhi`, `hhi_band`, `is_major_source`, `trend`) using the standard library only; verify unit tests for every exposure-metrics scenario (0.5/0.3/0.2 → HHI 0.38, single source → 1.0 `high`, 0.05 boundary, +10.0 pp, CAGR 0.10, short history → null with years available 2, no imports → no rows)
- [ ] 1.3 Add a test that imports `axis_pipeline.metrics` in a subprocess and asserts `pyspark` and `duckdb` are not in `sys.modules`

## 2. Gold exposure on DuckDB

- [ ] 2.1 Move the shared staging (manifest reading, BACI extract, Comtrade parsing, reference tables, `ref_metrics`) from `transforms/runner.py` into `transforms/staging.py`, which returns Arrow tables; verify all Phase 1 tests still pass unchanged
- [ ] 2.2 Write `transforms/sql/gold_exposure.sql` (shares, HHI, band, major flag, trend via window functions, point-in-time maxima, commodity group) and build it into `data/lake/<mode>/gold/gold_exposure/`; verify tests: one row per key, shares sum to 1, `ingested_at` ≥ every input fact's, band changes when the threshold changes
- [ ] 2.3 Add a test that the SQL and the Python metrics agree within 1e-9 on every sample row
- [ ] 2.4 Extend `data/samples/README.md` with a hand check of shares and HHI for HS 151110, 294110 and 854231 in 2023, and a test that `gold_exposure` matches it
- [ ] 2.5 Print `gold_exposure` row counts in `axis-pipeline build`; verify `build --sample` still runs offline in under 30 s

## 3. Spark runner and parity

- [ ] 3.1 Add `pyspark` (pinned per design §5) as a dev dependency and a `spark` pytest marker that skips when no supported Java is available; verify the skip message locally
- [ ] 3.2 Implement `transforms/spark_runner.py` that registers the staging tables in Spark, runs the same SQL files through `spark.sql`, and writes Parquet locally or Delta tables (`--catalog`); verify it builds the samples on local Spark
- [ ] 3.3 Write the parity test that compares every silver and gold table from both runners, sorted, within 1e-9, reporting the table and first differing row; verify it passes, and fails on a deliberately broken copy of one SQL file
- [ ] 3.4 Verify the Spark runner is idempotent: a second build with no new files keeps every table's rows and earliest `ingested_at`
- [ ] 3.5 Add a `parity` job to `ci.yml` (Java 17 via setup-java, `pytest -m spark`); verify it passes on the branch

## 4. Databricks job

- [ ] 4.1 Add `axis-pipeline-spark build --lake <path> --catalog <name>` as an entry point and package `config/` into the wheel; verify the built wheel runs the sample build from an installed copy outside the repo
- [ ] 4.2 Add `databricks.yml` (bundle with the `axis-trade-build` serverless wheel task, no schedule, host and token from the environment) and `databricks/setup.sql` (catalog `axis`, schemas, volume `axis.bronze.raw`); verify `databricks bundle validate` passes
- [ ] 4.3 Write the README "Databricks setup" section (create the Free Edition workspace, the token, run `setup.sql`, `databricks bundle deploy`, the GitHub secrets)
- [ ] 4.4 With the user's workspace: deploy, upload the sample lake to the volume, run the job, and compare `axis.gold.exposure` with the local sample build row by row; record the runtime's Spark version and adjust the PySpark pin if needed

## 5. Scheduled trade workflow

- [ ] 5.1 Make `fetch_baci` skip a release already in the manifest, with `axis-pipeline ingest --force` to re-download; verify tests for the skip and the force
- [ ] 5.2 Implement `pipeline/sync/databricks_upload.py`: download the remote manifest, upload new bronze files then the manifest, trigger `axis-trade-build` and wait; verify respx tests for nothing new (no upload, no trigger), new files (manifest uploaded last), a job failure (non-zero exit with the run URL) and missing secrets (fails naming the secret before fetching)
- [ ] 5.3 Add `.github/workflows/trade-ingest.yml` (cron `0 3 5 * *` plus `workflow_dispatch` with `periods` and `release` inputs, secrets only from GitHub, ingest failures still upload the rest and fail the run); verify with `actionlint` and a dispatch run after task 4.4
- [ ] 5.4 After Phase 1 task 5.3 and task 4.4, run the workflow manually once with live data and check that `axis.gold.exposure` matches a local live build

## Workflow follow-up

- Before archiving, review against PRD week 2 (exposure in `gold_exposure`, Databricks job, scheduled upload-and-trigger), then `openspec archive exposure-metrics-databricks`.
- Archive `foundations-trade-data` once its task 5.3 is done.
- Next change: `event-ingestion-extraction` (phase 3).
