# Spec Delta

## Purpose

Builds the silver event tables from bronze: one row per real-world event in `fact_event`, every alert or article behind it in `event_source`, and dated policy status changes in `event_status`, using fixed deduplication rules.

## ADDED Requirements

### Requirement: Event tables are rebuilt from bronze
The build SHALL produce `fact_event`, `event_source` and `event_status` from the landed GDACS, USGS, GDELT and extraction files listed in the manifest, rewritten whole on every build. Building twice from the same bronze SHALL give the same rows.

#### Scenario: Rebuild without new files
- **WHEN** the build runs twice with no new files landed in between
- **THEN** all three tables have the same rows, including the same event ids

### Requirement: Events carry the agreed columns
Each `fact_event` row SHALL hold a stable `event_id`, `event_type`, `category` (hazard or news), point latitude and longitude when known, `countries` (ISO3, where it originates), `affected_countries` (ISO3, the named targets of a news event, empty for hazards and for measures on every buyer), `commodity_groups`, `severity` (low, medium or high) with the source's raw value, `confidence`, `first_seen`, `last_updated`, `ended_at`, `status`, `source_count`, `published_at` and `ingested_at`.

#### Scenario: Quake row
- **WHEN** one USGS quake of magnitude 6.4 is built
- **THEN** its row has category hazard, type earthquake, its point, severity medium with raw value "M6.4", confidence 1 and source count 1

### Requirement: Updates join their event by native ID
Records SHALL be joined to one event by native ID before any other rule. A USGS record SHALL join an event when any value in its `ids` list matches any id already on that event, and the event SHALL take its fields from the record with the newest `updated`. A GDACS record SHALL join on event type and event id, each episode being an update.

#### Scenario: USGS preferred id changes
- **WHEN** a quake first lands as `us7000abcd` with ids `us7000abcd` and later lands with preferred id `at00xyz` and ids `at00xyz,us7000abcd`
- **THEN** there is one event, with the fields of the later record and both records in `event_source`

#### Scenario: GDACS episodes
- **WHEN** GDACS cyclone event 1001234 lands with episodes 1, 2 and 3
- **THEN** there is one event whose severity and `last_updated` come from episode 3

### Requirement: The same hazard from two sources is one event
A GDACS earthquake and a USGS earthquake SHALL be one event when they are of the same type, their points are within the configured distance (default 100 km) and their times are within the configured window (default 72 hours). An event SHALL hold at most one native event from each source, so two USGS quakes with distinct ids, such as a mainshock and its aftershock, stay separate events.

#### Scenario: Same quake twice
- **WHEN** GDACS and USGS report a quake 30 km and 20 minutes apart
- **THEN** `fact_event` has one event with source count 2 and both sources linked

#### Scenario: Aftershock stays separate
- **WHEN** USGS reports a magnitude 7.4 quake and, 6 hours later and 40 km away, a magnitude 6.5 aftershock with a different id
- **THEN** there are two events, and a GDACS record of the mainshock joins only the closer match in time and distance

#### Scenario: Too far apart
- **WHEN** two quakes of the same type are 150 km apart within an hour
- **THEN** they are two events

### Requirement: Policy events keep one event across status changes
A news result of type export ban, import restriction or tariff SHALL open a new event when it is announced or effective and no open event exists for the same country, commodity group and type. A later result for that key SHALL join the open event within the configured window (default 180 days). An event SHALL close when it is lifted. Its `status` is the latest status by status date.

#### Scenario: Ban announced, widened and lifted
- **WHEN** results for an Indonesian palm-oil export ban arrive as announced (22 April), effective (28 April), widened (2 May) and lifted (23 May)
- **THEN** there is one event with four `event_status` rows in date order and status lifted

#### Scenario: New ban after a lift
- **WHEN** a new export-ban announcement for the same country and group arrives after the earlier ban was lifted
- **THEN** it opens a second event

### Requirement: Other news events join within the time window
A news result of type strike, port closure, conflict or shortage SHALL join an existing event of the same type, country and commodity group whose `last_updated` is within the configured window (default 72 hours) of the result's date, and SHALL open a new event otherwise. A result naming several countries or groups SHALL make one event per country and group, each linking the same article.

#### Scenario: Strike reported by three outlets
- **WHEN** three articles over two days report the same port strike in Chile for the oils group
- **THEN** there is one event with source count 3

#### Scenario: Two countries
- **WHEN** one result names a conflict affecting `UKR` and `RUS`
- **THEN** there are two events, one per country, both linked to that article

### Requirement: Event ids stay stable across rebuilds
`event_id` SHALL be derived from the event's first member: the one landed first, with ties broken by source key. A rebuild that adds later members SHALL NOT change an existing event's id.

#### Scenario: Second source arrives later
- **WHEN** a USGS quake is built, and a later build adds the matching GDACS record
- **THEN** the event keeps the id it had after the first build

### Requirement: News events are keyed by the originating country
News events SHALL be split and joined by their originating `countries` only. An event's `affected_countries` SHALL be the union of its members' affected countries, so a two-country measure stays one event.

#### Scenario: Tariff on another country's goods
- **WHEN** one result is a tariff with countries `USA` and affected countries `CHN`, and a later result for the same tariff adds affected country `KOR`
- **THEN** there is one event in `USA`, with affected countries `CHN` and `KOR`

### Requirement: Hazard countries are resolved, never guessed
GDACS events SHALL take their countries from GDACS. A USGS event SHALL take the countries of a GDACS record joined to it, otherwise the country named at the end of its place text, through the names and aliases in the event country reference. When no country resolves, `countries` SHALL be empty and the event flagged `country_unresolved`.

#### Scenario: Place text
- **WHEN** a USGS quake's place is "18 km SSW of Hualien City, Taiwan" and no GDACS record joins it
- **THEN** its countries are `TWN`

#### Scenario: Open ocean
- **WHEN** a USGS quake's place is "Mid-Atlantic Ridge"
- **THEN** its countries are empty and it is flagged `country_unresolved`

### Requirement: Severity uses a configured mapping per source
`severity` SHALL be set from the configured mapping: GDACS alert level (green low, orange medium, red high); USGS PAGER alert when present, otherwise magnitude bands (default below 6.0 low, 6.0 to 6.9 medium, 7.0 and above high); news results from the extractor. A merged event SHALL take the highest severity among its sources and keep each source's raw value in `event_source`.

#### Scenario: Merged severity
- **WHEN** a GDACS orange alert and a USGS magnitude 7.1 quake are one event
- **THEN** the event's severity is high, and `event_source` keeps "orange" and "M7.1"

### Requirement: Every event links to all its sources
`event_source` SHALL have one row per alert or article behind each event, with URL, source, native id, `published_at`, `fetched_at` and raw severity, and for news rows the extractor `model` and `prompt_version`. Article rows SHALL hold the headline and URL only.

#### Scenario: Merged quake sources
- **WHEN** an event joins a GDACS record and two USGS records
- **THEN** `event_source` has three rows for that event, each with its link back to the source

### Requirement: Not-relevant and invalid results build no events
News results marked not relevant, and results without at least one resolved country, SHALL NOT create events. They SHALL still be counted in the build report by reason.

#### Scenario: Not relevant
- **WHEN** 40 of 120 extracted articles are marked not relevant
- **THEN** no event is created from them and the build report shows 40 not relevant
