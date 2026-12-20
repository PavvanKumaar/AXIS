# Spec Delta

## Purpose

Keeps AXIS's trade data current without manual steps: fetches in GitHub Actions (where internet access is allowed), uploads new raw files to Databricks and triggers processing.

## ADDED Requirements

### Requirement: Scheduled and manual trade runs
A GitHub Actions workflow SHALL run the trade ingest on a monthly schedule and on manual dispatch, then upload new raw files to the Databricks volume, then trigger the processing job and wait for it to finish.

#### Scenario: Monthly run
- **WHEN** the monthly schedule fires
- **THEN** the workflow fetches, uploads, triggers the job and reports the job's result as its own status

#### Scenario: Job fails
- **WHEN** the Databricks job run ends in failure
- **THEN** the workflow fails and links to the job run

### Requirement: Only new data is fetched and uploaded
The workflow SHALL read the bronze manifest from the volume before fetching, SHALL skip a BACI release or Comtrade month that is already landed, and SHALL upload only files not already in the volume, followed by the updated manifest.

#### Scenario: BACI release already landed
- **WHEN** the configured BACI release is already in the volume's manifest
- **THEN** the workflow does not download the release again

#### Scenario: Nothing new
- **WHEN** every requested Comtrade month and the BACI release are already landed
- **THEN** no files are uploaded and the job is not triggered

### Requirement: Credentials only from secrets
The workflow SHALL take `DATABRICKS_HOST`, `DATABRICKS_TOKEN` and `COMTRADE_API_KEY` from GitHub secrets, SHALL never print them, and SHALL fail naming the missing secret when one is absent.

#### Scenario: Missing Databricks token
- **WHEN** the workflow runs without `DATABRICKS_TOKEN`
- **THEN** it fails before fetching, naming `DATABRICKS_TOKEN`

### Requirement: A failed source still uploads the others
When one trade source fails to fetch, the workflow SHALL still upload and process what the other source landed, and SHALL finish with a failed status.

#### Scenario: Comtrade down
- **WHEN** Comtrade fails on every retry and a new BACI release lands
- **THEN** the BACI files are uploaded, the job runs, and the workflow ends failed, naming Comtrade
