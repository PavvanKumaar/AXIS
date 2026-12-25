# exposure-metrics Specification

## Purpose

Turns India's trade facts into the exposure figures AXIS shows for each watched commodity: who India buys from, how concentrated that is, and how it is changing, with every threshold visible as configuration.

## Requirements

### Requirement: Import share by source country
For each watched HS6 code and year, the system SHALL compute each source country's import share as India's imports of that code from that country divided by India's total imports of that code in that year, using the annual BACI rows of one release. The total SHALL include every valid exporter before any watchlist filter, rounding or grouping. Shares for one code and year SHALL sum to 1.

#### Scenario: Shares of three suppliers
- **WHEN** India's imports of HS 151110 in 2024 are 50 from Indonesia, 30 from Malaysia and 20 from Thailand (USD)
- **THEN** the shares are 0.5, 0.3 and 0.2

#### Scenario: Shares sum to one
- **WHEN** shares are computed for any code and year with a positive total
- **THEN** they sum to 1 within 1e-9

#### Scenario: Shares computed before the watchlist
- **WHEN** India imports a code from four countries worth 40, 30, 20 and 10 and only the first three are shown
- **THEN** the shown shares are 0.4, 0.3 and 0.2, not rescaled over the shown countries

#### Scenario: No imports
- **WHEN** India has no imports of a watched code in a year
- **THEN** no share rows exist for that code and year and no division by zero occurs

#### Scenario: All-zero denominator
- **WHEN** India has rows for a code and year but every valid value is 0
- **THEN** no share rows exist for that code and year, no division by zero occurs, and the build report lists the code and year as having a zero total

### Requirement: Concentration as HHI with bands
The system SHALL compute the Herfindahl-Hirschman index per HS6 code and year as the sum of squared import shares, on a 0 to 1 scale, and SHALL label it with a band (`low`, `moderate`, `high`) using thresholds read from `config/metrics.yaml`. The default thresholds (0.15 and 0.25) are scanning defaults, not calibrated cut-offs, and the continuous HHI SHALL be published alongside the band.

#### Scenario: HHI of three suppliers
- **WHEN** the shares are 0.5, 0.3 and 0.2
- **THEN** HHI is 0.38

#### Scenario: Single source
- **WHEN** one country supplies all of India's imports of a code in a year
- **THEN** HHI is 1.0 and the band is `high`

#### Scenario: Equal suppliers
- **WHEN** a code's imports are split equally across 10, 5 or 4 suppliers
- **THEN** HHI is 0.10 (`low`), 0.20 (`moderate`) or 0.25 (`high`) respectively, within 1e-9

#### Scenario: HHI exactly at the lower threshold
- **WHEN** a code's HHI is exactly 0.15 with the default thresholds
- **THEN** the band is `moderate`

#### Scenario: HHI stays within its bounds
- **WHEN** HHI is computed for any code and year with n suppliers
- **THEN** it lies within [1/n, 1]

#### Scenario: Band thresholds come from configuration
- **WHEN** the `high` threshold in `config/metrics.yaml` is changed from 0.25 to 0.40 and metrics are rebuilt
- **THEN** a code with HHI 0.38 changes from band `high` to `moderate`

### Requirement: Major source flag
The system SHALL flag a source country as a major source for a code and year when its import share is at or above the major-source threshold in `config/metrics.yaml` (default 0.05). Event matching uses this flag later.

#### Scenario: Threshold boundary
- **WHEN** a country's share is exactly 0.05 with the default threshold
- **THEN** it is flagged as a major source

#### Scenario: Just below the threshold
- **WHEN** a country's share is 0.0499 with the default threshold
- **THEN** it is not flagged as a major source

### Requirement: Five-year trend
For each code, source country and year y, the system SHALL compute the share change in percentage points and the value CAGR between the exact calendar years y−4 and y, with the window length (default 5) read from configuration. The start-year share SHALL be published with the change. The trend SHALL be null when the start year has no row, and the CAGR SHALL be null when the start value is 0.

#### Scenario: Share change over the window
- **WHEN** Indonesia's share of HS 151110 is 0.40 in 2020 and 0.50 in 2024 with a 5-year window
- **THEN** the 2024 row has share change +10.0 percentage points and start share 0.40

#### Scenario: Value growth
- **WHEN** import value from a country is 100 in 2020 and 146.41 in 2024
- **THEN** the 2024 row has value CAGR 0.10

#### Scenario: Short history
- **WHEN** a country first supplies a code in 2023 and the window ends in 2024
- **THEN** the 2024 share change, start share and CAGR are null and years available is 2

#### Scenario: Zero start value
- **WHEN** a country has a row in 2020 with value 0 and a positive value in 2024
- **THEN** the 2024 CAGR is null and the share change is computed from a start share of 0

#### Scenario: Missing middle year
- **WHEN** a country has rows for 2020, 2021, 2023 and 2024 but not 2022
- **THEN** the 2024 row has years available 4 and its share change and CAGR are computed from 2020 and 2024

### Requirement: Weight coverage
For each code and year, the system SHALL publish the share of import value whose rows report a quantity, and tonnage figures SHALL be flagged as incomplete when that coverage is below the minimum in `config/metrics.yaml` (default 0.9).

#### Scenario: One supplier without weight
- **WHEN** a code's imports are 60 from a country with a quantity and 40 from a country with no quantity
- **THEN** the weight coverage for that code and year is 0.6 and its tonnage is flagged as incomplete

#### Scenario: Full coverage
- **WHEN** every row for a code and year reports a quantity
- **THEN** the weight coverage is 1.0 and tonnage is not flagged

### Requirement: Gold exposure table
The system SHALL publish the metrics as `gold_exposure`, one row per HS6 code, source country and year, holding the import value, quantity, weight coverage, share, start share, HHI, HHI band, major-source flag, trend values, years available, the commodity group, the BACI release, and point-in-time columns taken from the fact versions used.

#### Scenario: One row per key
- **WHEN** `gold_exposure` is built from the samples
- **THEN** no two rows share the same HS6, source country and year

#### Scenario: Point-in-time columns come from the versions used
- **WHEN** a fact used by a `gold_exposure` row was first received on 1 February and a revision of it was received on 1 April, and gold is built as of 15 March
- **THEN** the row uses the February value, and its `ingested_at` is no later than 15 March and is not the April receipt time

#### Scenario: Point-in-time columns are the latest of the inputs
- **WHEN** any `gold_exposure` row is selected
- **THEN** its `ingested_at` and `published_at` equal the latest `ingested_at` and `published_at` among the fact versions used for its code-year and trend years

### Requirement: SQL and Python agree
The gold table SQL and the plain-Python metric functions SHALL produce the same share, HHI, trend and weight coverage values for the same input. The Python functions SHALL have no dependency on Spark or DuckDB, so the API can import them.

#### Scenario: Same numbers both ways
- **WHEN** the sample `fact_trade` rows and the synthetic edge-case fixtures are passed to the Python functions and built by SQL
- **THEN** every share, HHI, trend and weight coverage value matches within 1e-9

### Requirement: Hand check for three codes
For the checked-in samples, the shares and HHI for three watched codes (one per group) in the latest sample year SHALL equal values worked by hand and documented in `data/samples/README.md`.

#### Scenario: Documented hand check
- **WHEN** the sample build completes
- **THEN** the HHI and shares in `gold_exposure` for HS 151110, 294110 and 854231 in 2024 equal the documented hand-check values
