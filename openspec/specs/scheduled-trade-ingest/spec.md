# scheduled-trade-ingest Specification

## Purpose

Keeps AXIS's trade data current without manual steps: fetches in GitHub Actions (where internet access is allowed), uploads new raw files to Databricks and triggers processing.

## Requirements

### Requirement: Scheduled and manual trade runs
A GitHub Actions workflow SHALL run the trade ingest on a monthly schedule and on manual dispatch, then upload new raw files to the Databricks volume, then trigger the processing job and wait for it to finish.

#### Scenario: Monthly run
- **WHEN** the monthly schedule fires
- **THEN** the workflow fetches, uploads, triggers the job and reports the job's result as its own status

#### Scenario: Job fails
- **WHEN** the Databricks job run ends in failure
- **THEN** the workflow fails and links to the job run

### Requirement: Only new or revised data is fetched and uploaded
The workflow SHALL read the bronze manifest from the volume before fetching, SHALL skip a BACI release that is already landed, SHALL skip a Comtrade month only when its release and requested code set are unchanged, and SHALL upload only files not already in the volume, followed by the updated manifest.

#### Scenario: BACI release already landed
- **WHEN** the configured BACI release is already in the volume's manifest
- **THEN** the workflow does not download the release again

#### Scenario: Nothing new
- **WHEN** every requested Comtrade month is landed with its current `lastReleased` and code set, and the BACI release is landed
- **THEN** no files are uploaded and the job is not triggered

#### Scenario: Comtrade month revised
- **WHEN** Comtrade's availability shows a newer `lastReleased` for a month already in the volume's manifest
- **THEN** the workflow fetches that month again, uploads the new file under its own run id, and triggers the job

#### Scenario: Watched code set changed
- **WHEN** a code is added to the watchlist and a month was landed with the old code set
- **THEN** the workflow fetches that month again with the new code set and uploads it

### Requirement: Broken downloads are never uploaded
The workflow SHALL upload only files that passed body validation at ingest. A source whose body fails validation SHALL not be marked landed in the manifest that is uploaded, so the next run retries it, and the workflow SHALL end with a failed status naming the source and period or release.

#### Scenario: Empty Comtrade body
- **WHEN** Comtrade returns an empty body for a requested month
- **THEN** no file for that month is uploaded, the uploaded manifest does not list it, and the workflow ends failed naming Comtrade and the month

#### Scenario: Truncated BACI download
- **WHEN** the BACI ZIP download is truncated and fails the archive check
- **THEN** the ZIP is not uploaded, the release is not marked landed, and the next run downloads it again

### Requirement: Credentials only from secrets
The workflow SHALL take `DATABRICKS_HOST`, `DATABRICKS_TOKEN` and `COMTRADE_API_KEY` from GitHub secrets, SHALL never print them, and SHALL fail naming the missing secret when one is absent.

#### Scenario: Missing Databricks token
- **WHEN** the workflow runs without `DATABRICKS_TOKEN`
- **THEN** it fails before fetching, naming `DATABRICKS_TOKEN`

### Requirement: A failed source still uploads the others
When one trade source fails to fetch or fails validation, the workflow SHALL still upload and process what the other source landed, and SHALL finish with a failed status.

#### Scenario: Comtrade down
- **WHEN** Comtrade fails on every retry and a new BACI release lands
- **THEN** the BACI files are uploaded, the job runs, and the workflow ends failed, naming Comtrade
