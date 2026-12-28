# Proposal

## Why

Phase 1 gives AXIS a tested table of India's imports, but no exposure numbers yet and nothing running on a schedule. The exposure dashboard (F3), event matching and the demo all depend on three figures per commodity: who India buys from (import share), how concentrated that is (HHI), and how it has moved over five years. The PRD build plan puts these in `gold_exposure` in week 2, computed in Databricks and fed by a scheduled GitHub Actions upload-and-trigger flow.

Phase 1 also left three gaps that matter once the pipeline runs on a schedule. Silver keeps only the newest value per key but stamps it with the first time AXIS saw the key, so an as-of query can return a revision that did not exist yet at the cutoff. An empty or truncated download is landed as if it were good, after which every build fails. And the Comtrade skip looks at the period alone, so a revised month or a newly watched code is never fetched. This change fixes all three before anything is scheduled.

## What Changes

- **Exposure metrics in plain Python** (`pipeline/metrics/`): import share by source country, HHI per commodity and year, a 5-year trend (share change in percentage points, both endpoint shares, and value CAGR), a "major source" flag at a configurable share threshold, and weight coverage. They have no Spark or DuckDB dependency, so the API (phase 4) and the tests use the same functions.
- **`config/metrics.yaml`** holds every threshold (HHI bands, major-source share, trend window, minimum weight coverage), so the evidence panel can later show its assumptions. The values are AXIS's scanning defaults, not calibrated cut-offs.
- **`gold_exposure` table** built by shared SQL from `fact_trade`, one row per HS6, source country and year. It holds share, HHI, HHI band, trend, weight coverage and point-in-time columns, and is checked against the Python metrics, a hand check for three sample codes, and a set of synthetic edge-case fixtures (equal shares across 10, 5 and 4 suppliers, HHI exactly 0.15, shares just below and at 0.05, a missing middle year, a new supplier and an all-zero denominator), so every HHI band is exercised.
- **Version history in silver** (fixes the as-of bug): a new append-only `fact_trade_version` table keeps one row per published version of each key, with that version's own `ingested_at`. `fact_trade` becomes the current view (latest version per key). `fact_trade_as_of` picks, per key, the latest version received and published by the cutoff, so it returns the value AXIS actually knew then. Within one release, the newest landed copy is authoritative: a key it drops is dropped from the current view.
- **Ingest hardening**: every body is validated before it is marked landed (JSON parses, has data and no error field; a ZIP has non-zero size and passes `testzip`). The Comtrade skip key becomes (period, hash of the requested HS code set, `lastReleased`), so a revised month or a changed code list is re-fetched. BACI skips a release already landed. The returned `classificationCode` must match the requested HS edition. Rejects are de-duplicated by (source, record, reason), and the reject report shows value in USD as well as count.
- **`fact_trade_reported_total`**: Comtrade World (partner 0) rows are kept in their own small table instead of only being rejected, so the later "Recent months" view can show coverage (named partners ÷ World).
- **BACI V202601**: the configured release moves to V202601 (HS17, 2017–2024), so the five-year window is 2020–2024. Phase 1 task 5.3 switches `config/sources.yaml`; this change checks it and renames the sample fixtures to `_V202601`, matching the year files they already hold.
- **Databricks spike**: before building on them, a short task checks that Asset Bundles, Unity Catalog volumes, the Files API and job triggers work on Free Edition, since its limitations page does not document them.
- **Databricks processing**: a Databricks Free Edition job defined as a Databricks Asset Bundle in the repo. It reads landed files from a Unity Catalog volume, runs the same silver and gold SQL through `spark.sql`, and writes Delta tables under `axis.silver` and `axis.gold`.
- **DuckDB/Spark parity test**: the sample pipeline runs on both engines and must give identical silver and gold tables. It runs in CI on local PySpark, not against the workspace.
- **Scheduled trade workflow** (`.github/workflows/trade-ingest.yml`): monthly plus manual dispatch. It fetches BACI and Comtrade in Actions, uploads only new raw files and the manifest to the volume, then triggers the job and waits for it. Already-landed BACI releases and unchanged Comtrade months are skipped, using the manifest kept in the volume.

## Features

A "feature" here is a value AXIS calculates from the silver tables and stores in a gold table. Columns copied straight from the trade facts (codes, value, quantity, release, point-in-time dates) are not counted.

### Built in this change (Phase 2): 7 core features in `gold_exposure`, plus 2 supporting columns

Grain: one row per HS6, source country and year. Calculated from the annual rows of one BACI release only; Comtrade months do not feed shares in v1. Shares use every valid BACI exporter to India before any watchlist filter, rounding or "Other" grouping.

| # | Feature | Definition |
| --- | --- | --- |
| 1 | `share` | India's import value from this country ÷ India's total import value for the HS6 and year (all valid BACI rows). No row when the total is zero |
| 2 | `hhi` | Σ share² per HS6 and year, on a 0–1 scale; always within [1/n, 1] for n suppliers |
| 3 | `hhi_band` | `low` < 0.15 ≤ `moderate` < 0.25 ≤ `high`. These are AXIS's scanning defaults (the old 2010 US merger cut-offs, now superseded); the OECD uses 0.20 as illustrative and warns against universal cut-offs. Not calibrated. Set in `config/metrics.yaml`, and the UI always shows the continuous HHI beside the band |
| 4 | `is_major_source` | share ≥ 0.05 (configurable) |
| 5 | `share_change_pp` | (share in year y − share in year y−4) × 100, over a 5-year window; null if the start year has no row |
| 6 | `value_cagr` | (value_y ÷ value_{y−4})^(1/4) − 1; null if the start year has no row or its value is 0 |
| 7 | `years_available` | How many distinct years in [y−4, y] have a row for this country |

Supporting columns, also new in this change:

| Column | Definition | Why it is not counted separately |
| --- | --- | --- |
| `share_start` | The share in year y−4 (null if that year has no row) | It is the start point of feature 5, stored so the UI shows both endpoints next to the change |
| `quantity_coverage` | Share of the HS6-year's import value whose rows report a weight | It qualifies the tonnage column rather than describing exposure. Tonnes are suppressed or flagged below 0.9 |

Counting them, this change adds 9 gold columns. The count below keeps to the 7 core features so it lines up with the PRD data model.

### Defined now, built in Phase 6: 7 features

The definitions are decided. Each is built and specified in detail in the change for its phase.

| # | Feature | Gold table | Definition |
| --- | --- | --- | --- |
| 8 | `exposed_share` | `gold_event_match` | Sum of the shares of the distinct affected countries that are major sources, from the latest complete BACI year. The share of affected countries below the threshold is shown as one figure (`excluded_share`). Unknown coverage stays unknown |
| 9 | `rule_fired` | `gold_event_match` | The rule id and version, matched countries, each one's share, the threshold and the baseline year. v1 has only the country-share rule; a production-radius rule waits for a production-region dataset |
| 10 | `data_as_of` | `gold_event_match` | The trade year and release, the event's first-seen and last-updated times, and `computed_at` |
| 11 | `world_export_value_usd` | `gold_alternatives` | The candidate's exports of the HS6 for the latest complete BACI year, India-bound and other destinations counted once. Tonnes are shown only for oils, where weight coverage is ≥ 0.9 |
| 12 | `distance_km` | `gold_alternatives` | Great-circle distance between country centroids, labelled approximate. A secondary column; missing stays unknown, never 0 |
| 13 | `active_risk_status` | `gold_alternatives` | A dated status: confirmed restriction, other active hazard, no matching event with healthy feeds, or unknown coverage. It gates candidates rather than weighting them; a stale feed shows unknown and never improves rank |
| 14 | `rank` | `gold_alternatives` | Blocked candidates set aside, the rest sorted by `world_export_value_usd`. Candidates exclude India and the disrupted origins. `already_supplies_share` (the candidate's current share) is shown beside it, and every row says "Historical exports, not confirmed spare capacity" |

Phase 3 (events) fixes the event fields the LLM extracts and the severity scale in `fact_event`. Those are silver columns, not gold features, but features 8, 9 and 13 depend on them, so Phase 3 must land before Phase 6 builds them.

### Final count

**14 gold features in v1**: 7 in `gold_exposure` (this change) and 7 across `gold_event_match` and `gold_alternatives` (Phase 6), plus the supporting columns `share_start` and `quantity_coverage` in this change and `excluded_share` and `already_supplies_share` in Phase 6. The scenario simulator (F6) computes its optimistic, central and pessimistic conditional estimates on request from these features rather than storing new ones: gross at risk = T × s × c × m/12 (baseline annual value T, share s, cut c, duration m months), gap = gross × (1 − r), with replacement r = 0.75/0.5/0.25 by default.

Not in this change: the scenario simulator (F6) and fallback ranking with `gold_alternatives` (F7), both week 6; event feeds and `ingest.yml` (phase 3); the Supabase sync (phase 4); the "Recent months" Comtrade view (phase 5, reading `fact_trade_reported_total`).

## Capabilities

### New Capabilities

- `exposure-metrics`: the definitions of import share, HHI, HHI band, major-source flag, 5-year trend and weight coverage, and the `gold_exposure` table that holds them per HS6, source country and year.
- `databricks-processing`: running the silver and gold transforms as a scheduled Databricks job on Delta tables, with results identical to the local DuckDB run.
- `scheduled-trade-ingest`: the GitHub Actions flow that fetches trade data, uploads new raw files to the Databricks volume and triggers processing, without re-downloading what has already landed and unchanged.

### Modified Capabilities

- `trade-facts`: adds version history (`fact_trade_version`, with `fact_trade` as the current view), changes the as-of query to return the value known at the cutoff, adds `fact_trade_reported_total`, makes the newest copy of a release authoritative, and de-duplicates rejects.
- `trade-data-ingestion`: validates every body before it is marked landed, checks the returned HS classification, and changes the Comtrade skip key to (period, code-set hash, `lastReleased`).

`reference-data` keeps its requirements. These capabilities are defined in the Phase 1 change `foundations-trade-data`, which must be archived before this change, so the deltas apply to its published specs.

## Impact

- **New code**: `pipeline/metrics/exposure.py`, `pipeline/transforms/sql/gold_exposure.sql`, a Spark runner beside the DuckDB runner, `databricks.yml` plus a job entry point, `.github/workflows/trade-ingest.yml`, tests, and a parity job in `ci.yml`.
- **Changed Phase 1 code**: `merge_trade.sql` becomes an append to `fact_trade_version` plus a current view; `fact_trade_as_of`, the rejects SQL, the Comtrade and BACI fetchers and the bronze landing step change. The sample fixtures and `SAMPLE_RELEASE` are renamed to V202601 (`config/sources.yaml` is switched by Phase 1 task 5.3).
- **New dependencies**: `pyspark` (dev and test only, needs Java 17 in CI). Upload and trigger call the Files and Jobs REST APIs through the existing httpx client (design §10), so no Databricks SDK is added. The Databricks CLI deploys the bundle.
- **External services**: a Databricks Free Edition workspace, which the user creates, with the catalog `axis`, a volume for raw files, and a personal access token. GitHub secrets `DATABRICKS_HOST`, `DATABRICKS_TOKEN` and `COMTRADE_API_KEY`. Free Edition quota is fair-use: going over it stops compute for the day.
- **Phase 1 dependency**: `foundations-trade-data` must be archived first (its task 5.3, the first live run, confirms the formats and the release). Task 5.3 should land before the scheduled workflow is switched on.
- **Later phases**: phase 4 syncs `gold_exposure` to Supabase and serves it. Phase 5 builds the "Recent months" view on `fact_trade_reported_total`. Phase 6 builds scenario and fallback on the same metrics module.
