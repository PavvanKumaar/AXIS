# Databricks Free Edition trial run (Phase 2 task 4.1)

Run on 22 December 2026 against the user's Free Edition workspace, from a local shell with
Databricks CLI v1.33.0 and `databricks-sdk` 0.180.0, authenticated by `DATABRICKS_HOST` and
`DATABRICKS_TOKEN` from the gitignored `.env`. The point was to check, before writing any
bundle or upload code, three things the Free Edition limitations page does not document.

## Results

| Check | Result |
| --- | --- |
| Deploy an Asset Bundle with one serverless Python task | **Works.** `databricks bundle validate` and `deploy` created the job (target `dev`, development mode). |
| Upload to a Unity Catalog volume with the Files API (`databricks-sdk`) | **Works.** A managed volume was created with `w.volumes.create`, a file uploaded with `w.files.upload` (about 3 s), read back byte for byte and listed. |
| Trigger a job and wait through the Jobs API from a local shell | **Works.** `w.jobs.run_now(job_id).result()` returned `TERMINATED / SUCCESS` after 37 s (5 s setup, 28 s run); `w.jobs.get_run_output` returned the task's stdout. |
| The job reads files from the volume | **Works.** The task listed and read the uploaded file under `/Volumes/...` with plain Python file calls. |
| PyPI dependencies on serverless | **Works.** `duckdb>=1.1` declared in the environment spec installed as 2.0.1. |
| Permission to create the `axis` catalog | The user holds `CREATE_CATALOG` on the metastore (checked with `w.grants.get_effective`; nothing was created). |

## Runtime

| Serverless environment version | Spark | Python |
| --- | --- | --- |
| 2 | 4.2.0 | 3.11.10 |
| 3 | 4.2.0 | 3.12.3 |
| 4 | 4.2.0 | 3.12.3 |

The pipeline package requires Python 3.12, so the job must use **environment version 4**
(or 3); version 2 would refuse to install the wheel. PySpark is pinned to **4.2.x** to match
(design §8). Spark 4 needs Java 17 or 21: the parity tests run on Java 17 in CI and skip on
an unsupported local Java.

## What the trial run used

The bundle (kept out of the repo; the real one is task 4.3):

```yaml
bundle:
  name: axis-spike
targets:
  dev:
    mode: development
    default: true
resources:
  jobs:
    axis_spike:
      name: axis-spike
      tasks:
        - task_key: spark_version
          spark_python_task:
            python_file: ./spark_version.py
          environment_key: default
      environments:
        - environment_key: default
          spec:
            dependencies:
              - duckdb>=1.1
            environment_version: "4"
```

`spark_version.py` printed `spark.version`, the Python version, ran `SELECT 1 + 1`, tried
`import duckdb`, and listed and read the uploaded file in the volume.

## Left in the workspace

- Job `[dev] axis-spike` (bundle `axis-spike`, target `dev`). Remove with `databricks bundle destroy` from the bundle folder, or delete the job in the Jobs UI.
- Volume `workspace.default.axis_spike` holding one 38-byte test file. Delete it in Catalog Explorer, or with `w.volumes.delete("workspace.default.axis_spike")`.

Neither is used by the real pipeline, which uses catalog `axis` and volume `axis.bronze.raw` (task 4.3).

## Effect on the design

No change to the approach in design §9. Two details are now fixed: the job's environment
version (4) and the PySpark pin (4.2.x). Both are recorded in design §8 and §9.

## First live run (tasks 5.3 and 5.4, 2026-12-24)

- **First dispatch:** failed at once, naming all three missing secrets. The repository had none yet. Nothing was fetched.
- **Second dispatch:** Comtrade landed and uploaded (Nov 2025 to Aug 2026 plus availability files; Sep and Oct 2026 are not published yet). CEPII answered the runner with HTTP 403, so BACI failed. The job ran and failed with "no BACI release landed". From a home connection the same request returns the zip, so CEPII blocks cloud networks. See design.md §10a.
- **Seeding run:** `axis-pipeline sync` from a Mac downloaded BACI V202601 (794,583,540 bytes), uploaded it and skipped the Comtrade files already on the volume. `axis-trade-build` succeeded in 145 s.
- **Comparison:** the volume's files were copied into a fresh local lake (every sha256 checked) and built with DuckDB. All 9 tables match Databricks row for row: dim_country 237, dim_commodity 12, fact_trade and its version table 6,095, fact_export_supply and its version table 268,644, fact_trade_reported_total 120, rejects 2, gold exposure 3,619.
- **Data:** BACI years 2017 to 2024 (V202601's last year is 2024). India's 2024 imports of the watched codes: chips $21.75bn, oils $15.61bn, pharma $2.01bn.
- **Rejects (2):** BACI's "Europe EFTA, nes" aggregate (by design) and one Comtrade row from code 581, US Minor Outlying Islands, worth $240.14 in Feb 2026.

## First real run (task 4.5)

Run on 23 December 2026 with the real bundle (`databricks.yml`, job `axis-trade-build`)
against the same workspace.

1. `databricks/setup.sql` ran on the Serverless Starter Warehouse. It created catalog `axis`
   (no managed location needed), the schemas `bronze`, `silver` and `gold`, and the volume
   `axis.bronze.raw`.
2. `databricks bundle deploy` built the wheel with uv and uploaded it with a per-deploy
   version (`0.1.0+<n>`), then created the job.
3. A fresh sample lake (`axis-pipeline ingest --sample`) was uploaded with the Files API.
   The manifest went last. The lake's `bronze/` tree lands as
   `/Volumes/axis/bronze/raw/bronze/...`, because manifest paths are relative to the lake
   root and start with `bronze/`.
4. The first run failed. Serverless refuses `spark.sql.timestampType`
   (`CONFIG_NOT_AVAILABLE`), and the fallback's log line then raised as well:
   `conf.get(key, "default")` is validated by Spark Connect. Once the fallback was fixed, the
   run succeeded: 73 s, then 45 s when run again.
5. Every table was compared with the local DuckDB build of the same bronze files, row by
   row: `axis.silver.*` (8 tables) and `axis.gold.exposure`.
   - **All 9 match**, including `fact_trade_version` (190 rows) and `exposure` (180 rows).
   - A second run left the version tables unchanged.

**Timestamps.** Because `spark.sql.timestampType` cannot be set on serverless, the timestamp
columns (`published_at`, `ingested_at`) are Spark `TIMESTAMP`, a time-zone-aware instant,
where the local build has `TIMESTAMP_NTZ`. `spark.sql.session.timeZone=UTC` is accepted, so
the stored instants and their UTC display equal the local values. A session in another time
zone would display them shifted.

**Runtime.** Spark 4.2.0 on environment version 4, as in the trial run, so the PySpark pin
(4.2.x) stays.
