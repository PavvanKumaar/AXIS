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
Every fact row SHALL carry `published_at` (when the source released it), `ingested_at` (when AXIS first landed it), the source release identifier and the run id of the raw file it came from. The `exposure-metrics-databricks` change modifies this requirement, because a first-seen `ingested_at` on a revised row lets an as-of query return the later value.

#### Scenario: As-of query excludes later data
- **WHEN** trade facts are queried as known on 28 April 2022
- **THEN** no row with `ingested_at` after 28 April 2022 is returned

#### Scenario: Traceable to raw file
- **WHEN** any fact row is selected
- **THEN** its run id and release identify exactly one landed raw file

### Requirement: Invalid rows are rejected visibly
The system SHALL reject rows with unknown country or commodity codes, negative values or unparseable periods into a rejects table with the reason, and SHALL report the reject count per run.

#### Scenario: Negative value
- **WHEN** a raw row has value -10
- **THEN** it is in the rejects table with reason `negative_value` and absent from the fact table

### Requirement: Sample totals match a hand check
For the checked-in samples, India's total imports per HS6 code and year from the fact table SHALL equal the totals computed by hand from the sample source files.

#### Scenario: Palm oil sample total
- **WHEN** the sample run completes
- **THEN** the sum of `value_usd` for HS 151110, importer IND, source `baci`, year 2023 equals the documented hand-check total in `data/samples/README.md`
