# Spec Delta

## Purpose

Fetches natural-hazard alerts from GDACS and USGS and candidate disruption news from GDELT into the bronze layer, incrementally and offline-testable, so events can be extracted and deduplicated later.

## ADDED Requirements

### Requirement: GDACS events are fetched at every alert level
The system SHALL fetch GDACS events of the configured types (by default earthquakes, tropical cyclones, floods, volcanoes, droughts and wildfires) at green, orange and red alert levels, for every event running at any time within the fetch window, following every result page, and land each response unchanged in bronze with its source, `fetched_at` and `run_id`.

#### Scenario: Green alerts included
- **WHEN** GDACS returns a green-level flood and a red-level cyclone for the window
- **THEN** both events are in the landed body, and the request asked for all three alert levels explicitly

#### Scenario: Episode update fetched again
- **WHEN** a GDACS cyclone that began 10 days ago gets a new episode
- **THEN** the next run's response holds the new episode and is landed as a new file, and the earlier file is left unchanged

#### Scenario: Results over one page
- **WHEN** GDACS has more events in the window than fit on one result page
- **THEN** pages are requested until one is short or empty, every page is landed, and nothing is landed unless every page is valid

### Requirement: USGS earthquakes are fetched by update time
The system SHALL fetch USGS earthquakes of magnitude 4.5 or more whose `updated` time falls since the last successful USGS fetch, as GeoJSON, and land each response unchanged in bronze.

#### Scenario: Revised quake fetched
- **WHEN** USGS revises the magnitude of a quake that occurred before the window but was updated inside it
- **THEN** the revised record is in the landed body

#### Scenario: Small quakes left out
- **WHEN** a magnitude 4.2 quake occurs inside the window
- **THEN** the request does not ask for it and it is not landed

### Requirement: Fetch windows come from the manifest with an overlap
The GDACS, USGS and GDELT windows SHALL start at the source's last successful `fetched_at` in the bronze manifest minus a configured overlap (default 6 hours), and SHALL fall back to a configured lookback when the source has never landed (default 7 days, and 30 days for GDACS so events already running are picked up). A failed fetch SHALL NOT move the window forward.

#### Scenario: First run
- **WHEN** the manifest has no USGS entry
- **THEN** the USGS request asks for quakes updated in the last 7 days

#### Scenario: Failed run retried
- **WHEN** the USGS fetch fails in one run and succeeds in the next
- **THEN** the next run's window starts from the last successful USGS fetch, so no update is skipped

### Requirement: Event bodies are validated before landing
Every GDACS, USGS and GDELT body SHALL be checked before it is landed: it parses as JSON and has the expected top-level shape (a feature collection for GDACS and USGS, an article list for GDELT). An invalid body SHALL NOT be landed, and the source SHALL be reported as failed with the reason. An empty but valid result SHALL be landed and is not a failure.

#### Scenario: HTML error page
- **WHEN** GDELT answers with HTTP 200 and an HTML error page
- **THEN** nothing is landed for that call and GDELT is reported as failed, naming the call

#### Scenario: Quiet window
- **WHEN** USGS returns a valid feature collection with no features
- **THEN** the body is landed and USGS is reported as succeeded with 0 events

### Requirement: GDELT is searched with configured disruption queries
The system SHALL search GDELT DOC for each configured query, each one pairing disruption terms (such as export ban, tariff, strike, port closure, shortage, conflict) with commodity or country terms, for the window since that query's last successful fetch, spacing calls by a configured interval. It SHALL back off and retry when GDELT signals a rate limit, and SHALL record when a query hit the 250-record limit.

#### Scenario: Query hits the limit
- **WHEN** a query returns 250 articles
- **THEN** the run report says the query was truncated, naming it, so the query or window can be narrowed

#### Scenario: Rate limited
- **WHEN** GDELT answers a query with a rate-limit response
- **THEN** the call is retried with backoff, and if it still fails GDELT is reported as failed naming the query, the other queries and sources continue, and that query's next window starts from its own last successful fetch

### Requirement: GDELT articles are pre-filtered before extraction
Before extraction, articles SHALL be kept only when the headline matches at least one disruption keyword and at least one commodity or country keyword, the domain is not on the configured block list, and the URL or normalised headline has not already been seen. At most the configured number of articles (default 300) SHALL go to the extractor per run, newest first. Each kept article SHALL record which keywords matched.

#### Scenario: Off-topic headline dropped
- **WHEN** an article headline mentions a tariff but no watched commodity, commodity group or country
- **THEN** the article is not sent to the extractor

#### Scenario: Syndicated copy dropped
- **WHEN** two articles from different domains have the same normalised headline
- **THEN** only the first one seen is sent to the extractor

#### Scenario: Over the cap
- **WHEN** 420 articles pass the filter in one run
- **THEN** the newest 300 are sent to the extractor, and the run report shows how many were held back

### Requirement: Only headlines and links are stored from news
The system SHALL use only the URL, headline, domain, language, source country and seen date of each GDELT article, and SHALL never fetch or store article text. Landed GDELT bodies hold only what the article list returns, which has no article text.

#### Scenario: Article page never fetched
- **WHEN** an article passes the pre-filter
- **THEN** the system makes no request to the article's URL

### Requirement: Event sources run offline in tests and sample mode
Every event source SHALL be runnable against checked-in sample bodies with networking blocked, using the same code path as the live run.

#### Scenario: Sample ingest
- **WHEN** `axis-pipeline ingest --source events --sample` runs with no network
- **THEN** GDACS, USGS and GDELT sample bodies are landed in a sample lake and the run succeeds
