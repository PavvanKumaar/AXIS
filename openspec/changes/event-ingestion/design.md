# Design

## Context

Phases 1 and 2 set the patterns this change follows:
- Fetchers run in GitHub Actions (Databricks Free Edition blocks outbound calls) and land bodies byte-for-byte in bronze under `source=/date=/run_id=`, with a `_manifest.jsonl`.
- Bodies are validated before landing.
- `axis-pipeline sync` downloads the volume's manifest into a fresh lake, ingests, uploads new files with the manifest last, and runs a job.
- Silver and gold are rebuilt whole from bronze by shared SQL on DuckDB (local, tests) and Spark (Databricks). Python staging (`transforms/staging.py`) turns bronze files into Arrow tables first, on both engines. A parity test compares them.
- All HTTP is httpx, mocked with respx in tests, with networking blocked.

`architecture.md` describes events with a Supabase watermark and Delta `MERGE`. Supabase arrives in week 4, and `MERGE` would break the rebuild-from-bronze and DuckDB parity rules. Decisions 2 and 6 replace both; `architecture.md` is updated to match.

See proposal.md for the why and the specs for the required behaviour.

## Goals / Non-Goals

**Goals:**
- Hazards and news events in silver every 6 hours, deduplicated by the PRD rules, rebuildable from bronze at any time.
- Stay inside Groq's free tier with room to spare, and degrade to "pending" rather than failing when it refuses.
- Keep every LLM decision traceable: model, prompt version, time, and the article it came from.

**Non-Goals:**
- Gemini fallback and the Ollama baseline (week 9 and week 7). The LLM client is written so a second provider slots in, but none is built.
- Event-to-exposure matching (`gold_event_match`), the API and the feed UI (weeks 4–6).
- Event geometry beyond a point or a country list (no polygons, no production regions).
- Fetching article pages or storing article text.
- Calibrating the model's confidence.

## Decisions

### 1. Package layout
- `pipeline/ingest/gdacs.py`, `usgs.py`, `gdelt.py`: the fetchers, beside `baci.py` and `comtrade.py`. They use `ingest/http.py` (`with_retry`, `check`) and `BronzeWriter.land(validate=...)`.
- `pipeline/ingest/prefilter.py`: the GDELT keyword, domain and duplicate filter. It is pure Python and tested without HTTP.
- `pipeline/extract/`:
  - `schemas.py`: the Pydantic models. The JSON schema sent to Groq is generated from them, so the two can never drift.
  - `prompts/events_v1.md`: the prompt. Its version is the file name, so editing a prompt means adding `events_v2.md` and changing `config/events.yaml`.
  - `llm_client.py`: Groq over httpx.
  - `run.py`: batching, pending and landing.
- `pipeline/events/`: the pure-Python dedup (`dedup.py`), the country resolver (`countries.py`) and the severity mapping (`severity.py`). They have no DuckDB or Spark dependency, like `metrics/`.
- `config/events.yaml`: every event setting. `config/event_countries.csv` is the country reference for events.

Settings are read through `config.py`, with validated dataclasses like the existing configs.

### 2. Fetch windows from the manifest, not Supabase
The manifest already records `source` and `fetched_at` for every landed file, and `sync` already downloads it. So the window for USGS and GDELT is the newest `fetched_at` of a landed file for that source, minus `overlap_hours` (default 6). With no entry, the window falls back to `first_lookback_days` (default 7). A failed fetch lands nothing, so the window does not move.

GDACS uses the same window. Its `geteventlist/SEARCH` returns every event whose `fromdate`–`todate` range overlaps the requested range, and a running event's `todate` moves forward with each episode. So a cyclone that began two weeks ago and gets a new episode today is in today's window (checked against the live API in task 1.3, see `docs/events-sources.md`). Its first run looks back `gdacs.first_lookback_days` (default 30) rather than 7, to pick up long events already running. All three alert levels are asked for, because GDACS returns only orange and red by default.

An earlier draft asked for the last 30 days on every run. The live API showed that this is about 1,200 events, 13 pages and 1.7 MB a run, so it was dropped. The build keeps the newest episode per event either way.

Alternative considered: a watermark table in Supabase. Rejected for now because it would make week 3 depend on week 4, and it would be a second source of truth beside the manifest.

### 3. Source requests
- **USGS** `fdsnws/event/1/query?format=geojson&minmagnitude=4.5&updatedafter=<window start>&orderby=time`. One call is enough: the FDSN limit is 20,000 events, and a 6-hour window holds a few dozen.
- **GDACS** `gdacsapi/api/events/geteventlist/SEARCH` with `eventlist=EQ;TC;FL;VO;DR;WF`, `alertlevel=green;orange;red`, and `fromdate` and `todate`. The parameters come from GDACS's API quickstart. Page size and pagination are checked against the live API in task 1.3 before the fetcher is finished, and recorded in `docs/events-sources.md`.
- **GDELT** DOC 2.0 `api/v2/doc/doc?mode=artlist&format=json&maxrecords=250&sort=datedesc&startdatetime=&enddatetime=`, one call per configured query.
  - Four queries, one per commodity group (`oils`, `pharma`, `chips`) plus `shipping`, each pairing disruption terms with commodity or freight terms and limited to English sources (`sourcelang:english`), because the pre-filter's keywords are English and other languages were dropped anyway. GDELT rejects long queries with "Your query was too short or too long.": a 362-character query merging all three groups was rejected, and queries up to 160 characters were accepted, so each query stays at or under 160 characters.
  - Calls are spaced by `gdelt.min_interval_seconds` (default 60), and a 429 is retried after `gdelt.retry_backoff_seconds` (default 60, doubling over 4 tries). GDELT documents one request every 5 seconds, but in the live check (task 1.4) this IP got about one answer every few minutes once it was rate limited, with plain-text 429s and no `Retry-After`. An earlier draft had five queries 5 seconds apart; most runs would have ended with a query failed. At the rate seen, four queries take about 20–50 minutes a run.
  - Each query keeps its own window in the manifest (`query_name`), so a query that fails catches up from its own last landed file while the others move on.
  - A body that is not JSON (GDELT returns plain-text errors) fails validation. `{}` means no results and is valid.
  - Each landed body is one file per query, and its manifest entry carries the query name and whether it returned 250 records (truncated).

GDELT DOC artlist returns the URL, title, domain, language, source country and seen date, and no snippet. So the extractor works from headlines alone. `architecture.md` mentions "headlines + snippets"; this is corrected there.

### 4. Pre-filter
The filter runs on all GDELT records landed in the pending window (§5), not only this run's, so the result is deterministic. The steps:
1. Lower-case and strip the headline.
2. Require a disruption keyword and a commodity, commodity-group or country keyword. Matching is by whole word or phrase. The country names come from `event_countries.csv`, and the commodity terms from `events.yaml` plus the labels in `commodities.yaml`.
3. Drop domains on `gdelt.blocked_domains`.
4. Dedupe by normalised URL (scheme, `www.`, query string and fragment removed). Then dedupe by normalised headline (punctuation and whitespace collapsed), keeping the earliest seen. This groups syndicated copies.
5. Give each article an id: the first 16 hex characters of the SHA-256 of the normalised URL.
6. Record the matched keywords. The week-7 scorecard uses them as the keyword baseline.

### 5. Extraction and the pending queue
- **Pending** means the article passed the filter, its seen date is within `extract.max_age_hours` (default 72) of the run time, and no extraction row exists for it under the current `prompt_version`. Pending articles are ordered oldest first, then new ones newest first, and capped at `extract.max_articles_per_run` (default 300).
- **What sync downloads.** The pending set needs the recent GDELT and extraction files, not just the manifest. So `sync --target events` also downloads the GDELT and extract files whose manifest `fetched_at` falls inside the pending window. That is a few MB.
- **Requests.** Each request is OpenAI-compatible: `POST https://api.groq.com/openai/v1/chat/completions` with `response_format: {type: json_schema, json_schema: {name, strict: true, schema}}`.
  - The default model is `openai/gpt-oss-120b`. On Groq, strict mode is documented only for the GPT-OSS models.
  - The model, the requests-per-minute cap (default 25, under the free tier's 30) and the daily cap are in `events.yaml`. The task that adds the client checks the free-tier limits for the chosen model on Groq's rate-limits page and writes them into the config comments.
- **The answer** is `{"results": [{"article_id", "relevant", "event_type", "countries", "affected_countries", "commodity_groups", "status", "status_date", "severity", "confidence", "reason"}]}`. Strict mode needs every field present, so the optional fields are nullable rather than omitted. `countries` is where the disruption originates (the country imposing a measure, or where a strike or closure happens), and it is the dedup key (§6). `affected_countries` is the targets the headline names ("US tariff on Chinese chips": `USA`, affected `CHN`); empty means every buyer. Keeping them apart stops a two-country tariff from splitting into two events, and lets week-4 matching ask whether India, or a supplier India depends on, is hit.
- **Validation.** Pydantic validates the answer again. Unknown country codes are dropped and flagged. A result for an id that was not in the batch is discarded. A missing id stays pending.
- **Errors.**
  - A 429 is retried after `retry-after` (or with backoff) up to `extract.max_tries`.
  - A daily-limit 429 (the error body says tokens or requests per day) stops extraction for the run, leaving the rest pending.
  - A 5xx or a timeout is retried, then the batch stays pending.
- **Landing.** Results land as one JSONL file per run under `source=extract`. Each line holds the article fields (id, URL, headline, domain, seen date), the result, `model`, `prompt_version`, `extracted_at` and `run_id`. The key is read from `GROQ_API_KEY` only.

Alternative considered: one article per call. Rejected, because 300 calls a run would use the daily quota in 3 runs. Batches of 10 make about 30 calls a run.

### 6. Deduplication in Python staging, SQL for the final tables
Clustering is transitive and order-dependent:
- USGS records join through any shared value in `ids`.
- A GDACS record picks the nearest USGS match.
- A policy event stays open until it is lifted.

That cannot be written as one SELECT that runs the same on DuckDB and Spark, which have no recursive CTEs in common. So `events/dedup.py` does it in Python during staging, which already runs in Python on both engines. It outputs two Arrow tables:
- `event_member`: one row per source record, with its `event_id`, resolved countries, severity and raw fields.
- `event_status_change`.

The shared SQL files (`event_fact.sql`, `event_source.sql`, `event_status.sql`) then type the columns, pick each event's fields from its newest member, aggregate counts, and write the tables. Because both engines read the same staged tables, the parity test checks the SQL's typing and aggregation, not the clustering. The clustering is covered by unit tests on `dedup.py`.

The steps, in a fixed order so a rebuild gives the same ids:
1. **Load** every landed GDACS, USGS and extraction record from the manifest, sorted by `fetched_at`, then source key.
2. **Native ids.** A union-find over USGS `ids` values gives one group per quake. GDACS groups by `eventtype` + `eventid`. Each group takes its fields from its newest record: USGS by `updated`, GDACS by `episodeid`, then `datemodified`.
3. **Cross-source hazards.** For each GDACS group of type EQ, take the USGS groups within `dedup.distance_km` (great-circle, default 100) and `dedup.window_hours` (default 72) that are not already merged with another GDACS group. Join the closest by a combined score (distance ÷ limit + time gap ÷ limit). This is the "at most one native event per source" rule. Other GDACS types have no USGS counterpart.
4. **Policy news** (export ban, import restriction, tariff). Results are split into one record per (country, commodity group), and processed in status-date order per (type, country, group):
   - announced or effective, with no open event: open a new event;
   - any status while an event is open and within `dedup.policy_window_days` (default 180): join it;
   - lifted: close the event.
   
   Results without a status date use the article's seen date. Only `countries` splits records; `affected_countries` is carried along and unioned per event.
5. **Other news** (strike, port closure, conflict, shortage). Results are split the same way. A result joins the open event of the same (type, country, group) whose `last_updated` is within `dedup.window_hours`, otherwise it opens a new one. A missing commodity group becomes `any`.
6. **Event ids** come from the first member (§step 1 order): `usgs:<id>`, `gdacs:<type>:<eventid>`, or `news:<type>:<iso3>:<group>:<first article id>`. A later member cannot be earlier in that order, because a rebuild only adds files with later `fetched_at`. So ids are stable.

Alternative considered: Delta `MERGE` into `fact_event`. Rejected because DuckDB cannot run it and the parity rule would break, a rerun after a dedup-rule fix would need a backfill, and rebuilding is cheap at this volume (§Risks).

### 7. Countries and severity
- **The country reference.** `config/event_countries.csv` has `iso3,name,aliases`, with aliases separated by `;`.
  - It is generated once from the BACI V202601 `country_codes` file. Aggregates and "nes" rows are dropped; TWN is kept as Taiwan, as in `countries.csv`.
  - Aliases are added by hand for common short names ("US", "UK", "South Korea", "Ivory Coast"), for US states and territories (so "Alaska" and "CA" map to `USA`), and for a few GDACS spellings.
  - A small script under `scripts/` regenerates it from a BACI zip, so the source is traceable.
  - The extractor validates codes against it, because the extractor runs in Actions where `dim_country` is not available.
- **USGS place text.** The country is the text after the last comma, matched to a name or alias. With no comma, the whole place is tried. If nothing matches, `country_unresolved` is set and the countries are left empty. GDACS countries come from its `iso3` field, or its `affectedcountries` list when present.
- **Severity** comes from `events.yaml`:
  - GDACS: green is low, orange is medium, red is high.
  - USGS: the PAGER `alert` when not null (green low, yellow medium, orange and red high). Otherwise magnitude bands: below 6.0 low, 6.0–6.9 medium, 7.0 and above high.
  - News: the extractor's value.
  
  A merged event takes the highest. The raw values are kept per source. These are AXIS scanning defaults, documented as such in the config, like `metrics.yaml`.
- **Confidence**: 1.0 for GDACS and USGS records. For news, the model's value, with the highest across sources taken for the event. The UI must label it the model's own estimate.
- **`ended_at`**: GDACS `todate`; for USGS, the quake time; for news, the lifted date where there is one, otherwise null. `status` is the latest policy status for policy events and null otherwise. "Active" is left to the API, which knows the request time; the build stays time-independent.

### 8. CLI and sync
- `axis-pipeline ingest --source` gains `gdacs`, `usgs`, `gdelt` and the group `events`. `all` stays as every source, for local runs.
- A new `axis-pipeline extract` runs the extractor on the lake's pending articles.
- `axis-pipeline build` builds the event tables whenever event files exist, and writes empty tables otherwise. It accepts `--source events` to ingest, extract and build only events.
- `axis-pipeline sync` gains `--target trade|events` (default `trade`, so the trade workflow is unchanged).
  - The target sets the sources ingested, whether extraction runs, the files downloaded (§5), the job name, the secrets checked, and the pre-job gate. The BACI gate applies to trade only.
  - `SyncResult` gains a `pending` count for the report. Only the `JOB_NAME` constants and `has_baci` gate move behind the target.
- `axis-pipeline-spark build` gains `--tables trade|events` (default `trade`). The trade job is unchanged.

### 9. Databricks job
`databricks.yml` adds `axis_event_build` (`axis-event-build`).
- It uses the same wheel and environment as the trade job, a single serverless task running `axis-pipeline-spark build --tables events --lake /Volumes/axis/bronze/raw --catalog axis`, and `max_concurrent_runs: 1`.
- It writes `axis.silver.fact_event`, `axis.silver.event_source` and `axis.silver.event_status`.
- No catalog, schema or volume changes are needed.

### 10. event-ingest workflow
`.github/workflows/event-ingest.yml`:
- **Triggers.** It runs on `cron: "17 */6 * * *"` (off the hour, because GitHub delays top-of-hour crons) and on `workflow_dispatch`.
- **Settings.** `permissions: contents: read`, `shell: bash` and a timeout of 30 minutes.
- **Steps.** It checks out the repo, sets up uv and Python 3.12, and runs `uv run axis-pipeline sync --target events --lake "$RUNNER_TEMP/lake"` with the three secrets in `env`.
- **Concurrency.** Both workflows use `concurrency: {group: axis-volume, cancel-in-progress: false}`. The trade workflow's group changes from `trade-ingest` to `axis-volume`, and `test_lint.py` checks both.

GitHub keeps only one pending run per group. So if a trade run waits behind an event run and another event run queues, the older pending run is replaced. That is acceptable: the next event run is 6 hours away, and the trade run can be dispatched by hand. This is recorded in the README. A home-machine `axis-pipeline sync` for BACI is outside the group; the README says to run it when no workflow is running.

### 11. Samples
`data/samples/events/` holds:
- a GDACS body: a red cyclone with 3 episodes across two files, an orange earthquake and a green flood;
- USGS bodies: a mainshock, an aftershock, a quake whose preferred id changes between two files, an open-ocean quake, and a quake matching the GDACS one;
- GDELT bodies for two queries, including a syndicated duplicate, an off-topic headline and a blocked domain;
- `groq_answers.jsonl`: canned results keyed by article id.

The sample transport answers Groq requests by reading the article ids in the request and returning their canned results. Sample mode needs no key: it sets a dummy key inside the transport and never reads the environment. The samples are chosen so every dedup and status rule in the specs has a case.

## Risks / Trade-offs

- **Whole rebuild grows with bronze.** About 30 small files a day, a few thousand rows a month. → It is fine for v1. If a build passes 2 minutes, the build compacts older event files into one Parquet a month (a later change), or limits news to a rolling year.
- **GDELT's undocumented rate limit and query rules.** → The calls are spaced, back off, and run few queries. A query that hits 250 records is reported, so it can be narrowed. The live check in task 1.4 tunes the queries before the schedule is turned on.
- **Headlines alone can mislead the extractor** ("Indonesia mulls palm oil ban"). → The prompt maps "considering/mulls" to not relevant, or `announced` with low confidence. The model's confidence is stored. The feed shows the headline and link, and F11 measures precision in week 7.
- **Groq models and limits change.** → The model and caps are in config. Strict mode is used only where it is documented, and Pydantic validation runs regardless. Results keep the model name, so a switch shows in the data.
- **LLM self-reported confidence is not calibrated.** → It is labelled as the model's estimate, and no threshold in this change depends on it.
- **Country names in headlines are ambiguous** ("Georgia", "Guinea"). → Whole-word matching. The extractor decides the final countries. Known collisions are listed in the config, so "Georgia" alone does not pass the pre-filter without a disruption and commodity term.
- **One event per country splits two-country conflicts.** → This is deliberate: F5 counts each country once. The feed can group by the shared article later.
- **Cross-source merge only for earthquakes.** USGS covers only quakes. GDACS floods, cyclones and volcanoes stand alone. News never merges with hazards, because the extractor marks hazards not relevant.
- **The shared concurrency group can drop a pending run** (§10). → The cadence makes this rare and harmless. It is documented.
- **Public repo and secrets.** → The key goes in `env` only. Requests are logged without headers. A test asserts that the key never appears in landed files or reports.

## Migration Plan

1. Merge this change. Local and CI runs need no key, because samples are canned.
2. The user creates a Groq API key, adds `GROQ_API_KEY` to `.env`, and runs `gh secret set GROQ_API_KEY --repo PavvanKumaar/AXIS`.
3. Run `databricks bundle deploy` to add `axis-event-build`.
4. Run a live local `axis-pipeline build --source events` once, and review the queries and pre-filter counts (task 1.4).
5. Dispatch `event-ingest` by hand once, and compare `axis.silver.fact_event` with the local build of the same bronze.
6. Leave the schedule on.

Rollback: disable the workflow, or delete the job. Bronze is never edited, so the event tables can be rebuilt after any rule fix.

## Open Questions

- The GDACS page size and the exact `fromdate` format are confirmed against the live API in task 1.3. This changes only request parameters, not the design.
