# Design

## Context

Phase 1 left a local pipeline. Fetchers land raw files in `data/lake/<mode>/bronze/` with a `_manifest.jsonl`. A DuckDB runner stages them and runs single-SELECT SQL files in `pipeline/transforms/sql/` (written to the DuckDB/Spark shared subset) to produce Parquet silver tables. Databricks Free Edition is serverless only, allows 5 concurrent job tasks, blocks most outbound internet and has a fair-use daily compute quota that stops compute for the day when exceeded (PRD §2, §9). GitHub Actions is where fetching happens. See proposal.md for scope.

Three Phase 1 behaviours have to change before the pipeline runs on a schedule. `merge_trade.sql` keeps one row per key (newest publication, then newest run) but stamps it with the earliest `ingested_at` of any version, so `fact_trade_as_of` can return a later revision for an earlier cutoff, and the original value is lost from silver. Fetched bodies are landed without checks: an empty Comtrade body lands as 0 bytes and a truncated BACI ZIP lands as is, after which every build fails and the period is never retried. The Comtrade skip keys on the period alone. This change owns those fixes because Phase 1 is otherwise done.

## Goals / Non-Goals

**Goals:**
- `gold_exposure` with share, HHI, band, major-source flag, 5-year trend and weight coverage, built by SQL and matched by plain-Python functions.
- Silver that keeps every published version of a trade fact, so an as-of query returns the value AXIS knew at the cutoff.
- Ingest that never lands a broken body and re-fetches revised Comtrade months.
- The same SQL files run on DuckDB locally and in CI, and on Spark in Databricks, proven by a parity test.
- A monthly Actions workflow that fetches only what's new or revised, uploads it, triggers the job and reports the result.

**Non-Goals:**
- Scenario shortfall and fallback ranking (`gold_alternatives`): phase 6.
- Events, `ingest.yml` and `gold_event_match`: phase 3 and phase 6.
- Supabase sync and `gold_freshness`: phase 4.
- Exposure built from Comtrade months, and the "Recent months" view itself (phase 5). See §3.
- Estimate flags from Comtrade, versioning of reference mappings, and a fresh-vs-incremental rebuild check (week 9 hardening).

## Decisions

### 1. Metrics module is the reference, SQL is the production path
`pipeline/metrics/exposure.py` holds pure functions over plain rows (dicts or tuples): `import_shares`, `hhi`, `hhi_band`, `is_major_source`, `trend` and `quantity_coverage`. They use only the standard library. `gold_exposure.sql` computes the same values with window functions. A test feeds the sample `fact_trade` and the edge-case fixtures to both and compares them (spec "SQL and Python agree"). The API in phase 4 imports the module for on-the-fly cases such as replay as of a date.
*Alternative:* compute gold in Python and write it out. Rejected because it would not run as SQL in the Databricks job, and it would mean two code paths for the same table.

### 2. Metric definitions
- **Share** = value_usd(hs6, exporter, year) ÷ Σ value_usd(hs6, year) over all valid `fact_trade` rows with source `baci`. The total covers every valid exporter to India, before any watchlist filter, rounding or "Other" grouping; the watchlist only chooses which rows are displayed. Rejected rows (unknown country and so on) are not in the total. This is documented so the hand check uses the same rule.
- **All-zero denominator**: if India has rows for an hs6-year but every valid value is 0, no share rows are emitted and the hs6-year is listed in the build report as `zero_total`. This is separate from "no imports", where there are no rows at all. Neither case divides by zero.
- **HHI** = Σ share² per (hs6, year), on a 0–1 scale. For n suppliers it lies in [1/n, 1]. Default bands: `low` < 0.15 ≤ `moderate` < 0.25 ≤ `high`. These are AXIS's scanning defaults (the old 2010 US merger cut-offs, now superseded by the 2023 guidelines, which use 0.10/0.18); the OECD uses 0.20 as an illustrative "relatively high" level and warns against universal cut-offs. They are not calibrated, they live in config, and the UI always shows the continuous HHI next to the band. A week 10 README table shows how many products are flagged at 0.15, 0.20 and 0.25.
- **Major source**: share ≥ 0.05 (architecture §5 event-match rule), also a default in config.
- **Trend** over a window of N=5 calendar years ending at year y: `share_change_pp` = (share_y − share_{y−N+1}) × 100, and `value_cagr` = (value_y / value_{y−N+1})^(1/(N−1)) − 1. The endpoints are the exact years y−4 and y. Both values are null when the start year has no row for that country, and `value_cagr` is also null when the start value is 0. `share_start` stores share_{y−N+1} (null when missing), so the UI shows both endpoint shares next to the change. `years_available` counts the distinct years in [y−4, y] that have a row; a missing middle year lowers it but does not null the trend. A country missing in a year counts as no row, not as 0. This keeps "new supplier" visible as a null trend rather than infinite growth.
- **Weight coverage**: `quantity_coverage` = Σ value_usd of rows with a non-null `quantity_t` ÷ Σ value_usd, per hs6-year (the same value on each country row). `quantity_t` sums silently skip nulls, so without this a missing weight would undercount tonnes. Tonnage is suppressed or flagged when coverage is below `min_quantity_coverage` (default 0.9).
- **Threshold comparisons** use HHI and share rounded to 12 decimals, in both the Python functions and the SQL, so float noise (an HHI of 0.15000000000000002 or 0.1499999999999999 for exactly 0.15) cannot move a value across a band or the major-source line. The stored HHI and share are not rounded.
- All thresholds are in `config/metrics.yaml`. The runner loads them into a one-row `ref_metrics` table that the SQL joins, so the SQL holds no literal thresholds.
- **Edge-case fixtures**: the checked-in samples have exactly 3 suppliers per product-year, so every HHI is `high` and band tests would prove nothing. Small synthetic `fact_trade` fixtures in the tests cover equal shares across 10, 5 and 4 suppliers (HHI 0.10, 0.20, 0.25), HHI exactly 0.15, shares just below and at 0.05, a missing middle year, a new supplier and an all-zero denominator. They run through both the Python functions and the SQL.

### 3. gold_exposure is built from one BACI release only
BACI is the complete, reconciled annual source. Exposure comes only from the annual rows of a single BACI release, and the whole window is rebuilt when the release changes. Copy says "as of <data year>", never a hard-coded year. Columns: `hs6, commodity_group, exporter_iso3, year, value_usd, quantity_t, quantity_coverage, share, share_start, hhi, hhi_band, is_major_source, share_change_pp, value_cagr, years_available, tonnage_incomplete, release, published_at, ingested_at`. `tonnage_incomplete` is `quantity_coverage < min_quantity_coverage`, the flag the weight-coverage requirement asks for. `published_at` and `ingested_at` are the maxima over the `fact_trade_version` rows actually used for the code-year and the trend years (the versions current at build time, or at the cutoff for an as-of build), not the first time each key was seen.

Comtrade months do not feed shares in v1: there are no provisional shares. Partial-year months would distort shares and HHI, and the named partners in a month do not add up to the World total (in the May 2023 sample, the two palm partners cover about 83% of the World row). Instead, a separate "Recent months" view (phase 5) shows India's monthly import value per watched HS6 from named partners, the World total, coverage (named partners ÷ World) and the release date. To support it, Comtrade World (partner 0) rows go to `fact_trade_reported_total` (`source, importer_iso3, hs6, period, value_usd, quantity_t, release, published_at, ingested_at, run_id`) instead of only being rejected. Other aggregate partners are still rejected as `aggregate_partner`.

### 4. Version history in silver, not Delta time travel
Silver gets an append-only `fact_trade_version` table: one row per version of a key (source, exporter, importer, hs6, period), carrying the version's `release`, `published_at`, values, its own `ingested_at` (the manifest `fetched_at` of the run that first landed it) and its `run_id`. A landed row becomes a new version only when its release, `published_at`, value or quantity differs from the key's latest version, so re-landing identical data adds nothing. `fact_trade` becomes the current view: per key, the latest version by `published_at`, then `run_id`. `fact_trade_as_of(cutoff)` filters versions to `ingested_at <= cutoff` and `published_at <= cutoff` first, then takes the latest per key. Filtering after ranking would lose the original value, which is the Phase 1 bug.

Example (the spec scenario): a key first lands on 1 February with value A; a revision published 1 March is received on 1 April with value B. As of 15 February the answer is A. As of 15 March it is still A, because B had not been received. After 1 April it is B.

Within one release, the newest landed copy is authoritative. When a newer copy of the same release omits a key, the current view drops it instead of carrying the old row over (the older version rows stay in `fact_trade_version`). The current view therefore takes, per source and release, only keys present in that release's newest landed copy. Rejects are de-duplicated by (source, record, reason), so landing the same file twice does not double the reject report.

`fact_export_supply` (other BACI flows of watched codes, used for fallback ranking) goes through the same two SQL files with its own `fact_export_supply_version`, so both trade tables keep one code path and an honest `ingested_at`. The as-of query works at version level: it does not re-apply the newest-copy rule as of the cutoff, so a flow dropped by a newer copy before the cutoff still shows its last version. Dropped flows are rare (a release re-landed with fewer rows) and the current view handles them.

*Alternative:* Delta time travel. Rejected: VACUUM limits how far back it reaches, this job writes in overwrite mode, it records when the table changed rather than when AXIS received each version, and DuckDB has no equivalent, so the parity test could not cover it. The version table is small (watched codes only).

### 5. Ingest validation and the Comtrade revision skip
Every fetched body is checked before it is written to bronze or added to the manifest:
- Comtrade data and availability bodies: the JSON parses, has a `data` list, and has no error field. An empty `data` list for a period with a `lastReleased` is an error, not "no trade".
- BACI ZIP: non-zero size and `zipfile.testzip()` passes.
- The returned `classificationCode` matches the requested HS edition (Comtrade monthly is HS22, requested as `H6`). Bronze keeps the full JSON, so reported/estimated flags can be read later.

On any failure the file is not marked landed, nothing is written for it, and the source fails with an error naming the period or release and the check. The next run retries it.

The Comtrade skip key becomes (period, hash of the requested HS code set, `lastReleased`). The availability call is always made (it is cheap and counts once against the 500 calls a day). A period is re-fetched when its `lastReleased` is newer than the landed one or the watched code set changed. The new payload lands under its own run id, and its rows become new versions (§4). BACI skips a release already in the manifest (§9).

The reject report shows the value in USD as well as the count per reason, so a few large rejected rows are not hidden behind a small count.

### 6. BACI V202601
The configured release moves from V202501 to V202601 (CEPII, January 2026; HS17, 2017–2024), so the five-year window is 2020–2024. Phase 1 task 5.3 makes the config switch after confirming the release on the CEPII site; this change checks it (task 0.2) and renames the fixtures. Zip `BACI_HS17_V202601.zip`, year files `BACI_HS17_Y{year}_V202601.csv`, `published_at` 2026-01-22 (the date in the release Readme) in `config/sources.yaml`. The sample fixtures already hold 2020–2024, which a real V202501 release does not contain (it ends at 2023), so they are renamed to `_V202601` and their README updated. The HS17 → HS22 identity mapping holds for all 12 watched codes at six digits, so Comtrade and BACI rows still line up; the `classificationCode` check (§5) guards against an edition change. Task 5.3 also checks India's reporter code 699 against the Comtrade reference.

### 7. Spark runner mirrors the DuckDB runner's staging only
A new `transforms/spark_runner.py` does the engine-specific work that the DuckDB runner does: it reads the manifest, calls the existing `extract_baci` (pure Python plus DuckDB, which also runs on Databricks serverless as a pip dependency) and the Comtrade JSON parsing, and registers the same staging tables with `createDataFrame` + `createOrReplaceTempView`. The SQL files are then run unchanged through `spark.sql`. Staging logic shared by both runners moves into `transforms/staging.py`, which returns Arrow tables, so the two runners differ only in how they register tables and write output. Output is Parquet locally and Delta (`saveAsTable`) in Databricks.
*Appending versions on Delta:* the job reads the current `fact_trade_version` table as `trade_existing`, the SQL selects only the incoming versions not already present, and the job appends them. `fact_trade`, `fact_trade_reported_total`, `rejects` and gold are derived tables and are overwritten with their recomputed result. This gives the same semantics on both engines and keeps the parity test meaningful. History is in `fact_trade_version`, not in Delta history.
*Alternative:* `MERGE INTO`. Rejected for now because it has no DuckDB equivalent in the shared subset. It can come back if table sizes make the recompute too slow (they are small: watched codes only).

### 8. Parity test on local PySpark
`pyspark` (pinned to 4.2.x, the Spark version of the Databricks serverless runtime found in the trial run, `docs/databricks-spike.md`) is a dev dependency. Tests marked `spark` build the samples with both runners in a temp dir and compare sorted rows table by table, including `fact_trade_version` and `fact_trade_reported_total`, with float tolerance 1e-9. On failure they report the first differing row. They are skipped when no supported Java is found (the local machine has Java 27, which PySpark may not support). CI runs them in a separate job with `actions/setup-java` Java 17.

### 9. Databricks layout, bundle and spike
- **Spike first.** Free Edition's limitations page does not say whether Asset Bundles, Unity Catalog volumes, the Files API and job triggers through the Jobs API work. Before any bundle or upload code, a short spike in the user's workspace deploys a one-task bundle that prints the Spark version, uploads a file to a volume with `databricks-sdk`, and triggers and waits for the job. If one of these fails, the design is revised before tasks 4.2–4.5 and 5.x start.
- Catalog `axis`, schemas `bronze`, `silver` and `gold`, and the volume `axis.bronze.raw`, which holds the same `source=/date=/run_id=` tree and `_manifest.jsonl` as the local lake. The job is run with `--lake /Volumes/axis/bronze/raw`, so the lake's `bronze/` tree sits at `/Volumes/axis/bronze/raw/bronze/` (manifest paths are relative to the lake root). On serverless `spark.sql.timestampType` cannot be set, so Delta timestamp columns are `TIMESTAMP` (instants) read in a UTC session, where local Parquet has `TIMESTAMP_NTZ`; the values are equal (task 4.5).
- `databricks.yml` (Asset Bundle) at the repo root defines one job, `axis-trade-build`, with a single serverless Python wheel task on serverless environment version 4 (Python 3.12, Spark 4.2; version 2 is Python 3.11 and cannot install the wheel). The task runs the entry point `axis-pipeline-spark build --lake /Volumes/axis/bronze/raw --catalog axis`. It is built from `pipeline/` as a wheel with `config/` packaged as data. The job has no schedule of its own: Actions triggers it.
- Catalog, schemas and volume are created by a one-time `setup.sql`, documented in the README. They are not created by the job, because Free Edition permissions vary.
- Gold table name: `axis.gold.exposure` (the `gold_` prefix is dropped inside the `gold` schema). Locally it stays `gold_exposure` Parquet under `data/lake/<mode>/gold/`.

### 10. trade-ingest workflow
Steps:
1. Check that the secrets are present.
2. Download `_manifest.jsonl` from the volume into a fresh runner-local lake, using the Files API.
3. Run `axis-pipeline ingest --source all`. The manifest-based skipping now covers BACI (§11) and Comtrade revisions (§5). Bodies are validated before they are landed.
4. Upload the bronze files whose paths are not in the remote manifest, then the merged manifest last, so a half-finished upload never advertises missing files.
5. If anything was uploaded, run `axis-trade-build` and wait.
6. Exit non-zero if ingest reported a failure (including a failed validation) or the job failed.

The cron is `0 3 5 * *` (the 5th of each month, after Comtrade's usual monthly releases), plus `workflow_dispatch` with optional `periods` and `release` inputs. Upload and trigger are a small module, `pipeline/sync/databricks_upload.py`, run as `axis-pipeline sync --lake <fresh dir>`. It calls the Files API (`/api/2.0/fs/files`) and Jobs API (`/api/2.2/jobs/...`) directly with httpx rather than through `databricks-sdk`: the SDK uses `requests`, which respx cannot mock, and httpx is already the pipeline's HTTP client. So `databricks-sdk` is not a dependency (it was used only by hand in the spike).

### 10a. BACI is seeded from a home connection

The first live run (task 5.4) found that CEPII answers GitHub's runners with HTTP 403, while the same request from a home connection gets the zip. So BACI cannot be fetched from GitHub Actions. A release changes about once a year, when `baci.current_release` is edited by hand, so the release is seeded at that point by running `axis-pipeline sync` once from a home machine. The monthly run then skips BACI (§11) and never contacts CEPII. When CEPII refuses, the fetcher raises a `DownloadBlockedError` that says so and is not retried. If the volume holds no BACI release, sync still uploads Comtrade, does not start the job (it cannot build without a release) and fails the run, saying why. A self-hosted runner on a home machine could take over the whole run later; it is not set up, because the repository is public.

### 11. BACI skip when already landed
`fetch_baci` gains a pre-check: if the manifest already has a `release_zip` for that release, it skips with a message and lands nothing. This is new behaviour inside the existing fetcher, needed so the scheduled run doesn't move 2 GB every month. `axis-pipeline ingest --force` keeps the old behaviour for deliberate re-downloads.

## Risks / Trade-offs

- [PySpark vs Databricks runtime drift] → pin PySpark to the runtime's Spark major version. The parity test covers SQL semantics, and the first real job run is checked by hand (a task) against the local build.
- [Free Edition features undocumented, quota fair-use] → the spike (§9) runs before anything is built on bundles, volumes or the Jobs API. The job touches only watched-code rows, the BACI extract runs only when a new release lands, and the cadence is monthly.
- [Upload is not atomic] → the manifest is uploaded last, and the job builds only from files listed in the manifest.
- [BACI shares lag by about 2 years] → the dashboard (phase 5) labels the data year ("as of <data year>"), and the "Recent months" view gives recent context without mixing months into shares.
- [Version table grows with every revision] → watched codes only, and a version is added only when its value or release differs; a few thousand rows a year.
- [Changing Phase 1 SQL after it shipped] → Phase 1 tests must keep passing except the as-of test, which is replaced by the stricter value-level test; the change is called out in the trade-facts delta.
- [Stricter validation fails runs that used to "succeed"] → intended: a failed source is reported and retried next run, and the other source still uploads.
- [HHI bands read as authority] → copy calls them AXIS defaults, shows the continuous HHI, and the week 10 sensitivity table shows what changes at 0.15/0.20/0.25.
- [Comtrade free key quota (500 calls a day)] → the availability call is one per period, and data calls happen only for new or revised periods.
- [Java 27 locally] → Spark tests skip locally if they cannot start, and CI is the source of truth.
- [Workspace setup is manual] → step-by-step README section and a `setup.sql`. Nothing runs until the user adds the secrets.

## Migration Plan

Phase 1 (`foundations-trade-data`) is archived first, so the `trade-facts` and `trade-data-ingestion` deltas here apply to its published specs. Then:
1. Check that `config/sources.yaml` is on V202601 (switched by Phase 1 task 5.3) and rename the sample fixtures.
2. Replace `merge_trade.sql` with the version append and current view. The first build after the change rebuilds silver from bronze, so existing local lakes need no manual migration: every landed version gets its own `ingested_at` from the manifest.
3. The user creates the Free Edition workspace and token, runs the spike, and runs `setup.sql`.
4. Add the GitHub secrets.
5. `databricks bundle deploy`.
6. Run the workflow manually once.
7. Compare `axis.gold.exposure` with the local live build.
8. Leave the schedule on.

Rollback: disable the workflow. Silver history lives in `fact_trade_version`, and bronze is never edited, so any table can be rebuilt.

## Open Questions

- None open. The serverless runtime's Spark version was settled by the trial run (Spark 4.2.0, Python 3.12.3 on environment version 4; see `docs/databricks-spike.md`).
