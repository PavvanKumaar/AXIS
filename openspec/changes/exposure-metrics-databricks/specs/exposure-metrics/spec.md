# Spec Delta

## Purpose

Turns India's trade facts into the exposure figures AXIS shows for each watched commodity: who India buys from, how concentrated that is, and how it is changing, with every threshold visible as configuration.

## ADDED Requirements

### Requirement: Import share by source country
For each watched HS6 code and year, the system SHALL compute each source country's import share as the value of India's imports of that code from that country divided by India's total imports of that code in that year, using annual BACI rows from the trade fact table. Shares for one code and year SHALL sum to 1.

#### Scenario: Shares of three suppliers
- **WHEN** India's imports of HS 151110 in 2023 are 50 from Indonesia, 30 from Malaysia and 20 from Thailand (USD)
- **THEN** the shares are 0.5, 0.3 and 0.2

#### Scenario: Shares sum to one
- **WHEN** shares are computed for any code and year with imports
- **THEN** they sum to 1 within 1e-9

#### Scenario: No imports
- **WHEN** India has no imports of a watched code in a year
- **THEN** no share rows exist for that code and year and no division by zero occurs

### Requirement: Concentration as HHI with bands
The system SHALL compute the Herfindahl-Hirschman index per HS6 code and year as the sum of squared import shares, on a 0 to 1 scale, and SHALL label it with a band (`low`, `moderate`, `high`) using thresholds read from `config/metrics.yaml`.

#### Scenario: HHI of three suppliers
- **WHEN** the shares are 0.5, 0.3 and 0.2
- **THEN** HHI is 0.38

#### Scenario: Single source
- **WHEN** one country supplies all of India's imports of a code in a year
- **THEN** HHI is 1.0 and the band is `high`

#### Scenario: Band thresholds come from configuration
- **WHEN** the `high` threshold in `config/metrics.yaml` is changed from 0.25 to 0.40 and metrics are rebuilt
- **THEN** a code with HHI 0.38 changes from band `high` to `moderate`

### Requirement: Major source flag
The system SHALL flag a source country as a major source for a code and year when its import share is at or above the major-source threshold in `config/metrics.yaml` (default 0.05). Event matching uses this flag later.

#### Scenario: Threshold boundary
- **WHEN** a country's share is exactly 0.05 with the default threshold
- **THEN** it is flagged as a major source

### Requirement: Five-year trend
For each code, source country and year, the system SHALL compute the change in import share in percentage points and the compound annual growth rate of import value over a window of years ending at that year, with the window length (default 5 years) read from configuration. Where the start year of the window has no data, the trend SHALL be null and the number of years available SHALL be recorded.

#### Scenario: Share change over the window
- **WHEN** Indonesia's share of HS 151110 is 0.40 in 2019 and 0.50 in 2023 with a 5-year window
- **THEN** the 2023 row has share change +10.0 percentage points

#### Scenario: Value growth
- **WHEN** import value from a country is 100 in 2019 and 146.41 in 2023
- **THEN** the 2023 row has value CAGR 0.10

#### Scenario: Short history
- **WHEN** a country first supplies a code in 2022 and the window ends in 2023
- **THEN** the 2023 trend values are null and years available is 2

### Requirement: Gold exposure table
The system SHALL publish the metrics as `gold_exposure`, one row per HS6 code, source country and year, holding the import value, share, HHI, HHI band, major-source flag, trend values, the commodity group, and point-in-time columns: the latest `published_at` and latest `ingested_at` of the facts used.

#### Scenario: One row per key
- **WHEN** `gold_exposure` is built from the samples
- **THEN** no two rows share the same HS6, source country and year

#### Scenario: Point-in-time columns
- **WHEN** any `gold_exposure` row is selected
- **THEN** its `ingested_at` is no earlier than the `ingested_at` of every fact row it was computed from

### Requirement: SQL and Python agree
The gold table SQL and the plain-Python metric functions SHALL produce the same share, HHI and trend values for the same input. The Python functions SHALL have no dependency on Spark or DuckDB, so the API can import them.

#### Scenario: Same numbers both ways
- **WHEN** the sample `fact_trade` rows are passed to the Python functions and `gold_exposure` is built by SQL
- **THEN** every share, HHI and trend value matches within 1e-9

### Requirement: Hand check for three codes
For the checked-in samples, the shares and HHI for three watched codes (one per group) in one year SHALL equal values worked by hand and documented in `data/samples/README.md`.

#### Scenario: Documented hand check
- **WHEN** the sample build completes
- **THEN** the HHI and shares in `gold_exposure` for HS 151110, 294110 and 854231 in 2023 equal the documented hand-check values
