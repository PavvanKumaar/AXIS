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

1. **Fetch** GDACS events, USGS M4.5+ quakes and GDELT articles since the last successful run (watermark stored in a small `ingest_state` table in Supabase).
2. **Pre-filter GDELT** by keywords (export ban, strike, port, closure, tariff, shortage, conflict, plus commodity and country names) and by source domain. Target: under ~300 articles per run.
3. **Extract** with the LLM: batches of headlines + snippets sent to Groq with a strict JSON schema; responses validated by Pydantic. On rate limit or failure, retry with backoff, then fall back to Gemini. Each record stores `model`, `prompt_version`, `extracted_at`.
4. **Upload** raw JSON/CSV files to a Databricks Unity Catalog volume, partitioned by `source/date/run_id`.
5. **Trigger** the Databricks Job through the Jobs API and wait for completion.
6. **Sync** (`sync.yml`) reads changed gold rows via the Databricks SQL Statement API and upserts them into Supabase.

Trade data (BACI yearly, Comtrade monthly) is loaded by a separate, manually or monthly triggered workflow, since it changes rarely.

### 4.2 Processing (Databricks Job)

| Layer | Tables | What happens |
|---|---|---|
| Bronze | `bronze.events_raw`, `bronze.trade_raw` | Files loaded as-is with `source`, `fetched_at`, `run_id`. Append-only, never edited. |
| Silver | `dim_country`, `dim_commodity`, `fact_trade`, `fact_event`, `event_source` | Standard ISO3 and HS6 codes, typed columns, units normalised to USD and tonnes. Events deduplicated by type + location (within 100 km) + time window (72 h) using Delta `MERGE`. |
| Gold | `gold_exposure`, `gold_event_match`, `gold_alternatives`, `gold_freshness` | Import share and HHI per HS6 and source country; event-to-commodity matches with the rule that fired; ranked fallback countries; data freshness per source. |

Every silver and gold row keeps `published_at` (when the source published it) and `ingested_at` (when AXIS saw it). The replay feature filters on `ingested_at <= replay_date`, so historical cases never use future information.

### 4.3 Serving

- Supabase holds gold copies plus `app_user`, `watchlist_item`, `digest_preference`, `ingest_state`.
- Row-level security: users can read and write only their own watchlist and preferences; gold tables are read-only to the API's role.
- FastAPI uses an asyncpg connection pool and short-lived caching (in-memory, 5 min) for heavy read endpoints.

---

## 5. Core logic

| Metric | Definition |
|---|---|
| Import share | value of India's imports of HS6 *c* from country *s* ÷ India's total imports of *c*, per year |
| Concentration (HHI) | Σ (share of each source country)², from 0 (spread out) to 1 (single source) |
| Event match | Fires when an event's countries include a source with share ≥ 5% for a watched HS6, or the event lies within a defined radius of a known production region |
| Scenario shortfall | Lost supply = share × cut % × duration; offset by fallback capacity assumptions at three levels (optimistic, central, pessimistic) |
| Fallback ranking | Weighted score of world export volume, distance to India, active event risk and existing concentration; every row labelled "historical exports, not confirmed spare capacity" |

All thresholds and weights live in one config file and are shown in the evidence panel, so assumptions are visible to the user.

---

## 6. API design (FastAPI)

| Method and path | Purpose | Auth |
|---|---|---|
| `GET /health` | Liveness and data freshness | Public |
| `GET /commodities` | HS6 list with groups | Public |
| `GET /exposure/{hs6}` | Shares, HHI, 5-year trend | Public |
| `GET /events?since=&severity=&bbox=` | Live events, paginated | Public |
| `GET /matches` | Events touching the user's watchlist | User |
| `POST /scenarios` | Run a shortfall scenario | Public |
| `GET /alternatives/{hs6}` | Ranked fallback countries | Public |
| `GET/POST/DELETE /watchlist` | Manage watchlist items | User |
| `GET /replay/{case}` | Point-in-time view of a historical case | Public |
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

- Ingest steps are **idempotent**: each run has a `run_id`, and Delta `MERGE` plus upserts mean a re-run never duplicates rows.
- Retries with exponential backoff on every external call; one failed source doesn't stop the others.
- `gold_freshness` and `/health` power the freshness indicator in the UI (amber after 12 h, red after 24 h).
- GitHub Actions run history and Databricks job runs are the operational log; failures notify by GitHub email.
- `sync.yml` runs daily even with no new data, which also stops Supabase's free project from pausing.

---

## 10. Testing

| Level | What | Tool |
|---|---|---|
| Unit | Shares sum to 100%, HHI on hand-worked examples, scenario ranges ordered, ranking weights | pytest |
| Transform | Bronze → silver → gold on `data/samples/` | pytest + DuckDB (and dbt tests if adopted) |
| Point-in-time | Replay never returns rows with `ingested_at` after the replay date | pytest |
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
| Databricks Free Edition | Serverless only, daily compute quota, restricted outbound internet, non-commercial | Fetch outside; incremental jobs; one-time full BACI load |
| Groq | 30 requests/min, 1,000/day | Keyword pre-filter, batching, Gemini fallback |
| Supabase | Pauses after 7 idle days; limited storage on free plan | Daily sync job; store only gold tables for tracked commodities |
| Render | Sleeps when idle, slow first request | Warm-up ping before demos; loading state in UI |
| Vercel Hobby | Non-commercial | Move to paid plan if AXIS charges users |
| UN Comtrade | Daily call quota on free key | Monthly India-only pulls, cached in bronze |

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
| Processing | Databricks + Spark + Delta | Postgres-only, DuckDB-only | Handles full BACI history and growth; time travel for replay; strong data-engineering signal |
| Scheduling | GitHub Actions + Databricks Jobs | Databricks Jobs only, Prefect, Airflow | Databricks blocks outbound calls; Actions is free and needs no server |
| LLM | Groq main, Gemini fallback, Ollama baseline | Paid Claude/OpenAI | ₹0 budget; measured against baselines |
| Serving DB + auth | Supabase | Neon + Clerk, Databricks SQL | Postgres and auth in one free service; millisecond reads |
| API | FastAPI | Flask, Express, Spring Boot | Same language as pipeline, automatic validation and docs, async |
| Front end | Next.js + Tailwind + shadcn/ui | Vite React, Streamlit | Polished UI, persistent layouts, developer's strength |
| Map | MapLibre + deck.gl | Mapbox, Leaflet | GPU rendering, no licence fees |
| BI tool | None in v1 | Power BI, Tableau | Power BI Desktop is Windows-only; not essential |
| dbt | Optional, recommended | PySpark only | Makes SQL modelling and data tests visible |
