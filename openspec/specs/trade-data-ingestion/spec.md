# trade-data-ingestion Specification

## Purpose

Brings external trade data (CEPII BACI and UN Comtrade) into AXIS exactly as published, with enough provenance to trace every later number back to the file and release it came from.

## Requirements

### Requirement: Raw trade files are landed unchanged
The system SHALL store each fetched BACI or Comtrade payload byte-for-byte as received, in the raw (bronze) layer, partitioned by source, date and run id. Raw files SHALL never be edited after landing.

#### Scenario: BACI file landed as received
- **WHEN** a BACI release file is fetched
- **THEN** the raw layer holds a file under `source=baci/date=<fetch date>/run_id=<id>/` whose checksum equals the checksum of the downloaded bytes

#### Scenario: Re-landing does not overwrite
- **WHEN** a later run fetches the same BACI release again
- **THEN** the earlier run's raw file is unchanged and the new copy lands under its own run id

### Requirement: Every landed file carries provenance
The system SHALL record, for each landed file, its source, the source's release or version identifier, the source URL or query, the fetch timestamp in UTC, the run id and a content checksum.

#### Scenario: Provenance recorded for a Comtrade pull
- **WHEN** a monthly Comtrade pull for India imports of period 2024-06 completes
- **THEN** a manifest entry exists with source `comtrade`, period `2024-06`, the query parameters used, the UTC fetch time, the run id and the checksum

### Requirement: BACI is limited to India as importer and the watched codes
The system SHALL keep only BACI rows where the importer is India, plus the world-export rows for watched HS6 codes needed later for fallback ranking, and SHALL discard all other rows before they reach silver tables.

#### Scenario: Non-India flows dropped
- **WHEN** a BACI year file containing flows from Brazil to China is processed
- **THEN** no row with importer China appears in the trade facts

#### Scenario: World exports of watched codes kept
- **WHEN** a BACI year file contains Malaysia's exports of HS 151110 to Pakistan
- **THEN** that flow is kept in the export-supply data for HS 151110

### Requirement: Comtrade pulls India monthly imports only
The system SHALL request UN Comtrade monthly import data with India as reporter for the watched HS6 codes, and SHALL respect the free key's daily call quota by fetching only periods not already landed.

#### Scenario: Already-landed period skipped
- **WHEN** a Comtrade pull is requested for periods 2024-05 and 2024-06 and 2024-05 is already landed
- **THEN** only one request is made, for 2024-06

#### Scenario: Missing key
- **WHEN** a live Comtrade pull runs and no subscription key is configured
- **THEN** the run fails with a message naming the missing setting and lands no files

### Requirement: Ingestion runs offline on samples
The system SHALL run the full ingest-to-facts flow from the checked-in sample files with no network access and no API key.

#### Scenario: Sample run in CI
- **WHEN** the pipeline runs in sample mode on a machine with no network
- **THEN** it completes and produces the reference and trade fact tables from `data/samples/`

### Requirement: A failed source does not stop the others
The system SHALL retry each external fetch with backoff, and when one source still fails SHALL record the failure and continue with the remaining sources.

#### Scenario: Comtrade down, BACI succeeds
- **WHEN** Comtrade returns HTTP 503 on every retry during a run that also fetches BACI
- **THEN** the BACI files land, the run reports Comtrade as failed, and the process exits non-zero
