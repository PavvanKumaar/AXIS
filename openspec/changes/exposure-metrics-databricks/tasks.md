# Tasks

## 0. Before starting

- [x] 0.1 Confirm `foundations-trade-data` is archived (its task 5.3 done) so `openspec/specs/trade-facts` and `openspec/specs/trade-data-ingestion` exist; verify `openspec list --specs` lists both and `openspec validate exposure-metrics-databricks --strict` shows no "target spec does not exist" notes
- [x] 0.2 Check that `config/sources.yaml` is on BACI V202601 with release date 2026-01-22 (the date in the release Readme) (Phase 1 task 5.3 makes that switch; if it has not, finish 5.3 first rather than editing the config here) and rename the sample fixtures to `BACI_HS17_Y{2020..2024}_V202601.csv`, `country_codes_V202601.csv` and `product_codes_HS17_V202601.csv`, updating `SAMPLE_RELEASE` in `pipeline/ingest/samples.py`, `data/samples/README.md` and every test reference; verify `grep -r V202501` finds nothing outside history and all Phase 1 tests pass

## 1. Metric definitions

- [x] 1.1 Add `config/metrics.yaml` (HHI bands 0.15/0.25, major-source share 0.05, trend window 5, minimum weight coverage 0.9, each commented as an AXIS default, not a calibrated cut-off) with a pydantic loader that rejects bands out of order or outside 0–1; verify with tests for a valid file and a bad file
- [x] 1.2 Implement `pipeline/metrics/exposure.py` (`import_shares`, `hhi`, `hhi_band`, `is_major_source`, `trend`, `quantity_coverage`) using the standard library only; verify unit tests for every exposure-metrics scenario (0.5/0.3/0.2 → HHI 0.38, shares before the watchlist 0.4/0.3/0.2, single source → 1.0 `high`, 0.05 flagged and 0.0499 not, +10.0 pp with start share 0.40, CAGR 0.10, short history → null with years available 2, zero start value → CAGR null, missing middle year → years available 4, no imports → no rows, all-zero total → no rows and flagged, coverage 0.6 flagged)
- [x] 1.3 Add synthetic edge-case fixtures (`pipeline/tests/fixtures/exposure_edge_cases`) as small `fact_trade` inputs: equal shares across 10, 5 and 4 suppliers, HHI exactly 0.15, shares 0.0499 and 0.05, a missing middle year, a new supplier, an all-zero denominator and a null-quantity row; verify HHI is 0.10 `low`, 0.20 `moderate`, 0.25 `high`, 0.15 `moderate`, and a property test that HHI stays within [1/n, 1] on random share vectors
- [x] 1.4 Add a test that imports `axis_pipeline.metrics` in a subprocess and asserts `pyspark` and `duckdb` are not in `sys.modules`

## 2. Silver history, ingest hardening and gold exposure on DuckDB

- [x] 2.1 Move the shared staging (manifest reading, BACI extract, Comtrade parsing, reference tables, `ref_metrics`) from `transforms/runner.py` into `transforms/staging.py`, which returns Arrow tables; verify all Phase 1 tests still pass unchanged
- [x] 2.2 Replace `merge_trade.sql` with an append to `fact_trade_version` (new version only when release, `published_at`, value or quantity differs; each version keeps its own `ingested_at`) and a `fact_trade` current view that keeps only keys present in the newest landed copy of each release; verify tests: revision adds a version, identical re-run adds nothing, a key dropped from a newer copy of the same release leaves `fact_trade` but stays in `fact_trade_version`
- [x] 2.3 Rewrite `fact_trade_as_of` to filter versions by `ingested_at <= cutoff` and `published_at <= cutoff` before taking the latest per key; verify the Feb/Mar/Apr test on the Indonesia→India 151110 2023-05 row (original 459,524,577.59 landed 1 Feb, revision 12,345 published 1 Mar and landed 1 Apr): 15 Feb and 15 Mar return the original, 2 Apr returns the revision. It replaces the Phase 1 key-only as-of test
- [x] 2.4 Route Comtrade World (partner 0) rows to `fact_trade_reported_total` instead of rejects; verify the May 2023 sample gives one 151110 total of 690,138,425.86 USD and no reject for it, while other aggregate partners are still rejected as `aggregate_partner`
- [x] 2.5 De-duplicate rejects by (source, record, reason) and add the rejected value in USD per reason to the reject report; verify landing the same sample twice keeps the reject count, and the report shows count and value
- [x] 2.6 Validate every body before landing (JSON parses, has `data`, no error field; ZIP non-zero size and `testzip()` passes) and assert the returned `classificationCode` matches the requested HS edition; verify respx tests: empty Comtrade body, error payload, wrong classification and a truncated ZIP each land nothing, leave no manifest entry, fail the source naming the period or release, and are retried on the next run
- [x] 2.7 Change the Comtrade skip key to (period, hash of the requested code set, `lastReleased`), calling availability every run; verify respx tests: unchanged period skipped (one availability call, no data call), newer `lastReleased` re-fetched under a new run id with the old file untouched, code set changed re-fetched
- [x] 2.8 Write `transforms/sql/gold_exposure.sql` (shares over all valid exporters, HHI, band, major flag, trend via window functions with `share_start`, `years_available` over [y−4, y], `quantity_coverage`, zero-total exclusion, point-in-time maxima from the versions used, commodity group) and build it into `data/lake/<mode>/gold/gold_exposure/`; verify tests: one row per key, shares sum to 1, `ingested_at` equals the latest of the versions used, a gold build as of 15 March uses the February value, band changes when the threshold changes, the all-zero code-year is listed in the build report
- [x] 2.9 Add a test that the SQL and the Python metrics agree within 1e-9 on every sample row and every edge-case fixture
- [x] 2.10 Extend `data/samples/README.md` with a hand check of shares and HHI for HS 151110, 294110 and 854231 in 2024 (the latest sample year), and a test that `gold_exposure` matches it
- [x] 2.11 Print `gold_exposure`, `fact_trade_version` and `fact_trade_reported_total` row counts and the reject value in `axis-pipeline build`; verify `build --sample` still runs offline in under 30 s

## 3. Spark runner and parity

- [x] 3.1 Add `pyspark` (pinned per design §8) as a dev dependency and a `spark` pytest marker that skips when no supported Java is available; verify the skip message locally
- [x] 3.2 Implement `transforms/spark_runner.py` that registers the staging tables in Spark, runs the same SQL files through `spark.sql`, appends new rows to `fact_trade_version` and overwrites the derived tables, writing Parquet locally or Delta tables (`--catalog`); verify it builds the samples on local Spark
- [x] 3.3 Write the parity test that compares every silver and gold table from both runners (including `fact_trade_version` and `fact_trade_reported_total`), sorted, within 1e-9, reporting the table and first differing row; verify it passes, and fails on a deliberately broken copy of one SQL file
- [x] 3.4 Verify the Spark runner is idempotent: a second build with no new files keeps every table's rows and each version's `ingested_at`, and a build after a revised file appends a version without changing the earlier one
- [x] 3.5 Add a `parity` job to `ci.yml` (Java 17 via setup-java, `pytest -m spark`); verify it passes on the branch

## 4. Databricks job

- [x] 4.1 Spike in the user's Free Edition workspace before any bundle or upload code: deploy a one-task serverless bundle that prints the Spark version, upload a file to a Unity Catalog volume with `databricks-sdk` (Files API), and trigger and wait for the job through the Jobs API from a local shell; verify all three work and record the result and Spark version in `docs/databricks-spike.md`. If any fails, revise design §9 before continuing
- [x] 4.2 Add `axis-pipeline-spark build --lake <path> --catalog <name>` as an entry point and package `config/` into the wheel; verify the built wheel runs the sample build from an installed copy outside the repo
- [x] 4.3 Add `databricks.yml` (bundle with the `axis-trade-build` serverless wheel task, no schedule, host and token from the environment) and `databricks/setup.sql` (catalog `axis`, schemas, volume `axis.bronze.raw`); verify `databricks bundle validate` passes
- [x] 4.4 Write the README "Databricks setup" section (create the Free Edition workspace, the token, run `setup.sql`, `databricks bundle deploy`, the GitHub secrets, and the fair-use quota note); verify by following it on a clean checkout
- [x] 4.5 With the user's workspace: deploy, upload the sample lake to the volume, run the job, and compare `axis.gold.exposure` and `axis.silver.fact_trade_version` with the local sample build row by row; adjust the PySpark pin if the runtime's Spark version differs from the spike's record

## 5. Scheduled trade workflow

- [x] 5.1 Make `fetch_baci` skip a release already in the manifest, with `axis-pipeline ingest --force` to re-download; verify tests for the skip and the force
- [x] 5.2 Implement `pipeline/sync/databricks_upload.py`: download the remote manifest, upload new bronze files then the manifest, trigger `axis-trade-build` and wait; verify respx tests for nothing new (no upload, no trigger), new files (manifest uploaded last), a revised Comtrade month (new file uploaded, job triggered), a failed validation (file not uploaded, not in the uploaded manifest), a job failure (non-zero exit with the run URL) and missing secrets (fails naming the secret before fetching)
- [ ] 5.3 Add `.github/workflows/trade-ingest.yml` (cron `0 3 5 * *` plus `workflow_dispatch` with `periods` and `release` inputs, secrets only from GitHub, ingest or validation failures still upload the rest and fail the run); verify with `actionlint` and a dispatch run after task 4.5
- [ ] 5.4 After task 4.5, run the workflow manually once with live data and check that `axis.gold.exposure` matches a local live build, that the data year is V202601's 2024, and that the reject report's value column is plausible

## Workflow follow-up

- Archive order: `foundations-trade-data` must be archived before this change (task 0.1), because this change modifies its `trade-facts` and `trade-data-ingestion` specs. Archiving this change first would fail.
- Before archiving, review against PRD week 2 (exposure in `gold_exposure`, Databricks job, scheduled upload-and-trigger) and the as-of fix, then `openspec archive exposure-metrics-databricks`.
- Week 10 README: the HHI sensitivity table (products flagged at 0.15/0.20/0.25, import value covered at 2/5/10%).
- Next change: `event-ingestion-extraction` (phase 3).
