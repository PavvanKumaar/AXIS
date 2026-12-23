# AXIS: Analytical eXposure Intelligence System

AXIS shows how exposed India's imports of edible oils, pharma ingredients and semiconductors
are to live disruptions. See [the PRD](docs/product/AXIS-PRD.md),
[the architecture](docs/architecture/architecture.md) and [the design system](docs/design/design.md).
Work is planned phase by phase as OpenSpec changes in `openspec/changes/`.

| Folder | What it holds | Built in |
| --- | --- | --- |
| `pipeline/` | Python 3.12 package `axis_pipeline`: trade ingestion, silver tables, later metrics and sync | phase 1 onward |
| `config/` | Watched HS6 codes, country metadata, HS concordance, source settings | phase 1 |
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

   To build the same tables with Spark (as the Databricks job does), writing Parquet under
   `<lake>/spark/`: `uv run axis-pipeline-spark build --lake ../data/lake/sample`. The job
   runs the wheel from `uv build --wheel`, which carries `config/` inside it, with
   `--catalog axis` to write Delta tables instead.
4. To inspect a table:
   ```bash
   uv run python -c "import duckdb; print(duckdb.sql(\"from '../data/lake/sample/silver/fact_trade/data.parquet' limit 10\"))"
   ```

### Live data

- **BACI** (CEPII) needs no key. `uv run axis-pipeline ingest --source baci` streams the release
  zip (about 2 GB) set by `baci.current_release` in `config/sources.yaml` into `data/lake/live/`.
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
