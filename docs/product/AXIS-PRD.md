# AXIS v1 spec: stack and features

Dec 19, 2026 · @Pavvan Kumaar

AXIS (Analytical eXposure Intelligence System) v1 shows signed-in users which of India’s imports of edible oils, pharma ingredients and semiconductors are exposed to live global disruptions, runs entirely on free tiers, and ships a working demo in 6 weeks.

## Stack

Every piece below has a free tier, so the running cost is ₹0.

| Layer | Choice | Free-tier note |
| --- | --- | --- |
| Scheduling and ingestion | GitHub Actions cron (Python fetchers) | Plenty for a few short runs a day; unlimited if the repo is public |
| Processing | Databricks Free Edition: PySpark, Delta tables, Databricks Jobs | Serverless only, 5 concurrent job tasks, restricted outbound internet, non-commercial |
| Trade data | CEPII BACI (annual, HS6) + UN Comtrade (monthly India imports) | Comtrade free key has a daily call quota |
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
| F2 | Watchlist | Pick commodities (HS6 codes in the 3 groups) and the source countries you buy from | Watchlist saves to the account and survives a reload | Demo |
| F3 | Exposure dashboard | Per commodity: India’s import share by source country, concentration (HHI), 5-year trend, world map | Numbers match a hand check against BACI for 3 sample codes | Demo |
| F4 | Live disruption feed | Deduplicated events with type, place, severity, confidence and source links, on the map | Feed refreshes at least every 6 hours; the same quake from 2 sources shows once | Demo |
| F5 | Event-to-exposure match | “This event touches a country supplying X% of your HS 1511 imports” | Each match shows the rule that fired and the data dates used | Demo |
| F6 | Scenario simulator | Choose country, commodity, cut % and duration; get optimistic, central and pessimistic shortfall | Ranges move sensibly with the inputs and show their assumptions | Demo |
| F7 | Fallback countries | Ranked alternative source countries with the reasons for each rank | Each row says “historical exports, not confirmed spare capacity” | Demo |
| F8 | Evidence panel | Every number links to its source, as-of date and assumptions | No number on screen lacks a source | Demo |
| F9 | Email digest | Daily or weekly email of new events touching your watchlist | Digest sends only when there is a match | Polish (wk 10) |
| F10 | Historical replay | Indonesia palm oil ban 2022, Red Sea 2023-24, Taiwan quake 2024, using only data available at the time | Each case page shows what AXIS would have flagged and what imports did next | Polish |
| F11 | Extractor scorecard | Precision and recall of Groq vs keyword baseline vs local model on about 200 hand-labelled articles | Results table is in the app and the README | Polish |
| F12 | Chat with the data | Plain-English questions answered from the gold tables, with sources | Answers cite the tables and rows they used | After core |

## Data model

Databricks holds the full history in bronze (raw), silver (cleaned) and gold (app-ready) Delta tables; only the gold tables are copied to Supabase for the app.

| Table | Layer | Grain | Key columns |
| --- | --- | --- | --- |
| `raw_events_*`, `raw_trade_*` | Bronze | One file per fetch | Payload, source, fetched\_at |
| `dim_country` | Silver | Country | ISO3, name, region, lat/lon |
| `dim_commodity` | Silver | HS6 code | Code, description, group (oils, pharma, chips) |
| `fact_trade` | Silver | Exporter, importer, HS6, period | Value USD, quantity, source, published\_at |
| `fact_event` | Silver | Deduplicated event | Type, geometry, countries, severity, confidence, first\_seen, last\_updated, status |
| `event_source` | Silver | Article or alert per event | URL, source, published\_at, extractor and version |
| `gold_exposure` | Gold | HS6, source country, year | India import share, HHI, trend |
| `gold_event_match` | Gold | Event, HS6 | Exposed share, rule fired, data as-of dates |
| `gold_alternatives` | Gold | HS6, candidate country | World export volume, distance, active risk, rank |
| `app_user_watchlist` | Supabase only | User, HS6, country | Created\_at |

Every silver and gold row keeps `published_at` and `ingested_at`, so the replay feature can ask “what did we know on 28 April 2022?” without leaking later data.

## Build plan

The working demo lands at the end of week 6; weeks 7 to 10 add replay, the scorecard, the digest and polish.

1. **Week 1, foundations:** monorepo (`pipeline/`, `api/`, `web/`), DuckDB local dev, BACI and Comtrade loaders, `dim_country`, `dim_commodity`, `fact_trade`, tests.
2. **Week 2, exposure:** import share, HHI and trends in `gold_exposure`; Databricks workspace, Jobs and the GitHub Actions upload-and-trigger flow running on a schedule.
3. **Week 3, events:** GDACS and USGS fetchers, GDELT keyword pre-filter, Groq extractor returning strict JSON, deduplication into `fact_event`.
4. **Week 4, API and auth:** FastAPI endpoints for exposure, events, matches and watchlists; Supabase Auth; gold tables synced to Supabase.
5. **Week 5, front end:** Next.js app with watchlist setup, exposure dashboard, MapLibre map and event feed.
6. **Week 6, demo:** event-to-exposure matching, scenario simulator, fallback countries, evidence panel. Deploy to Vercel and Render. **Gate: a working public demo URL.**
7. **Week 7, extractor scorecard:** label about 200 articles; score Groq, keyword baseline and the local model.
8. **Week 8, replay:** point-in-time queries and the three case pages.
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
| BACI is about 2 years behind | Structural data looks stale | Show the as-of year everywhere; use Comtrade monthly data for recent India imports |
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
