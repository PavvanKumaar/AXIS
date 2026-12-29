# Spec Delta

## ADDED Requirements

### Requirement: Event job builds the event tables from the volume
A second Databricks job, `axis-event-build`, SHALL read the event files and manifest from the AXIS volume, build `fact_event`, `event_source` and `event_status` as Delta tables in `axis.silver` with the same SQL as the local build, and SHALL make no outbound internet calls. It SHALL be defined in the same Asset Bundle, with no schedule of its own.

#### Scenario: Event job after an upload
- **WHEN** the job runs after GDACS, USGS, GDELT and extraction files have been uploaded
- **THEN** `axis.silver.fact_event`, `axis.silver.event_source` and `axis.silver.event_status` exist as Delta tables containing those events

#### Scenario: Trade tables untouched
- **WHEN** the event job runs
- **THEN** it writes no trade or gold table

### Requirement: Event tables match between engines
The parity test SHALL also build the sample event tables with DuckDB and with local Spark and compare them row by row, with list columns compared in a fixed order.

#### Scenario: Event parity on samples
- **WHEN** the parity test runs on the checked-in event samples
- **THEN** both engines produce the same rows in `fact_event`, `event_source` and `event_status`
