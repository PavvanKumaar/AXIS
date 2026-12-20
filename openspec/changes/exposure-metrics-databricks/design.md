# Design

## Context

Phase 1 left a local pipeline. Fetchers land raw files in `data/lake/<mode>/bronze/` with a `_manifest.jsonl`. A DuckDB runner stages them and runs single-SELECT SQL files in `pipeline/transforms/sql/` (written to the DuckDB/Spark shared subset) to produce Parquet silver tables. Databricks Free Edition is serverless only, allows 5 concurrent job tasks, blocks most outbound internet and has a daily compute quota (PRD §2, §9). GitHub Actions is where fetching happens. See proposal.md for scope.

## Goals / Non-Goals

**Goals:**
- `gold_exposure` with share, HHI, band, major-source flag and 5-year trend, built by SQL and matched by plain-Python functions.
- The same SQL files run on DuckDB locally and in CI, and on Spark in Databricks, proven by a parity test.
- A monthly Actions workflow that fetches only what's new, uploads it, triggers the job and reports the result.

**Non-Goals:**
- Scenario shortfall and fallback ranking (`gold_alternatives`): phase 6.
- Events, `ingest.yml` and `gold_event_match`: phase 3 and phase 6.
- Supabase sync and `gold_freshness`: phase 4.
- Exposure built from Comtrade months. See open questions.

## Decisions

### 1. Metrics module is the reference, SQL is the production path
`pipeline/metrics/exposure.py` holds pure functions over plain rows (dicts or tuples): `import_shares`, `hhi`, `hhi_band`, `is_major_source` and `trend`. They use only the standard library. `gold_exposure.sql` computes the same values with window functions. A test feeds the sample `fact_trade` to both and compares them (spec "SQL and Python agree"). The API in phase 4 imports the module for on-the-fly cases such as replay as of a date.
*Alternative:* compute gold in Python and write it out. Rejected because it would not run as SQL in the Databricks job, and it would mean two code paths for the same table.

### 2. Metric definitions
- **Share** = value_usd(hs6, exporter, year) ÷ Σ value_usd(hs6, year) over valid `fact_trade` rows with source `baci`. Rejected rows (unknown country and so on) are not in the total. This is documented so the hand check uses the same rule.
- **HHI** = Σ share² per (hs6, year), on a 0–1 scale. Default bands from the US DOJ/FTC thresholds rescaled to 0–1: `low` < 0.15 ≤ `moderate` < 0.25 ≤ `high`.
- **Major source**: share ≥ 0.05 (architecture §5 event-match rule).
- **Trend** over a window of N=5 years ending at year y: `share_change_pp` = (share_y − share_{y−N+1}) × 100, and `value_cagr` = (value_y / value_{y−N+1})^(1/(N−1)) − 1. Both are null when the start year has no row for that country. `years_available` counts the years present in the window. A country missing in a year counts as no row, not as 0. This keeps "new supplier" visible as a null trend rather than infinite growth.
- All thresholds are in `config/metrics.yaml`. The runner loads them into a one-row `ref_metrics` table that the SQL joins, so the SQL holds no literal thresholds.

### 3. gold_exposure is built from BACI years only
BACI is the complete, reconciled annual source. Comtrade months stay in `fact_trade` for freshness, but in v1 they do not feed shares, because partial-year months would distort shares and HHI. Columns: `hs6, commodity_group, exporter_iso3, year, value_usd, quantity_t, share, hhi, hhi_band, is_major_source, share_change_pp, value_cagr, years_available, release, published_at, ingested_at`, where `published_at` and `ingested_at` are the maxima over the code-year's facts.

### 4. Spark runner mirrors the DuckDB runner's staging only
A new `transforms/spark_runner.py` does the engine-specific work that the DuckDB runner does: it reads the manifest, calls the existing `extract_baci` (pure Python plus DuckDB, which also runs on Databricks serverless as a pip dependency) and the Comtrade JSON parsing, and registers the same staging tables with `createDataFrame` + `createOrReplaceTempView`. The SQL files are then run unchanged through `spark.sql`. Staging logic shared by both runners moves into `transforms/staging.py`, which returns Arrow tables, so the two runners differ only in how they register tables and write output. Output is Parquet locally and Delta (`saveAsTable`, mode overwrite) in Databricks.
*Upsert on Delta:* the Phase 1 `merge_trade.sql` already computes the merged result from existing rows plus new rows. The job reads the current Delta table as `trade_existing` and overwrites with the result. This gives the same semantics as a Delta MERGE, keeps the parity test meaningful, and Delta history keeps every version.
*Alternative:* `MERGE INTO`. Rejected for now because it has no DuckDB equivalent in the shared subset. It can come back if table sizes make overwrite too slow (they are small: watched codes only).

### 5. Parity test on local PySpark
`pyspark` (pinned to the Spark major version of the Databricks serverless runtime) is a dev dependency. Tests marked `spark` build the samples with both runners in a temp dir and compare sorted rows table by table, with float tolerance 1e-9. On failure they report the first differing row. They are skipped when no supported Java is found (the local machine has Java 27, which PySpark may not support). CI runs them in a separate job with `actions/setup-java` Java 17.

### 6. Databricks layout and bundle
- Catalog `axis`, schemas `bronze`, `silver` and `gold`, and the volume `axis.bronze.raw`, which holds the same `source=/date=/run_id=` tree and `_manifest.jsonl` as the local lake. Paths are read from `/Volumes/axis/bronze/raw/`.
- `databricks.yml` (Asset Bundle) at the repo root defines one job, `axis-trade-build`, with a single serverless Python wheel task. The task runs the entry point `axis-pipeline-spark build --lake /Volumes/axis/bronze/raw --catalog axis`. It is built from `pipeline/` as a wheel with `config/` packaged as data. The job has no schedule of its own: Actions triggers it.
- Catalog, schemas and volume are created by a one-time `setup.sql`, documented in the README. They are not created by the job, because Free Edition permissions vary.
- Gold table name: `axis.gold.exposure` (the `gold_` prefix is dropped inside the `gold` schema). Locally it stays `silver/../gold/gold_exposure` Parquet under `data/lake/<mode>/gold/`.

### 7. trade-ingest workflow
Steps:
1. Check that the secrets are present.
2. Download `_manifest.jsonl` from the volume into a fresh runner-local lake, using the Files API via `databricks-sdk`.
3. Run `axis-pipeline ingest --source all`. The existing manifest-based skipping now covers BACI too: a new check skips a BACI release already in the manifest.
4. Upload the bronze files whose paths are not in the remote manifest, then the merged manifest last, so a half-finished upload never advertises missing files.
5. If anything was uploaded, run `axis-trade-build` and wait.
6. Exit non-zero if ingest reported a failure or the job failed.

The cron is `0 3 5 * *` (the 5th of each month, after Comtrade's usual monthly releases), plus `workflow_dispatch` with optional `periods` and `release` inputs. Upload and trigger are a small module, `pipeline/sync/databricks_upload.py`, tested with respx against the Files and Jobs API shapes.

### 8. BACI skip when already landed
`fetch_baci` gains a pre-check: if the manifest already has a `release_zip` for that release, it skips with a message and lands nothing. This is new behaviour inside the existing fetcher, needed so the scheduled run doesn't move 2 GB every month. `axis-pipeline ingest --force` keeps the old behaviour for deliberate re-downloads.

## Risks / Trade-offs

- [PySpark vs Databricks runtime drift] → pin PySpark to the runtime's Spark major version. The parity test covers SQL semantics, and the first real job run is checked by hand (a task) against the local build.
- [Free Edition limits: daily quota and serverless only] → the job touches only watched-code rows, and the BACI extract runs only when a new release lands. Monthly cadence.
- [Upload is not atomic] → the manifest is uploaded last, and the job builds only from files listed in the manifest.
- [BACI shares lag by about 2 years] → the dashboard (phase 5) must label the data year. See open questions about Comtrade.
- [Java 27 locally] → Spark tests skip locally if they cannot start, and CI is the source of truth.
- [Workspace setup is manual] → step-by-step README section and a `setup.sql`. Nothing runs until the user adds the secrets.

## Migration Plan

Additive only. Deploy order:
1. The user creates the Free Edition workspace and token and runs `setup.sql`.
2. Add the GitHub secrets.
3. `databricks bundle deploy`.
4. Run the workflow manually once.
5. Compare `axis.gold.exposure` with the local live build.
6. Leave the schedule on.

Rollback: disable the workflow. The Delta tables keep history.

## Open Questions

- Should Comtrade months feed a provisional current-year exposure, labelled as such? This affects phase 5 copy. Decide before the dashboard is built.
- The serverless runtime's Spark version (and so the PySpark pin) is checked when the workspace is created.
