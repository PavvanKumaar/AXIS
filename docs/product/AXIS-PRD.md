# AXIS v1 spec: stack and features

Dec 19, 2026 · @Pavvan Kumaar

AXIS (Analytical eXposure Intelligence System) v1 shows signed-in users which of India’s imports of edible oils, pharma ingredients and semiconductors are exposed to live global disruptions, runs entirely on free tiers, and ships a working demo in 6 weeks.

The trade baseline is one CEPII BACI release, V202601 (HS17, data to 2024). Shares, concentration and trends come only from that release and are rebuilt in full when it changes. Recent UN Comtrade months are shown in a separate view with their coverage, never mixed into shares.

## Stack

Every piece below has a free tier, so the running cost is ₹0.

| Layer | Choice | Free-tier note |
| --- | --- | --- |
| Scheduling and ingestion | GitHub Actions cron (Python fetchers) | Plenty for a few short runs a day; unlimited if the repo is public |
| Processing | Databricks Free Edition: PySpark, Delta tables, Databricks Jobs | Serverless only, 5 concurrent job tasks, restricted outbound internet, non-commercial |
| Trade data | CEPII BACI V202601 (annual, HS6, 2017–2024) as the baseline + UN Comtrade (monthly India imports, shown separately) | Comtrade free key: 500 calls a day |
| Event data | GDACS, USGS earthquakes, GDELT news | All free |
| LLM | Groq (main), Gemini (fallback), Ollama local model (baseline) | Groq: 30 requests a minute, 1,000 a day |
| App database and auth | Supabase (Postgres + Auth) | Pauses after 7 days idle |
| Backend API | FastAPI (Python) on Render | Free instance sleeps when idle, so the first request is slow |
| Front end | Next.js + React + TypeScript + Tailwind on Vercel | Hobby plan, non-commercial |
| Maps and charts | MapLibre GL + ECharts | Open source; free basemap tiles (e.g. OpenFreeMap) |
| Email digest | Resend | Free monthly email allowance |
| Local dev and tests | DuckDB + pytest, Docker optional | Runs on your Mac |
| Repo | Private GitHub repo, public before applying |  |

Left out on purpose: Power BI (Windows-only Desktop app), Airflow and Prefect (more services to run for no extra benefit here), ML forecasting (moved to v2).

## Architecture

*Diagram: AXIS: fetch outside Databricks, process inside it, serve from Supabase (SupplyRadar v1 architecture · sources to app)*

All calls to the internet, including the LLM, happen in GitHub Actions, because Databricks Free Edition blocks most outbound traffic. Databricks only transforms data. A second GitHub Actions step reads the gold tables through the Databricks SQL API and copies them into Supabase, so the app never queries Databricks directly.

## v1 features

Eight features make the week-6 demo, three more are polish for week 10, and chat comes after the core works.

| # | Feature | What the user gets | Done when | Ships by |
| --- | --- | --- | --- | --- |
| F1 | Sign-in | Email magic link or Google login | A new user can sign up, log out and back in | Demo (wk 6) |
| F2 | Watchlist | Pick commodities (HS6 codes in the 3 groups) and the source countries you buy from | Watchlist saves to the account and survives a reload; it filters what is displayed, never the shares themselves | Demo |
| F3 | Exposure dashboard | Per commodity: India’s import share by source country, continuous HHI next to its band, 5-year trend (2020–2024, tied to the BACI release) with both endpoint shares, world map, a separate “Recent months” Comtrade view with coverage % | Shares, HHI and trend match a hand check against BACI for 3 sample codes; edge cases (all-zero year, missing start year, new supplier) show a flag instead of a number | Demo |
| F4 | Live disruption feed | Deduplicated events with type, place, severity, confidence and source links, on the map; policy events (bans, tariffs) carry status changes with dates | Feed refreshes at least every 6 hours; updates link by native source ID (USGS matched on any value in its `ids` list), then across sources by type + 100 km + 72 h, so the same quake from 2 sources shows once; aftershocks with distinct IDs stay separate | Demo |
| F5 | Event-to-exposure match | “Potential exposure: this event touches countries supplying X% of India’s import spending on HS 151110” | Each match shows the rule id and version, matched countries and their shares, the threshold, the baseline year and the timestamps; each country counts once; the share excluded below the threshold is shown | Demo |
| F6 | Scenario simulator | A conditional estimate: choose country, commodity, cut %, duration and a replacement assumption; get optimistic, central and pessimistic gaps from T×s×c×m/12×(1−r) | Zero cut or full replacement gives zero; optimistic ≤ central ≤ pessimistic; assumptions (replacement rates, uniform months, unchanged prices) are on screen | Demo |
| F7 | Fallback countries | Alternative source countries ranked by BACI export value, with “already supplies India” share, approximate distance and a dated risk status | Risk status is a gate: a failed or stale feed shows “unknown” and never improves rank; each row says “historical exports, not confirmed spare capacity”; pharma and chip rows add “same HS6 ≠ qualified substitute” | Demo |
| F8 | Evidence panel | Every number links to its source, data year and release, as-of date and assumptions | No number on screen lacks a source and its timestamps; static caveats (routes and indirect links not modelled, broad pharma and chip HS6 lines, Taiwan reported as “Other Asia, nes”) are shown | Demo |
| F9 | Email digest | Daily or weekly email of new potential exposures on your watchlist | Digest sends only when there is a match | Polish (wk 10) |
| F10 | Historical replay | Retrospective reconstructions, built from data available today, using only what was published by each cutoff: Indonesia palm oil ban 2022, Red Sea 2023-24, Taiwan quake 2024 | Each page shows what AXIS would have flagged and what imports did next, with no lead-time claims; Indonesia records announced, narrowed, widened, effective and lifted dates; outcome windows are frozen before looking; Red Sea is shown as a coverage boundary (routes not modelled); Taiwan shows as one event | Polish |
| F11 | Extractor scorecard | Precision, recall and F1 of Groq vs keyword baseline vs local model on about 200 hand-labelled articles, including irrelevant ones, with syndicated copies grouped | Results table (plus duplicate-alert and wrong-merge counts) is in the app and the README | Polish |
| F12 | Chat with the data | Plain-English questions answered from the gold tables, with sources | Answers cite the tables and rows they used | After core |

## Data model

Databricks holds the full history in bronze (raw), silver (cleaned) and gold (app-ready) Delta tables; only the gold tables are copied to Supabase for the app.

| Table | Layer | Grain | Key columns |
| --- | --- | --- | --- |
| `raw_events_*`, `raw_trade_*` | Bronze | One file per fetch | Payload, source, fetched\_at |
| `dim_country` | Silver | Country | ISO3, name, region, lat/lon |
| `dim_commodity` | Silver | HS6 code | Code, description, group (oils, pharma, chips) |
| `fact_trade_version` | Silver | Exporter, importer, HS6, period, release | Value USD, quantity, source, published\_at, its own ingested\_at (append-only) |
| `fact_trade` | Silver | Exporter, importer, HS6, period | Current version view of `fact_trade_version` |
| `fact_trade_reported_total` | Silver | HS6, month | Comtrade World (partner 0) total, release date |
| `fact_event` | Silver | Deduplicated event | Type, geometry, countries, severity, confidence, first\_seen, last\_updated, status |
| `event_source` | Silver | Article or alert per event | URL, source, published\_at, extractor and version |
| `gold_exposure` | Gold | HS6, source country, year | share, share\_start, hhi, hhi\_band, is\_major\_source, share\_change\_pp, value\_cagr, years\_available, quantity\_coverage |
| `gold_event_match` | Gold | Event, HS6 | exposed\_share, excluded\_share, rule\_fired, data\_as\_of |
| `gold_alternatives` | Gold | HS6, candidate country | world\_export\_value\_usd, already\_supplies\_share, distance\_km, active\_risk\_status, rank |
| `app_user_watchlist` | Supabase only | User, HS6, country | Created\_at |

Every silver and gold row keeps `published_at` and `ingested_at`. Each version row keeps its own `ingested_at`, so a replay of a period AXIS observed picks the version it held at the cutoff and later revisions don’t leak. The 2022–24 cases predate AXIS, so they are retrospective and use published dates instead.

## Build plan

The working demo lands at the end of week 6; weeks 7 to 10 add replay, the scorecard, the digest and polish.

1. **Week 1, foundations:** monorepo (`pipeline/`, `api/`, `web/`), DuckDB local dev, BACI and Comtrade loaders, `dim_country`, `dim_commodity`, `fact_trade`, tests.
2. **Week 2, exposure:** import share, HHI and trends in `gold_exposure`; trade version history (`fact_trade_version`), ingest validation before landing, the Comtrade skip that re-fetches revised months, and the move to BACI V202601; Databricks workspace, Jobs and the GitHub Actions upload-and-trigger flow running on a schedule.
3. **Week 3, events:** GDACS and USGS fetchers, GDELT keyword pre-filter, Groq extractor returning strict JSON, deduplication into `fact_event`.
4. **Week 4, API and auth:** FastAPI endpoints for exposure, events, matches and watchlists; Supabase Auth; gold tables synced to Supabase.
5. **Week 5, front end:** Next.js app with watchlist setup, exposure dashboard, MapLibre map and event feed.
6. **Week 6, demo:** event-to-exposure matching, scenario simulator, fallback countries, evidence panel. Deploy to Vercel and Render. **Gate: a working public demo URL.**
7. **Week 7, extractor scorecard:** label about 200 articles; score Groq, keyword baseline and the local model.
8. **Week 8, replay:** published-date cutoffs and the three retrospective case pages, with outcome windows frozen first.
9. **Week 9, digest and hardening:** Resend email digest, retries, data-freshness badges, error states.
10. **Week 10, ship:** README, architecture diagram, 3-minute demo video, one-page memo per replay case, repo made public.

## Free-tier limits and risks

| Risk | Effect | Plan |
| --- | --- | --- |
| Databricks blocks most outbound internet | Fetchers can’t run inside Databricks | Fetch in GitHub Actions, upload raw files to a Databricks volume, then trigger the job |
| Databricks daily compute quota | Heavy jobs stop for the day | Do the big BACI load once; daily jobs touch only new data |
| Groq 1,000 requests a day | Not every GDELT article can go to the LLM | Keyword and source pre-filter first; batch several headlines per call; Gemini as fallback |
| Supabase pauses after 7 idle days | Demo breaks before an interview | Daily GitHub Actions ping, which also refreshes the data |
| Render free instance sleeps | First page load is slow | Show a warm-up loader; ping before demos |
| BACI lags the calendar (V202601 runs to 2024) | Structural data looks stale | Show the as-of year everywhere; show recent Comtrade months separately with coverage %, never as provisional shares |
| Revised trade data leaks into a replay | Replay shows numbers AXIS didn’t have yet | Append-only `fact_trade_version` with each version’s own `ingested_at` |
| Bad or empty downloads | A truncated file breaks every build | Validate each body (JSON parses, ZIP tests clean) before landing; fail the source clearly |
| Country share read as lost supply | Users overstate the impact | Label alerts “potential exposure” and scenarios “conditional estimate”; caveats on every figure |
| Route disruptions aren’t modelled | Shipping shocks go unflagged | Say so on screen; the Red Sea case is shown as a coverage boundary |
| Free tiers are non-commercial | Can’t charge users on this setup | Fine for v1; move to paid tiers if people want to pay |
| Data licences | Republishing news text may not be allowed | Store and show headlines and links only, never full article text |

## Out of scope for v1

- Company-level supplier mapping (purchase orders, bills of materials, customs data)
- Mitigation optimisation and calibrated probabilities
- Time-series forecasting and graph propagation models
- NASA FIRMS, weather, port and shipping data
- WhatsApp or Telegram alerts
- Power BI or Tableau reports
- Countries other than India as the importer
- Combined exposure across simultaneous events
- Production-region radius matching (no production-region dataset yet)
- Shipping-route modelling
- Monthly baselines in the simulator and calibrated replacement rates
