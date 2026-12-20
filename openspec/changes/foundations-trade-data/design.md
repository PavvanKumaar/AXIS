# Design

## Context

The repo holds only docs (PRD, architecture.md, design.md). architecture.md fixes the stack: Python 3.12 fetchers that will run in GitHub Actions, PySpark on Delta in Databricks Free Edition for processing, and DuckDB with pytest for local development. This phase builds the local half. The code must later run inside a Databricks job (phase 2) without a rewrite, and it has to work with no network and no keys so CI stays free and deterministic. See proposal.md for scope.

## Goals / Non-Goals

**Goals:**
- One command builds bronze → silver (`dim_country`, `dim_commodity`, `fact_trade`) from samples, offline, in under 30 seconds.
- Transform logic is written so phase 2 can run the same rules in PySpark and get identical output.
- Live BACI and Comtrade fetchers exist and are tested against recorded responses. Running them for real is a manual command in this phase.

**Non-Goals:**
- No Databricks workspace, Delta tables or scheduled Actions (phase 2).
- No metrics (share, HHI, trend) and no gold tables (phase 2).
- No Supabase. The Comtrade watermark is derived from the raw-file manifest, not from an `ingest_state` table (that table comes with phase 4).

## Decisions

### 1. Layout and tooling
`pipeline/` is a uv-managed Python 3.12 package (`axis_pipeline`) with the sub-packages from architecture.md §3: `ingest/`, `transforms/`, `metrics/` (empty for now), `sync/` (empty) and `tests/`. Linting uses ruff and testing uses pytest. `api/` and `web/` each get only a README stating which phase fills them, so the monorepo shape is fixed now without empty framework boilerplate.
*Alternative considered:* scaffolding FastAPI and Next.js now. Rejected because it produces untested code that phases 4 and 5 would redo.

### 2. Local lake mirrors the Databricks layout
Raw files go to `data/lake/bronze/source=<s>/date=<YYYY-MM-DD>/run_id=<id>/` with a `_manifest.jsonl` (source, release, url/query, fetched_at UTC, run_id, sha256). Silver tables are Parquet under `data/lake/silver/<table>/`, queried through DuckDB. `data/lake/` is gitignored. In phase 2 the same paths map onto a Unity Catalog volume and Delta tables.
*Alternative considered:* a single DuckDB file. Rejected because Parquet maps 1:1 onto Delta and keeps the bronze/silver split visible.

### 3. Transforms written as SQL that runs on both engines
The silver rules (code mapping, unit conversion, rejects, upsert by natural key) are written as SQL kept to the subset DuckDB and Spark SQL share (no engine-specific functions), run by a thin Python runner. Phase 2 executes the same `.sql` files with `spark.sql`. pytest then checks the rules themselves, not one engine.
*Alternatives considered:* PySpark DataFrame code, which needs a JVM in CI and is slow for tests; and pandas, which would need a second implementation in phase 2.

### 4. HS revision: HS2017 (BACI `HS17`)
The PRD needs a 5-year trend (2020–2024). BACI HS22 only starts in 2022, while HS17 covers 2017 onward. All AXIS codes are HS2017 HS6. India reports to Comtrade in HS2022 from 2022 on, so a small concordance file (`config/hs22_to_hs17.csv`) covering only the watched codes maps Comtrade rows back. Watched codes were picked to be unchanged between HS17 and HS22 wherever possible.
*Alternative considered:* HS22 everywhere. Rejected because the trend would get only 2–3 years.

### 5. Seed watched list (`config/commodities.yaml`)
Twelve codes, four per group. This is a starting default the user can edit, since adding codes is configuration only:

| Group | HS6 (HS2017) | Product |
| --- | --- | --- |
| oils | 151110 | Crude palm oil |
| oils | 151190 | Refined palm oil and fractions |
| oils | 150710 | Crude soybean oil |
| oils | 151211 | Crude sunflower-seed oil |
| pharma | 294110 | Penicillins and derivatives |
| pharma | 294190 | Other antibiotics |
| pharma | 292429 | Other cyclic amides (incl. paracetamol) |
| pharma | 291639 | Other aromatic monocarboxylic acids (incl. ibuprofen) |
| chips | 854231 | Processors and controllers (ICs) |
| chips | 854232 | Memories (ICs) |
| chips | 854239 | Other integrated circuits |
| chips | 854129 | Transistors, other than photosensitive (≥1 W) |

The Figma mockups also use HS 310420 (potash) and 854140, which fall outside these groups, so the demo data must use codes from this list.

### 6. Country codes
`dim_country` is built from the BACI release's `country_codes` file (numeric code → ISO3, name). Region and lat/lon come from a small checked-in `config/countries.csv` (Natural Earth admin-0 centroids). Comtrade's numeric reporter and partner codes use the same UN M49-based scheme (India = 699, to be checked against the Comtrade reporter reference in task 5.3), so one mapping serves both sources. Aggregates such as "World" and "Areas, nes" go to rejects with reason `aggregate_partner` instead of turning into fake countries.

### 7. Point-in-time columns
`published_at` comes from BACI's release month (config map `release → date`, e.g. `V202601 → 2026-01-15`) and from Comtrade's data-availability endpoint (`lastReleased` per reporter and period). `ingested_at` is the manifest `fetched_at` of the first run that landed the row. Re-runs keep the earliest `ingested_at`.

This is not point-in-time correct for revised rows: the merge keeps the newest version's values but stamps them with the first-seen `ingested_at`, so an as-of query before a revision returns the revised value. Phase 2 (`exposure-metrics-databricks`) replaces this with an append-only `fact_trade_version` table, where each version keeps its own `ingested_at`, and a `fact_trade` current view. See Known limitations.

### 8. Idempotency
Each run gets a `run_id` (UTC timestamp plus short hash). Silver loads upsert on the natural key `(source, exporter, importer, hs6, period)`. A row whose values change in a newer release is updated with the new release id and `published_at`, and keeps its original `ingested_at`, so the earlier value is lost from silver. Full history lives only in bronze. Delta time travel is not the answer (VACUUM limits it, phase 2 writes in overwrite mode, and DuckDB has none); phase 2 adds version-level history in silver as `fact_trade_version`.

### 9. Tests and fixtures
`data/samples/` holds a hand-cut BACI extract (about 200 rows: India imports of the 12 codes for 2020–2024 plus some world exports for 151110), the matching country and product files, two recorded Comtrade JSON responses, and a README with the hand-worked palm oil 2023 total. HTTP is mocked with `respx` against those recordings. CI runs `ruff check`, `pytest` and the sample pipeline on Python 3.12.

## Risks / Trade-offs

- [BACI full archive is about 2 GB] → the live fetcher streams the zip, keeps the original in the local lake (gitignored), and filters to India imports and watched-code world exports in one pass. Only the samples go into git.
- [Comtrade free quota and HS22 codes] → only India as reporter, only the 12 codes, only missing periods, and the concordance file. A missing key fails loudly (see spec).
- [The shared SQL subset could drift between DuckDB and Spark] → keep to ANSI functions. Phase 2 adds a parity test that runs the same SQL on both engines against the samples.
- [Hand-cut samples might not match real BACI formats] → fixture headers are copied from the real release files, and the first live run is checked against them (task 5.3).
- [Lat/lon centroids are approximate] → used only for map placement and distance ranking, which is labelled as approximate in the evidence panel later.

## Known limitations (fixed in exposure-metrics-databricks)

These were found after the build. Facts from the samples are correct; the defects affect revisions, re-runs and live data.

- As-of returns later revisions: the merge stamps the newest version with MIN(`ingested_at`), so an early cutoff sees a later value.
- The Comtrade skip is keyed on period only, so a month with a newer `lastReleased` or a newly watched code is never re-fetched.
- Bodies are not validated before landing: an empty or truncated file is marked landed and breaks every later build.
- The BACI fetcher re-downloads the full release on every run.
- Rejects are duplicated once per landed copy of the same file (facts are unaffected).
- Within one release, a key dropped from a newer landed copy carries over from the older copy.
- Comtrade World (partner 0) totals survive only as text in rejects, with no table for reconciliation (phase 2 adds `fact_trade_reported_total`).
- Null quantities are summed silently: nothing flags weight coverage (phase 2 adds `quantity_coverage`).

## First live run (task 5.3, 20 December 2026)

One live ingest and build into `data/lake/live`, with no format-mismatch rejects.

- **BACI**: release V202601 (`BACI_HS17_V202601.zip`, 795 MB, Readme release date 2026-01-22), year files 2017–2024, headers `t,i,j,k,v,q`, country and product file headers identical to the fixtures, units thousand USD and tonnes. HS codes come already zero-padded. `config/sources.yaml` now names V202601.
- **Comtrade**: 10 months landed (2025-11 to 2026-08); 2026-09 and 2026-10 had no release yet and were skipped as designed. Every row has reporter 699 (India), `classificationCode` `H6` (HS2022, as requested through the identity map), partner2 0, customs `C00` and transport mode 0, and all 12 watched codes came back. Live rows carry flags the fixtures lack (`isReported`, `isNetWgtEstimated`, `isQtyEstimated`, `isAggregate`); 727 of 2,597 rows have an estimated net weight.
- **Silver**: 237 countries, 12 commodities, 6,095 `fact_trade` rows (BACI 3,619 for 2017–2024, $212.0bn; Comtrade 2,476, $51.84bn) and 268,644 `fact_export_supply` rows, built in about 6 s.
- **Rejects (122)**: the 120 Comtrade World totals (expected, kept in phase 2's `fact_trade_reported_total`), BACI aggregate 697 "Europe EFTA, nes", and one Comtrade row from partner 581 (US Minor Outlying Islands, not in the BACI country list) worth $240.
- **Weights**: 412 of 3,619 BACI rows and 1,162 of 2,476 Comtrade rows have no quantity. That supports phase 2's `quantity_coverage`.
- **Quota**: 22 Comtrade calls, far below the free 500-a-day limit.

## Open Questions

- BACI code 490 ("Other Asia, nes", ISO3 `S19` in the live file) is Taiwan in practice. The live build keeps it as `S19` with no centroid, holding $20.71bn of India imports across 117 rows, mostly chips. The samples used `TWN`, and `config/countries.csv` has a `TWN` row that the live data never joins. Decide before any Taiwan alert or map (phase 5/6): map 490 → `TWN` in config, or keep `S19` and label it "Other Asia, nes (Taiwan)".
