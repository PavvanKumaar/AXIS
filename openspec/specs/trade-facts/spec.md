# trade-facts Specification

## Purpose

Holds India's imports by source country, HS6 code and period as one cleaned, typed table with standard codes and units, the base for every exposure, match and scenario figure AXIS shows.

## Requirements

### Requirement: One row per flow, source and period
The trade fact table SHALL hold one row per exporter, importer, HS6 code, period and data source, where period is a year for BACI and a month for Comtrade, and SHALL keep BACI and Comtrade rows side by side rather than merging them.

#### Scenario: Both sources for the same flow
- **WHEN** BACI has Indonesia→India HS 151110 for 2023 and Comtrade has the same flow for 2023-06
- **THEN** the table holds one row with source `baci`, period `2023`, granularity `year`, and one with source `comtrade`, period `2023-06`, granularity `month`

#### Scenario: Re-run does not duplicate
- **WHEN** the same raw files are processed twice
- **THEN** the row count is unchanged after the second run

### Requirement: Values are in USD and tonnes
The system SHALL store trade value in US dollars (not thousands) and quantity in metric tonnes, converting from each source's published unit, and SHALL keep quantity empty when the source does not report it.

#### Scenario: BACI value converted from thousands
- **WHEN** a BACI row reports value 4820.4 (thousand USD) and quantity 5100.2 (tonnes)
- **THEN** the fact row has `value_usd` 4820400 and `quantity_t` 5100.2

#### Scenario: Comtrade weight converted from kilograms
- **WHEN** a Comtrade row reports net weight 12500000 kg
- **THEN** the fact row has `quantity_t` 12500

#### Scenario: Missing quantity
- **WHEN** a source row has no quantity
- **THEN** `quantity_t` is null and the row is still kept

### Requirement: Every row is point-in-time traceable
Every fact row and fact version SHALL carry `published_at` (when the source released it), `ingested_at` (when AXIS first landed that version), the source release identifier and the run id of the raw file it came from. A query as of a cutoff SHALL return, per flow, the latest version whose `ingested_at` and `published_at` are both at or before the cutoff, so it returns the value AXIS knew at that time.

#### Scenario: As-of query excludes later data
- **WHEN** trade facts are queried as known on 28 April 2022
- **THEN** no row with `ingested_at` after 28 April 2022 is returned

#### Scenario: As-of query returns the value known at the cutoff
- **WHEN** Indonesia→India HS 151110 for 2023-05 is first landed on 1 February with value 459,524,577.59 USD, and a revision with value 12,345 USD published on 1 March is landed on 1 April
- **THEN** a query as of 15 February returns 459,524,577.59, a query as of 15 March still returns 459,524,577.59, and a query as of 2 April returns 12,345

#### Scenario: Traceable to raw file
- **WHEN** any fact row is selected
- **THEN** its run id and release identify exactly one landed raw file

### Requirement: Invalid rows are rejected visibly
The system SHALL reject rows with unknown country or commodity codes, negative values or unparseable periods into a rejects table with the reason, SHALL hold each rejected record once per source and reason however many times its file is landed, and SHALL report the reject count and rejected value in USD per reason for each run.

#### Scenario: Negative value
- **WHEN** a raw row has value -10
- **THEN** it is in the rejects table with reason `negative_value` and absent from the fact table

#### Scenario: Same file landed twice
- **WHEN** a raw file containing one row with an unknown country code is landed in two runs
- **THEN** the rejects table holds that record once with reason `unknown_country_code`

#### Scenario: Reject report shows value
- **WHEN** a run rejects two rows worth 1,500,000 USD and 10 USD for the same reason
- **THEN** the reject report shows a count of 2 and a value of 1,500,010 USD for that reason

### Requirement: Sample totals match a hand check
For the checked-in samples, India's total imports per HS6 code and year from the fact table SHALL equal the totals computed by hand from the sample source files.

#### Scenario: Palm oil sample total
- **WHEN** the sample run completes
- **THEN** the sum of `value_usd` for HS 151110, importer IND, source `baci`, year 2023 equals the documented hand-check total in `data/samples/README.md`

### Requirement: Every version of a trade fact is kept
The system SHALL keep an append-only history of trade facts with one row per version of each flow (source, exporter, importer, HS6, period), where a new version is any change in release, `published_at`, value or quantity. Each version SHALL carry its own `ingested_at`. The trade fact table SHALL be the current view: the latest version per flow.

#### Scenario: Revision adds a version
- **WHEN** a flow first landed with value 100 is landed again in a later release with value 120
- **THEN** the version history holds both rows, each with its own `ingested_at`, and the trade fact table holds only the row with value 120

#### Scenario: Identical data adds nothing
- **WHEN** the same raw files are processed twice
- **THEN** the version history row count is unchanged after the second run

### Requirement: Newest copy of a release is authoritative
Within one source release, the system SHALL build the current trade facts from the newest landed copy only. A flow that a newer copy of the same release omits SHALL be absent from the trade fact table, while its earlier versions stay in the version history.

#### Scenario: Key dropped in a newer copy
- **WHEN** a BACI release is landed twice and the second copy no longer contains Thailand→India HS 151110 for 2024
- **THEN** the trade fact table has no row for that flow, and the version history still holds the row from the first copy

### Requirement: Comtrade reported totals are kept
The system SHALL store Comtrade rows whose partner is World (code 0) in a separate reported-total table with value, quantity, release, `published_at`, `ingested_at` and run id, SHALL keep them out of the trade fact table, and SHALL not count them as rejects. Other aggregate partners SHALL still be rejected.

#### Scenario: World row stored as a total
- **WHEN** the May 2023 Comtrade sample is processed and it holds a World row for HS 151110 worth 690,138,425.86 USD
- **THEN** the reported-total table holds that row for importer IND, HS 151110, period 2023-05, and no trade fact or reject row is created from it
