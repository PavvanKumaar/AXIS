# Spec Delta

## Purpose

Runs AXIS's silver and gold transforms inside Databricks on Delta tables, from raw files uploaded to a volume, with results that match the tested local pipeline exactly.

## ADDED Requirements

### Requirement: Job builds silver and gold from the volume
A Databricks job SHALL read the raw files and manifest from the AXIS Unity Catalog volume, build the silver tables (`dim_country`, `dim_commodity`, `fact_trade`, `fact_export_supply`, `rejects`) and `gold_exposure` as Delta tables in the `axis` catalog, and SHALL make no outbound internet calls.

#### Scenario: Job run after an upload
- **WHEN** the job runs after a BACI release and Comtrade months have been uploaded to the volume
- **THEN** `axis.silver.fact_trade` and `axis.gold.exposure` exist as Delta tables containing those rows

#### Scenario: No network inside the job
- **WHEN** the job runs
- **THEN** it reads only from the volume and catalog tables and fetches nothing from the internet

### Requirement: One set of SQL for both engines
The job SHALL run the same `.sql` transform files as the local DuckDB pipeline, through `spark.sql`, with no engine-specific copies of the rules.

#### Scenario: Shared files
- **WHEN** a transform rule changes in `pipeline/transforms/sql/`
- **THEN** both the local build and the Databricks job use the changed rule without further edits

### Requirement: DuckDB and Spark give identical results
The system SHALL include a parity test that builds the sample pipeline with DuckDB and with local Spark, and compares every silver and gold table row by row. CI SHALL run it on every push.

#### Scenario: Parity on samples
- **WHEN** the parity test runs on the checked-in samples
- **THEN** both engines produce the same rows in every table, with numbers equal within 1e-9

#### Scenario: Divergence caught
- **WHEN** a SQL change uses a function whose result differs between the engines
- **THEN** the parity test fails and names the table and the first differing row

### Requirement: Reruns are idempotent on Delta
Running the job again with no new files SHALL leave every silver and gold table with the same rows, and SHALL keep each fact row's earliest `ingested_at`. Earlier table versions SHALL stay available through Delta history.

#### Scenario: Second run with nothing new
- **WHEN** the job runs twice with no upload in between
- **THEN** the row counts and contents of all tables are unchanged

### Requirement: Job is defined in the repository
The job, its schedule-free trigger and its target catalog and volume SHALL be defined in a Databricks Asset Bundle in the repository, deployable with one command, with the workspace host and token taken from the environment and never committed.

#### Scenario: Deploy from a clean checkout
- **WHEN** a user with `DATABRICKS_HOST` and `DATABRICKS_TOKEN` set runs the documented deploy command
- **THEN** the job exists in their workspace and can be run
