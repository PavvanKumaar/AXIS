# Proposal

## Why

AXIS can now say who India buys each watched commodity from, but not what is happening to those suppliers. The live disruption feed (F4) and event-to-exposure matching (F5, week 6) both need a clean, deduplicated table of events: natural hazards from GDACS and USGS, and trade-policy and logistics disruptions (export bans, tariffs, strikes, port closures) pulled out of GDELT news. The PRD build plan puts this in week 3, so the API (week 4) and the front end (week 5) have real events to serve.

## What Changes

- **Hazard fetchers** for GDACS (earthquakes, cyclones, floods, volcanoes, droughts, wildfires, at every alert level) and USGS (earthquakes of magnitude 4.5 and above). Both are asked for what changed since the last successful run, with an overlap so late updates are not missed: USGS by update time, GDACS by date range. GDACS search returns every event still running inside the range, so a new episode of a long event such as a cyclone or flood is fetched again. Bodies are validated and landed byte-for-byte in bronze, like the trade sources.
- **GDELT news fetcher with a keyword pre-filter**: a few GDELT DOC queries (disruption terms combined with commodity and country terms), then a local filter on the headline, the source domain and duplicates (the same URL, or syndicated copies of one headline). At most a configured number of articles per run go on to the extractor (default 300). Only headlines, URLs and metadata are kept, never article text.
- **Groq extractor returning strict JSON**: batches of headlines are sent to Groq with a JSON schema in strict mode, and every answer is checked again with Pydantic. Each article gets either "not relevant" or one event: type, countries (ISO3, where it originates), affected countries (the named targets), commodity groups, policy status and date where given, severity and the model's confidence. Every result keeps `model`, `prompt_version` and `extracted_at`, and is landed in bronze, so Databricks never calls the LLM. Rate limits and failures retry with backoff; articles still unextracted stay pending and are tried again next run.
- **Deduplication into `fact_event`**, rebuilt from bronze on every build, with three new silver tables:
  - `fact_event`: one row per real-world event, with type, point or country geometry, countries, affected countries, severity, confidence, `first_seen`, `last_updated` and status.
  - `event_source`: every alert or article behind an event, with URL, source, `published_at`, and for extracted rows the extractor model and prompt version.
  - `event_status`: dated status changes of policy events (announced, narrowed, widened, effective, lifted).
  
  Records are joined first by native ID (USGS on any value in its `ids` list, GDACS on event type + event id, with episodes as updates), then across sources by type, distance (100 km) and time (72 h). Aftershocks with their own IDs stay separate. Policy events are joined by country, commodity group, event type and effective week.
- **`config/events.yaml`** holds every event setting: GDELT queries and keywords, the domain block list, the per-run article cap, batch size, Groq model, the dedup distance and time window, and the severity mapping for each source.
- **Databricks**: a second job, `axis-event-build`, runs the shared event SQL through `spark.sql` into `axis.silver`. It has no schedule of its own and makes no outbound calls. The DuckDB/Spark parity test covers the event tables too.
- **Scheduled event workflow** (`.github/workflows/event-ingest.yml`): every 6 hours, plus manual dispatch. It fetches, filters, extracts, uploads only new files and the manifest, and runs `axis-event-build`. It shares one concurrency group with `trade-ingest`, so the two never write the volume's manifest at the same time.
- **New secret** `GROQ_API_KEY`, kept in `.env` locally and in GitHub repository secrets.

Gemini as a second LLM, the Ollama baseline and the extractor scorecard are not in this change. Gemini fallback waits for week 9 (retries and hardening), and the scorecard is week 7. Until then a Groq outage only delays news events: hazards still flow, and pending articles are retried.

## Capabilities

### New Capabilities
- `event-ingestion`: fetching GDACS, USGS and GDELT incrementally into bronze, with validation, watermarks and the GDELT keyword and domain pre-filter.
- `event-extraction`: turning pre-filtered headlines into validated, versioned event records with Groq strict JSON output, including batching, rate limits and pending retries.
- `event-facts`: the silver event tables (`fact_event`, `event_source`, `event_status`) and the deduplication rules that build them.
- `scheduled-event-ingest`: the 6-hourly GitHub Actions run that fetches, extracts, uploads and triggers the event job.

### Modified Capabilities
- `databricks-processing`: adds the `axis-event-build` job that builds the event tables on Delta from the volume. The existing trade job requirements are unchanged.

## Impact

- **Code**: new `pipeline/ingest/gdacs.py`, `usgs.py` and `gdelt.py`; a new `pipeline/extract/` package (`llm_client.py`, `schemas.py`, `prompts/`); a new `pipeline/events/` package for the pure-Python dedup; new event SQL in `pipeline/transforms/sql/`; event staging in `staging.py`; new `ingest`, `build` and `sync` options in `cli.py`; a target option in `sync/databricks_upload.py` so it can run the event job.
- **Config**: new `config/events.yaml`; a new `config/event_countries.csv` (ISO3, name and aliases for every country, taken from the BACI country list), so the extractor can check codes without the trade tables, and place names like "Hualien City, Taiwan" or "Alaska" resolve to ISO3. `config/countries.csv` is unchanged.
- **Samples**: offline GDACS, USGS and GDELT bodies and canned Groq answers under `data/samples/events/`, so tests and `--sample` builds run without a network.
- **Databricks**: a second job in `databricks.yml`; the catalog and volume are unchanged.
- **GitHub**: a new workflow and the `GROQ_API_KEY` secret. The trade workflow joins the shared concurrency group.
- **Free tiers**: Groq is limited to 30 requests a minute and 1,000 a day. With a cap of 300 articles a run and 10 headlines a call, 4 runs a day use about 120 calls. GDELT has an undocumented rate limit, so calls back off. Each Databricks event build touches only small tables.
- **Docs**: `architecture.md` says events use Delta `MERGE` and keep their watermark in Supabase. This change keeps the project's rebuild-from-bronze pattern and keeps the watermark in the volume's manifest (see design), so `architecture.md` is updated to match.
