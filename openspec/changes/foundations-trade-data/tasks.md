# Tasks

## 1. Monorepo scaffold

- [x] 1.1 Create `pipeline/`, `api/`, `web/`, `data/samples/`, `config/` and `.github/workflows/`, with `api/README.md` and `web/README.md` naming the phase that fills each; verify the tree matches architecture.md §3 for these folders
- [x] 1.2 Add a root `.gitignore` (including `data/lake/`, `.venv/`, `__pycache__/`, `.env`) and `.env.example` listing `COMTRADE_API_KEY`; verify `git status` stays clean after a sample run
- [x] 1.3 Initialise `pipeline/` as a uv project on Python 3.12 with duckdb, pyarrow, httpx, pydantic, pyyaml, plus dev deps pytest, respx and ruff; verify `uv sync` and `uv run pytest` (zero tests) succeed

## 2. Reference data

- [x] 2.1 Write `config/commodities.yaml` with the 12 seed HS6 codes and groups (design §5) and a pydantic loader that rejects codes that aren't 6 digits; verify with tests for a valid file and a 5-digit code
- [x] 2.2 Add `config/countries.csv` (ISO3, region, lat, lon) and `config/hs22_to_hs17.csv` for the watched codes; verify a test that every watched code and every country in the samples has an entry
- [x] 2.3 Implement the `dim_country` build from the BACI country file plus `countries.csv`, with aggregates and unknown codes sent to rejects; verify tests: 699 → IND/India, "World" → `aggregate_partner`, an unmapped code → `unknown_country_code`
- [x] 2.4 Implement the `dim_commodity` build from the BACI product file filtered by the watched list, recording source, release and `ingested_at`; verify a test that HS 151110 has group `oils` and the product-file description, and that adding a code to the YAML adds a row

## 3. Raw landing and fetchers

- [x] 3.1 Implement the bronze writer: partitioned paths, sha256, `_manifest.jsonl` entry, never overwriting an existing run; verify tests for checksum equality and that a second run lands beside the first
- [x] 3.2 Implement the BACI fetcher: stream the release zip, keep the original, extract India-import rows and world exports of watched codes; verify against a tiny fixture zip with respx that filtering keeps only the expected rows
- [x] 3.3 Implement the Comtrade fetcher for India monthly imports of watched codes: skip periods already in the manifest, read `lastReleased` from data availability, retry with backoff; verify respx tests for the skipped period, the missing key (fails, lands nothing) and 503-on-every-retry
- [x] 3.4 Add a `axis-pipeline ingest --source baci|comtrade|all [--sample]` CLI that keeps going after one source fails and exits non-zero; verify a test where Comtrade fails, BACI lands and the exit code is 1

## 4. Trade facts

- [x] 4.1 Write the shared silver SQL for `fact_trade` (code mapping, USD and tonne conversion, HS22→HS17, rejects with reasons, `published_at`/`ingested_at`/release/run_id) and the DuckDB runner with upsert on the natural key; verify tests for thousand-USD→USD, kg→t, null quantity, negative value → reject
- [x] 4.2 Verify idempotency and point-in-time behaviour: running the sample pipeline twice keeps the row count, keeps the earliest `ingested_at`, and an as-of 2022-04-28 query returns no later-ingested rows
- [x] 4.3 Build `data/samples/` (BACI extract, country/product files, two recorded Comtrade responses) and `data/samples/README.md` with the hand-worked HS 151110 IND 2023 total; verify a test that the pipeline total equals the documented number
- [x] 4.4 Add `axis-pipeline build --sample` that runs ingest plus silver offline; verify it finishes in under 30 s with networking blocked (pytest-socket or the equivalent) and prints row and reject counts per table

## 5. CI and docs

- [x] 5.1 Add `.github/workflows/ci.yml` that runs `ruff check`, `pytest` and `axis-pipeline build --sample` on Python 3.12 with uv caching, for pushes and PRs; verify the workflow passes on the branch
- [x] 5.2 Write the README "Local setup" section (install uv, `uv sync`, run the sample build, where live keys go, how to add a watched code); verify by following it from a fresh clone
- [x] 5.3 With the user's Comtrade key, run one live BACI and Comtrade ingest locally and compare the file headers and units to the fixtures; record the BACI release id in config; verify no rejects come from format mismatches. Checks:
  - Confirm the latest BACI release on the CEPII site (expected V202601, HS17 2017–2024), its zip and year-file names (`BACI_HS17_V202601.zip`, `BACI_HS17_Y{year}_V202601.csv`) and the CSV headers; set the release and release date in `config/sources.yaml`
  - Check India's reporter code 699 against the Comtrade reporter reference
  - In live Comtrade responses, confirm `classificationCode` matches the requested HS edition, the value and weight units, and the partner detail (named partners plus partner 0 World)
  - Check rejects by value (USD) as well as by count
  - Stay within the free key's 500 calls/day quota (up to 100,000 records per call)
  - Done 20 December 2026; results in design.md "First live run"

## Workflow follow-up

- Before this change is archived, review it against the PRD week-1 scope, then archive it with `openspec archive foundations-trade-data`.
- Next change: `exposure-metrics-databricks` (phase 2).
