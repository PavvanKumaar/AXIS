# AXIS: Analytical eXposure Intelligence System

AXIS shows how exposed India's imports of edible oils, pharma ingredients and semiconductors
are to live disruptions. See [the PRD](docs/product/AXIS-PRD.md),
[the architecture](docs/architecture/architecture.md) and [the design system](docs/design/design.md).
Work is planned phase by phase as OpenSpec changes in `openspec/changes/`.

| Folder | What it holds | Built in |
| --- | --- | --- |
| `pipeline/` | Python 3.12 package `axis_pipeline`: trade ingestion, silver tables, later metrics and sync | phase 1 onward |
| `config/` | Watched HS6 codes, country metadata, HS concordance, source settings | phase 1 |
| `databricks/` | One-time workspace setup SQL; the job itself is `databricks.yml` at the root | phase 2 |
| `data/samples/` | Small synthetic fixtures in the real source formats, for tests and offline runs | phase 1 |
| `api/` | FastAPI service | phase 4 |
| `web/` | Next.js app | phase 5 |

## Local setup

1. Install [uv](https://docs.astral.sh/uv/getting-started/installation/), for example
   `brew install uv` or `curl -LsSf https://astral.sh/uv/install.sh | sh`. uv fetches
   Python 3.12 itself if you don't have it.
2. Install the pipeline and its dev tools:
   ```bash
   cd pipeline
   uv sync
   ```
3. Run the checks and the offline sample build. These need no network and no keys:
   ```bash
   uv run ruff check .
   uv run pytest
   uv run axis-pipeline build --sample
   ```
   The build lands the sample files in `data/lake/sample/bronze/` and writes the silver tables
   (`dim_country`, `dim_commodity`, `fact_trade` and `fact_export_supply` with their version histories, `fact_trade_reported_total`, `rejects`) as Parquet
   under `data/lake/sample/silver/`, and `gold_exposure` (import share, HHI, trend and weight coverage per HS6, source country and year) under `data/lake/sample/gold/`. It prints the row count of each table and the rejects by reason, with their value in USD.
   `data/lake/` is gitignored.

   `uv run pytest` also runs the Spark parity tests (`-m spark`, about a minute), which build
   the samples with local PySpark and require every table to match the DuckDB build. Spark 4
   needs Java 17 or 21; without one they skip with a message. On macOS:
   `brew install openjdk@17` (found automatically), or set `AXIS_SPARK_JAVA_HOME`. Use
   `uv run pytest -m "not spark"` for the fast run. CI runs them in the `parity` job.

   The suite also holds:
   - **unit tests** for small branches (`test_units.py`);
   - **regression tests** (`test_regressions.py`): a golden snapshot of the whole sample
     build in `tests/fixtures/golden/`, plus one test per fixed bug. After an intended
     change to the data or the SQL, run `AXIS_UPDATE_GOLDEN=1 uv run pytest
     tests/test_regressions.py` and review the snapshot diff;
   - **lint tests** (`test_lint.py`): ruff; the shared SQL stays in the DuckDB/Spark subset
     (one `SELECT` per file, no `::`, `QUALIFY`, `EXCLUDE` or file readers); the
     workflows and `databricks.yml` keep the properties the specs rely on.

   CI's `repo` job also runs actionlint on the workflows and `openspec validate --all --strict`.

   To build the same tables with Spark (as the Databricks job does), writing Parquet under
   `<lake>/spark/`: `uv run axis-pipeline-spark build --lake ../data/lake/sample`. It finds
   Java 17 or 21 the same way the tests do, even when your default `java` is newer, and
   stops with a message if there is none. The job
   runs the wheel from `uv build --wheel`, which carries `config/` inside it, with
   `--catalog axis` to write Delta tables instead.
4. To inspect a table:
   ```bash
   uv run python -c "import duckdb; print(duckdb.sql(\"from '../data/lake/sample/silver/fact_trade/data.parquet' limit 10\"))"
   ```

### Live data

- **BACI** (CEPII) needs no key. `uv run axis-pipeline ingest --source baci` streams the release
  zip (about 2 GB) set by `baci.current_release` in `config/sources.yaml` into `data/lake/live/`.
  A release that has already landed is skipped, so re-running is cheap; add `--force` to
  download it again.
- **UN Comtrade** needs a free subscription key from <https://comtradedeveloper.un.org/>. Copy
  `.env.example` to `.env`, which is gitignored, and set `COMTRADE_API_KEY`. Export it before you
  run anything, for example `set -a; source ../.env; set +a`. In GitHub Actions, store it as a
  repository secret. Never commit it.
  ```bash
  uv run axis-pipeline ingest --source comtrade --periods 2024-01:2024-06
  uv run axis-pipeline build --no-ingest      # rebuild silver from what has landed
  ```
  Months already landed are skipped, which saves the daily quota. Without the key the command
  stops, names the missing setting and lands nothing.

### Adding a watched code

Add a line to `config/commodities.yaml`, for example
`- {hs6: "151321", group: oils, label: Crude coconut oil}`. The code must be a quoted 6-digit
HS2017 code, and the group is `oils`, `pharma` or `chips`. Add its HS2022 equivalent to
`config/hs22_to_hs17.csv`, then rerun `axis-pipeline build`. To use the code in the samples,
add sample rows for it under `data/samples/` as well.

## Databricks setup

The production build runs on Databricks Free Edition as the job `axis-trade-build`
(`databricks.yml`). Each month the `trade-ingest` GitHub Actions workflow fetches new data,
uploads the raw files to the volume `axis.bronze.raw` and starts the job. The job runs the
same SQL as the local build through Spark and writes Delta tables to `axis.silver.*` and
`axis.gold.exposure`. You set this up once.

1. **Create a workspace.** Sign up for [Databricks Free Edition](https://www.databricks.com/learn/free-edition).
   Your workspace address (the browser URL up to the end of the domain, for example
   `https://dbc-a1b2c3d4-e5f6.cloud.databricks.com`, without `/browse` or `?o=...`) is
   `DATABRICKS_HOST`.
2. **Create a token.** In the workspace, open your avatar, then **Settings**, **Developer**,
   **Access tokens**, **Generate new token**. Give it a lifetime of 90 days or less and the
   scopes for jobs, files and Unity Catalog (not read-only, because the workflow uploads files
   and starts runs). Copy it at once: Databricks shows it only once. This is `DATABRICKS_TOKEN`.
3. **Create the catalog, schemas and volume.** Open the **SQL editor**, paste
   [`databricks/setup.sql`](databricks/setup.sql) and run it. It creates the catalog `axis`,
   the schemas `bronze`, `silver` and `gold`, and the volume `axis.bronze.raw`, and it is safe
   to run again. The job never creates these itself.
4. **Install the Databricks CLI** (tested with v1.33.0), for example
   `brew tap databricks/tap && brew install databricks`. Add the host and token to your
   gitignored `.env` (see `.env.example`), or sign in through the browser with
   `databricks auth login --host <DATABRICKS_HOST>` instead of using the token locally.
5. **Deploy the job** from the repo root. `deploy` builds the wheel with `uv build --wheel`
   (so `uv` must be on your PATH), uploads it and creates or updates the job:
   ```bash
   set -a; source .env; set +a
   databricks bundle validate
   databricks bundle deploy
   ```
   The job has no schedule. It needs raw files on the volume before its first run; the
   `trade-ingest` workflow uploads them with `axis-pipeline sync --lake <empty dir>`, which
   copies the volume's manifest, fetches only what is new, uploads it (manifest last) and
   runs the job. You can run the same command locally with the three secrets exported. After an upload you can also start it by hand with
   `databricks bundle run axis_trade_build`. Results appear in Catalog Explorer under `axis`.
6. **Add the GitHub secrets.** In the repository, open **Settings**, **Secrets and variables**,
   **Actions**, and add `DATABRICKS_HOST`, `DATABRICKS_TOKEN` and `COMTRADE_API_KEY`, or run
   `gh secret set <NAME>` for each one and paste the value when asked. The workflow reads them
   only from there and stops, naming the secret, if one is missing. Never commit them.

**The monthly run.** `.github/workflows/trade-ingest.yml` runs `axis-pipeline sync` at 03:00 UTC
on the 5th of each month. To run it by hand, open **Actions**, **trade-ingest**, **Run workflow**;
you can give Comtrade `periods` (for example `2024-01:2024-06`) and a BACI `release`, or leave
them blank for the last 12 months and the configured release. The run fails, naming the
cause, if a secret is missing, a source fails or the job fails; whatever did land is still
uploaded and built. GitHub only offers **Run workflow** once the file is on `main`.

**BACI is seeded from your own machine.** CEPII refuses downloads from cloud networks such as
GitHub's runners (HTTP 403) but allows home connections. So when you set a new
`baci.current_release` in `config/sources.yaml` (about once a year), run this once from your
own machine with `.env` filled in:

```bash
cd pipeline && uv run axis-pipeline sync --lake "$(mktemp -d)/lake"
```

It downloads the release (about 800 MB), uploads it with any new Comtrade months and runs the
job. After that the monthly run skips BACI, because the release is already on the volume. Until
it is seeded, the monthly run still uploads Comtrade but fails, saying so, and does not start the
job.

**Free Edition quota.** Free Edition is serverless only and has a fair-use daily compute quota:
if a day's use goes over it, compute stops until the next day. AXIS stays well inside it. The
job builds only the watched codes, the BACI extract runs only when a new release lands, and
the workflow runs once a month. If a run is cut off, run the job again the next day.
