# AXIS Architecture (architecture.md)

AXIS (Analytical eXposure Intelligence System) tells Indian importers which of their commodities are exposed to live global disruptions, how badly, and where else they could source from. This document describes how the system is built for v1 and why.

**Constraints that shape everything:** ₹0 running cost (free tiers only), one developer, a working demo in 6 weeks, and a design that can grow to more commodities and countries without a rewrite.

---

## 1. System overview

```
                ┌───────────────────────────────────────────────┐
  SOURCES       │ GDACS · USGS · GDELT (live)   BACI · Comtrade │
                └───────────────────────┬───────────────────────┘
                                        │ HTTPS
                ┌───────────────────────▼───────────────────────┐
  INGEST        │ GitHub Actions (cron, every 6 h)              │
                │  fetch → keyword pre-filter → LLM extract     │
                │  (Groq → Gemini fallback) → upload raw files  │
                └───────────────────────┬───────────────────────┘
                                        │ Databricks Files API + Jobs API
                ┌───────────────────────▼───────────────────────┐
  PROCESS       │ Databricks Free Edition: one Databricks Job   │
                │  Bronze (raw) → Silver (clean) → Gold (ready) │
                │  PySpark on Delta tables (+ dbt, optional)    │
                └───────────────────────┬───────────────────────┘
                                        │ Databricks SQL API (pulled by GitHub Actions)
                ┌───────────────────────▼───────────────────────┐
  SERVE         │ Supabase: Postgres (gold copies, user data)   │
                │           Auth (magic link, Google)           │
                └───────────────────────┬───────────────────────┘
                                        │ SQL (asyncpg)
                ┌───────────────────────▼───────────────────────┐
  API           │ FastAPI on Render                             │
                │  exposure · events · matches · scenarios ·    │
                │  alternatives · watchlists · digest           │
                └──────────────┬─────────────────────┬──────────┘
                               │ JSON over HTTPS     │ Resend API
                ┌──────────────▼──────────┐   ┌──────▼──────────┐
  PRESENT       │ Next.js on Vercel       │   │ Email digest    │
                │ MapLibre + deck.gl,     │   │ (daily/weekly)  │
                │ ECharts, shadcn/ui      │   └─────────────────┘
                └─────────────────────────┘
```

**Key rule:** every call to the outside internet (feeds, LLMs, Supabase sync) runs in GitHub Actions, because Databricks Free Edition restricts outbound traffic. Databricks only transforms data. The app never queries Databricks directly.

---

## 2. Components

| Component | Technology | Responsibility | Does not do |
|---|---|---|---|
| Ingestion | Python 3.12 in GitHub Actions | Fetch feeds, pre-filter, call LLM, upload raw files, trigger job, sync gold to Supabase | Heavy joins or aggregation |
| Processing | Databricks Free Edition, PySpark, Delta Lake | Clean, standardise, deduplicate, compute exposure and rankings | Call external APIs |
| Serving DB | Supabase Postgres | Fast reads for the app, user accounts, watchlists | Store raw history |
| Auth | Supabase Auth | Sign-up, magic links, Google login, JWT issuing | Authorisation logic (FastAPI + row-level security do that) |
| API | FastAPI on Render | Validate requests, check JWT, query Postgres, run scenario and ranking maths | Long batch jobs |
| Front end | Next.js 15 (App Router), TypeScript, Tailwind, shadcn/ui on Vercel | All UI; see design.md | Business logic beyond display |
| Email | Resend | Send digests | Decide what to send (the API does) |
| Local dev | DuckDB, pytest, Docker Compose (optional) | Run pipeline logic and tests on a sample on a Mac | — |

---

## 3. Repository layout (monorepo)

```
axis/
├── .github/workflows/
│   ├── ingest.yml          # every 6 h: fetch → extract → upload → trigger job
│   ├── sync.yml            # after job: gold tables → Supabase
│   ├── digest.yml          # daily 08:00 IST: call API digest endpoint
│   └── ci.yml              # on push/PR: lint, type-check, tests
├── pipeline/
│   ├── ingest/             # gdacs.py, usgs.py, gdelt.py, baci.py, comtrade.py
│   ├── extract/            # llm_client.py, prompts/, schemas.py (Pydantic)
│   ├── transforms/         # bronze_to_silver.py, silver_to_gold.py (PySpark)
│   ├── metrics/            # exposure.py, hhi.py, scenario.py, alternatives.py (pure Python, shared with API)
│   ├── dbt/                # optional: dbt models + tests for silver/gold
│   ├── sync/               # databricks_to_supabase.py
│   └── tests/
├── api/
│   ├── app/
│   │   ├── main.py
│   │   ├── routers/        # exposure.py, events.py, matches.py, scenarios.py, alternatives.py, watchlists.py, digest.py
│   │   ├── models/         # Pydantic request/response schemas
│   │   ├── db.py           # asyncpg pool
│   │   └── auth.py         # Supabase JWT verification
│   └── tests/
├── web/
│   ├── app/                # (shell)/layout.tsx keeps nav + map mounted
│   ├── components/         # map/, charts/, tables/, panels/, ui/ (shadcn)
│   ├── lib/                # api client (generated types), query keys
│   └── styles/
├── data/samples/           # small fixtures for tests and local dev
├── docs/                   # design.md, architecture.md, PRD, case memos
└── README.md
```

`pipeline/metrics/` is plain Python with no Spark dependency, so the same exposure, HHI and scenario functions are used in Databricks, in the API and in tests.

---

## 4. Data flow in detail

### 4.1 Ingestion (`ingest.yml`, every 6 hours)

1. **Fetch** GDACS events, USGS M4.5+ quakes and GDELT articles since the last successful run (watermark stored in a small `ingest_state` table in Supabase). Records are keyed by the source's native ID, so an update links to the event it revises:
   - USGS: match on any value in the comma-separated `ids` list and keep the newest `updated`. The preferred `id` can change, so it is not used alone. Aftershocks have their own IDs and stay separate events.
   - GDACS: `eventtype` + `eventid`, with each `episodeid` treated as an update to that event.
   - GDELT DOC: at most 250 records per call and an unpublished rate limit, so calls back off and retry.
2. **Pre-filter GDELT** by keywords (export ban, strike, port, closure, tariff, shortage, conflict, plus commodity and country names) and by source domain. Target: under ~300 articles per run.
3. **Extract** with the LLM: batches of headlines + snippets sent to Groq with a strict JSON schema; responses validated by Pydantic. On rate limit or failure, retry with backoff, then fall back to Gemini. Each record stores `model`, `prompt_version`, `extracted_at`.
4. **Upload** raw JSON/CSV files to a Databricks Unity Catalog volume, partitioned by `source/date/run_id`.
5. **Trigger** the Databricks Job through the Jobs API and wait for completion.
6. **Sync** (`sync.yml`) reads changed gold rows via the Databricks SQL Statement API and upserts them into Supabase.

Trade data (BACI yearly, Comtrade monthly) is loaded by a separate, manually or monthly triggered workflow, since it changes rarely. That workflow:

- **Validates every body before landing it.** JSON must parse, contain data and carry no error field. A ZIP must have a non-zero size and pass `testzip`. On failure the file is not marked as landed and the source fails with a clear error, so the next run retries it.
- **Skips Comtrade months only when nothing changed.** The skip key is (period, hash of the requested HS code set, `lastReleased`). The availability call is cheap, so it always runs. A month is re-fetched when `lastReleased` is newer than the landed release or the code set changed. The returned `classificationCode` must match the requested HS edition.
- **Skips BACI when the release is already landed**, instead of downloading it on every run.
- **Runs on BACI release V202601** (HS17, 2017–2024), so the five-year window is 2020–2024. The whole window is rebuilt from that one release when the release changes.

### 4.2 Processing (Databricks Job)

| Layer | Tables | What happens |
|---|---|---|
| Bronze | `bronze.events_raw`, `bronze.trade_raw` | Files loaded as-is with `source`, `fetched_at`, `run_id`. Append-only, never edited. |
| Silver | `dim_country`, `dim_commodity`, `fact_trade_version`, `fact_trade`, `fact_trade_reported_total`, `fact_event`, `event_source` | Standard ISO3 and HS6 codes, typed columns, units normalised to USD and tonnes. `fact_trade_version` is append-only: one row per (source, exporter, importer, hs6, period, release/`published_at`), each with its own `ingested_at`. `fact_trade` is the current view (latest version per key; within one release the newest landed copy wins, so dropped keys do not carry over). `fact_trade_reported_total` keeps Comtrade World (partner 0) totals for coverage checks. Events are deduplicated by native ID first, then across sources by type + location (within 100 km) + time window (72 h) using Delta `MERGE`. Policy events (bans, tariffs) deduplicate by (country, commodity group, event type, effective week) and carry status changes (announced / narrowed / widened / effective / lifted) with dates. Every event links to all its sources. |
| Gold | `gold_exposure`, `gold_event_match`, `gold_alternatives`, `gold_freshness` | `gold_exposure`: `share`, `share_start`, `hhi`, `hhi_band`, `is_major_source`, `share_change_pp`, `value_cagr`, `years_available`, `quantity_coverage` per HS6, year and source country. `gold_event_match`: `exposed_share`, `excluded_share`, `rule_fired`, `data_as_of`. `gold_alternatives`: `world_export_value_usd`, `already_supplies_share`, `distance_km`, `active_risk_status`, `rank`. `gold_freshness`: data freshness per source. |

Every silver and gold row keeps `published_at` (when the source published it) and `ingested_at` (when AXIS received it). Gold takes both from the versions it actually used, not from the first version seen. An as-of query picks, per key, the latest version in `fact_trade_version` with `ingested_at <= cutoff` (and `published_at <= cutoff`). This works for periods AXIS itself observed after launch. Delta time travel is not relied on: VACUUM limits it, some gold writes overwrite, and DuckDB has none.

The 2022–24 replay cases predate AXIS, so `ingested_at` cutoffs cannot apply to them. They are **retrospective** reconstructions: events filtered by report date before the cutoff, and trade limited to the latest BACI year that would have been released by then (approximated by release year). They are labelled "retrospective, built from data available today" and make no claims about warning lead time.

### 4.3 Serving

- Supabase holds gold copies plus `app_user`, `watchlist_item`, `digest_preference`, `ingest_state`.
- Row-level security: users can read and write only their own watchlist and preferences; gold tables are read-only to the API's role.
- FastAPI uses an asyncpg connection pool and short-lived caching (in-memory, 5 min) for heavy read endpoints.

---

## 5. Core logic

| Metric | Definition |
|---|---|
| Import share (`share`) | Value of India's imports of HS6 *c* from country *s* ÷ India's total imports of *c*, per year, from annual BACI rows of one release. The denominator uses all valid BACI exporters to India, before any watchlist filter, rounding or "Other" grouping; the watchlist only picks which rows to show. If every valid value for an HS6-year is zero, no shares are emitted and the row is flagged. A share means "share of India's import spending from that country", not "X% of imports stopped". |
| Concentration (`hhi`, `hhi_band`) | Σ share², computed once per HS6-year, between 1/n and 1. Bands at 0.15 and 0.25 and the 5% major-source cut-off (`is_major_source`) are AXIS's scanning defaults (the 0.15/0.25 bands are the old 2010 US merger cut-offs, now superseded); the OECD uses 0.20 as illustrative. Not calibrated. The UI always shows the continuous HHI next to the band. |
| Trend | Exact endpoints y−4 and y. `share_change_pp` = share(y) − share(y−4), shown with both endpoint shares (`share_start`). `value_cagr` is null when the start year is missing or its value is 0. `years_available` counts distinct years in [y−4, y]. `quantity_coverage` = share of value whose rows have a weight; tonnage is suppressed or flagged below 0.9. |
| Event match (potential exposure) | Country-share rule only: fires when an event's countries include a major source for a watched HS6. `exposed_share` = sum of shares of the distinct affected countries that are major sources, from the latest complete BACI year; `excluded_share` is the affected share below the threshold, shown as one figure. Unknown coverage stays unknown. `rule_fired` holds rule id and version, matched countries, each share, threshold and baseline year. The production-radius rule is removed until a production-region dataset exists. |
| Scenario (conditional estimate) | Inputs: affected country share *s*, baseline annual value *T* (USD) for the HS6, cut *c* (0–1), duration *m* months (1–12), replacement *r* (0–1). Gross at risk = *T* × *s* × *c* × *m*/12. Gap = gross × (1 − *r*). Share of normal in-window imports = *s* × *c* × (1 − *r*). Three cases from replacement defaults: optimistic *r* = 0.75, central 0.5, pessimistic 0.25 (editable, no probabilities). Assumes uniform monthly imports and unchanged prices, shown on screen. USD first; tonnes only with adequate `quantity_coverage`. A missing input never defaults to 0. |
| Fallback ranking | Excludes India and the disrupted origin(s). Gate on `active_risk_status` (confirmed restriction / other active hazard / no matching event with healthy feeds / unknown coverage): blocked candidates are set aside. Eligible ones are sorted by `world_export_value_usd` (BACI India-bound + other-destination exports, latest complete year, counted once). `distance_km` (approximate, centroid to centroid; missing stays unknown, never 0), `already_supplies_share` and status are shown as columns. No existing-concentration factor. If weights are ever used, they live in config and their components are shown. Every row says "Historical exports, not confirmed spare capacity." |

Comtrade monthly data feeds a separate **Recent months** view, never the shares: India's monthly import value per watched HS6 from named partners, the World total from `fact_trade_reported_total`, coverage % (named partners ÷ World) and release date.

All thresholds and weights live in one config file and are shown in the evidence panel, so assumptions are visible to the user.

---

## 6. API design (FastAPI)

| Method and path | Purpose | Auth |
|---|---|---|
| `GET /health` | Liveness and data freshness | Public |
| `GET /commodities` | HS6 list with groups | Public |
| `GET /exposure/{hs6}` | Shares, HHI, 5-year trend, plus the Comtrade recent months strip with coverage % | Public |
| `GET /events?since=&severity=&bbox=` | Live events, paginated | Public |
| `GET /matches` | Events touching the user's watchlist | User |
| `POST /scenarios` | Run a shortfall scenario | Public |
| `GET /alternatives/{hs6}` | Ranked fallback countries | Public |
| `GET/POST/DELETE /watchlist` | Manage watchlist items | User |
| `GET /replay/{case}` | Retrospective view of a historical case, built from data published by the cutoff | Public |
| `POST /internal/digest` | Build and send digests via Resend | Service token |

- OpenAPI schema generated by FastAPI; TypeScript types for the front end generated from it (`openapi-typescript`), so API changes break the build, not the UI.
- Errors follow one shape: `{ "error": { "code", "message", "details" } }`.

---

## 7. Front end architecture

- **App Router** with a persistent `(shell)/layout.tsx` holding the nav rail, top bar and map, so the map is never re-created on navigation.
- **Server components** for static content; client components for the map, charts, tables and simulator.
- **TanStack Query** for all API data: caching, background refresh every 5 minutes for events, prefetch on hover.
- **Map:** MapLibre GL for the basemap and layers, deck.gl `ArcLayer` for trade flows, loaded with `next/dynamic` (`ssr: false`).
- **State:** URL search params hold the selected commodity, country and event, so every view is shareable; small UI state in React context; no global store needed in v1.
- **Auth:** Supabase JS client in the browser; the access token is sent as a `Bearer` header to FastAPI.
- Visual rules, motion and navigation behaviour: see `design.md`.

---

## 8. Security and privacy

- Secrets (Groq, Gemini, Databricks token, Supabase service key, Resend key) live only in GitHub Actions secrets and Render/Vercel environment variables. Nothing secret in the front end except the Supabase anon key.
- FastAPI verifies Supabase JWTs on user endpoints; Postgres row-level security as a second line of defence.
- Only headlines, URLs and extracted fields from news are stored and shown, never full article text.
- Free-tier Gemini may use prompts for training outside the EU/UK, so only public news is ever sent to it; user data never goes to an LLM.
- CORS restricted to the Vercel domain; basic rate limiting on public endpoints.

---

## 9. Reliability and observability

- Ingest steps are **idempotent**: each run has a `run_id`. Events use Delta `MERGE` and Supabase uses upserts, so a re-run never duplicates rows. Trade tables are rebuilt from the shared SQL and written whole (no `MERGE INTO`, which DuckDB lacks); `fact_trade_version` is keyed by version, so re-landing the same release adds nothing and a revision adds one row without overwriting the original.
- Every body is validated before it is marked as landed (see §4.1). An empty or truncated file fails its source loudly and is retried on the next run, instead of breaking every later build.
- Rejects are de-duplicated by (source, record, reason), so landing a file twice does not double them. The reject report shows value (USD) as well as count.
- Retries with exponential backoff on every external call; one failed source doesn't stop the others.
- A failed or stale feed makes the related status "unknown". It never makes a country look safer or rank higher.
- `gold_freshness` and `/health` power the freshness indicator in the UI (amber after 12 h, red after 24 h).
- GitHub Actions run history and Databricks job runs are the operational log; failures notify by GitHub email.
- `sync.yml` runs daily even with no new data, which also stops Supabase's free project from pausing.

---

## 10. Testing

| Level | What | Tool |
|---|---|---|
| Unit | Shares sum to 100%, HHI on hand-worked examples | pytest |
| Metric edge cases | Synthetic inputs: equal shares across 10, 5 and 4 suppliers (HHI 0.10, 0.20, 0.25), HHI exactly 0.15, shares just below and at 0.05, a missing middle year, a new supplier, an all-zero denominator, HHI always within [1/n, 1] | pytest |
| Scenario properties | Zero cut or r = 1 gives zero gap; gap rises with cut and duration; optimistic ≤ central ≤ pessimistic; a missing input never becomes 0 | pytest (property tests) |
| Transform | Bronze → silver → gold on `data/samples/` | pytest + DuckDB (and dbt tests if adopted) |
| Point-in-time | Revision replay: a value landed in Feb and revised in Apr returns the original value for a 15 Feb cutoff and the revision for a cutoff after April. Replay never returns rows with `ingested_at` after the cutoff | pytest |
| Ingest robustness | Comtrade re-fetches a month when `lastReleased` is newer or the code set changed, and skips it otherwise; an empty body or bad ZIP is not marked landed and fails the source | pytest |
| LLM extraction | Precision and recall on ~200 hand-labelled articles vs keyword baseline and local Ollama model | evaluation script, results in README |
| API | Endpoint contracts and auth | pytest + httpx |
| Front end | Type checks, component tests for tables and panels, one end-to-end happy path | tsc, Vitest, Playwright |

CI (`ci.yml`) runs lint, type checks and unit tests on every push.

---

## 11. Environments and deployment

| Environment | Pipeline | DB | API | Web |
|---|---|---|---|---|
| Local | DuckDB on samples | Supabase local (CLI) or a dev project | `uvicorn --reload` | `next dev` |
| Production | Databricks Free Edition | Supabase free project | Render free web service | Vercel Hobby |

Deploys are automatic from `main`: Render and Vercel build on push; Vercel creates a preview URL for every pull request.

---

## 12. Free-tier limits to design around

| Service | Limit | Mitigation |
|---|---|---|
| Databricks Free Edition | Serverless only, fair-use daily compute quota (an overrun shuts compute down for the rest of the day), restricted outbound internet, non-commercial. Asset Bundles, volumes and the Statement Execution API are likely to work but are not documented on the limitations page | Fetch outside; incremental jobs; one BACI load per release; an early Phase 2 spike confirms bundles, volumes and the Statement Execution API before anything is built on them |
| Groq | 30 requests/min, 1,000/day | Keyword pre-filter, batching, Gemini fallback |
| Supabase | Pauses after 7 idle days; limited storage on free plan | Daily sync job; store only gold tables for tracked commodities |
| Render | Sleeps when idle, slow first request | Warm-up ping before demos; loading state in UI |
| Vercel Hobby | Non-commercial | Move to paid plan if AXIS charges users |
| UN Comtrade | Free key: 500 calls/day, up to 100,000 records per call | Monthly India-only pulls, cached in bronze; skip months whose `lastReleased` and code set are unchanged |

---

## 13. How it scales later

- **More commodities and countries:** add HS codes to `dim_commodity` and importers to config; Spark jobs already process the full BACI matrix.
- **Company-level exposure:** a `company_bom` / `purchase_order` upload path into silver, matched to HS6 and supplier countries.
- **Higher volume:** move Databricks and Supabase to paid tiers, replace GitHub Actions scheduling with Databricks Workflows or Airflow, and add a queue for LLM extraction.
- **Chat with the data (after core):** a text-to-SQL or retrieval layer in FastAPI over the gold tables, answering only with cited rows.

---

## 14. Decisions log

| Decision | Chosen | Alternatives considered | Why |
|---|---|---|---|
| Processing | Databricks + Spark + Delta | Postgres-only, DuckDB-only | Handles full BACI history and growth; strong data-engineering signal |
| Scheduling | GitHub Actions + Databricks Jobs | Databricks Jobs only, Prefect, Airflow | Databricks blocks outbound calls; Actions is free and needs no server |
| LLM | Groq main, Gemini fallback, Ollama baseline | Paid Claude/OpenAI | ₹0 budget; measured against baselines |
| Serving DB + auth | Supabase | Neon + Clerk, Databricks SQL | Postgres and auth in one free service; millisecond reads |
| API | FastAPI | Flask, Express, Spring Boot | Same language as pipeline, automatic validation and docs, async |
| Front end | Next.js + Tailwind + shadcn/ui | Vite React, Streamlit | Polished UI, persistent layouts, developer's strength |
| Map | MapLibre + deck.gl | Mapbox, Leaflet | GPU rendering, no licence fees |
| BI tool | None in v1 | Power BI, Tableau | Power BI Desktop is Windows-only; not essential |
| dbt | Optional, recommended | PySpark only | Makes SQL modelling and data tests visible |
| Trade history for as-of | Append-only `fact_trade_version` with per-version `ingested_at` | Delta time travel | VACUUM limits time travel, some writes overwrite, and DuckDB has none; a version table keeps every revision and works the same locally and on Databricks |
| Trade baseline | One BACI release (V202601) for shares, HHI and trend; Comtrade months in a separate Recent months view | Mixing recent Comtrade months into BACI shares | Different releases and coverage would make shares inconsistent; one release is rebuilt in full and stays comparable across years |
| Fallback ranking | Gate on dated risk status, then sort by export value | Weighted risk score | No data to calibrate weights; a gate keeps blocked or unknown candidates out of the top and stays explainable |
