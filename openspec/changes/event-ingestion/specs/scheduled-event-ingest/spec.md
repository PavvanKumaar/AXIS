# Spec Delta

## Purpose

Runs event ingestion on a schedule in GitHub Actions: fetch hazards and news, extract news events, upload new raw files to the Databricks volume and build the event tables, so the disruption feed stays fresh.

## ADDED Requirements

### Requirement: Scheduled and manual event runs
A GitHub Actions workflow SHALL run every 6 hours and on manual dispatch. Each run SHALL fetch GDACS, USGS and GDELT, extract pending articles, upload the new bronze files and then the manifest to the volume, run `axis-event-build` and wait for it.

#### Scenario: Scheduled run
- **WHEN** the 6-hourly schedule fires and the sources have new records
- **THEN** the new files are on the volume and `axis.silver.fact_event` includes the new events when the run ends

#### Scenario: Job fails
- **WHEN** `axis-event-build` fails
- **THEN** the workflow run fails and links to the job run

### Requirement: Only new files are uploaded
The run SHALL download the volume's manifest first, use it for the fetch windows and for pending articles, and upload only files whose paths are not already on the volume, with the manifest uploaded last. When nothing new was landed, the job SHALL NOT be started.

#### Scenario: Nothing new
- **WHEN** every source returns nothing new and no article is pending
- **THEN** nothing is uploaded, the job is not started and the run succeeds

### Requirement: Trade and event runs never write the volume at once
The event and trade workflows SHALL share one concurrency group that queues runs rather than cancelling them, so their manifest downloads and uploads never overlap.

#### Scenario: Monthly trade run during an event run
- **WHEN** the trade schedule fires while an event run is uploading
- **THEN** the trade run waits until the event run ends, and the volume's manifest keeps the entries of both

### Requirement: A failed source or extractor still uploads the rest
A source that fails or fails validation SHALL NOT be uploaded, while the other sources SHALL still be uploaded and the job still run. Extraction failures SHALL leave articles pending without blocking hazards. The run SHALL end failed when any source failed, naming it, and SHALL report pending articles without failing when only rate limits held them back.

#### Scenario: GDELT down
- **WHEN** GDELT fails and GDACS and USGS succeed
- **THEN** the GDACS and USGS files are uploaded, the job runs, and the run ends failed naming GDELT

#### Scenario: Groq daily limit
- **WHEN** Groq refuses calls after half the batches
- **THEN** the landed results and hazards are uploaded, the job runs, and the run succeeds and reports the pending count

### Requirement: Event run credentials come only from secrets
The workflow SHALL take `DATABRICKS_HOST`, `DATABRICKS_TOKEN` and `GROQ_API_KEY` from repository secrets through the environment, SHALL check that all three are set before fetching, and SHALL never print them.

#### Scenario: Groq key missing
- **WHEN** the workflow runs without the `GROQ_API_KEY` secret
- **THEN** it fails before fetching and the message names `GROQ_API_KEY` as the missing secret
